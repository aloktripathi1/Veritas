# Progress

Resume point for a fresh session. Last updated: 2026-11-26.

## State
- Branches: `phase-0-fixes-rename` (P0 commits) and `d0-free-deploy` (stacked on it: D0 code). `main` is untouched. Nothing is pushed.
- P0 is done and verified offline. D0 **code** is done and verified offline. D0 **deployment has not happened**: no Render, Neon, R2 or GitHub secrets exist yet, and Docker is not installed on this machine.
- Next gate: you create the accounts and set secrets (docs/deploy.md), then confirm. I never see secret values.
- Order (amended): P0, D0, P1, D1, P2, P3, P4, P5 (AWS), P6, P7. The brief for P6 and P7 is still incomplete.
- Project name is the placeholder **Sakshya** (no name was supplied). One `sed` pass renames it; the old name survives only in CHANGELOG.md.

## What was run (numbers from this session)
| Check | Result | Command |
|---|---|---|
| Full suite, all extras (Python 3.14.4 venv) | **230 passed, 2 skipped, 1 deselected (live)**; the 2 skipped need `TEST_DATABASE_URL` | `python -m pytest -q` |
| Same, strict resource warnings | 230 passed, 2 skipped | `-W error::ResourceWarning` |
| No extras (system Python) | 132 passed, 17 skipped | `python3 -m pytest -q` |
| Coverage | 92% overall (`config`, `identity`, `graph` 100%; `db` 97%; `api` 92%; `llm` 67%). Migration files report 0%: Alembic runs them, coverage does not record it; uninvestigated, as before | `--cov=sakshya` |
| Ruff | clean | `ruff check .` |
| Smoke script vs a real uvicorn on loopback | 4 tests pass (demo mode, live run with tokens and cost, wrong key, build-SHA wait) | `tests/test_smoke.py` |
| Baseline before any change | 136 passed, ruff clean | start of session |

## What was NOT run
- **Docker**: image never built, compose never started, `HEALTHCHECK` never exercised (Docker not installed; no sudo).
- **Postgres**: no server here. An attempt to run a Postgres binary unpacked from a downloaded wheel was denied by the sandbox and I did not work around it. The advisory-lock migration, concurrent startup, rate-limit and budget SQL and reconciliation are tested on SQLite, plus a fake-connection test of the lock sequence. Real-Postgres tests exist in `tests/test_config.py` (gated by `TEST_DATABASE_URL`) and CI runs them against a service container. **They have not run.**
- **GitHub Actions workflow**: never executed. Action versions were checked against each repo's latest release on 2026-11-26 (checkout v7, setup-python v7, buildx v4, login v4, build-push v7, trivy v0.36.0).
- **Trivy and pip-audit**: not run. **`render blueprints validate`**: not run (the `image:` / `runtime: image` syntax was confirmed from Render's Blueprint spec text).
- **Live LLM calls, R2, Neon, Render**: none. No cold-start time has been measured; the cost per live run below comes from an earlier recorded run, not a new one.
- **Real Cloudflare R2**: the S3 code is tested against moto only. R2 compatibility with path-style `put_object` / `head_object` / `get_object` is assumed, not tested.

## Verified free-tier limits (read 2026-11-26; sources in docs/deploy.md)
- Render Free web service: spins down after 15 min idle, about 1 minute to spin up, 750 instance hours per month, ephemeral disk, may restart any time, no one-off jobs, may be suspended for high service-initiated traffic. Image-backed services do not auto-deploy (use the deploy hook with `imgURL`). `preDeployCommand` is paid-only. https://render.com/docs/free , /deploy-hooks , /deploying-an-image , /blueprint-spec
- Neon Free: 100 CU-hours per project per month, 1 GB storage per project, scale to zero after 5 min, 5 GB transfer. The pooled endpoint (PgBouncer, transaction mode) does **not** support session advisory locks, so migrations use a direct URL. https://neon.com/docs/introduction/plans , /connect/connection-pooling
- R2: 10 GB-month, 1M Class A and 10M Class B operations per month, free egress. https://developers.cloudflare.com/r2/pricing/
- GitHub: standard runners free in public repos (this repo is public); GHCR free for public packages. https://docs.github.com/en/billing/concepts/product-billing/github-actions , /github-packages
- Anthropic claude-sonnet-5-5: $2 / $10 per million input / output tokens, from the claude-api skill's table cached 2026-10-06. **Not verified against the live pricing page.** Confirm before trusting the USD budget.
- Cost per live run: `examples/runs/round2/r5_a/run.json` records 24,704 input and 16,758 output tokens over 3 calls, about $0.22 at those prices. One run, one corpus.

## What changed (P0)
| Defect | Fix | Tests |
|---|---|---|
| 1 hardcoded date | `clock.py` (`SystemClock`, `FixedClock`, `resolve_today`); every entry point defaults to today | `tests/test_clock.py`, including a scan that no source file holds a run-date literal |
| 2 corpus text, first-match calcs, fixed metrics | `data/metrics.yaml` ontology (metrics, families, point-in-time, gap checks, declarative calculations); calculations and conflicts scoped per entity, document and period; the extraction prompt lists keys from the ontology | `tests/test_ontology.py` |
| 3 `OTHER_ENTITY` regex | `entities.py` entity master (ISIN, symbol, aliases, CSV), longest-name masking, case-sensitive ticker match, generic fallback word list in `data/identity.yaml`; `--company` no longer defaults to one company | `tests/test_identity.py` (Tata Motors Finance Services, Infosys BPM Services, Reliance Industries Services, with and without the master) |
| 4 years 1900 to 2100 dropped | a bare year is skipped only with a date cue before it; "2,000 crore", "1,950" and "1950 crore" are checked | `tests/test_validate.py` |
| 7 hygiene | `examples/` for evidence.json, output.md, runs/; requirements split into runtime, dev, adapters; prompts are package data; docs root is `./research_pack` or `SAKSHYA_DOCS_ROOT`; `.env.example` defaults to `anthropic`; README is 92 lines; rename done | existing tests updated |

Limits of the fixes:
- The entity master in tests is a **synthetic fixture** (made-up ISINs). The real master comes from an official source in P1. Until then `SAKSHYA_ENTITY_MASTER` is unset and the generic fallback applies: a word list (`services`, `finance`, `bpm`, `network`...), generic but still a heuristic.
- Year handling is a heuristic. A bare "2024" with no cue and no unit is ambiguous; "a 2024 news report" and "the 2025 budget" are treated as dates, "revenue of 1950" as a number.
- Entity scoping depends on the model filling `entity` consistently. Generic labels ("the company", "management") map to the subject; any other label becomes a separate entity, so a model that invents a different label for the subject would hide a conflict. Not measured.
- Defect 5 (period binding beyond markdown tables) is not done: it is P4. The service half of defect 6 is D0 (done) and P5 (SQS, ECS, migrations as a task).

## What changed (D0 code)
- `config.py`: environment-only settings. `SAKSHYA_ENV=production` refuses SQLite, a missing bucket and zero token prices. URLs are normalised and TLS is required for non-local hosts.
- `db.py` + migration `0003`: API keys (hash only), per-minute rate windows, per-day usage with reservations, run columns (attempts, heartbeat, tokens, cost, artifact hash, idempotency key, source), `pg_advisory_lock` around migrations, `claim`, `heartbeat`, `reconcile`.
- `jobs.py`: bounded thread pool, 30 s heartbeat, startup `recover()`. `api.py`: auth on every route except `/healthz` and `/version`, rate limit, idempotency, queue cap, body-size limit, budget reserve and settle, `DEMO_MODE`, artifact endpoint. `storage.py`: content-hashed `SnapshotStore` (local, S3 with `endpoint_url`). `admin.py`: `sakshya-admin`.
- Web UI (`src/sakshya/web/`, served at `/` and `/ui/*`): checked in Chrome against a local demo-mode server (login, brief, hover tooltip with the quote, conflicts tab, no console errors). That check found and fixed a bug (`[hidden]` overridden by `display:grid`). Not checked: a live run from the UI, the Evidence/Calculations/Run tabs visually, phone width, Firefox/Safari. P6 (SPA on static hosting, trace viewer, change feed, eval dashboard) is still open.
- `sakshya-admin create-key` now migrates a brand-new database first (it failed on one; found while testing the UI).
- `Dockerfile` (multi-stage, non-root uid 10001, healthcheck, `GIT_SHA`), `docker-compose.yml` (Postgres + MinIO), `render.yaml`, `.github/workflows/ci.yml`, `scripts/smoke.py`, `docs/deploy.md`, ADR 011.
- The `claude-cli` provider is refused when `SAKSHYA_ENV=production`.

## Risks
1. Budget enforcement depends on `SAKSHYA_PRICE_*`; wrong prices mean wrong USD accounting. The token budget is independent of price.
2. In-process jobs on a free instance can be killed at any restart. Reconciliation reruns from the start, so a run can be paid for twice: the dead attempt's tokens are not recorded because the process died before settling.
3. Render's "uncommonly high service-initiated traffic" suspension could in principle be triggered by Neon, R2 and Anthropic calls. Volume here is small; Render publishes no number.
4. Neon's 5 minute scale-to-zero plus Render's 15 minute spin-down means the first request after idle pays both wake-ups. Not measured.
5. The demo brief is a real recorded run on the 8-document sample pack, not live data. Present it as a fixture, not as market research.

## Phase checklist
- [x] P0 fixes and rename (items 1-4, 7)
- [~] D0 free deploy: code, Docker, Render Blueprint, CI, smoke script and docs done; **deploy, cold-start measurement and the live smoke run wait for your accounts**
- [ ] P1 data layer
- [ ] D1 redeploy with real ingest; GitHub Actions cron talking to Neon and R2
- [ ] P2 evaluation (needs your labels; Round 3 baseline in evaluation.md)
- [ ] P3 agent loop
- [ ] P4 verification upgrades (including defect 5)
- [ ] P5 AWS deploy (plan and cost estimate, your "approved", apply, smoke test)
- [ ] P6, P7 (brief incomplete)

## Questions that block the next step
1. Confirm the Render, Neon and R2 accounts exist and the secrets from docs/deploy.md are set. Then I can push the branches, let CI run, and report the measured cold start and the live smoke result.
2. Name: keep **Sakshya** or give the real one.
3. Anthropic key and spend: total USD cap through D1 and a per-day cap for the deployed key (code defaults: $1.00 and 300,000 tokens per key per day).
4. Public or private deployment, and whether briefs need a "not investment advice" notice.
5. Data sources you may legally use for P1 and D1 (BSE API, NSE feed, paid vendor, company IR pages, or none: manual PDF upload).
6. May I install Docker (needs sudo) to build and run the image and compose stack locally? Otherwise the first real build happens in CI.
7. The rest of the P6 and P7 text.

AWS region, profile and monthly budget are not needed until P5.
