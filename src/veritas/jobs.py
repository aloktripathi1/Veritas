"""In-process job runner: a bounded thread pool, a heartbeat while a run executes, and recovery of runs a dead process left behind.

This is the stage-1 (single instance, no queue) design. A run interrupted by a restart is not resumed: reconciliation requeues it
from the start while attempts remain, then fails it. Stage 2 replaces this with an SQS worker (see docs/deploy.md)."""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from typing import Callable

from .config import Settings
from .db import Store
from .llm import LLM, LLMError
from .loader import LoadError
from .pipeline import PipelineError, run
from .storage import SnapshotStore

log = logging.getLogger("veritas.jobs")
HEARTBEAT_S = 30.0


class InlineExecutor(Executor):
    """Runs submitted work in the calling thread. For tests, so a request returns after its job finished."""

    def submit(self, fn, /, *args, **kwargs):
        from concurrent.futures import Future

        f: Future = Future()
        try:
            f.set_result(fn(*args, **kwargs))
        except BaseException as e:  # noqa: BLE001
            f.set_exception(e)
        return f


class JobRunner:
    def __init__(self, db: Store, settings: Settings, get_llm: Callable[[], LLM], today: Callable[[], str], snapshots: SnapshotStore | None = None,
                 executor: Executor | None = None, heartbeat_s: float = HEARTBEAT_S):
        self.db, self.settings, self.get_llm, self.today, self.snapshots, self.heartbeat_s = db, settings, get_llm, today, snapshots, heartbeat_s
        self.executor = executor or ThreadPoolExecutor(max_workers=settings.max_concurrent_runs, thread_name_prefix="run")

    def submit(self, run_id: str) -> None:
        self.executor.submit(self.execute, run_id)

    def shutdown(self) -> None:
        # Do not wait: a run still in flight keeps its heartbeat only while this process lives, so the next start reconciles it.
        self.executor.shutdown(wait=False, cancel_futures=True)

    def recover(self) -> dict[str, list[str]]:
        """Startup reconciliation of runs left 'running' or 'queued' by a previous process; resubmits what can still run."""
        out = self.db.reconcile(self.settings.stuck_after_s, self.settings.max_attempts)
        for run_id in out["resubmit"]:
            self.submit(run_id)
        if any(out.values()):
            log.warning("reconciled runs", extra={k: len(v) for k, v in out.items()})
        return out

    def _beat(self, run_id: str, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat_s):
            try:
                self.db.heartbeat(run_id)
            except Exception:   # a heartbeat failure must not kill the run; reconciliation will judge it
                log.exception("heartbeat failed", extra={"run_id": run_id})

    def execute(self, run_id: str) -> None:
        if not self.db.claim(run_id):
            return
        params = self.db.run_params(run_id)
        stop = threading.Event()
        beat = threading.Thread(target=self._beat, args=(run_id, stop), daemon=True)
        beat.start()
        model = None
        log.info("job started", extra={"run_id": run_id, "ticker": params["ticker"], "engine": params["engine"]})
        try:
            model = self.get_llm()
            today = self.today()
            if params["engine"] == "graph":
                from .graph import run_graph
                res = run_graph(params["ticker"], params["company"], params["docs_dir"], model, today, None, params["use_entailment"])
            else:
                res = run("robust", params["ticker"], params["company"], params["docs_dir"], model, today, None, params["use_entailment"])
            usage = dict(getattr(model, "usage", {}) or {})
            res.usage = usage
            cost = self.settings.cost_usd(int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)))
            digest = self._snapshot(res)
            self.db.save_result(run_id, res, cost, digest)
            log.info("job finished", extra={"run_id": run_id, "passed": res.validation.ok, "llm_calls": res.llm_calls, "repairs": res.repairs, "cost_usd": cost})
        except (LoadError, LLMError, PipelineError) as e:
            self._fail(run_id, f"{type(e).__name__}: {e}", model)
            log.warning("job failed", extra={"run_id": run_id, "error": str(e)[:300]})
        except Exception:   # a job must record any failure rather than die silently
            self._fail(run_id, "internal error (see server logs)", model)
            log.exception("job crashed", extra={"run_id": run_id})
        finally:
            stop.set()

    def _fail(self, run_id: str, message: str, model) -> None:
        usage = dict(getattr(model, "usage", {}) or {}) if model is not None else {}
        self.db.save_error(run_id, message, usage, self.settings.cost_usd(int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))))

    def _snapshot(self, res) -> str | None:
        """Store the brief and its registry as one immutable object; the run row keeps only the hash."""
        if self.snapshots is None:
            return None
        payload = {"brief": res.brief, "evidence": [e.model_dump() for e in res.evidence], "calculations": [c.model_dump() for c in res.calcs],
                   "conflicts": [c.model_dump() for c in res.conflicts], "issues": [i.model_dump() for i in res.validation.issues]}
        try:
            return self.snapshots.put(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8"), "application/json")
        except Exception:   # object storage trouble must not lose a finished run: the database already has the brief
            log.exception("snapshot failed")
            return None
