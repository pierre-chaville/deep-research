# Backend (`gene_research/`)

Python 3.13, FastAPI, Pydantic v2, httpx, and psycopg 3 against PostgreSQL with pgvector. There is no ORM and no migration framework. The frontend calls the API through the Vite proxy.

## Module boundaries

| Module | Owns | Must not |
| --- | --- | --- |
| `models.py` | Pydantic schemas (`Record`, `SourceRecord`, `StudyExtraction`, `Population`, `Finding`, `Evidence`, `FieldEvidence`) and the closed vocabularies | Do I/O |
| `verify.py` | Quote verification (exact, then normalized) with offsets into the original text | Do I/O |
| `llm.py` | `OpenRouter`: structured chat completions and embeddings through `HttpGateway`; usage and cost | Parse source payloads or touch the database |
| `extraction.py` | Module B: draft schema, prompt, repair loop, `ground` (code builds `StudyExtraction` from verified quotes) | Do HTTP itself or touch the database |
| `pipeline.py` | Module B jobs: gather passages, skip unchanged input, extract, store the run | Contain SQL or parsing |
| `http.py` | `HttpGateway`: the only outbound HTTP path for sources (spacing, retries) | Parse payloads or touch the database |
| `sources/` | One module per connector (`pubmed.py`, `europepmc.py`, `trials.py`, `openalex.py`, `biorxiv.py`, `ctis.py`, `rsrt.py`, `irsf.py`; `html_text.py` turns untrusted HTML into text): a fetch function using the gateway plus a pure `parse_*` function. `Sources` in `__init__.py` is the facade callers use | Touch the database or FastAPI |
| `diseases.py` | `DiseaseProfile`: loads and validates `config/diseases/<id>.toml` (names, genes, relevance terms, related disorders, watch queries, organization sources); `run_disease` for a run's profile | Contain facts about a disease |
| `database.py` | Connection settings, migrations, writes (`save_studies`), identifier reconciliation | Call external APIs |
| `api.py` | HTTP routes, request validation, mapping failures to HTTP responses. `/api/runs` reads research runs through `agents/browse.py`; run IDs are validated by pattern before any file is read. `/api/kb/*` serves the knowledge base through `kb.py` (and trial history and watch weeks through `watch/store.py`); without a database it answers 503. `/api/watch/*` serves the watch weeks and events through `watch/browse.py`. `/api/eval` serves scenarios and saved scores through `evaluation.py`. `/api/launch/*` starts and stops jobs through `jobs.py`, behind `local_request` (this computer, `X-Gene-Research-Request` header) and `GENE_RESEARCH_WEB_LAUNCH` | Contain parsing or SQL |
| `migrate.py` | CLI wrapper around `database.migrate` | |
| `extract.py` | `gene_research.extract` operator command over `pipeline.py` (also `python -m gene_research extract`) | Contain extraction logic |
| `embeddings.py` | Module B job: embed stored passages (`evidence_passage` only) | Embed anything but public source text |
| `kb.py` | Read side: hybrid search (SQL filters + full-text + vector, fused by reciprocal rank) and comparison matrices over `current_extraction`, plus the scope counts (`stats`) and the study page (`study_page`) the web app reads | Write to the database |
| `cli.py`, `__main__.py` | `python -m gene_research migrate / ingest / extract / embed / kb query / kb compare / research / eval` | Contain business logic |
| `agents/` | Module A research agent; see [agents/AGENTS.md](agents/AGENTS.md) | Reimplement HTTP, parsing or SQL |
| `evaluation.py` | Deterministic scoring of research runs against `eval/scenarios/*.toml`; each score records its thresholds and the failing entries and markers. Also reads scenarios and saved scores for the web app | Use an LLM to decide pass or fail |
| `watch/runner.py` | Module C: the weekly watch steps, their resume logic and budgets | Contain SQL, parsing or model calls (extraction and escalation are injected callables) |
| `watch/trial_diff.py`, `watch/rules.py`, `watch/digest.py` | Trial normalization and typed diff; materiality rules and the finding comparison; digest rendering | Do I/O |
| `watch/store.py` | SQL for watch steps, watermarks, `trial_version`, `trial_change`, `materiality_event` | Call external APIs |
| `jobs.py` | Background jobs started from the web app: spending ceilings, the `python -m gene_research` launcher, the job this API started (only it can be stopped) | Run agent or watch code in the API process |
| `watch/browse.py` | Read side for the web app: week summaries and detail from the stored step results; reads the digest by week name from `weekly_reports/` | Write, or call a source |

Keep this split when adding features. A new external source is a new module in `sources/`, exposed through a `Sources` method. Keep HTTP handling out of the connectors. If an application or service layer becomes necessary, for example for the research orchestrator or the watch job, add it as a separate module rather than growing `api.py`.

## Models

- Every model subclasses `Record` (`extra="forbid"`, `strict=True`). Do not relax either setting; send ambiguous input through an explicit conversion instead.
- Optional fields default to `None`. Never use placeholder strings or invented defaults.
- `SourceRecord` holds only what a connector retrieved (identifiers, title, abstract, registry type, phase and structured population fields). Extracted data lives in `StudyExtraction`. Load stored snapshot payloads with `SourceRecord.from_payload`, which accepts payloads saved before the split.
- `StudyExtraction` vocabularies (`StudyDesign`, `EvidenceBasis`, `PublicationStatus`, `AgeGroup`, `Modality`, `EndpointDomain`) are closed `Literal`s. A value is set only from a verified quote or a structured source field. `FieldEvidence.basis` keeps retrieval and interpretation apart: `quoted` (the value is the source text), `classified` (a model label for a verified quote), `structured` (a source field). `publication_status` is derived from the source alone; PubMed indexing does not prove peer review, so it says `journal_article`.
- Empty extraction fields mean "not found in `examined_sections`", never "not reported by the study". Say so in UI and reports.
- `SourceRecord` requires at least one of `pmid`, `doi` or `trial_id`. Connectors skip records that have none, as `europe_pmc` does, rather than inventing one.
- `Evidence.identifier` follows the `PMID:`, `DOI:`, `NCT########` or `EU-CT:` pattern. `Evidence.verify(source_text)` (which calls `verify.verify_quote`) must pass before a quote is treated as evidence. Store the matched slice of the source text, not the model's rendering of it.
- `SourceRecord.source` is a closed `Literal`. Adding a source means extending it.

## External sources

- Every request goes through `HttpGateway.get` (`Sources.gateway`). It applies the host's `Policy` from `http.POLICIES` (default: at least 0.4 s between requests, 3 attempts on 429/5xx and transport errors, `Retry-After` honored up to 10 s), counts requests sent in `calls`, and emits an `http` span when given a `Tracer`. Do not call `client.get` directly.
- `archive.py` stores every successful response under `GENE_RESEARCH_ARCHIVE_DIR` (default `data/raw/`, git-ignored), keyed by a hash of method, URL and parameters. `GENE_RESEARCH_HTTP_MODE` selects `live`, `read-through`, `replay` or `off`. Replay misses raise `ArchiveMiss`, an `httpx.HTTPError`, so they surface as unavailable sources. Parameters named in `archive.SECRET_PARAMS` (`api_key`, `mailto`, `email`) never reach cache keys, index files or traces; add new credential parameters there.
- Tests that go through `api.search` must point `GENE_RESEARCH_ARCHIVE_DIR` at a temporary directory, as `tests/test_literature.py` does.
- The caller creates and owns the `httpx.Client` (currently `api.py`, with `timeout=12`). Connectors receive it and do not create their own.
- Connectors raise on bad upstream data (`KeyError`, `ValueError`, `ValidationError`, `ElementTree.ParseError`, `httpx.HTTPError`). `api.search` catches exactly these per source and reports the source in `unavailable_sources`. It returns 502 only when every requested source failed. If you add exception types, keep the list specific; never use a bare `except`.
- Validate path parameters before putting them in URLs, as `citations` and `full_text` do.
- RSRT and IRSF pages are `OrgUpdate` records stored in `org_update`: organization communications, kept apart from studies and evidence passages. CTIS uses an undocumented portal API; keep its shape checks strict.
- Credentials reach connectors through `Sources` arguments (`ncbi_api_key`, `openalex_api_key`); callers read them with `setting()`. A key may also change the host policy, as `http.NCBI_WITH_KEY` does.
- Paginating connectors stop at an explicit page cap and raise with a "narrow it" message instead of truncating silently. When a source cannot return everything (OpenAlex cursor paging needs an API key), return the reported total and a `truncated` flag, as `openalex.CitationResult` does.
- Upstream API references are linked in [ARCHITECTURE.md](../ARCHITECTURE.md#source-connectors).

## Persistence

- `database_url()` reads `DATABASE_URL` from the environment first, then from the repository `.env`. Without it, the API runs live searches and saves nothing. Keep that fallback working.
- Use raw SQL with psycopg parameters (`%s` / `%(name)s`) and `psycopg.sql.Identifier` for identifiers. Never build SQL from strings.
- Writes that reconcile study IDs, and migrations, take `pg_advisory_xact_lock(WRITE_LOCK)` inside the transaction. New writers that touch `study` or `study_identifier` must take the same lock.
- Writes are idempotent. Snapshots deduplicate on `(source, external_id, content_hash)`, and identifiers are lowercased in `study_identifiers`. Preserve both properties.
- Identifier schemes in `study_identifier` are `pmid`, `doi`, `nct` and `euct` (`trial_scheme`). Snapshots store the source's native ID in `external_id` (`external_id()`).
- Module B tables (migration 006): `extraction_run` (one row per attempt, `accepted` or `quarantined`, with schema and prompt versions, requested and reported model, input hash, `passage_ids`, tokens, cost and the `StudyExtraction` JSON in `result`), typed copies for queries (`extracted_study`, `extracted_intervention`, `extracted_mechanism`, `extracted_finding`, `field_evidence`) and `extraction_quarantine`. `save_extraction_run` writes all of them in one transaction. The `current_extraction` view is the latest accepted run per study; read through it. The legacy `study_extraction` table (schema version 1) is no longer written.
- `passage_embedding` keeps an untyped `vector` column with `model`, `dimensions` and `input_sha256`. Each embedding model gets a partial HNSW expression index at its dimension (migration 007: `google/gemini-embedding-001`, 1536, cosine). Queries must cast with the same expression (`embedding::vector(1536)`) and filter on `model`, as `kb.query` does. Vectors are passed as pgvector text literals (`vector_literal`); there is no pgvector Python adapter.
- `kb.py` reports scope with its results: counts cover ingested and extracted records only. Keep the "empty is not absence" wording in any new output.
- `evidence_passage` rows are unique on `(snapshot_id, locator, text_sha256)` and carry `url`, `section` and `quantitative`; write them with `_save_passage`.
- Bump `extraction.SCHEMA_VERSION` when `StudyExtraction` or the draft schema changes, and `PROMPT_VERSION` when the prompt changes. `snapshots_to_extract` then lists the stale studies.
- Module C tables (migrations 008 and 010, keyed by disease): `watch_run`, `watch_step` (one row per week and step, with its JSON result), `watch_watermark`, `trial_version` (normalized tracked fields, unique on disease, trial and content hash, `last_observed_at` updated on every observation), `trial_change` (typed change with field locator and both version IDs, keyed to `detected_week`) and `materiality_event`. `save_studies` returns a `SavedRecord` per input (study and snapshot IDs, and whether either is new); `save_org_updates` returns `new`, `changed` or `unchanged` per page.
- `raw_response` indexes the archived bodies (`save_raw_responses`); the bodies stay on disk. `citation_edge` stores edges keyed by `WorkRef.key()`, so cited works need not be saved studies; resolve them by joining `study_identifier`. The legacy `citation` table is unused by new code.
- The API saves every discovered record, including duplicates across sources. Deduplication is for display only (see `test_api_persists_each_source_record_before_display_deduplication`).
- **Migrations** are numbered SQL files in `migrations/`: `NNN_<snake_case_name>.sql`, three digits, the next unused number, applied in numeric order.
  - Never edit, renumber or delete a migration once it is committed. Fix mistakes with a new migration.
  - Keep each file safe to re-run (`IF NOT EXISTS`, `IF EXISTS`), because `gene_research.migrate` can run against a database that already has it.
  - `database.migrate()` applies numbered SQL files in order in one transaction under `WRITE_LOCK`. It re-runs idempotent migrations on each invocation.

## Tests

- Use the `unittest` framework under `tests/`, run with `.venv/Scripts/python -m unittest discover -s tests -v`.
- Never hit live services in tests. Use `httpx.MockTransport` with synthetic payloads and patch `gene_research.api.httpx.Client` and `gene_research.api.database_url`, following `tests/test_literature.py`.
- Database tests run only when `GENE_RESEARCH_TEST_DATABASE_URL` is set. They create and drop a throw-away schema (`tests/test_database.py`). Never point them at a database holding real data.
- For each new connector, cover the parsing contract with a fixture, a failure that lands in `unavailable_sources`, and missing fields that stay `None`.
- Benchmark questions from the project brief (adult communication, mouse-to-trial gaps, and others) make good scenario names. Keep their fixtures synthetic.

## Disease profiles

- Anything specific to one disease belongs in its profile, not in code, prompts or rules. Take a `DiseaseProfile` as an argument; use `DEFAULT_DISEASE` only at entry points (CLI, API).
- `config/materiality.toml` may use `{disease}` and `{genes}`, which `load_rules(disease)` fills in. `config/watch.toml` holds only what every disease shares.
- Never default an evidence `condition` to the run's disease: it names what the source studied.
- `save_studies(url, records, disease)` links every stored study to the disease it was collected for (`study_disease`, migration 009). It records why the study is here, not what it is about, and a study can have several. `kb.query`, `kb.compare`, `kb.stats` and `snapshots_to_extract` take `disease=None` for all diseases.
- The API takes an optional `disease`; the watch and launch routes fall back to `DEFAULT_DISEASE`. `/api/diseases` lists the profiles for the web app's selectors; every file in `config/diseases/` appears there, drafts included.
- Migrations rerun in full: a backfill must only touch rows that no later write could have produced.
- Do not add a profile from memory: check its gene symbols, synonyms and queries against a source, and have a person review it.

## Weekly watch (Module C)

- One run covers one disease and one week. Weeks, steps, watermarks, trial versions and events are keyed by disease (migration 010), and findings and known interventions are compared within the disease only. Trial versions are duplicated for a trial two diseases track: with a shared history, the first watch to see a change would hide it from the other. `trial_change` has no disease column; it follows its versions.
- `store.exclusive_run` lets one watch run at a time (dry runs included), so that `max_cost_all_diseases_usd` in `config/watch.toml` holds. Budgets under `[extraction]` and `[escalation]` are per disease.
- `python -m gene_research watch run [--disease] [--week] [--dry-run] [--no-escalation] [--no-extract]` runs `watch.runner.run_week`: windows, poll, trials, extract, compare, materiality, escalate, digest, watermarks. Each step returns JSON stored in `watch_step`. A rerun of the week skips finished steps and reads their stored results, so a step must not rely on in-memory state from an earlier one. Keep steps idempotent.
- Watermarks advance only for sources whose poll succeeded, and never backwards. Windows are fixed in the `windows` step, so a resumed week uses the same windows.
- "New" and "updated" are judged from storage times (`study_disease.added_at` for new, `source_snapshot.observed_at`, `org_update.observed_at`) against `windows.new_after`: when an earlier week last finished its poll or trials step. They do not depend on whether this call inserted the row, so records saved by a dry run, an interrupted attempt or a web-app search still count as new. A `new_trial` fact also requires the trial to be new to the knowledge base, not only to `trial_version`. A study found by several literature sources in one week is listed and extracted once, under the first source in `config/watch.toml`. `relate` never compares a study with its own findings.
- The first week a trial is seen has nothing to compare: `trials.baseline` is true when no trial was observed before the week, and the `first_in_human` rule is not applied then.
- Materiality rules are declarative (`config/materiality.toml`) over deterministic facts. Template values that are missing render as "not stated". Significance classes come only from the reported significance text (`rules.significance_class`); a `challenges` relation is a contradiction candidate, never a confirmed conflict.
- Model calls happen only through `Watch.extractor` (Module B) and `Watch.escalator` (Module A with a seeded plan, `orchestrator.start(..., seed_sub_questions=...)`). Both are `None` when disabled, and the digest lists what was skipped and why.
- The digest keeps journal records, preprints, registry records and organization updates in separate sections, labels escalation reports as model-written, and always ends with a Coverage table.
- Tests: `tests/test_watch.py` (diff, rules, connectors, digest; the two-week replay over `httpx.MockTransport`, resume after a failed step, dry run and escalation budget against the throw-away schema).

## Extraction and planned agent code

The explicit `gene_research.extract` operator command coordinates OpenRouter extraction from saved public records. `passages.py` parses the inputs, `pipeline.py` gathers them and skips unchanged input, `extraction.py` validates the structured response, runs up to `MAX_REPAIRS` repair turns and grounds the excerpts, and `database.py` stores the run. LLM calls go through `llm.OpenRouter` and therefore the gateway and archive; never call the provider with a bare client. A run is quarantined only when the output never validates or the model stops early; provider HTTP errors propagate and store nothing. Model prices for cost fallback live in `config/models.toml`. Agent orchestration will use **LangChain Deep Agents** (the `deepagents` package, built on LangGraph). When you add agent code:

- Put it in its own package, `gene_research/agents/`, and create `gene_research/agents/AGENTS.md` in the same change. Describe the entry points, subagents, tools, state and persistence, budgets and evaluation as they are actually implemented.
- Check the current `deepagents` and LangGraph APIs in their official documentation before writing code. Do not rely on remembered signatures. Pin both in `requirements.txt` with bounded ranges.
- Deep Agents tools are thin wrappers over the existing deterministic code (`Sources`, `database.py`). Do not reimplement HTTP, parsing or SQL inside tools. Tool inputs and outputs are `Record` models, and a tool failure is returned as an explicit error, never as an empty result.
- Give each subagent one well-defined job, such as search, citation traversal, extraction or comparison. Keep raw source text in tool results and storage instead of piling it into the orchestrator's context.
- Use Deep Agents' file and state features only for intermediate working notes. Evidence and study records belong in PostgreSQL via `database.py`.
- Use deterministic Python for anything that does not need judgment: parsing, ID matching, deduplication, citation-graph traversal and diffing.
- Validate every LLM output against a strict `Record` model. Use `None` for fields the source does not report, and run `Evidence.verify` on every quote before storing it.
- Carry provenance (identifier, URL, locator, snapshot) through every step. Drop claims that lose their source.
- Bound runs by query, document, hop and token budgets. Record unexplored branches and failed sources in the run output.
- Record the model ID, prompt version and source retrieval dates with each run so it can be reproduced.
- Evaluate with recorded fixtures. Check citation correctness and excerpt grounding deterministically, test contradictory and missing-source cases, and never rely on LLM-as-judge alone.
- Send no identifiable patient data to a provider without explicit authorization. Keep API keys in `.env` and document them in `.env.example`.
