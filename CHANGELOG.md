# Changelog

## Unreleased
- Name kept: Veritas. A trial rename to a placeholder was made and reverted before merging; nothing in history outside this branch uses the other name.
- Environment variables now share one prefix, `VERITAS_` (previously `VERITAS_` for the service and `SRV_` for the provider: `SRV_PROVIDER`, `SRV_MODEL`, `SRV_RETRIES` are now `VERITAS_PROVIDER`, `VERITAS_MODEL`, `VERITAS_RETRIES`).
- Console scripts: `veritas`, `veritas-api`, `veritas-mcp`, `veritas-eval`, `veritas-admin`.
- Moved `evidence.json`, `output.md` and `runs/` to `examples/`; prompts now ship as package data under `src/veritas/prompts/`.
- Run date comes from an injectable clock (default: today, UTC); `--company` is required unless an entity master knows the ticker.
