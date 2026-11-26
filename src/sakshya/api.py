"""HTTP API (FastAPI) over the pipeline: submit a brief job, poll it, read its evidence, re-validate an edited brief.

Every route except /healthz needs an API key (Authorization: Bearer <key>, or X-API-Key). Keys carry a per-minute rate limit and a
daily token and USD budget kept in the database; a run is refused when the budget cannot cover it. Jobs run on a bounded in-process
pool, are persisted to SQL, and runs a dead process left behind are reconciled at startup. SAKSHYA_DEMO_MODE serves cached briefs
and never calls an LLM. Configuration comes from environment variables only (see config.py). Requires the `api` extra.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from importlib import resources
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .clock import Clock, resolve_today
from .config import Settings, settings_from_env
from .db import ApiKey, Store
from .llm import LLM, make_llm
from .loader import LoadError
from .jobs import JobRunner
from .logging_setup import configure_logging
from .evidence import Calc
from .models import Conflict, Evidence, Issue
from .storage import SnapshotStore, make_snapshot_store
from .paths import PathError, default_docs_root, resolve_docs_dir
from .pipeline import validate_against_registry
from .validate import Metrics

log = logging.getLogger("sakshya.api")
MAX_BRIEF_CHARS = 50_000
DEMO_DIR = ("data", "demo")


class BriefRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=32, examples=["SRVCABLE"])
    company: str = Field(min_length=1, max_length=200, examples=["Sarvottam Cables Ltd"])
    docs_dir: str = Field(min_length=1, max_length=1000, description="relative to SAKSHYA_DOCS_ROOT, or absolute inside it")
    use_entailment: bool = True
    engine: Literal["graph", "classic"] = "graph"


class BriefAccepted(BaseModel):
    run_id: str
    status: Literal["queued", "done"] = "queued"


class BriefOut(BaseModel):
    run_id: str
    status: Literal["queued", "running", "done", "failed"]
    ticker: str
    passed: bool | None = None
    brief: str | None = None
    errors: list[Issue] = []
    warnings: list[Issue] = []
    evidence_count: int = 0
    llm_calls: int | None = None
    repairs: int | None = None
    seconds: float | None = None
    error: str | None = None
    source: str = "live"
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class EvidenceOut(BaseModel):
    evidence: list[Evidence]
    calculations: list[Calc]
    conflicts: list[Conflict]


class ValidateIn(BaseModel):
    brief_markdown: str = Field(min_length=1, max_length=MAX_BRIEF_CHARS)


class ValidateOut(BaseModel):
    ok: bool
    issues: list[Issue]
    metrics: Metrics


def seed_demo(db: Store) -> int:
    """Insert the recorded demo briefs shipped as package data (idempotent). They are real outputs of a recorded run, labelled source=demo."""
    n = 0
    root = resources.files("sakshya").joinpath(*DEMO_DIR)
    for d in root.iterdir():
        if not d.is_dir():
            continue
        meta = json.loads(d.joinpath("meta.json").read_text(encoding="utf-8"))
        reg = json.loads(d.joinpath("evidence.json").read_text(encoding="utf-8"))
        n += db.seed_demo(f"demo-{d.name}", d.name, meta["company"], d.joinpath("output.md").read_text(encoding="utf-8"),
                          [Evidence(**e) for e in reg["evidence"]], [Calc(**c) for c in reg["calculations"]], [Conflict(**c) for c in reg["conflicts"]],
                          [Issue(**i) for i in meta["issues"]], meta)
    return n


def create_app(llm: LLM | Callable[[], LLM] | None = None, store: Store | None = None, docs_root: str | Path | None = None,
               today: str | None = None, clock: Clock | None = None, settings: Settings | None = None, snapshots: SnapshotStore | None = None,
               inline: bool = False) -> FastAPI:
    """Build the app. `llm` is an LLM or a factory (default make_llm, called per job so credentials are only needed when a job runs).
    `inline=True` runs jobs in the request thread (tests)."""
    cfg = settings or settings_from_env()
    root = Path(docs_root or default_docs_root()).expanduser().resolve()
    db = store or Store(cfg.database_url, migrate=cfg.migrate_on_start, migration_url=cfg.migration_database_url)
    owned = store is None
    get_llm: Callable[[], LLM] = llm if callable(llm) else (lambda: llm) if llm is not None else make_llm
    snaps = snapshots if snapshots is not None else make_snapshot_store(cfg.s3_bucket, cfg.s3_endpoint_url, cfg.s3_region)
    from .jobs import InlineExecutor
    runner = JobRunner(db, cfg, get_llm, lambda: resolve_today(today, clock), snaps, InlineExecutor() if inline else None)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        seed_demo(db)
        if not cfg.demo_mode:
            runner.recover()
        yield
        runner.shutdown()
        if owned:
            db.close()      # a store passed in by the caller stays the caller's to close

    app = FastAPI(title="Sakshya API", version="0.1.0", description="Evidence-cited research briefs with deterministic validation.", lifespan=lifespan)
    if cfg.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(cfg.cors_origins), allow_methods=["GET", "POST"], allow_headers=["Authorization", "X-API-Key", "Content-Type", "Idempotency-Key"])

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        rid, t0 = request.headers.get("x-request-id") or uuid.uuid4().hex[:12], time.perf_counter()
        if int(request.headers.get("content-length") or 0) > cfg.max_body_bytes:
            response = JSONResponse({"detail": f"request body over {cfg.max_body_bytes} bytes"}, status_code=413)
        else:
            response = await call_next(request)
        response.headers["x-request-id"] = rid
        log.info("request", extra={"request_id": rid, "method": request.method, "path": request.url.path, "status": response.status_code,
                                   "ms": round((time.perf_counter() - t0) * 1000, 1)})
        return response

    def auth(request: Request, authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None)) -> ApiKey:
        token = x_api_key or (authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None)
        key = db.authenticate(token) if token else None
        if key is None:
            raise HTTPException(401, "missing or invalid API key", headers={"WWW-Authenticate": "Bearer"})
        if not db.allow_request(key):
            raise HTTPException(429, f"rate limit of {key.rate_per_min} requests per minute exceeded", headers={"Retry-After": "30"})
        request.state.key = key
        return key

    def need_run(run_id: str) -> dict[str, Any]:
        r = db.get_run(run_id)
        if r is None:
            raise HTTPException(404, f"unknown run_id {run_id!r}")
        return r

    ui_files = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8", "app.css": "text/css; charset=utf-8"}
    # No inline script and no third-party origin: a brief or quote containing markup cannot execute code in the page.
    csp = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"

    def ui_response(name: str) -> Response:
        if name not in ui_files:
            raise HTTPException(404, "not found")
        body = resources.files("sakshya").joinpath("web", name).read_bytes()
        return Response(body, media_type=ui_files[name], headers={"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                                                                 "Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    def ui_index() -> Response:
        return ui_response("index.html")

    @app.get("/ui/{name}", include_in_schema=False)
    def ui_asset(name: str) -> Response:
        return ui_response(name)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        try:
            with db.engine.connect() as c:
                c.execute(text("SELECT 1"))
        except Exception as e:
            raise HTTPException(503, f"database unavailable: {type(e).__name__}") from e
        return {"status": "ok", "database": "ok"}

    @app.get("/version", tags=["ops"])
    def version() -> dict[str, str]:
        """Which build is running; CI polls this to know a deploy went live before it runs the smoke test."""
        return {"version": app.version, "sha": os.environ.get("SAKSHYA_GIT_SHA", "unknown")}

    @app.get("/me/usage", tags=["ops"])
    def my_usage(key: ApiKey = Depends(auth)) -> dict[str, Any]:
        return {"key": key.name, "rate_per_min": key.rate_per_min, "daily_usd": key.daily_usd, "daily_tokens": key.daily_tokens, **db.usage_today(key.id),
                "demo_mode": cfg.demo_mode}

    @app.post("/briefs", status_code=202, response_model=BriefAccepted, tags=["briefs"])
    def submit_brief(req: BriefRequest, key: ApiKey = Depends(auth),
                     idempotency_key: str | None = Header(default=None, max_length=100)):
        ticker = req.ticker.strip()
        if cfg.demo_mode:    # never reaches an LLM: answer from the cached, recorded briefs
            cached = db.latest_demo(ticker)
            if cached is None:
                raise HTTPException(404, f"DEMO_MODE: no cached brief for {ticker!r}")
            return JSONResponse({"run_id": cached, "status": "done"}, status_code=200)
        try:
            directory = str(resolve_docs_dir(root, req.docs_dir))
        except PathError as e:
            raise HTTPException(422, str(e)) from e
        if idempotency_key:
            existing = db.find_by_idempotency(key.id, idempotency_key)
            if existing:
                return BriefAccepted(run_id=existing)
        if db.count_active() >= cfg.max_queued_runs + cfg.max_concurrent_runs:
            raise HTTPException(429, "the run queue is full; retry later", headers={"Retry-After": "60"})
        if not db.reserve(key, cfg.est_run_usd, cfg.est_run_tokens):
            raise HTTPException(429, "daily budget exhausted for this API key (USD or tokens)", headers={"Retry-After": "3600"})
        try:
            run_id = db.create_run(ticker, req.company.strip(), directory, req.use_entailment, engine=req.engine, api_key_id=key.id,
                                   idempotency_key=idempotency_key, reserved_usd=cfg.est_run_usd, reserved_tokens=cfg.est_run_tokens)
        except IntegrityError:
            db.unreserve(key, cfg.est_run_usd, cfg.est_run_tokens)
            existing = db.find_by_idempotency(key.id, idempotency_key or "")
            if existing:
                return BriefAccepted(run_id=existing)
            raise
        runner.submit(run_id)
        return BriefAccepted(run_id=run_id)

    @app.get("/briefs", tags=["briefs"])
    def list_briefs(ticker: str | None = None, limit: int = 20, _: ApiKey = Depends(auth)) -> list[dict[str, Any]]:
        return db.list_runs(ticker, max(1, min(limit, 100)))

    @app.get("/briefs/{run_id}", response_model=BriefOut, tags=["briefs"])
    def get_brief(run_id: str, _: ApiKey = Depends(auth)) -> BriefOut:
        r = need_run(run_id)
        return BriefOut(run_id=r["id"], status=r["status"], ticker=r["ticker"], passed=r["passed"], brief=r["brief"],
                        errors=[i for i in r["issues"] if i.severity == "error"], warnings=[i for i in r["issues"] if i.severity == "warning"],
                        evidence_count=r["evidence_count"], llm_calls=r["llm_calls"], repairs=r["repairs"], seconds=r["seconds"], error=r["error"],
                        source=r["source"], input_tokens=r["input_tokens"], output_tokens=r["output_tokens"], cost_usd=r["cost_usd"])

    @app.get("/briefs/{run_id}/evidence", response_model=EvidenceOut, tags=["briefs"])
    def get_evidence(run_id: str, _: ApiKey = Depends(auth)) -> EvidenceOut:
        r = need_run(run_id)
        if r["status"] != "done":
            raise HTTPException(409, f"run is {r['status']}; evidence is available once it is done")
        ev, calcs, conflicts = db.registry(run_id)
        return EvidenceOut(evidence=ev, calculations=calcs, conflicts=conflicts)

    @app.get("/briefs/{run_id}/artifact", tags=["briefs"])
    def get_artifact(run_id: str, _: ApiKey = Depends(auth)) -> dict[str, Any]:
        """The immutable snapshot (brief + registry) stored for this run, read back from object storage by its content hash."""
        r = need_run(run_id)
        if not r["artifact_hash"] or snaps is None:
            raise HTTPException(404, "no stored artifact for this run")
        from .storage import SnapshotError
        try:
            return {"sha256": r["artifact_hash"], **json.loads(snaps.get(r["artifact_hash"]))}
        except SnapshotError as e:
            raise HTTPException(502, f"object storage: {e}") from e

    @app.post("/briefs/{run_id}/validate", response_model=ValidateOut, tags=["briefs"])
    def validate(run_id: str, body: ValidateIn, _: ApiKey = Depends(auth)) -> ValidateOut:
        r = need_run(run_id)
        if r["status"] != "done":
            raise HTTPException(409, f"run is {r['status']}; validation needs a finished run")
        if r["source"] == "demo":
            raise HTTPException(409, "demo runs have no source documents to validate against")
        ev, calcs, conflicts = db.registry(run_id)
        try:
            v = validate_against_registry(body.brief_markdown, r["ticker"], r["company"], r["docs_dir"], ev, calcs, conflicts)
        except LoadError as e:
            raise HTTPException(409, f"source documents are no longer available: {e}") from e
        return ValidateOut(ok=v.ok, issues=v.issues, metrics=v.metrics)

    @app.get("/stats", tags=["briefs"])
    def stats(ticker: str | None = None, _: ApiKey = Depends(auth)) -> dict[str, Any]:
        """Pass rate, repair histogram and most frequent validation errors over finished runs."""
        return db.stats(ticker)

    return app


def main() -> None:
    import uvicorn
    configure_logging(os.environ.get("SAKSHYA_LOG_LEVEL", "INFO"))
    uvicorn.run(create_app(), host=os.environ.get("SAKSHYA_HOST", "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"),
                port=int(os.environ.get("PORT") or os.environ.get("SAKSHYA_PORT", "8000")), log_config=None)


if __name__ == "__main__":
    main()
