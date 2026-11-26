# Sakshya

An evidence-cited stock research agent that checks its own work. Give it an NSE ticker and a folder of documents; it writes a one-page brief
(Snapshot, Bull case, Bear case, Open questions, Sources) in which every factual sentence cites a verbatim quote and every number is verified
by code before the brief is accepted. "Sakshya" is a placeholder name; see [CHANGELOG.md](CHANGELOG.md) for the previous one.

Status: P0 (defect fixes, rename) and the stage-1 deployment code (D0) are written. Nothing is deployed yet. Exact status and what was not run:
[docs/PROGRESS.md](docs/PROGRESS.md).

## How it works
The model is an untrusted component with deterministic checks around it.
- **Quotes are verified.** The model proposes claims with verbatim quotes; code locates each in the source and rejects invented text, numbers
  that are not in the quote, and values read from the wrong table column or period.
- **Numbers come from Python.** Growth, margin change, pledge as a share of total and similar figures are computed in code from a YAML metric
  ontology ([src/sakshya/data/metrics.yaml](src/sakshya/data/metrics.yaml)), scoped per entity and period.
- **Disagreement is surfaced.** Cross-source conflicts are detected by code; the brief must disclose them.
- **Hostile documents are expected.** Look-alike companies are excluded by an identity gate (entity master with ISIN, symbol and aliases);
  instruction-like text is redacted before the model sees it; the validator is the backstop.
- **Failure is loud.** A brief with errors after two repair passes is written to `output.md.FAILED`, never `output.md`.

```mermaid
flowchart LR
    D[documents] --> G["identity gate + injection redaction"] --> X["LLM: claims with quotes"] --> R["registry E## (verbatim)"]
    R --> C["Python: calculations + conflicts"] --> W["LLM: write brief"] --> V["validator"] --> J["advisory judge"]
    J -->|"errors, up to 2 passes"| P["repair"] --> V
    J -->|clean| O["brief + evidence"]
    J -->|failing| F["FAILED, nothing delivered"]
```
Design notes: [docs/architecture.md](docs/architecture.md), decisions in [docs/decisions/](docs/decisions/), measurements in [docs/evaluation.md](docs/evaluation.md).

## Quick start (local)
Python 3.11 or newer.
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install --no-deps -e .
python -m pytest -q                      # offline: scripted model, SQLite, moto for S3; no network, no key
cp .env.example .env                     # set ANTHROPIC_API_KEY for live runs; .env is git-ignored
sakshya SRVCABLE research_pack --company "Sarvottam Cables Ltd" --out brief.md --artifacts out/
```
`--company` is required unless `SAKSHYA_ENTITY_MASTER` (a CSV of symbol, isin, legal_name, aliases) knows the ticker. The run date is today (UTC);
`--today YYYY-MM-DD` pins it. Exit codes: 0 passed, 1 validation failed (saved as `.FAILED`), 2 input, LLM or extraction error.

## Interfaces
| Interface | Entry point | Notes |
|---|---|---|
| CLI | `sakshya` | classic or `--engine graph` (LangGraph) |
| HTTP API | `sakshya-api` | API keys, rate limit, daily budget, async runs, reconciliation |
| Admin | `sakshya-admin` | `create-key`, `revoke-key`, `usage`, `migrate`, `reconcile` |
| MCP server / client | `sakshya-mcp`, `python -m sakshya.mcp_client` | stdio; needs `requirements-adapters.txt` |
| Evaluation | `sakshya-eval` | repeated runs with Wilson intervals, judge agreement |

## HTTP API
Every route except `/`, `/ui/*`, `/healthz` and `/version` needs `Authorization: Bearer <key>` (or `X-API-Key`). Keys are created with `sakshya-admin` and only their hash is stored.

| Endpoint | Purpose |
|---|---|
| `POST /briefs` | queue a run; 202 with `run_id`. Honors `Idempotency-Key`. 429 when rate limit, queue or daily budget is exhausted. In `SAKSHYA_DEMO_MODE`, returns the cached brief (200) and never calls an LLM |
| `GET /briefs/{id}`, `/evidence`, `/artifact` | status, brief, errors, tokens and cost; registry; the immutable snapshot from object storage |
| `POST /briefs/{id}/validate` | deterministic re-check of an edited brief against that run's registry |
| `GET /briefs`, `/stats`, `/me/usage` | past runs; pass rate and error codes; today's spend for the key |
| `GET /healthz`, `/version` | liveness plus a database check; running build SHA |
| `GET /` | the web UI (static, no build step): brief with hover-to-source citations, evidence, conflicts, calculations, run cost; shows a "waking up" state during a free-tier cold start; asks for an API key kept in the tab only |

Configuration is environment variables only ([src/sakshya/config.py](src/sakshya/config.py)): `DATABASE_URL`, `SAKSHYA_MIGRATION_DATABASE_URL`,
`SAKSHYA_S3_BUCKET`, `SAKSHYA_S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `ANTHROPIC_API_KEY`, `SAKSHYA_PROVIDER` (default
`anthropic`), `SAKSHYA_MODEL` (default `claude-sonnet-5-5`), `SAKSHYA_DEMO_MODE`, `SAKSHYA_ENV=production` (refuses SQLite, a missing bucket and
zero prices). The `claude-cli` provider is development only and is refused in production.

## Deploy
Stage 1 is free: Render (image from GHCR) + Neon + Cloudflare R2 + GitHub Actions. Steps, verified limits with source URLs, cold-start behaviour and
what you must configure yourself: [docs/deploy.md](docs/deploy.md). Locally, `docker compose up --build` runs the API with Postgres and MinIO
(written, not yet run on a machine with Docker). Smoke test a live URL: `BASE_URL=... SMOKE_API_KEY=... python scripts/smoke.py [--live]`.
Stage 2 (AWS) re-points the same image; it is not started.

## Results so far
Numbers are in [docs/evaluation.md](docs/evaluation.md); each cites its recorded run under `examples/runs/`.
- Live, one corpus, classic engine: nine runs passed validation after the fixes their earlier failures motivated. This is not a reliability estimate.
- Adversarial: two paraphrased injections written to evade the scanner were run live (4 runs); validation passed 4 of 4, resisted by the model itself.
- Deterministic validator vs wrong citations: flagged 17 of 24 rewritten sentences on `examples/runs/round2/r5_a`; the other 7 have no number to bind.
- Offline: see the test count in [docs/PROGRESS.md](docs/PROGRESS.md). The evaluation set is one corpus; broader measurement is phase P2.

## Layout
```
src/sakshya/   core: loader identity entities injection evidence ontology calc validate entail pipeline graph render clock
               service: api config db jobs storage admin llm   adapters: mcp_server mcp_client langchain_tools evalkit sim
               data/ (metrics.yaml, identity.yaml, demo briefs)  prompts/  migrations/
tests/  scripts/ (smoke.py, evaluate.py, demo.sh)  docs/  examples/ (recorded runs)  research_pack/ (8 sample documents)
```

## Troubleshooting
- `ANTHROPIC_API_KEY is not set`: fill `.env`. `validation FAIL`: read `issues` in `run.json`; the brief is in `.FAILED`.
- API `422` for `docs_dir`: it must be inside `SAKSHYA_DOCS_ROOT` (default `./research_pack`).
- `production requires ...` at startup: `Settings.validate` names the missing variable.
