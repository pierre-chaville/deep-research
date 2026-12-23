# Backend (`rett/`)

Python 3.13, FastAPI, Pydantic v2, httpx, and psycopg 3 against PostgreSQL with pgvector. There is no ORM and no migration framework. The frontend calls the API through the Vite proxy.

## Module boundaries

| Module | Owns | Must not |
| --- | --- | --- |
| `models.py` | Pydantic schemas (`Record`, `SourceRecord`, `Population`, `Finding`, `Evidence`) | Do I/O |
| `http.py` | `HttpGateway`: the only outbound HTTP path for sources (spacing, retries) | Parse payloads or touch the database |
| `sources/` | One module per connector (`pubmed.py`, `europepmc.py`, `trials.py`, `openalex.py`, `biorxiv.py`, `ctis.py`, `rsrt.py`, `irsf.py`; `html_text.py` turns untrusted HTML into text): a fetch function using the gateway plus a pure `parse_*` function. `Sources` in `__init__.py` is the facade callers use | Touch the database or FastAPI |
| `database.py` | Connection settings, migrations, writes (`save_studies`), identifier reconciliation | Call external APIs |
| `api.py` | HTTP routes, request validation, mapping failures to HTTP responses | Contain parsing or SQL |
| `migrate.py` | CLI wrapper around `database.migrate` | |

Keep this split when adding features. A new external source is a new module in `sources/`, exposed through a `Sources` method. Keep HTTP handling out of the connectors. If an application or service layer becomes necessary, for example for the research orchestrator or the watch job, add it as a separate module rather than growing `api.py`.

## Models

- Every model subclasses `Record` (`extra="forbid"`, `strict=True`). Do not relax either setting; send ambiguous input through an explicit conversion instead.
- Optional fields default to `None`. Never use placeholder strings or invented defaults.
- `SourceRecord` requires at least one of `pmid`, `doi` or `trial_id`. Connectors skip records that have none, as `europe_pmc` does, rather than inventing one.
- `Evidence.identifier` follows the `PMID:`, `DOI:`, `NCT########` or `EU-CT:` pattern. `Evidence.verify(source_text)` must pass before a quote is treated as evidence.
- `SourceRecord.source` is a closed `Literal`. Adding a source means extending it.

## External sources

- Every request goes through `HttpGateway.get` (`Sources.gateway`). It applies the host's `Policy` from `http.POLICIES` (default: at least 0.4 s between requests, 3 attempts on 429/5xx and transport errors, `Retry-After` honored up to 10 s), counts requests sent in `calls`, and emits an `http` span when given a `Tracer`. Do not call `client.get` directly.
- `archive.py` stores every successful response under `RETT_ARCHIVE_DIR` (default `data/raw/`, git-ignored), keyed by a hash of method, URL and parameters. `RETT_HTTP_MODE` selects `live`, `read-through`, `replay` or `off`. Replay misses raise `ArchiveMiss`, an `httpx.HTTPError`, so they surface as unavailable sources. Parameters named in `archive.SECRET_PARAMS` (`api_key`, `mailto`, `email`) never reach cache keys, index files or traces; add new credential parameters there.
- Tests that go through `api.search` must point `RETT_ARCHIVE_DIR` at a temporary directory, as `tests/test_literature.py` does.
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
- `raw_response` indexes the archived bodies (`save_raw_responses`); the bodies stay on disk. `citation_edge` stores edges keyed by `WorkRef.key()`, so cited works need not be saved studies; resolve them by joining `study_identifier`. The legacy `citation` table is unused by new code.
- The API saves every discovered record, including duplicates across sources. Deduplication is for display only (see `test_api_persists_each_source_record_before_display_deduplication`).
- **Migrations** are numbered SQL files in `migrations/`: `NNN_<snake_case_name>.sql`, three digits, the next unused number, applied in numeric order.
  - Never edit, renumber or delete a migration once it is committed. Fix mistakes with a new migration.
  - Keep each file safe to re-run (`IF NOT EXISTS`, `IF EXISTS`), because `rett.migrate` can run against a database that already has it.
  - `database.migrate()` applies numbered SQL files in order in one transaction under `WRITE_LOCK`. It re-runs idempotent migrations on each invocation.

## Tests

- Use the `unittest` framework under `tests/`, run with `.venv/Scripts/python -m unittest discover -s tests -v`.
- Never hit live services in tests. Use `httpx.MockTransport` with synthetic payloads and patch `rett.api.httpx.Client` and `rett.api.database_url`, following `tests/test_literature.py`.
- Database tests run only when `RETT_TEST_DATABASE_URL` is set. They create and drop a throw-away schema (`tests/test_database.py`). Never point them at a database holding real data.
- For each new connector, cover the parsing contract with a fixture, a failure that lands in `unavailable_sources`, and missing fields that stay `None`.
- Benchmark questions from the project brief (adult communication, mouse-to-trial gaps, and others) make good scenario names. Keep their fixtures synthetic.

## Extraction and planned agent code

The explicit `rett.extract` operator command coordinates OpenRouter extraction from saved public records. `passages.py` parses the inputs, `extraction.py` validates the structured response and grounds the excerpts, and `database.py` stores the extraction run. Agent orchestration will use **LangChain Deep Agents** (the `deepagents` package, built on LangGraph). When you add agent code:

- Put it in its own package, `rett/agents/`, and create `rett/agents/AGENTS.md` in the same change. Describe the entry points, subagents, tools, state and persistence, budgets and evaluation as they are actually implemented.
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
