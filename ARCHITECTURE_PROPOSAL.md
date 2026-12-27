# Genetic Disease Research Assistant: architecture proposal

Status: **approved, decisions recorded 2026-12-20** (see §14). It answers step 1 ("Architecture Proposal First") of [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Starting point

### 1.1 What exists and is worth keeping

| Asset | Where | Keep because |
| --- | --- | --- |
| Strict Pydantic base (`Record`, `extra="forbid"`, `strict=True`), `Evidence.verify`, `None` for missing values | `gene_research/models.py` | Already meets the "no invented values" rule |
| Shared HTTP gateway with per-host spacing, bounded retries, `Retry-After` | `Sources.get` in `gene_research/sources.py` | Becomes the single rate-limited and cached gateway |
| PubMed, Europe PMC (search, citations, OA XML) and ClinicalTrials.gov v2 connectors | `gene_research/sources.py` | Working parsers with tests |
| PostgreSQL + pgvector, identifier reconciliation, snapshot dedup on content hash, advisory write lock | `gene_research/database.py`, `migrations/001` | A sound base for the knowledge base (KB) |
| Excerpt-grounded extraction: the LLM returns locator + quote per field, and local code verifies and builds the record | `gene_research/extraction.py`, `gene_research/passages.py` | The right pattern for Module B: the model selects text, code decides |
| Per-source failure reporting (`unavailable_sources`) | `gene_research/api.py` | The same contract extends to coverage gaps in runs and digests |

### 1.2 Why the previous proposal is not satisfying

[ARCHITECTURE_old.md](ARCHITECTURE_old.md) described the right components but not the parts the new spec cares about. The code it produced shows the gaps:

1. **Module A is not a deep agent.** "Search, traverse, follow leads" is a single pipeline. There is no revisable plan, no sub-agents with bounded contexts, no on-disk workspace, no saturation metric and no cost budget.
2. **Source data and extracted data share one model.** `Study` holds both connector metadata and LLM-extracted fields, so you cannot tell which fields were retrieved and which were extracted. `study_extraction.result` is an opaque `jsonb` blob, so comparison matrices cannot query it.
3. **Nothing can be replayed.** `source_snapshot.payload` stores the normalized `Study`, not the raw API response, and there is no HTTP cache. A parser fix cannot be re-applied to history, and tests and evals cannot replay real runs.
4. **Extraction versioning and quality control are thin.** There is a prompt version, but no schema version, no source-text hash, no bounded repair pass, no quarantine and no stored verification status per quote. Verification accepts exact matches only.
5. **The evidence classes required by AGENTS.md have no fields.** There are no enums for human, animal or cell evidence, for peer-reviewed, preprint or registry records, or for pediatric versus adult populations, so these cannot be kept apart in data.
6. **The citation graph cannot hold a frontier.** `citation` requires both endpoints to be saved studies, so unresolved references (the frontier) have nowhere to go. OpenAlex is not used.
7. **Module C, observability and evaluation are missing.** There are no watermarks, trial diffs, materiality rules, traces, token or cost accounting, or eval harness.
8. **Small inconsistencies.** `source_snapshot.external_id` stores the URL. The default model in `extraction.py` (`openai/gpt-4.1-mini`) differs from the one the README names.

The old document also planned UI first. The new spec plans CLI first. The Vue app stays as a read-only viewer and is not on the critical path.

## 2. Guiding decisions

1. **One deterministic core, two orchestrators.** Connectors, archive, identity, passages, extraction, verification, KB queries and diffing are plain Python. Module A (the agent) and Module C (the DAG) both call this core and never reimplement it. Agent tools are thin wrappers over it.
2. **PostgreSQL holds the evidence. The run folder holds the agent's working memory.** Every ledger line in `runs/<id>/` points to a verified quote stored in PostgreSQL (`field_evidence.id` or `evidence_passage.id`). This satisfies the spec's per-run workspace and the AGENTS.md rule that evidence belongs in PostgreSQL. *(Decision D1.)*
3. **The model selects, code decides.** LLMs choose excerpts, plan and synthesize. Code verifies quotes, renders the reference list, computes saturation, enforces budgets and checks that every claim is cited.
4. **Everything is replayable.** Raw responses are archived and content-addressed. Each LLM call is recorded with its request hash. Tests and CI evals run from the archive with no network access.
5. **Few new dependencies.** Use the standard library (`argparse`, `tomllib`, `sqlite3`, `gzip`, `hashlib`) wherever it is enough. New pins are limited to `deepagents`/`langgraph`, a LangChain chat-model adapter, and an embedding backend (decision D3).

## 3. Package layout

The layout evolves from the current tree. Existing modules keep their names until a dedicated refactor commit moves them.

```
gene_research/
  models.py            Record schemas: existing + SourceRecord / StudyExtraction split, enums
  http.py              HttpGateway (from Sources.get): per-source policy, archive/cache, trace hook
  archive.py           Content-addressed raw-response store + cache modes (live/record/replay)
  sources/             One module per connector: fetch_*() via gateway, parse_*(raw) pure
    pubmed.py  europepmc.py  openalex.py  trials.py  ctis.py  biorxiv.py  rsrt.py  irsf.py
  identity.py          Canonical identifiers + reconciliation (from database.study_identifiers)
  passages.py          Existing: abstract / OA XML / registry -> Passage (+ text hash, offsets)
  verify.py            Quote verifier: exact, then normalized; returns verification status
  extraction.py        Module B extractor (existing, + repair pass, schema version, quarantine)
  database.py          Connection, migrations, writes (existing; grows by table group)
  kb.py                Read side: hybrid search, comparison matrix, landscape
  telemetry.py         Tracer (JSONL spans), token/cost accounting, BudgetGuard counters
  pipeline/            Module B jobs: ingest.py, extract_jobs.py, embed.py
  watch/               Module C: dag.py, watermarks.py, trial_diff.py, materiality.py, digest.py
  agents/              Module A (own AGENTS.md, per gene_research/AGENTS.md)
    orchestrator.py  subagents.py  tools.py  workspace.py  plan.py  saturation.py  budget.py  report.py
  api.py               FastAPI read endpoints (existing)
  cli.py / __main__.py `python -m gene_research <command>`
eval/
  scenarios/*.toml     Benchmark questions + property checks (no expected "answers")
  fixtures/            Synthetic archived responses and recorded LLM responses
  harness.py           Runs a scenario and scores it
migrations/003_... onward
runs/  weekly_reports/  data/raw/      git-ignored outputs
```

## 4. Storage layer

PostgreSQL with pgvector stays. The raw archive lives on disk and is indexed in PostgreSQL. New tables come in new migrations (003+). Committed migrations are never edited.

### 4.1 Tables by concern

| Concern | Tables | Notes |
| --- | --- | --- |
| Raw archive | `raw_response(id, source, request_key, url, status, fetched_at, body_sha256, body_path, bytes)` | Bodies stored gzipped in `data/raw/ab/abcdef….gz`. `request_key` = sha256 of method + URL + sorted params with secrets stripped. This is both the HTTP cache and the replay source. *(D4: disk or `bytea`.)* |
| Identity | `study`, `study_identifier` (existing); schemes extended to `pmid, pmcid, doi, nct, euct, biorxiv_doi, openalex` | bioRxiv versions are kept as `doi` + `version` on the snapshot, not as separate studies |
| Source records | `source_snapshot` (+ `raw_response_id`, `external_id` corrected to the native ID, `kind`: `publication / preprint / registry / org_update`) | The normalized payload is derived from the raw response and can be re-derived after a parser fix |
| Text | `evidence_passage` (+ `text_sha256`, `section`, `char_start/char_end`), `passage_embedding` (+ HNSW index) | One passage per abstract, OA section, table or registry field. Embeddings: `google/gemini-embedding-001` through OpenRouter (D3). Its default output is 3072 dimensions, above pgvector's 2000-dimension HNSW limit for `vector`, OpenRouter forwards a `dimensions` parameter (checked 2026-12-23), so vectors are stored at 1536 dimensions with a partial HNSW expression index on `vector(1536)` (migration 007). |
| Citation graph | `citation_edge(citing_scheme, citing_id, cited_scheme, cited_id, cited_study_id NULL, source, observed_at)` | Unresolved targets are allowed, so the frontier can be stored. The old `citation` table stays and its rows are migrated. |
| Module B | `extraction_run`, `study_extraction` (typed columns), `extracted_intervention`, `extracted_mechanism`, `extracted_finding`, `field_evidence`, `extraction_quarantine` | See §6 |
| Module C | `source_watermark`, `watch_run`, `watch_step`, `trial_version`, `trial_change`, `materiality_event` | See §7 |
| Module A | `research_run`, `run_evidence` (ledger rows mirrored from disk), `run_claim` | See §5 |
| IRSF NHS | Separate schema `nhs`, created only by the import command | Never exposed to agent tools or LLM calls unless explicitly authorized |

### 4.2 Model split (API-visible change)

- `SourceRecord` holds what a connector returned: identifiers, title, abstract, registry phase and status, dates and publication types. It is retrieved, not interpreted.
- `StudyExtraction` holds what Module B extracted: population, intervention, mechanism, findings, limitations and adult relevance. Each field carries `FieldEvidence` (quote, locator, passage ID, `verification: exact | normalized`, `basis: quoted | structured_registry_field`).
- Closed enums are filled only from a grounded quote or a structured source field, otherwise `None`:
  - `study_design`: trial, observational, case report, preclinical in vivo, preclinical in vitro, review, systematic review, meta-analysis
  - `evidence_basis`: human, animal, cell, computational, mixed
  - `publication_status`: peer reviewed, preprint, registry, organization update
  - `age_group`: pediatric, adult, mixed
  - `modality`: small molecule, gene therapy, MECP2 reactivation, RNA editing, ASO, behavioral, assistive device, other
- **"Not reported" semantics.** `None` plus `examined_sections` on the extraction, for example `["abstract"]`. A field missing from an abstract-only read is "not found in abstract", not "not reported by the study". The UI and reports must say which.

Per AGENTS.md, the frontend fields that read `Study` are updated in the same change.

## 5. Source clients (`http.py`, `archive.py`, `sources/`)

### 5.1 Gateway

`HttpGateway.get/post(source, url, params)` evolves from `Sources.get` and keeps its retry contract.

- **Per-source policy:** requests per second, concurrency 1, timeout, max retries and `Retry-After` cap. NCBI: 3/s, or 10/s with `NCBI_API_KEY`. OpenAlex: 10 requests/s and a small daily budget without a key; an optional free `OPENALEX_API_KEY` raises the budget and is required for cursor paging past the first page (its current docs no longer describe the `mailto` polite pool). Org sites: ≤1 request every 5 s and `robots.txt` honored.
- **Cache modes:** `live` (fetch and archive), `read-through` (serve from the archive within a TTL; the development default), and `replay` (archive only, a miss is an error; used by tests and evals). Watermarked watch polls always run `live`.
- **Trace:** every call emits a span with source, status, latency, bytes and `cache_hit`, and increments the API-call budget counter.
- **Errors:** the typed exceptions list in `gene_research/AGENTS.md` stays. A failed source becomes a coverage gap, never an empty result.

### 5.2 Connectors

Each connector is a fetch function plus a pure `parse(raw) -> list[SourceRecord]`, so fixture tests do not need the gateway.

| Source | Discovery | Incremental key | Notes |
| --- | --- | --- | --- |
| PubMed | ESearch (with history server for large sets) + batched EFetch | `datetype=edat` date window | Publication types feed `study_design` as a structured basis |
| Europe PMC | `search` with `cursorMark`; `references`, `citations`, `fullTextXML` | `FIRST_IDATE` window | Main OA full-text source; covers some preprints |
| OpenAlex | `referenced_works`, `cites:` filter, cursor paging | — | Primary citation-graph source; Semantic Scholar optional *(D5)* |
| ClinicalTrials.gov v2 | `query.cond` / `query.term`, `pageToken` | `LastUpdatePostDate` range | Full-record snapshot of every tracked NCT for diffing |
| CTIS | JSON API behind the public portal: POST `ctis-public-api/search` by medical condition, GET `retrieve/<EU CT number>` for the full record | `decisionDate` / record diff | Undocumented API: a shape change is a source failure *(D6)* |
| bioRxiv / medRxiv | `details/{server}/{from}/{to}/{cursor}` filtered by category and Rett terms | posted-date window | Versions kept; published-DOI link reconciles preprint and paper |
| RSRT | Sitemap as change feed (`lastmod`) for news, press releases and the cures roadmap; article HTML reduced to text | sitemap `lastmod` + content hash | Scraping approved *(D7)*; ≤1 request / 5 s |
| IRSF | WordPress REST API: posts (with text), research projects and trial listings (title, dates, categories only) | `modified_after` + content hash | Stored as `org_update`, never as evidence *(D7)* |
| IRSF Natural History Study | `gene_research import irsf-nhs <file>`: local import only | file hash | Separate schema, access-controlled, no LLM, no external calls |

## 6. Module B: deterministic extraction pipeline

```
ingest(ids|query) -> archive raw -> parse SourceRecord -> reconcile identity
  -> passages (+sha256) -> [skip if (text_sha256, schema_v, prompt_v, model) exists]
  -> LLM excerpt selection (strict JSON schema)
  -> validate (Pydantic strict) --fail--> repair pass with validation errors (max 2) --fail--> quarantine
  -> verify every quote (exact | normalized | failed) --any required field failed--> drop field / quarantine
  -> build StudyExtraction (code, not model) -> upsert typed tables -> embed passages + verified quotes
```

- **Versioning.** `SCHEMA_VERSION` (bumped when `StudyExtraction` changes) and `PROMPT_VERSION` are stored on `extraction_run` together with model ID, `source_text_sha256`, timestamps, token counts, cost, attempts and status. `gene_research extract --reextract --schema-version N` re-runs stale extractions. Old rows are kept, and "current" means the latest accepted run for each snapshot.
- **Quote verifier (`verify.py`).** Exact substring first. Then a normalized match: NFKC, collapsed whitespace, unified quotes, dashes and ligatures, and hyphenation removed at line breaks. The status is stored, and normalized matches map back to original offsets. `Evidence.verify` delegates to it.
- **Field confidence** is deterministic, never self-reported by the LLM: `verified_exact` > `verified_normalized` > `structured_field` > absent.
- **Quarantine.** The raw LLM output, validation errors and reason are stored. `gene_research kb quarantine list|retry` exposes them. Nothing quarantined is visible to KB queries or agents.
- **Hybrid query (`kb.py`).** SQL filters on the typed columns and enums, combined with `tsvector` and pgvector rankings fused by reciprocal rank fusion. Results always carry evidence class labels.
- **Comparison matrix.** Rows and columns come from any two enums or endpoint domains, for example modality × endpoint domain for adults. Each cell lists study counts by evidence basis and links to the studies. **Landscape** groups targets and interventions by maturity: cell → animal → phase 1/2/3 → approved.

## 7. Module C: weekly watch

There is no workflow engine. The DAG is a fixed list of idempotent step functions. Each step is recorded in `watch_step`, so a rerun of the same ISO week resumes where it stopped. It is scheduled by Windows Task Scheduler or cron through `python -m gene_research watch run`.

1. Load watermarks. Each source polls `[watermark − overlap, now]`. The overlap (default 14 days) catches late indexing.
2. Poll sources live → archive → dedupe against the KB by identifier and content hash.
3. Refresh every tracked trial (all Rett NCT/EU-CT records in the KB plus new ones) → `trial_version` → **trial diff**.
4. Route new publications and preprints through Module B, within a weekly extraction budget. Overflow is listed in the digest, not dropped silently.
5. Contradiction candidates: new findings that share (intervention or mechanism, endpoint domain, evidence basis) with existing records but differ in direction or significance. Detection is deterministic. The LLM's explanation, if any, is labeled as interpretation.
6. Evaluate materiality rules → `materiality_event`.
7. Escalate if any event fired and the escalation budget remains: a bounded Module A mini-run seeded from an event template (§8.6).
8. Render `weekly_reports/YYYY-WW.md`: new evidence by class, trial changes, what it reinforces, challenges or extends, escalation sections, and a **coverage** section listing each source, its window, result count and failures. An empty week still reports what was searched.
9. Advance watermarks **only** for sources that succeeded.

**Trial diff engine.** A CT.gov v2 record is normalized into a tracked field set: overall status, `whyStopped`, phases, enrollment count and type, start, primary completion and completion dates with their types, results first posted, primary and secondary outcomes, arms and interventions, minimum and maximum age, and site count. The diff emits typed changes (`status_change`, `phase_change`, `enrollment_change`, `date_shift(days)`, `results_posted`, `outcome_added/removed/modified`, `eligibility_change`). Each change cites the registry field locator and both snapshot IDs, so it is verifiable evidence in its own right.

**Materiality rules** are declarative in `config/materiality.toml` (`tomllib`, no new dependency). Each rule has an ID, a match on change type or extraction enums, an escalation question template and a budget. The initial set follows the spec: results posted; a phase 2/3 status transition; first-in-human (a phase 1 trial for a new intervention not already in the KB); a substantial MECP2 gene therapy, reactivation or RNA editing outcome (modality enum + a primary endpoint finding); and a contradiction candidate.

## 8. Module A: deep research agent

Built on LangChain Deep Agents (`deepagents` on LangGraph). Per `gene_research/AGENTS.md`, current signatures are checked against the official docs before coding. The design uses only its core primitives: a planning tool, a pluggable filesystem backend, a `task` tool for sub-agents, and a LangGraph checkpointer.

### 8.1 Run workspace `runs/<run_id>/`

| File | Writer | Content |
| --- | --- | --- |
| `run.json` | code | Question, budgets, model per role, prompt, schema and code versions, start time |
| `plan.json` / `plan.md` | `plan_revise` tool (validated); `.md` rendered | Sub-questions (status, confidence, hypotheses, strategies, gaps, supporting entries, adversarial checks) and an append-only `revisions[]` with reasons |
| `evidence_ledger.jsonl` | `record_evidence` tool only | One verified entry per line: entry ID, identifier, URL, locator, quote, `field_evidence_id`/`passage_id`, evidence class, sub-question IDs, recorded by |
| `citation_graph.json` | graph tools (code) | Nodes, edges, and a frontier with deterministic relevance scores and hop depth |
| `searches.jsonl` | gateway hook | Every query: source, terms, date, result count, failures. Supports "absence of evidence" statements. |
| `contradictions.md` + `contradictions.json` | critic via tool | Conflicting entry pairs, replication status, unresolved debates |
| `notes/<subagent>-<n>.md` | sub-agents | Compact syntheses that cite entry IDs only |
| `report.md` | orchestrator, then `report_check` | Final briefing (§8.5) |
| `ingest_candidates.json` | code | High-value IDs proposed for Module B |
| `trace.jsonl`, `budget.json`, `checkpoint.sqlite` | telemetry, budget guard, LangGraph | Observability and resume |

Writes are atomic (temp file + rename) and the ledger is append-only. `gene_research research resume <run_id>` reloads the checkpoint and files.

### 8.2 Orchestrator loop (waves)

The orchestrator reasons freely, but its tools impose a wave rhythm:

1. **Plan:** decompose the question → `plan_revise` (v1).
2. **Dispatch:** `task` → one or more sub-agents with a brief that names sub-question IDs.
3. **Integrate:** read the sub-agent reports, which are compact and contain entry IDs, not text.
4. **`end_wave`** (code) returns saturation metrics, coverage status and budget state. The orchestrator must call `plan_revise` with a reason (add, reprioritize or prune) before the next dispatch.
5. Repeat until a stop condition (§8.4), then **synthesize**.

The orchestrator's context holds only the plan, reports and metrics. It never sees raw full text.

### 8.3 Sub-agent contracts

Each sub-agent has its own context, a narrow tool set, and must finish by calling `submit_report` with a strict `Record`. A malformed report is rejected and counts against the budget.

| Sub-agent | Tools (wrappers over the core) | Returns |
| --- | --- | --- |
| **Citation Graph Explorer** | `search_literature`, `expand_citations(ids, direction, depth)` (deterministic BFS via OpenAlex / Europe PMC), `score_frontier`, `resolve_ids` | `ExplorationReport`: nodes and edges added, seminal candidates (ID + reason), top frontier items, novelty counts |
| **Deep Reader & Evidence Extractor** | `get_passages(id)`, `fetch_full_text`, `extract_study` (= Module B pipeline), `record_evidence(passage_id, quote, …)` | `ReadingReport`: ledger entry IDs, ≤N key findings each tied to an entry, limitations, sections examined |
| **Contradiction & Replication Critic** | `search_literature` with null, negative and replication templates, `expand_citations(forward)`, `ledger_read`, `record_contradiction` | `CritiqueReport` per sub-question: checks with verdict `contradicted / failed_replication / replicated / no_replication_found / methodological_concern / translational_gap`, plus the searches run |
| **Cross-Disease Analogist** (on demand) | Same as reader + explorer, scoped to configured disorders (Angelman, Fragile X, CDKL5, SYNGAP1, …) | `AnalogyReport`: disorder, mechanism, modality, entry IDs, transfer rationale **labeled as interpretation**, translational gaps |

Because the reader reuses Module B, every paper an agent reads also enriches the KB with versioned, verified records.

### 8.4 Convergence, saturation and budgets

**Saturation (computed per wave from the ledger and graph):**
- `novel_paper_ratio`: relevant papers first seen this wave ÷ papers touched this wave.
- `novel_claim_ratio`: new claim keys ÷ ledger entries added. A claim key is the normalized (intervention or mechanism, endpoint domain, evidence basis, direction) tuple from the extraction, so it is deterministic.
- Saturated when both ratios stay below the threshold (default 0.10) for `k` consecutive waves (default 2).

**Coverage.** Every active sub-question has ≥1 supporting entry **and** ≥1 critic check, or is explicitly marked `evidence_gap` with the searches that found nothing.

**Stop** when saturated and covered, or when any hard budget is hit.

**Budgets (`BudgetGuard`, shared counters, configured in `run.json`):**

| Budget | Counted at | Default (to tune) |
| --- | --- | --- |
| Wall clock | guard | 45 min |
| Tokens and cost | LangChain callback + provider usage, priced per role (§9) | $5 per run (D2) |
| External API calls | HttpGateway | 600 |
| Citation hop depth | `expand_citations` | 3 |
| Sub-agent spawns | `task` wrapper | 24 |

At 80 % of any budget, tool results carry a warning. At 100 %, expansion tools return a `BudgetExhausted` error, unexplored frontier items are written to the report, and the orchestrator must synthesize. At 110 %, code stops the graph and produces a **deterministic fallback report** from the ledger. `stop_reason` is always recorded.

### 8.5 Synthesis with guaranteed provenance

- The orchestrator writes `report.md` and cites ledger entries as `[E12]`. It never writes references itself.
- `report_check` (code) runs before the report is accepted:
  - Every `[E#]` must resolve to a verified ledger entry.
  - Every paragraph in an evidence section must carry at least one citation.
  - The reference list is **rendered from the ledger**, with PMID, DOI or trial ID, URL and quote.
  - Unknown markers or uncited paragraphs fail the check and are sent back once for repair. Anything still failing is removed and listed.
- Report sections keep the integrity rules: **Evidence** (by evidence basis and publication status), **Contradictions and replication**, **Interpretation and hypotheses** (labeled), **Adult relevance and extrapolation limits**, **Gaps and unexplored frontier**, and **What was searched** (from `searches.jsonl`).

### 8.6 Escalation mode (called by Module C)

This is the same agent with a preset: an event-specific question template, a pre-seeded plan, a small budget (default: 10 min, $0.50, depth 1, 4 spawns) and no analogist. Its report is appended to the weekly digest as a section.

## 9. LLM access

- Keep OpenRouter, as today. Use one LangChain chat-model adapter configured with the OpenRouter base URL for the agents, and the existing raw `httpx` call for Module B, which is simpler and already tested.
- Assign a model per role in `.env` (D2). Defaults:

  | Role | Setting | Model | Price per M tokens (input / output) |
  | --- | --- | --- | --- |
  | Orchestrator, critic | `GENE_RESEARCH_MODEL_ORCHESTRATOR` | `openai/gpt-6.2-sol` | $2 / $10 |
  | Reader, explorer, analogist | `GENE_RESEARCH_MODEL_SUBAGENT` | `openai/gpt-6-luna` | $0.10 / $0.50 |
  | Module B extraction | `GENE_RESEARCH_MODEL_EXTRACTION` (replaces `OPENROUTER_MODEL`, kept as fallback) | `openai/gpt-6-luna` | $0.10 / $0.50 |
  | Embeddings | `GENE_RESEARCH_MODEL_EMBEDDING` | `google/gemini-embedding-001` | from provider usage |

  Cost is taken from OpenRouter's reported usage cost when present, otherwise computed from a price table in `config/models.toml`, so prices can change without code changes. The $5 ceiling applies per research run. For scale: the orchestrator alone reaches it at about 1.5 M input + 200 k output tokens, so keep the orchestrator's context lean as §8.2 requires.
- The extraction default now comes from `GENE_RESEARCH_MODEL_EXTRACTION` (fallback `OPENROUTER_MODEL`, then `openai/gpt-6-luna`); the old `openai/gpt-4.1-mini` default is gone.
- Embeddings send only public source text. IRSF Natural History Study data is never embedded.
- Record every call (request hash → response) through the same archive. `replay` mode makes agent tests deterministic.
- Fetched text is passed only inside data fields, never as instructions. All system prompts keep the "untrusted data" clause.

## 10. Observability and cost

- `telemetry.Tracer` writes JSONL spans: run ID, span and parent ID, kind (`agent_step`, `subagent`, `tool`, `http`, `llm`, `pipeline_step`), name, start and end, status, latency, tokens in and out, cost, cache hit, error.
- Output goes to `runs/<id>/trace.jsonl` (Module A), `watch_runs/<week>/trace.jsonl` (Module C) and `extraction_run` rows (Module B).
- Field names follow OpenTelemetry GenAI conventions, so a later OTLP exporter (Langfuse, Phoenix) is a small adapter, not a rewrite. No exporter dependency now.
- `gene_research trace summarize <run>` prints the step tree, cost by role, API calls and cache hit rate by source, and the stop reason.

## 11. Evaluation harness (`eval/`)

- One TOML file per benchmark question: the question, the budget, and **property checks** rather than expected answers.
- **Scored metrics:**
  - Citation traceability: cited claims resolved ÷ claims.
  - Quote match rate: verified ÷ quotes, split into exact and normalized.
  - Contradiction surfacing: seeded synthetic conflicts must appear in `contradictions.json`.
  - Schema completeness: share of extraction fields filled versus explicit `None`.
  - **Fabrication rate:** filled fields without grounding. Must be 0.
  - Tokens and cost, stop reason.
- **Two modes:**
  - `replay`: synthetic fixtures with obviously fake IDs, runs in CI.
  - `live`: real sources and models. Scorecards go to the git-ignored `eval/results/`.
- **First scenario:** benchmark 4 (adult communication), which the current tests already model. The other four are added once Module A works end to end.
- No LLM-as-judge for pass or fail. An optional judge score is reported separately.

## 12. CLI entry points (`python -m gene_research …`, argparse)

| Command | Purpose |
| --- | --- |
| `migrate` | Apply migrations (existing `gene_research.migrate` kept as an alias) |
| `ingest --query Q --source … \| --id PMID:… \| --from-run RUN` | Module B ingestion |
| `extract --snapshot N \| --pending \| --reextract --schema-version N` | Module B extraction (existing `gene_research.extract` kept as an alias) |
| `kb query --text … --modality … --age-group adult --basis human` | Hybrid search |
| `kb compare --rows modality --cols endpoint_domain [--filters]` | Comparison matrix (Markdown / CSV) |
| `kb landscape`, `kb quarantine list\|retry` | Landscape map; quarantine review |
| `research "<question>" [--budget-file f] [--max-cost 5]`, `research resume RUN`, `research status` | Module A |
| `watch run [--week 2026-W51] [--dry-run] [--no-escalation]`, `watch status` | Module C |
| `eval run --scenario adult-communication [--replay\|--live]` | Evaluation |
| `trace summarize RUN` | Observability |
| `import irsf-nhs FILE` | Local authorized import, separate schema |

The FastAPI app later gains read-only endpoints (runs, digests, KB matrix) for the Vue viewer. Long-running work stays in CLI processes, not HTTP requests.

## 13. Implementation increments

Each increment ends with passing tests and `ruff check`. Refactors that only move code go in their own commits.

1. **Core:**
   - Split `HttpGateway` and `archive.py` out of `Sources.get`; split the connectors into `sources/` (move-only commit).
   - Add the raw archive and cache modes, the per-source policy and the tracer.
   - Migrations 003–005: archive, identity schemes, `citation_edge`, snapshot fixes.
   - Add the OpenAlex, bioRxiv and ClinicalTrials.gov full-record connectors. CTIS, RSRT and IRSF were added once D6 and D7 were settled.
   - Tests: parsing fixtures, failures that become coverage gaps, missing fields that stay `None`, and replay determinism.
2. **Module B:**
   - `SourceRecord` / `StudyExtraction` split, with the frontend updated.
   - Typed extraction tables, `verify.py`, repair pass, quarantine, versioning and re-extraction.
   - Embeddings (after D3), `kb query`, `kb compare`.
3. **Module A** (built in increment 3; differences from §8 are listed in `gene_research/agents/AGENTS.md` under Limits: agent LLM calls are not archived, resume uses the run files rather than a checkpointer, and the agent does not run Module B extraction itself):
   - Workspace, plan tools, ledger, graph tools, the four sub-agents, `end_wave`, saturation, `BudgetGuard`, `report_check`.
   - `gene_research/agents/AGENTS.md`.
   - The adult-communication eval in replay, then one live run.
4. **Module C** (built in increment 4; differences from §7: the CTIS records are re-polled and deduplicated but not diffed, contradiction candidates compare intervention, endpoint domain and evidence basis but not mechanisms, and `--dry-run` still saves retrieved records; see `gene_research/AGENTS.md`, "Weekly watch"):
   - Watermarks, trial diff, materiality rules, digest and escalation hook.
   - Task Scheduler instructions in the README.
   - Two-week replay test: the baseline week, then a week with a synthetic trial status change that fires escalation.

## 14. Decisions (recorded 2026-12-20)

| # | Decision | Outcome |
| --- | --- | --- |
| D1 | Source of truth for evidence | PostgreSQL. The run ledger references DB IDs (§2.2). |
| D2 | Models per role | `openai/gpt-6.2-sol` ($2 / $10 per M tokens) for orchestrator and critic; `openai/gpt-6-luna` ($0.10 / $0.50) for reader, explorer and extraction. Cost ceiling $5 per research run (§9). |
| D3 | Embedding backend | OpenRouter embedding API with `google/gemini-embedding-001` at 1536 dimensions (confirmed in increment 2, §4.1). |
| D4 | Raw archive location | Gzipped files on disk (`data/raw/`) indexed in PostgreSQL. |
| D5 | Citation graph sources | OpenAlex + Europe PMC. Semantic Scholar only if coverage gaps appear. |
| D6 | CTIS access | Checked in increment 1: the portal's JSON API serves search and full records, so no manual export is needed. It is undocumented and may change. |
| D7 | RSRT and IRSF scraping | Approved. Connectors still honor `robots.txt`, a ≤1 request / 5 s rate and content-hash change detection (§5). |
| D8 | `Study` split | Accepted: `SourceRecord` / `StudyExtraction` in increment 2, with matching frontend updates. |
| D9 | Default budgets | §8.4 defaults, tuned later from eval traces. Escalation runs keep their smaller preset (§8.6). |

## 15. Risks and limits

- **Saturation is a proxy.** It measures diminishing novelty in what the explorer could reach, not completeness of the literature. Reports must state this and list the unexplored frontier.
- **Normalized quote matching can accept a quote that differs from the source.** The normalization rules are fixed and tested, and the status is shown so a reader can tell exact from normalized matches.
- **Contradiction detection compares structured fields,** so it misses conflicts that the extraction did not capture. The critic agent's searches cover part of this gap.
- **Full text is open access only.** Many paywalled papers are read from the abstract alone. `examined_sections` makes this visible and must not be read as "not reported".
- **The deepagents API changes quickly.** It is pinned with a bounded range and wrapped in `gene_research/agents/` so its surface stays small.
