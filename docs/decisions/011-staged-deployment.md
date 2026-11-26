# ADR 011: Free first, AWS second, same container

**Decision:** deploy to Render (free web service) + Neon + Cloudflare R2 with GitHub Actions first; AWS (ECS Fargate, RDS, S3, SQS) is phase P5 and re-points the same image.
**Why:** a free environment forces the service to be stateless and configured purely by environment variables, which is exactly what makes the later move cheap. It also surfaces the failure modes AWS would hide (cold starts, restarts, ephemeral disk).
**Rules this imposes:** `DATABASE_URL` for Postgres, an S3-compatible `SnapshotStore` with `endpoint_url` for objects, no SQLite or local files in the deployed path (enforced by `Settings.validate` when `VERITAS_ENV=production`), no provider SDKs in the app.
**Costs:** the free tier sleeps and may restart at any time, so jobs are not durable queue items; reconciliation requeues or fails them instead. Migrations run at start (Render's pre-deploy command is paid-only) under an advisory lock, which needs Neon's direct endpoint. No horizontal scaling.
**Revisit when:** a real queue is needed (P5: SQS, one-off migration task, Bedrock behind the same `LLM` interface).
