#!/usr/bin/env python3
"""Post-deploy smoke test against a live URL. Standard library only. Exit code 0 = every check passed.

  BASE_URL=https://example.onrender.com SMOKE_API_KEY=... python scripts/smoke.py [--live]

Checks: /healthz (retries through a free-tier cold start and prints how long the wake-up took), a request without a key is refused,
the cached demo brief is served, and with --live one budget-limited live run completes and reports token usage and cost.
The key is read from the environment and never printed."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

FAILED: list[str] = []


def call(base: str, path: str, key: str | None = None, body: dict | None = None, timeout: float = 90.0, headers: dict | None = None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if key:
        h["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        with e:
            raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"raw": raw[:200].decode("utf-8", "replace")}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)


def wait_healthy(base: str, budget_s: float) -> float | None:
    """Poll /healthz until it answers 200. Returns seconds taken (cold start included), or None if the budget ran out."""
    t0 = time.time()
    while time.time() - t0 < budget_s:
        try:
            code, body = call(base, "/healthz", timeout=30)
            if code == 200 and body.get("status") == "ok":
                return time.time() - t0
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(5)
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("BASE_URL", ""))
    ap.add_argument("--live", action="store_true", help="also run one live brief (spends LLM budget; needs SMOKE_DOCS_DIR and a key with budget)")
    ap.add_argument("--ticker", default="SRVCABLE")
    ap.add_argument("--company", default="Sarvottam Cables Ltd")
    ap.add_argument("--docs-dir", default=os.environ.get("SMOKE_DOCS_DIR", "."))
    ap.add_argument("--cold-start-budget", type=float, default=240.0)
    ap.add_argument("--expect-sha", default=os.environ.get("EXPECT_SHA", ""), help="wait until /version reports this build before testing")
    ap.add_argument("--poll", type=float, default=10.0, help="seconds between status polls of the live run")
    a = ap.parse_args(argv)
    base, key = a.base_url.rstrip("/"), os.environ.get("SMOKE_API_KEY", "")
    if not base or not key:
        print("BASE_URL and SMOKE_API_KEY are required", file=sys.stderr)
        return 2

    woke = wait_healthy(base, a.cold_start_budget)
    check("healthz answers 200 with a working database", woke is not None, f"{woke:.1f}s including any cold start" if woke is not None else "no answer in budget")
    if woke is None:
        return 1
    if a.expect_sha:
        t0, seen = time.time(), ""
        while time.time() - t0 < 600:
            try:
                seen = call(base, "/version", timeout=30)[1].get("sha", "")
            except (urllib.error.URLError, TimeoutError, OSError):
                seen = ""
            if seen == a.expect_sha:
                break
            time.sleep(5)
        check("new build is live", seen == a.expect_sha, f"running {seen or 'unreachable'}, expected {a.expect_sha[:12]}")
        if seen != a.expect_sha:
            return 1
    code, _ = call(base, "/stats")
    check("request without an API key is refused", code == 401, f"status {code}")
    code, _ = call(base, "/stats", key="sk_definitely_wrong")
    check("request with a wrong API key is refused", code == 401, f"status {code}")
    code, usage = call(base, "/me/usage", key)
    check("valid key is accepted and reports usage", code == 200 and "daily_usd" in usage, f"status {code}")
    code, demo = call(base, "/briefs/demo-" + a.ticker, key)
    check("cached demo brief is served", code == 200 and demo.get("source") == "demo" and "## Snapshot" in (demo.get("brief") or ""), f"status {code}")
    code, ev = call(base, "/briefs/demo-" + a.ticker + "/evidence", key)
    check("demo evidence registry is served", code == 200 and len(ev.get("evidence", [])) > 10, f"status {code}")

    if a.live and not usage.get("demo_mode"):
        before = usage.get("usd", 0.0)
        code, acc = call(base, "/briefs", key, {"ticker": a.ticker, "company": a.company, "docs_dir": a.docs_dir, "use_entailment": False}, headers={"Idempotency-Key": f"smoke-{int(time.time())}"})
        check("live run accepted", code == 202, f"status {code} {acc if code != 202 else ''}")
        if code == 202:
            run_id, t0, got = acc["run_id"], time.time(), {}
            while time.time() - t0 < 600:
                _, got = call(base, f"/briefs/{run_id}", key)
                if got.get("status") in ("done", "failed"):
                    break
                time.sleep(a.poll)
            check("live run finished", got.get("status") == "done", f"status {got.get('status')} in {time.time() - t0:.0f}s; {got.get('error') or ''}")
            check("live run passed validation", got.get("passed") is True, f"{len(got.get('errors', []))} error(s)")
            check("token usage and cost were recorded", bool(got.get("input_tokens")) and got.get("cost_usd") is not None,
                  f"in={got.get('input_tokens')} out={got.get('output_tokens')} cost=${got.get('cost_usd')}")
            _, after = call(base, "/me/usage", key)
            check("daily usage increased by the run's cost", after.get("usd", 0) > before, f"{before} -> {after.get('usd')}")
    elif a.live:
        print("SKIP  live run (server is in DEMO_MODE)")
    print(f"\n{len(FAILED)} check(s) failed" if FAILED else "\nall checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
