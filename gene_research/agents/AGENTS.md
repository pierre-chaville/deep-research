# Research agent (`gene_research/agents/`, Module A)

A LangChain Deep Agent (`deepagents` on LangGraph) that runs a multi-hop literature investigation in waves and writes a checked report. Read [../AGENTS.md](../AGENTS.md) first; its integrity, extraction and source rules apply here too. Design background: [ARCHITECTURE_PROPOSAL.md §8](../../ARCHITECTURE_PROPOSAL.md).

## Entry points

- `python -m gene_research research start "<question>" [--disease rett] [--max-cost 5] [--max-minutes 45] [--max-api-calls 600] [--max-depth 3] [--max-spawns 24] [--no-analogist]`
- `python -m gene_research research resume RUN_ID`: rebuilds the agent and continues from the run files.
- `python -m gene_research research status [RUN_ID]`
- `python -m gene_research eval score RUN_ID --scenario adult-communication` and `eval run --scenario …` (`gene_research/evaluation.py`, scenarios in `eval/scenarios/`, scores in the git-ignored `eval/results/`).
- Escalation runs from the weekly watch (`python -m gene_research watch run`) call `orchestrator.start(..., seed_sub_questions=..., seeded_by=...)`: the plan starts at version 1 with the rule's sub-questions, the seed is recorded as a plan revision, and `run.json` names `seeded_by`.
- In code: `orchestrator.start(...)` creates the workspace, `orchestrator.run(ws, sources, orchestrator_model, subagent_model, resume)` runs it and always leaves a `report.md`.

## Modules

| Module | Owns |
| --- | --- |
| `orchestrator.py` | Agent assembly (`create_deep_agent`), the sub-agent roles (`ROLES`), `TaskGuard` around the `task` tool, `start`, `run`, the fallback path |
| `tools.py` | Every tool (`build_tools(ctx, recorded_by)`), the citation-graph scoring, `finalize` (report.md, budget, ingestion candidates) |
| `records.py` | Strict `Record`s: plan, ledger entry, check, search log, tool inputs, sub-agent reports |
| `workspace.py` | `runs/<run_id>/` files: atomic JSON writes, append-only JSONL, one lock |
| `budget.py` | `BudgetLimits`, `BudgetGuard` (shared counters), `BudgetMiddleware` (model cost, hard stop) |
| `saturation.py` | Wave metrics and sub-question coverage |
| `report.py` | `check_report`, cleaning, rendering of references, searches, frontier, footer; `fallback_report` |
| `browse.py` | Read side for the web app (`/api/runs`): run summaries and detail from the run files and `eval/results/`; never writes. Tolerates a JSONL line still being written |
| `prompts.py` | System prompts, as functions of the `DiseaseProfile`; bump `PROMPT_VERSION` on any change |

## Agents and tools

| Agent | Model (setting) | Tools | Returns |
| --- | --- | --- | --- |
| orchestrator | `GENE_RESEARCH_MODEL_ORCHESTRATOR` (`openai/gpt-6.2-sol`) | `plan_read`, `plan_revise`, `ledger_read`, `score_frontier`, `end_wave`, `write_report`, `task` | the report |
| `citation-explorer` | `GENE_RESEARCH_MODEL_SUBAGENT` (`openai/gpt-6-luna`) | `search_literature`, `expand_citations`, `score_frontier`, `plan_read` | `ExplorationReport` |
| `deep-reader` | subagent | `search_literature`, `get_passages`, `fetch_full_text`, `record_evidence`, `ledger_read`, `plan_read` | `ReadingReport` |
| `critic` | orchestrator model (D2) | `search_literature`, `expand_citations`, `get_passages`, `record_evidence`, `ledger_read`, `record_check`, `plan_read` | `CritiqueReport` |
| `cross-disease-analogist` (unless `--no-analogist`) | subagent | `search_literature`, `expand_citations`, `get_passages`, `record_evidence`, `plan_read` | `AnalogyReport` |

- Sub-agents return their report through `response_format=ToolStrategy(<Report>)`, so it is schema-validated. `TaskGuard` then rejects reports that cite unknown entry, check or search IDs, writes each report to `notes/<agent>-<n>.md`, and collects seminal candidates. Every `task` call is logged to `spawns.jsonl` (`SpawnLog`): sub-agent, task text, wave, start and end, status `accepted`, `rejected`, `refused` (before launch) or `failed`, its note and the IDs it cited.
- The default general-purpose sub-agent and the `execute` tool are disabled through a harness profile registered for the model's provider. The built-in file tools may write only under `notes/` (`PERMISSIONS`).
- Tools wrap existing code only: `Sources` (through the gateway and archive), `passages.py`, `verify.verify_quote`, `extraction.publication_status`. Do not add HTTP, parsing or SQL here. A tool failure raises `ToolException`, which the agent sees as an explicit error.
- The orchestrator never sees passage text: only `get_passages` returns text, and only reading agents have it.

## State and persistence (`runs/<run_id>/`, git-ignored)

| File | Written by |
| --- | --- |
| `run.json` | `start`: disease ID (absent in older runs, which are Rett syndrome runs), question, limits, model IDs, prompt and extraction schema versions |
| `plan.json`, `plan.md` | `plan_revise` (IDs are never dropped; pruning is a status; `evidence_gap` needs existing search IDs), refreshed by `end_wave` |
| `evidence_ledger.jsonl` | `record_evidence` only: quote verified and stored as the passage's own text, deduplicated per passage |
| `checks.jsonl`, `contradictions.md`, `contradictions.json` | `record_check` |
| `searches.jsonl` | `search_literature`, `expand_citations` (including failures and empty results) |
| `citation_graph.json` | search and expansion tools; frontier scores are deterministic |
| `sources/*.json` | retrieved records and their passages (the text quotes are verified against) |
| `state.json`, `budget.json` | wave counters, ID counters, saturation history, report state; budget snapshot |
| `notes/`, `spawns.jsonl` | `TaskGuard` (runs before the launch log existed have no `spawns.jsonl`) |
| `report.md`, `ingest_candidates.json` | `finalize` |

Resume rebuilds the agent and sends the plan and the last wave metrics; it does not use a LangGraph checkpointer (the files are the state). Budget counters, including elapsed time, carry over from `budget.json`.

## Waves, convergence and budgets

- Rhythm enforced by code: `task` is refused until the plan exists, and again after each `end_wave` until `plan_revise` is called.
- `end_wave` computes `novel_paper_ratio` and `novel_claim_ratio` (claim key: subject, endpoint domain, evidence basis, direction). Saturated: both below 0.10 for 2 consecutive waves. Covered: every active sub-question has a ledger entry and a check, or is an `evidence_gap` with valid search IDs. `write_report` is refused until `end_wave` recommends stopping or a budget is exhausted.
- Budgets: wall clock, cost (OpenRouter-reported cost, else `config/models.toml` prices), API calls (gateway count), citation depth, sub-agent spawns. At 80 % tool results carry a warning; at 100 % expansion tools and `task` refuse; at 110 % cost or time `BudgetMiddleware` ends the graph before the next model call and `run` writes the deterministic fallback report from the ledger. `stop_reason` is always recorded.
- Model provider failures: the caller passes the client's exception types as `run(..., provider_errors=...)` (the CLI passes `OpenRouterError` and `httpx.HTTPError`). Such a failure ends the run with the fallback report and a `model provider error` stop reason; resume the run afterwards. Any other exception still propagates after the fallback report is written.
- `ChatOpenRouter(timeout=...)` is in milliseconds (it maps to the SDK's `timeout_ms`). A value in seconds gives sub-second timeouts that are retried for minutes.

## Report provenance

`write_report` runs `check_report`: every `[E#]` must resolve, paragraphs in Evidence, Contradictions and Adult relevance must cite, identifiers typed by the model are refused, and the five sections are required. One repair round is allowed; after that, offending paragraphs are removed and listed in the report. References, the search log, the unexplored frontier and the run footer are rendered by code. The Interpretation section gets an explicit "model interpretation" label.

## Evaluation and tests

- `tests/test_agents.py`: tool contracts, budgets, report check, a scripted end-to-end run (`ScriptedModel` replays tool calls for the orchestrator and sub-agents in call order, with `StubSources`), the hard-stop fallback, and the replay evaluation, including a tampered passage that must count as fabrication. All fixtures are synthetic.
- `gene_research/evaluation.py` scores property checks only (traceability, quote re-verification, fabrication rate, coverage, contradiction surfacing, cost, stop reason). No LLM judges pass or fail.
- Before changing deepagents usage, check the installed version's docstrings (`create_deep_agent`, `SubAgent`, `FilesystemPermission`, `register_harness_profile`) or the official docs; the API moves quickly. Pins are in `requirements.txt`.

## Limits

- Agent LLM calls go through `langchain-openrouter`, not `HttpGateway`, so they are not in the raw archive and cannot be replayed from it; source calls are. Tests use the scripted model instead.
- Evidence labels (basis, design, domain, direction) are the recording agent's classification of a verified quote.
- The agent does not run Module B extraction. `ingest_candidates.json` lists identifiers to ingest and extract with `python -m gene_research ingest` / `extract`.
- No identifiable patient data may enter a run: tools only reach public sources.
