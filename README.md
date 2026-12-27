# Genetic Disease Research Assistant

An evidence-grounded literature research tool for genetic diseases. Rett syndrome and CDKL5 deficiency disorder have a profile. It is research assistance, not clinical advice.

The first increment provides a web search across PubMed, Europe PMC, and ClinicalTrials.gov. See [the architecture proposal](ARCHITECTURE.md) for the planned deep research, knowledge base, and weekly watch.

## Run locally

From the repository root, set up and start the API.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m uvicorn gene_research.api:app
```

In a second terminal, start Vue and open the URL Vite prints.

```powershell
cd frontend
npm install
npm run dev
```

The Vite development server proxies API requests to port 8000. Live literature search requires outbound access to the three public sources.

## Enable PostgreSQL persistence

Create a PostgreSQL database on a server with pgvector available. The migration enables the `vector` extension if needed, so run it with a role that can create tables and enable the extension or have your database administrator enable it first.

From the repository root, copy the example and edit `.env` with your database URL. An existing `DATABASE_URL` environment variable takes precedence.

```powershell
Copy-Item .env.example .env
# Edit .env before running the migration.
.venv/Scripts/python -m gene_research.migrate
```

With a database URL configured, literature searches save normalized records, source snapshots, and available abstracts or trial summaries. Matching identifiers link duplicate records across sources. Repeating an unchanged search reuses existing snapshots. Without a database URL, the app continues to run live searches without saving them.

## Extract evidence from a saved record

Set `OPENROUTER_API_KEY` in the repository `.env`. Extraction defaults to `openai/gpt-6-luna`. To use another OpenRouter model with structured output support, set `GENE_RESEARCH_MODEL_EXTRACTION` (`OPENROUTER_MODEL` is still read as a fallback). [OpenRouter structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs)

Apply the migrations, run a literature search to save a record, then choose its snapshot ID. The example uses snapshot `42`.

```powershell
.venv/Scripts/python -m gene_research.migrate
.venv/Scripts/python -m gene_research.extract --list
.venv/Scripts/python -m gene_research.extract --snapshot 42
.venv/Scripts/python -m gene_research.extract --pending --limit 20 --max-cost 0.50
.venv/Scripts/python -m gene_research.extract --quarantined
.venv/Scripts/python -m gene_research.extract --retry 7
```

- **Inputs.** Literature extraction reads the saved abstract. Add `--pmcid` with the matching article's PMCID to include Europe PMC open-access XML. ClinicalTrials.gov snapshots also read the public protocol and posted results fields. Every passage read is stored in `evidence_passage`, and the result lists the sections examined: an empty field means "not found in the abstract", not "not reported by the study".
- **Grounding.** The model only selects excerpts. Code checks each quote against its passage (exact match, then a normalized match for typographic quotes, dashes, ligatures, whitespace and line-break hyphenation) and stores the original source text with its offsets. Vocabulary labels (study design, evidence basis, age group, modality, endpoint domain) are marked as model labels tied to a verified quote. Registry fields such as enrollment and study type take precedence and are marked as structured.
- **Repair and quarantine.** Output that fails the schema, or quotes that cannot be verified, get up to two repair turns. Values still unverified are dropped and listed with the reason. Output that never validates is quarantined with the raw response; list it with `--quarantined` and retry it with `--retry RUN_ID` on the same passages.
- **Versions and reuse.** Each run stores the schema and prompt versions, the requested and reported models, a hash of the input, tokens and cost. An unchanged snapshot is not sent again unless `--force` is given. `--pending` picks one snapshot per study that has no run at the current schema version, which also covers stale extractions after a schema change, and stops at `--max-cost` USD (default 1.0).
- Web searches never trigger OpenRouter calls. Model calls go through the same archive as source requests, so `GENE_RESEARCH_HTTP_MODE=replay` replays them.

Sources over the input budget are rejected with an actionable error. Quote verification checks that the text and its location exist in the source; whether the source supports a broader scientific interpretation still requires review.

## Build and query the knowledge base

`python -m gene_research` groups the operator commands. `python -m gene_research extract` takes the same options as `gene_research.extract`.

```powershell
.venv/Scripts/python -m gene_research migrate
.venv/Scripts/python -m gene_research ingest --query "Rett syndrome communication" --source pubmed trials --limit 50
.venv/Scripts/python -m gene_research extract --pending --limit 20 --max-cost 0.50
.venv/Scripts/python -m gene_research embed
.venv/Scripts/python -m gene_research kb query --text "eye-gaze communication" --age-group adult
.venv/Scripts/python -m gene_research kb compare --rows modality --cols endpoint_domain --evidence-basis human
.venv/Scripts/python -m gene_research kb compare --rows modality --cols evidence_basis --format csv
```

- `ingest` searches PubMed, Europe PMC, ClinicalTrials.gov and CTIS (by medical condition), saves the records and indexes the archived responses. Failed sources are listed, never silently skipped.
- `ingest --disease` (default `rett`) records which disease the studies were collected for. `kb query`, `kb compare` and `extract --pending` accept `--disease` to cover only those; without it they cover every disease.
- `embed` sends stored passages (public source text only) to `GENE_RESEARCH_MODEL_EMBEDDING` through OpenRouter and stores 1536-dimension vectors. Passages under 40 characters are skipped and long ones are embedded from their first 6,000 characters.
- `kb query` combines full-text and semantic rankings (reciprocal rank fusion), optionally restricted by the extraction vocabularies. Each hit shows its evidence class labels, or "not extracted yet". `--no-semantic` avoids the embedding call for the query text.
- In the web app, **Knowledge base** offers the same search and comparison, a study page (sources, current extraction with its quotes, extraction attempts, stored passages, registry history, and the research runs and watch weeks that cite it) and the scope of what is stored. Semantic matching is opt-in there because it sends the search text to OpenRouter.
- `kb compare` counts studies with an accepted extraction per pair of values, split by evidence basis. Counts cover only what has been ingested and extracted: an empty cell is not evidence that no study exists.

## Run a research investigation

The research agent (Module A) decomposes a question into sub-questions, dispatches a citation explorer, a deep reader, an adversarial critic and, when relevant, a cross-disease analogist, and repeats in waves until the evidence saturates and every sub-question has both evidence and an adversarial check, or a budget runs out.

```powershell
.venv/Scripts/python -m gene_research research start "Are there studies focused on improving communication in adult women with Rett syndrome?" --max-cost 2 --max-minutes 30
.venv/Scripts/python -m gene_research research status
.venv/Scripts/python -m gene_research research resume 20261223T101500Z-a1b2c3
.venv/Scripts/python -m gene_research eval score 20261223T101500Z-a1b2c3 --scenario adult-communication
```

- `--disease` selects a disease profile from `config/diseases/` (default `rett`). The profile supplies the disease name, genes, relevance terms and related disorders used in the prompts and the ranking of leads. The web app offers the same choice on its search, knowledge base, weekly watch and research run pages.
- Models: `GENE_RESEARCH_MODEL_ORCHESTRATOR` (orchestrator and critic, default `openai/gpt-6.2-sol`) and `GENE_RESEARCH_MODEL_SUBAGENT` (other sub-agents, default `openai/gpt-6-luna`) through OpenRouter.
- Everything a run produces is in `runs/<run_id>/` (git-ignored): the plan and its revision log, the evidence ledger, adversarial checks, the search log, the citation graph, sub-agent notes and `report.md`.
- Every quote in the ledger is verified against the stored source text. The report cites ledger entries; references, the search log and the unexplored frontier are rendered from the run files, and model interpretation is labeled. If the agent cannot finish a checked report, a deterministic report of the verified evidence is written instead.
- Budgets are hard ceilings (cost, wall clock, API calls, citation depth, sub-agent dispatches). The run stops at 110 % of the cost or time budget at the latest.
- `eval score` checks a run against a scenario's properties (citation traceability, quote re-verification, fabrication rate 0, coverage, cost) without an LLM judge. The score also records the thresholds used and which ledger entries or report markers failed. **Evaluation** in the web app lists the scenarios and every score with trends across runs, and opens each score with its failures linked to the run's evidence.

To follow a run in the browser, open **Research runs** in the web app (`npm run dev`, with the API running): it shows the plan and its revisions, each round, the sub-agents launched and their reports, the evidence ledger, the critic's checks, every search, the citation graph and the report. A run in progress refreshes every 5 seconds.

To start, resume or stop runs and watch weeks from the browser, set `GENE_RESEARCH_WEB_LAUNCH=1` in `.env` and restart the API. This is for local, single-user use: the API accepts these requests only from the same computer. Each start shows its worst-case cost and asks for confirmation. A run may not budget more than `GENE_RESEARCH_WEB_MAX_COST_USD` (default $5), and nothing starts if today's spend could pass `GENE_RESEARCH_WEB_DAILY_COST_USD` (default $10). One job runs at a time; its output is in `process.log` next to its files.

## Run the weekly watch

The weekly watch (Module C) polls each source for the window since its last successful poll, with a 14-day overlap to catch late indexing. It runs these steps:

- Saves new records and refreshes every tracked ClinicalTrials.gov trial.
- Records typed registry changes, such as status, dates, results posted, outcomes and eligibility.
- Extracts new publications and preprints within a weekly budget.
- Applies the materiality rules in `config/materiality.toml`.
- Escalates matches to short research runs within a weekly budget.
- Writes `weekly_reports/<disease>/YYYY-WW.md`.

It needs `DATABASE_URL`. Run `python -m gene_research migrate` first.

```powershell
.venv/Scripts/python -m gene_research watch run --dry-run       # no model calls, watermarks unchanged
.venv/Scripts/python -m gene_research watch run                 # current ISO week
.venv/Scripts/python -m gene_research watch run --week 2026-W52 --no-escalation
.venv/Scripts/python -m gene_research watch run --disease rett  # one run per disease (default: rett)
.venv/Scripts/python -m gene_research watch status
```

- **Several diseases:** run the watch once per disease, one after the other; overlapping runs are refused. Each disease has its own weeks, history, digest and weekly budgets. `max_cost_all_diseases_usd` in `config/watch.toml` (default $3.50) caps what they spend together on one week.
- **Settings:** shared sources, overlap and the weekly budgets are in `config/watch.toml`; queries and organization sources are in the disease profile, `config/diseases/rett.toml`. An escalation run defaults to 10 minutes, $0.50, citation depth 1 and 4 sub-agent dispatches, with no analogist.
- **Resume:** each step is recorded per ISO week. Rerunning the same week resumes at the first unfinished step, and a finished week is not run again.
- **Failed sources:** a source that fails keeps its watermark, so next week's window covers the gap. The digest's Coverage section lists every source with its window, result count and any failure. An empty week still reports what was searched.
- **Labels:** registry changes and contradiction candidates are computed from structured fields. Escalation sections are model-written reports, labelled as such, with their own provenance checks.
- **Without an API key:** if `OPENROUTER_API_KEY` is not set, nothing is extracted or escalated. The digest lists what was skipped.
- **Dry run:** `--dry-run` still saves retrieved records and trial versions to the database. These writes are idempotent, and the real run of the same week still lists those records as new.

### Schedule it

Windows Task Scheduler: this example runs every Monday at 07:00 from the repository folder. Adjust the path to your checkout.

```powershell
$repo = "C:\Users\you\apps\deep-research"
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\python.exe" -Argument "-m gene_research watch run" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 7am
Register-ScheduledTask -TaskName "Gene research weekly watch" -Action $action -Trigger $trigger -Description "python -m gene_research watch run"
```

The task runs as your user and reads `.env` from the repository. Check results with `python -m gene_research watch status`, or open **Weekly watch** in the web app: a timeline of weeks with source health, and per week what was searched, the new records by evidence class, registry changes, extractions, rule matches with their research runs, and the digest. A run that fails part-way can be rerun for the same week with `--week`. With cron, the equivalent line is `0 7 * * 1 cd /path/to/deep-research && .venv/bin/python -m gene_research watch run`.

## Verify

```powershell
.venv/Scripts/python -m unittest discover -s tests -v
cd frontend
npm run build
```

To include the PostgreSQL integration test, set `GENE_RESEARCH_TEST_DATABASE_URL` to a development or test database with pgvector available before running the Python suite. The test creates and removes its own schema.

