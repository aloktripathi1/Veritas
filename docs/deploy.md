# Deploying stage 1 (free): Render + Neon + Cloudflare R2 + GitHub Actions

Stage 1 is a single container on Render's free tier, a Neon Postgres, an R2 bucket and GitHub Actions. Stage 2 (AWS, phase P5) re-points the
same image: same code, same environment variables. Nothing in the app is provider-specific; everything below is configuration.

## Verified free-tier limits
Read from the providers' own documentation on 2026-11-26. Re-check before relying on them: pages change.

| Provider | Limit that matters here | Source |
|---|---|---|
| Render web service (Free) | spins down after 15 min without inbound traffic; spin-up takes about one minute; 750 free instance hours per workspace per month; ephemeral filesystem (lost on redeploy, restart, spin-down); "might restart at any time"; no persistent disk, no scaling past one instance, no one-off jobs, no shell; outbound SMTP ports blocked; may be suspended for "uncommonly high" service-initiated traffic (database, API and object-storage calls count); Render states free instances are not for production | https://render.com/docs/free |
| Render image-backed services | no auto-deploy when a new image is pushed: trigger the deploy hook (`imgURL` selects a tag or digest); image must be `linux/amd64`, at most 10 GB compressed; Render re-pulls the image on every deploy and some restarts, so it must stay in the registry; `preDeployCommand` is paid-only (so stage 1 migrates at app start) | https://render.com/docs/deploying-an-image , https://render.com/docs/deploy-hooks , https://render.com/docs/blueprint-spec |
| Neon (Free) | 100 CU-hours per project per month; 1 GB storage per project; scale to zero after 5 minutes idle; 5 GB public network transfer per project; 6 hours restore window; no spending notifications | https://neon.com/docs/introduction/plans |
| Neon pooled endpoint | PgBouncer in transaction mode: **session-level advisory locks are not supported** and `SET` is unsafe. Migrations must use the direct (non-`-pooler`) URL | https://neon.com/docs/connect/connection-pooling |
| Cloudflare R2 | free per month: 10 GB-month storage, 1 million Class A and 10 million Class B operations; egress free | https://developers.cloudflare.com/r2/pricing/ |
| GitHub Actions | standard runners are free in public repositories; private repositories draw from $12 of included compute on GitHub Free (a 2-core Linux minute costs $0.006) | https://docs.github.com/en/billing/concepts/product-billing/github-actions |
| GitHub Packages / GHCR | public packages are free; container registry storage and bandwidth are "currently free" with a promised month of notice before a change | https://docs.github.com/en/billing/concepts/product-billing/github-packages |
| Anthropic API (not free) | claude-sonnet-5-5: $2 per million input tokens, $10 per million output tokens (from the model table the Claude API skill cached on 2026-10-06; confirm on the pricing page before setting a budget) | `VERITAS_PRICE_*` in `config.py` |

Consequences baked into the design: reconciliation of runs killed by restarts (Render may restart at any time), no local files (ephemeral
disk), the direct migration URL (Neon pooler), a request-time DB wake-up after 5 idle minutes (Neon), and no keep-alive pinger.

## What you set up (I never see these values)
1. **Neon**: create a project. Copy two connection strings: the pooled one (host contains `-pooler`) and the direct one. Both need `sslmode=require`.
2. **Cloudflare R2**: create a bucket and an API token with object read and write on that bucket. Note the account endpoint `https://<account-id>.r2.cloudflarestorage.com`.
3. **GHCR**: after the first CI push on `main`, set the `veritas` package visibility to Public (package settings), or add a read-only registry credential in Render.
4. **Render**: New > Web Service > Existing Image `ghcr.io/aloktripathi1/veritas:latest`, plan Free, health check path `/healthz`. Or apply `render.yaml` as a Blueprint. Then set, in the dashboard:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Neon pooled URL |
| `VERITAS_MIGRATION_DATABASE_URL` | Neon direct URL |
| `VERITAS_S3_BUCKET`, `VERITAS_S3_ENDPOINT_URL` | bucket name; R2 endpoint |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | the R2 token (the S3 client reads the standard names) |
| `ANTHROPIC_API_KEY` | your key (unneeded if `VERITAS_DEMO_MODE=true`) |
| `VERITAS_DEMO_MODE` | `true` to serve cached briefs only and never call an LLM |
5. **GitHub** (repo Settings): variable `DEPLOY_ENABLED=true` (the deploy job is skipped until it is set), secrets `RENDER_DEPLOY_HOOK_URL` (service Settings > Deploy Hook), `SMOKE_API_KEY`; variables `SMOKE_BASE_URL`, optionally `SMOKE_LIVE=true`. Create an environment `render-free`; add required reviewers there if you want a manual approval.
6. **First API key**, from your own shell, so the plaintext never leaves your machine:
   ```bash
   export DATABASE_URL='<neon direct url>'     # your shell only
   veritas-admin create-key --name smoke --daily-usd 0.50 --daily-tokens 200000
   ```
   The key is printed once and only its SHA-256 is stored. Put it in the `SMOKE_API_KEY` secret.

## Behaviour to know
- **Web UI.** The same service serves a static UI at `/` (no build step, no third-party scripts, CSP `script-src 'self'`): brief with hover-to-source citations, evidence, conflicts, calculations, run cost, new-run form. It asks for an API key and keeps it in the tab (sessionStorage), and while the server or database is waking it shows a "waking up" banner and retries by itself. A request to a sleeping Render service is answered by Render's own loading page until the app is up; a UI on separate static hosting (P6) can show the waiting state earlier.
- **Cold start.** After 15 idle minutes Render stops the service; the next request waits about a minute (Render's figure). Neon also suspends compute after 5 idle minutes, which adds a database wake-up to the first query. **Measured here: nothing yet; no deployment exists.** `scripts/smoke.py` retries `/healthz` for up to 240 s and prints the time it took, so the first CI run records it. A browser UI (P6) must show a "waking up" state and retry; do not add a pinger.
- **Migrations** run at app start under a Postgres advisory lock (`pg_advisory_lock`), over `VERITAS_MIGRATION_DATABASE_URL`. Stage 2 runs `veritas-admin migrate` as a one-off ECS task instead and sets `VERITAS_MIGRATE_ON_START=false`.
- **Reconciliation.** Runs execute on a one-thread pool in the API process and write a heartbeat every 30 s. At startup, a run still `running` with a heartbeat older than `VERITAS_STUCK_AFTER_S` (600) is requeued from the start while it has attempts left (`VERITAS_MAX_ATTEMPTS`, 2), otherwise failed and its budget reservation released. Runs are not resumed mid-graph; checkpoint resume is P3.
- **Budgets.** Each key has a per-minute rate limit and a daily USD and token budget. Accepting a run reserves `VERITAS_EST_RUN_USD` (0.35) and `VERITAS_EST_RUN_TOKENS` (60,000); the reservation is replaced by the measured cost when the run ends. When today's spend plus reservations plus one more run exceeds the budget, `POST /briefs` returns 429. A recorded live run (`examples/runs/round2/r5_a`: 24,704 input and 16,758 output tokens, 3 calls) costs about $0.22 at the prices above.
- **Demo mode.** The recorded demo brief for the sample pack is seeded into the database at startup (`demo-SRVCABLE`, source `demo`). With `VERITAS_DEMO_MODE=true`, `POST /briefs` returns it with status 200 and never builds an LLM client.
- **Rollback.** Render keeps the two previous deploys on free web services (https://render.com/docs/free). Image rollbacks need the old digest to remain in GHCR: CI tags every image with its commit SHA, so redeploy a SHA by calling the deploy hook with `imgURL`.
- **Secrets** live only in the Render, Neon, Cloudflare and GitHub dashboards. Logs carry ids and counts, never documents, prompts or keys.

## Not verified yet (status at the time of writing)
The workflow, `render.yaml` and Dockerfile were written but not run: Docker is not installed on the development machine, there is no Render, Neon or R2 account in use, and GitHub Actions has not executed the workflow. The Postgres integration tests run only when `TEST_DATABASE_URL` is set (CI sets it). `render blueprints validate` was not run. See docs/PROGRESS.md for the exact list.
