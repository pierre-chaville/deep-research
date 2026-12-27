# Frontend plan: exploring the project's results

The web app grows from a literature search page into the place to understand and explore what the project produces: research runs (Module A), the knowledge base (Module B), the weekly watch (Module C) and evaluations. This plan sets the order, the views and the endpoints. Implementation rules are in [frontend/AGENTS.md](frontend/AGENTS.md) and [gene_research/AGENTS.md](gene_research/AGENTS.md).

## Decisions (December 2026)

| Question | Decision |
| --- | --- |
| Order | Research runs, then knowledge base, then weekly watch, then evaluation, then launching from the browser |
| Dependencies | Vue Router (several views with their own URLs); markdown-it with `html: false` (model-written reports are untrusted text) |
| Citation graph | A graph library: Cytoscape.js, loaded only with the Citations tab |
| Launching runs from the browser | In scope, as phase 5 |

## Principles

- Read first. The API serves data that already exists (run files, PostgreSQL, `eval/results/`); runs and watch weeks are started from the command line until phase 5.
- Build views from stored structured data (ledger entries, watch step results), not by parsing the Markdown digest or report. The Markdown stays available.
- Research display rules everywhere: quoted evidence (`QuoteBlock`) is visually separate from model-written text (`ModelText`); every record shows its evidence type and publication status; missing values read "Not reported"; failed or unavailable sources are always shown; an empty result says what was searched, where and when.
- Charts are plain SVG or CSS. No chart library.

## Phase 0: foundations (done)

Router and navigation, `api.js` (`getJson`), `labels.js`, and the shared components in `src/components/ui/`.

## Phase 1: research runs (done)

- `/runs`: every run with its status, stop reason, report state, evidence count, sub-agent launches, cost and evaluation result.
- `/runs/:runId`, one tab each, the open tab and selected evidence entry kept in the URL:
  - Overview: models, prompt version, budget meters (time, cost, API calls, launches), cost by model, contents, evaluation metrics and checks, knowledge-base candidates.
  - Plan: sub-questions with status, priority, confidence, hypotheses, strategies and gaps, the evidence and checks attached to each, and the revision history with the reason given.
  - Rounds: per round, new papers and new claims (code-computed saturation), coverage, stop recommendation and the orchestrator's summary.
  - Sub-agents: a timeline of launches (bars by start and end, rejected and refused launches marked) and one card per launch with its task and the report it returned. Runs recorded before `spawns.jsonl` show the reports only.
  - Evidence: the ledger with filters; citations elsewhere in the page open the entry.
  - Critic checks: verdict, rationale, entries judged, searches used; contradiction candidates flagged.
  - Searches: per-source totals (empty, failed) and every search with filters.
  - Citations: the graph (read, expanded, search results, citation-only works; works with verified evidence ringed), a node panel and a "most connected works" table as the accessible alternative.
  - Report: rendered Markdown, labelled model-written, with `[E12]` markers linking to the ledger.
- A run in progress is re-read every 5 seconds.
- Backend: `gene_research/agents/browse.py`, `GET /api/runs`, `/api/runs/{id}`, `/api/runs/{id}/report`, `/api/runs/{id}/graph`; `TaskGuard` writes `spawns.jsonl`.

## Phase 2: knowledge base (done)

Views: `/kb` (search and scope), `/kb/compare` (matrix) and `/kb/studies/{id}` (study page). The study page already shows the registry version history of a trial, so phase 3 links to it rather than adding a separate trial page.


- Search over the hybrid `kb.query` with filters (design, evidence basis, age group, modality, endpoint domain), showing which ranking matched (full text, vector).
- Study page: identifiers and snapshots from each source, the current extraction with field evidence and its basis (quoted, classified, structured), findings, passages, trial version history, and the research runs and watch weeks that cite the study.
- Comparison matrix over `kb.compare`, cells listing their studies, CSV export.
- Scope panel: counts by evidence class, extracted, quarantined and not extracted, labelled as covering stored records only.
- Endpoints: `/api/kb/vocabularies`, `/api/kb/search`, `/api/kb/studies/{id}`, `/api/kb/compare`, `/api/kb/compare.csv`, `/api/kb/stats`.

## Phase 3: weekly watch (done)

Views: `/watch` (week timeline, source health, rule matches across weeks) and `/watch/{week}` (coverage, new records by class, registry changes, extraction, relations, rule matches and escalations, watermarks, digest). A trial's version history is on its study page (phase 2), so there is no separate trial endpoint; source health is part of `/api/watch/weeks`.


- Week timeline: per ISO week, new records by evidence class, trial changes, materiality events and escalations; weeks with failed sources flagged.
- Week page from the stored step results, linking to study pages and to escalation runs.
- Trial history: for one NCT ID, its versions on a timeline with each typed change, its registry field and old and new values.
- Materiality events across weeks with status and the linked run; source health (watermarks, failures per week).
- Endpoints: `/api/watch/weeks` (with watermarks), `/api/watch/weeks/{week}`, `/api/watch/events`.

## Phase 4: evaluation (done)

Views: `/eval` (scenarios with their checks; every score, newest first, with trends against the previous score of the same scenario) and `/eval/{run}/{scenario}` (checks with threshold and measured value, citation integrity, plan coverage, run process). Scores now record their thresholds (`expected`) and which ledger entries and report markers failed (`details`); older scores lack them and the page says so.


- Scenario list with their property checks; a result page with metrics and checks, failing checks linked to the ledger entry or sub-question; one scenario's results across runs, to catch regressions after a prompt or model change.
- Endpoints: `/api/eval` (scenarios and all scores), `/api/eval/results/{run_id}/{scenario}`.

## Phase 5: launching from the browser (done)

Decisions (December 2026): $5 per run and $10 per day by default, one job at a time, off unless `GENE_RESEARCH_WEB_LAUNCH=1`, and a full watch week can be run from the browser.

- The API creates the run folder, then starts `python -m gene_research research launch <id>` (or `research resume`, `watch run --week`) as a separate process; its output goes to `process.log` in the run's or week's folder. `gene_research/jobs.py` holds the launcher and the job this API started; only that job can be stopped.
- Ceilings are enforced by the server: a run's cost budget at most `GENE_RESEARCH_WEB_MAX_COST_USD`; today's spend (runs started today, escalations included, plus watch extraction) plus the job's worst case at most `GENE_RESEARCH_WEB_DAILY_COST_USD`. The worst case is the budget plus the 10 % overrun before the hard stop.
- The cost shown is the worst case and the actual cost of finished runs, never a prediction. A dialog confirms each start, listing the limits, models and outside services, with a warning not to include patient details.
- Writes are accepted only from this computer and only with the `X-Gene-Research-Request` header (a foreign site cannot send it without a CORS preflight, which the API does not answer). Scoring a run (`/api/eval/score`) is local and free, so it needs the header but not the flag.
- Views: `/runs/new`; Resume, Stop and the process log on a run's page; Run week on `/watch`; Score this run on a run's overview.
- Disease choice: `GET /api/diseases` lists the profiles; the knowledge base, watch and launch endpoints take a `disease`.
- Endpoints: `GET /api/launch`, `POST /api/launch/research`, `POST /api/launch/research/{run_id}/resume`, `POST /api/launch/watch`, `POST /api/launch/stop`, `POST /api/eval/score`, `GET /api/runs/{run_id}/log`, `GET /api/watch/weeks/{week}/log`.

Original outline:


- Start or resume a research run, and run a watch week, as a background job; the page follows it by re-reading the run files.
- A cost estimate and a confirmation before each start.
- Local, single-user only. Anything shared needs authentication first.
