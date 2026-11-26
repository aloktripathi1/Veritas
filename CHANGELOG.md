# Changelog

## Unreleased
- Renamed the project from "Veritas" to "Sakshya" (placeholder name; change in one sed pass). Package `sakshya`, env prefix `SAKSHYA_`
  (was `VERITAS_` and `SRV_`), console scripts `sakshya-api`, `sakshya-mcp`, `sakshya-eval`. Historical run artifacts under `examples/runs/` are unchanged.
- Moved `evidence.json`, `output.md` and `runs/` to `examples/`; prompts now ship as package data under `src/sakshya/prompts/`.
