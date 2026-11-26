# Progress

Resume point for a fresh session. Last updated: 2026-11-26, end of ground-rules step (no code changed yet).

## State
- Branch: `phase-0-fixes-rename` (only this file added). `main` is untouched.
- Blocked on: the brief still contains unfilled placeholders (`<NEW_NAME>`, `<AWS_REGION>`, `<AWS_PROFILE>`, `<MONTHLY_BUDGET_USD>`) and ends mid-sentence at P6. See Questions.
- No AWS resources exist. No `terraform apply` run. No LLM calls made. No secrets touched.

## What I read
README, docs/architecture.md, requirements.md, evaluation.md, ADRs 001-010, prompts/*, every file under `src/veritas/` except the bodies of `calc.py`, `entail.py`, `render.py`, `evalkit.py`, `sim.py`, `mcp_client.py`, `langchain_tools.py` (skimmed only; I will read them before touching them), and the file list of `tests/`.

## Baseline measured today
| Check | Result | How |
|---|---|---|
| Tests, all extras installed | 136 passed, 1 deselected (live) | fresh venv from `requirements.txt`, `python -m pytest -q` |
| Tests, no extras (system python 3.14.4) | 76 passed, 9 skipped | same command |
| Ruff | clean | `ruff check .` |
Not run: live tests, Docker (not installed here), Terraform (not installed here), Postgres, any AWS call. `aws` CLI 2.31.35 is present; profiles `default` and `asr-training` exist, nothing queried.

## Understanding
Pipeline: load docs (D1..Dn, line numbers) -> identity gate -> injection redaction -> LLM extract claims with verbatim quotes -> registry E## (quote located, value in quote, table column vs period) -> Python calcs C## and conflicts -> LLM writes brief citing E##/C## -> deterministic validator -> advisory LLM entailment judge -> up to 2 repairs -> `output.md` or `output.md.FAILED`. Same flow exists as `pipeline.run` and as a LangGraph engine (`graph.py`); service layer is FastAPI + SQLAlchemy/Alembic, MCP stdio server, LangChain adapter, `veritas-eval`.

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

## Phase checklist
- [ ] P0 fixes and rename (items 1-4, 7). Gate: tests green, no "veritas" outside a changelog note. Needs the name.
- [ ] P1 data layer
- [ ] P2 evaluation (needs your labels; Round 3 baseline in evaluation.md)
- [ ] P3 agent loop
- [ ] P4 verification upgrades
- [ ] P5 AWS deploy (plan + cost estimate -> your "approved" -> apply -> smoke test)
- [ ] P6 product surface (brief cut off at "Remote MCP server")

Item 6 (service defects) is assigned to P5 where the queue, auth and Docker work lives, except the prompts-as-package-data and `.env.example` provider default, which I will fix in P0 because they break installs. Say so if you want all of item 6 earlier.

## Plan for P0 (starts once the name is known)
1. Injectable clock (`Clock` protocol, `SystemClock`, `FixedClock`); `today` defaults to the real date everywhere; fixture tests pass a fixed clock. Regression test: no source file contains the literal date; default run uses the clock.
2. YAML metric ontology (`src/<name>/ontology/metrics.yaml`): keys, units, families, point-in-time flag, gap checks, derived calcs as declarative rules scoped per (entity, period). Remove corpus text from `evidence.py`. Regression tests: two entities in one pack produce separate calcs; a calc is never built from mixed entities; pledge/tax/capex calcs still reproduce the current outputs on `research_pack`.
3. Identity: interface now (`EntityMaster`, alias table, ISIN/symbol resolution), small fixture master for tests; the official master data source is a P1 deliverable. Look-alike test set: Tata Motors vs Tata Motors Finance Services, Infosys vs Infosys BPM Services, Reliance Industries vs Reliance Industries Services, plus the existing Sarvottam case.
4. `number_tokens`: skip a year only when adjacent to a date/period cue ("FY", "in", "since", month names, "CY"). Tests: "2,000 crore", "1,950", "in 2025", "FY2026".
5. Hygiene: `examples/` for evidence.json, output.md, runs/; split `requirements-dev.txt` and `requirements-langchain.txt`; prompts as package data with `importlib.resources`; `.env.example` default `anthropic`; README to 150 lines or fewer.
6. Rename package, scripts, env prefix (`SRV_` and `VERITAS_`), docs, Docker, compose. Changelog note keeps the old name once.

## Questions (blocking, 5)
1. **Fill the placeholders.** I need `<NEW_NAME>`, `<AWS_REGION>`, `<AWS_PROFILE>` (this machine has `default` and `asr-training`; I will not guess), and `<MONTHLY_BUDGET_USD>`. Also confirm the brief was cut off after "Remote MCP server" in P6 and send the rest.
2. **Data sources you may legally use.** NSE and BSE site terms restrict automated scraping and redistribution; I will check current terms in P1 and report, but you know what licences or API agreements you hold. Which of these do you have rights to: BSE corporate-announcement API, NSE data feed, a paid vendor, company IR pages you are allowed to fetch, or none (then P1 is manual PDF upload plus company IR pages and a news allowlist, and the 10-company gate uses PDFs you supply)?
3. **Public or private.** Public URL with a public eval dashboard, or private behind auth? Public output about listed stocks raises SEBI research-analyst and investment-advice questions. Do you want a "not investment advice" banner and no price targets, and who is the legal owner?
4. **LLM access and spend.** Is Bedrock model access already enabled in that account and region, and for which Claude models? I will verify with `list-foundation-models` and inference profiles only after you approve read-only AWS calls. Also: a cap in USD for live LLM spend across P2 to P4 (ablations on 15 companies at 3 to 6 calls per run add up).
5. **Labeling and review capacity.** P2 needs you to label claims by hand. Roughly how many claims can you label (my default: 300 across 15 companies, about 5 hours)? If fewer, I will shrink the eval set rather than substitute LLM labels.

Environment gaps I cannot fix myself: Docker and Terraform are not installed on this machine. P5 requires both (the brief requires an actual image build and compose run). Tell me whether to install them (needs sudo) or whether I should run those steps in CI only.
