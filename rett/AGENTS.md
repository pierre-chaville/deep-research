# Backend (`rett/`)

Python 3.13, FastAPI, Pydantic v2, httpx, and psycopg 3 against PostgreSQL with pgvector. There is no ORM and no migration framework. The frontend calls the API through the Vite proxy.

## Module boundaries

| Module | Owns | Must not |
| --- | --- | --- |
| `models.py` | Pydantic schemas (`Record`, `Study`, `Population`, `Finding`, `Evidence`) | Do I/O |
| `sources.py` | `Sources`: HTTP connectors that turn upstream payloads into `Study` objects | Touch the database or FastAPI |
| `database.py` | Connection settings, migrations, writes (`save_studies`), identifier reconciliation | Call external APIs |
| `api.py` | HTTP routes, request validation, mapping failures to HTTP responses | Contain parsing or SQL |
| `migrate.py` | CLI wrapper around `database.migrate` | |

Keep this split when adding features. A new external source belongs in `sources.py`, or in a new module that `api.py` calls the same way. Keep HTTP handling out of the connectors. If an application or service layer becomes necessary, for example for the research orchestrator or the watch job, add it as a separate module rather than growing `api.py`.

## Models

- Every model subclasses `Record` (`extra="forbid"`, `strict=True`). Do not relax either setting; send ambiguous input through an explicit conversion instead.
- Optional fields default to `None`. Never use placeholder strings or invented defaults.
- `Study` requires at least one of `pmid`, `doi` or `trial_id`. Connectors skip records that have none, as `europe_pmc` does, rather than inventing one.
- `Evidence.identifier` follows the `PMID:`, `DOI:`, `NCT########` or `EU-CT:` pattern. `Evidence.verify(source_text)` must pass before a quote is treated as evidence.
- `Study.source` is a closed `Literal`. Adding a source means extending it.

## External sources

- Every request goes through `Sources.get`. It spaces requests to the same host by at least 0.4 s, retries 429/5xx and transport errors up to 3 times, and honors `Retry-After` up to 10 s. Do not call `client.get` directly.
- The caller creates and owns the `httpx.Client` (currently `api.py`, with `timeout=12`). Connectors receive it and do not create their own.
- Connectors raise on bad upstream data (`KeyError`, `ValueError`, `ValidationError`, `ElementTree.ParseError`, `httpx.HTTPError`). `api.search` catches exactly these per source and reports the source in `unavailable_sources`. It returns 502 only when every requested source failed. If you add exception types, keep the list specific; never use a bare `except`.
- Validate path parameters before putting them in URLs, as `citations` and `full_text` do.
- Upstream API references are linked in [ARCHITECTURE.md](../ARCHITECTURE.md#source-connectors).

## Persistence

- `database_url()` reads `DATABASE_URL` from the environment first, then from the repository `.env`. Without it, the API runs live searches and saves nothing. Keep that fallback working.
- Use raw SQL with psycopg parameters (`%s` / `%(name)s`) and `psycopg.sql.Identifier` for identifiers. Never build SQL from strings.
- Writes that reconcile study IDs, and migrations, take `pg_advisory_xact_lock(WRITE_LOCK)` inside the transaction. New writers that touch `study` or `study_identifier` must take the same lock.
- Writes are idempotent. Snapshots deduplicate on `(source, external_id, content_hash)`, and identifiers are lowercased in `study_identifiers`. Preserve both properties.
- The API saves every discovered record, including duplicates across sources. Deduplication is for display only (see `test_api_persists_each_source_record_before_display_deduplication`).
- **Migrations:** `database.migrate()` currently executes only `migrations/001_initial.sql`, and its statements use `IF NOT EXISTS` so repeated runs are safe. For a schema change, add a new numbered file (`002_<name>.sql`), keep it idempotent, and update `migrate()` to apply it in order. Do not edit an applied migration. There is no version table yet; if you add one, call it out in your report.

## Tests

- Use the `unittest` framework under `tests/`, run with `.venv/Scripts/python -m unittest discover -s tests -v`.
- Never hit live services in tests. Use `httpx.MockTransport` with synthetic payloads and patch `rett.api.httpx.Client` and `rett.api.database_url`, following `tests/test_literature.py`.
- Database tests run only when `RETT_TEST_DATABASE_URL` is set. They create and drop a throw-away schema (`tests/test_database.py`). Never point them at a database holding real data.
- For each new connector, cover the parsing contract with a fixture, a failure that lands in `unavailable_sources`, and missing fields that stay `None`.
- Benchmark questions from the project brief (adult communication, mouse-to-trial gaps, and others) make good scenario names. Keep their fixtures synthetic.

## LLM and agent code (not yet implemented)

No LLM provider, agent framework or prompts exist yet. ARCHITECTURE.md plans LLM-assisted extraction and multi-hop research. The orchestration framework has not been chosen. When you add this code:

- Put it in its own module or package under `rett/` and give that package its own `AGENTS.md` describing entry points, tools, budgets and evaluation.
- Use deterministic Python for anything that does not need judgment: parsing, ID matching, deduplication, citation-graph traversal and diffing.
- Validate every LLM output against a strict `Record` model. Use `None` for fields the source does not report, and run `Evidence.verify` on every quote before storing it.
- Carry provenance (identifier, URL, locator, snapshot) through every step. Drop claims that lose their source.
- Bound runs by query, document, hop and token budgets. Record unexplored branches and failed sources in the run output.
- Record the model ID, prompt version and source retrieval dates with each run so it can be reproduced.
- Evaluate with recorded fixtures. Check citation correctness and excerpt grounding deterministically, test contradictory and missing-source cases, and never rely on LLM-as-judge alone.
- Send no identifiable patient data to a provider without explicit authorization. Keep API keys in `.env` and document them in `.env.example`.
