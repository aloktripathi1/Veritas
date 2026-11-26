# Progress

Resume point for a fresh session. Last updated: 2026-11-26, end of ground-rules step (no code changed yet).

## State
- Branch: `phase-0-fixes-rename` (only this file added). `main` is untouched.
- Blocked on: `<NEW_NAME>` (P0 rename). AWS region, profile and budget are now only needed at P5.
- No cloud resources exist. No LLM calls made. No secrets touched.
- Amendment received 2026-11-26: staged deployment (see Amended order). D0 does not start until P0 is done and you confirm the Render, Neon and R2 accounts exist.

## What I read
README, docs/architecture.md, requirements.md, evaluation.md, ADRs 001-010, prompts/*, every file under `src/sakshya/` except the bodies of `calc.py`, `entail.py`, `render.py`, `evalkit.py`, `sim.py`, `mcp_client.py`, `langchain_tools.py` (skimmed only; I will read them before touching them), and the file list of `tests/`.

## Baseline measured today
| Check | Result | How |
|---|---|---|
| Tests, all extras installed | 136 passed, 1 deselected (live) | fresh venv from `requirements.txt`, `python -m pytest -q` |
| Tests, no extras (system python 3.14.4) | 76 passed, 9 skipped | same command |
| Ruff | clean | `ruff check .` |
Not run: live tests, Docker (not installed here), Terraform (not installed here), Postgres, any AWS call. `aws` CLI 2.31.35 is present; profiles `default` and `asr-training` exist, nothing queried.

## Understanding
Pipeline: load docs (D1..Dn, line numbers) -> identity gate -> injection redaction -> LLM extract claims with verbatim quotes -> registry E## (quote located, value in quote, table column vs period) -> Python calcs C## and conflicts -> LLM writes brief citing E##/C## -> deterministic validator -> advisory LLM entailment judge -> up to 2 repairs -> `output.md` or `output.md.FAILED`. Same flow exists as `pipeline.run` and as a LangGraph engine (`graph.py`); service layer is FastAPI + SQLAlchemy/Alembic, MCP stdio server, LangChain adapter, `sakshya-eval`.

Core worth keeping (per brief): verbatim-quote registry, Python arithmetic, conflict detection, bounded repair, fail-closed output.

The design is fitted to one 8-document corpus about one company. Every defect below is a symptom of that. Existing numbers in evaluation.md are one corpus, one model, n=9 to 10 runs. They show the mechanisms work, not generalization. The sample pack has dates in 2026 and a look-alike company by construction, so it is a fixture, not real data.

## Known defects: where they are
| # | Defect | Location |
|---|---|---|
| 1 | Hardcoded 2026-09-23 | `pipeline.py:21,164`, `graph.py:203,221`, `cli.py:21`, `mcp_server.py:50`, `api.py:81` (via `DEFAULT_TODAY`), `evalkit.py:74,76`; also tests and `scripts/adversarial_live.py` |
| 2 | Corpus text in code; first-match calcs; fixed metric keys | `evidence.py` `run_calculations` (tip sheet "claims 60%", GST text, `by.get((doc, ...))`, `next(...)` over all docs), `GAP_CHECKS`, `POINT_IN_TIME`; metric list also in `prompts/extract.md` and `validate.py` `FAMILY_KEYWORDS`/`METRIC_FAMILIES` |
| 3 | `OTHER_ENTITY` regex fitted to "Network" etc. | `identity.py`; parent-ticker look-alikes (Tata Motors Finance Services) pass via rule 2/3 stem match |
| 4 | Years 1900-2100 dropped from number checks | `validate.number_tokens` |
| 5 | Period binding only for markdown tables | `evidence.table_period_problem` |
| 6 | Service: no auth/limits, BackgroundTasks, no queue, migrations at startup, single-stage Docker, `parents[2]/"prompts"`, `claude-cli` default, tokens not persisted, MCP in-memory stdio | `api.py`, `db.py` (`Store.__init__` runs `upgrade`), `Dockerfile`, `pipeline.py:19`, `.env.example`, `llm.make_llm`, `mcp_server.py` |
| 7 | Hygiene | root `evidence.json`, `output.md`, `runs/`; `requirements.txt` mixes pytest, langchain, mcp; README is 166 lines |

Extra findings while reading (not in the brief):
- `cli.py` hardcodes `--company` default "Sarvottam Cables Ltd". Same for `evalkit` (`TICKER`, `COMPANY`).
- `validate.py` `REC`/`DISTANCE`, `injection.PATTERNS` and `prompts/system.md` are English-only. P2 asks for Hindi/Hinglish payloads; expect the scanner to miss them.
- `evidence.locate` matches quotes on the first 1-3 line window, so a repeated sentence in a long PDF binds to the first occurrence. Needs offset provenance in P1.
- Grounding is by line numbers of a text file; PDFs/HTML need the v2 document model before anything else works.
- `Store.set_status` uses `assert` for validation (stripped under `-O`).
- Coverage shows migrations at 0%: not investigated (noted in evaluation.md).
- `evaluation.md` says 27 / 56 / 90 / 136 tests at different dates; fine as history.

## Amended order
P0, D0, P1, D1, P2, P3, P4, P5 (AWS), P6, P7. Stop at every gate. P6 and P7 text was cut off in the brief; still needed.

## Phase checklist
- [ ] P0 fixes and rename (items 1-4, 7, plus prompts as package data and `.env.example`). Gate: tests green, no old name outside a changelog note.
- [ ] D0 free deploy of the existing API with the bundled demo corpus (Render + Neon + R2 + GHCR + Actions). Gate: smoke test passes against the live URL.
- [ ] P1 data layer
- [ ] D1 redeploy with real ingest; scheduled batch refresh from a GitHub Actions cron talking directly to Neon and R2
- [ ] P2 evaluation (needs your labels; Round 3 baseline in evaluation.md)
- [ ] P3 agent loop
- [ ] P4 verification upgrades
- [ ] P5 AWS deploy (plan + cost estimate -> your "approved" -> apply -> smoke test); re-points the same container; migrations move to a one-off task
- [ ] P6, P7 (brief incomplete)

## D0 and D1 requirements (from the amendment)
Rules: verify every free-tier limit against official provider docs before relying on it and report with URLs; you create accounts and set all secrets in dashboards and GitHub secrets, I never see values; no provider-specific code, env vars only; one multi-stage non-root Dockerfile; stateless (Postgres via `DATABASE_URL` with SSL and `pool_pre_ping`; S3-compatible `SnapshotStore` with configurable `endpoint_url`; no SQLite or local files in the deployed path); migrations at start under a Postgres advisory lock (docs note stage 2 moves them to a one-off task); startup reconciliation of stuck `running` runs, tested; API-key auth, per-key rate limit, daily token and USD budget in the DB that refuses new runs; `DEMO_MODE` serving cached briefs with no LLM call; no keep-alive pinger, cold start handled in UI and docs.
CI: lint, test, build, scan, push to GHCR, trigger Render deploy, post-deploy smoke script (/healthz, auth failure, demo brief, one budget-limited live run).
Per-phase report adds: verified limits with source URLs, measured cold-start time, cost per live run from recorded token usage, what failed in the free environment.

Consequences for scope:
- Defect 6 items that D0 now needs (auth, rate limit, budget, reconciliation, advisory-lock migrations, stateless Postgres, multi-stage Docker, token persistence) move from P5 to D0. The SQS queue, ECS, Bedrock, Terraform stay in P5.
- `SnapshotStore` (S3 implementation with `endpoint_url`) is a P1 item in the old plan; D0 needs only the interface plus S3 impl for cached demo briefs. I will build the S3 impl in D0 and reuse it in P1.
- A "live run" in D0 uses the `anthropic` provider with a key you put in Render. Bedrock is P5.
- Free-tier web services sleep when idle; a live run can exceed request time, so runs stay async and the worker stays in the same process in D0 (no queue). I will say plainly in D0 what that loses (a restart mid-run is recovered by reconciliation, not resumed).
- Neon and Render limits change; I have not checked any of them yet and will not quote numbers from memory.

## Plan for P0 (starts once the name is known)
1. Injectable clock (`Clock` protocol, `SystemClock`, `FixedClock`); `today` defaults to the real date everywhere; fixture tests pass a fixed clock. Regression test: no source file contains the literal date; default run uses the clock.
2. YAML metric ontology (`src/<name>/ontology/metrics.yaml`): keys, units, families, point-in-time flag, gap checks, derived calcs as declarative rules scoped per (entity, period). Remove corpus text from `evidence.py`. Regression tests: two entities in one pack produce separate calcs; a calc is never built from mixed entities; pledge/tax/capex calcs still reproduce the current outputs on `research_pack`.
3. Identity: interface now (`EntityMaster`, alias table, ISIN/symbol resolution), small fixture master for tests; the official master data source is a P1 deliverable. Look-alike test set: Tata Motors vs Tata Motors Finance Services, Infosys vs Infosys BPM Services, Reliance Industries vs Reliance Industries Services, plus the existing Sarvottam case.
4. `number_tokens`: skip a year only when adjacent to a date/period cue ("FY", "in", "since", month names, "CY"). Tests: "2,000 crore", "1,950", "in 2025", "FY2026".
5. Hygiene: `examples/` for evidence.json, output.md, runs/; split `requirements-dev.txt` and `requirements-langchain.txt`; prompts as package data with `importlib.resources`; `.env.example` default `anthropic`; README to 150 lines or fewer.
6. Rename package, scripts, env prefix (`SAKSHYA_` and `SAKSHYA_`), docs, Docker, compose. Changelog note keeps the old name once.

## Questions (blocking)
1. **`<NEW_NAME>`.** Only blocker for P0. If you want, I can do P0 items 1 to 4 under the old name first and rename last, but a name now avoids a second churn.
2. **Anthropic API key for live runs** (D0 smoke test, P2 ablations). You set it in Render and GitHub secrets. What is the total USD cap for live LLM spend through D1, and per-day cap for the deployed service?
3. **Data sources you may legally use** (needed for P1/D1). Which do you hold rights to: BSE announcement API, NSE feed, paid vendor, company IR pages, or none (then manual PDF upload and allowlisted news)?
4. **Public or private** deployment, and a "not investment advice" banner with no price targets?
5. **Labeling capacity** for P2 (default assumption: 300 claims across 15 companies).

Deferred to P5: AWS region, profile, monthly budget. Docker and Terraform are not installed here; D0 needs a local Docker build to be honest about "ran it", so say if I may install Docker (sudo) or should rely on CI builds only.
