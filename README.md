# Rett Research Assistant

The first increment provides a web search across PubMed, Europe PMC, and ClinicalTrials.gov. See [the architecture proposal](ARCHITECTURE.md) for the planned deep research, knowledge base, and weekly watch.

## Run locally

From the repository root, set up and start the API.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m uvicorn rett.api:app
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
.venv/Scripts/python -m rett.migrate
```

With a database URL configured, literature searches save normalized records, source snapshots, and available abstracts or trial summaries. Matching identifiers link duplicate records across sources. Repeating an unchanged search reuses existing snapshots. Without a database URL, the app continues to run live searches without saving them.

## Extract evidence from a saved record

Set `OPENROUTER_API_KEY` in the repository `.env`. Extraction defaults to `openai/gpt-6-luna`. To use another OpenRouter model with structured output support, set `RETT_MODEL_EXTRACTION` (`OPENROUTER_MODEL` is still read as a fallback). [OpenRouter structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs)

Apply the migrations, run a literature search to save a record, then choose its snapshot ID. The example uses snapshot `42`.

```powershell
.venv/Scripts/python -m rett.migrate
.venv/Scripts/python -m rett.extract --list
.venv/Scripts/python -m rett.extract --snapshot 42
.venv/Scripts/python -m rett.extract --pending --limit 20 --max-cost 0.50
.venv/Scripts/python -m rett.extract --quarantined
.venv/Scripts/python -m rett.extract --retry 7
```

- **Inputs.** Literature extraction reads the saved abstract. Add `--pmcid` with the matching article's PMCID to include Europe PMC open-access XML. ClinicalTrials.gov snapshots also read the public protocol and posted results fields. Every passage read is stored in `evidence_passage`, and the result lists the sections examined: an empty field means "not found in the abstract", not "not reported by the study".
- **Grounding.** The model only selects excerpts. Code checks each quote against its passage (exact match, then a normalized match for typographic quotes, dashes, ligatures, whitespace and line-break hyphenation) and stores the original source text with its offsets. Vocabulary labels (study design, evidence basis, age group, modality, endpoint domain) are marked as model labels tied to a verified quote. Registry fields such as enrollment and study type take precedence and are marked as structured.
- **Repair and quarantine.** Output that fails the schema, or quotes that cannot be verified, get up to two repair turns. Values still unverified are dropped and listed with the reason. Output that never validates is quarantined with the raw response; list it with `--quarantined` and retry it with `--retry RUN_ID` on the same passages.
- **Versions and reuse.** Each run stores the schema and prompt versions, the requested and reported models, a hash of the input, tokens and cost. An unchanged snapshot is not sent again unless `--force` is given. `--pending` picks one snapshot per study that has no run at the current schema version, which also covers stale extractions after a schema change, and stops at `--max-cost` USD (default 1.0).
- Web searches never trigger OpenRouter calls. Model calls go through the same archive as source requests, so `RETT_HTTP_MODE=replay` replays them.

Sources over the input budget are rejected with an actionable error. Quote verification checks that the text and its location exist in the source; whether the source supports a broader scientific interpretation still requires review.

## Build and query the knowledge base

`python -m rett` groups the operator commands. `python -m rett extract` takes the same options as `rett.extract`.

```powershell
.venv/Scripts/python -m rett migrate
.venv/Scripts/python -m rett ingest --query "Rett syndrome communication" --source pubmed trials --limit 50
.venv/Scripts/python -m rett extract --pending --limit 20 --max-cost 0.50
.venv/Scripts/python -m rett embed
.venv/Scripts/python -m rett kb query --text "eye-gaze communication" --age-group adult
.venv/Scripts/python -m rett kb compare --rows modality --cols endpoint_domain --evidence-basis human
.venv/Scripts/python -m rett kb compare --rows modality --cols evidence_basis --format csv
```

- `ingest` searches PubMed, Europe PMC, ClinicalTrials.gov and CTIS (by medical condition), saves the records and indexes the archived responses. Failed sources are listed, never silently skipped.
- `embed` sends stored passages (public source text only) to `RETT_MODEL_EMBEDDING` through OpenRouter and stores 1536-dimension vectors. Passages under 40 characters are skipped and long ones are embedded from their first 6,000 characters.
- `kb query` combines full-text and semantic rankings (reciprocal rank fusion), optionally restricted by the extraction vocabularies. Each hit shows its evidence class labels, or "not extracted yet". `--no-semantic` avoids the embedding call for the query text.
- `kb compare` counts studies with an accepted extraction per pair of values, split by evidence basis. Counts cover only what has been ingested and extracted: an empty cell is not evidence that no study exists.

## Run a research investigation

The research agent (Module A) decomposes a question into sub-questions, dispatches a citation explorer, a deep reader, an adversarial critic and, when relevant, a cross-disease analogist, and repeats in waves until the evidence saturates and every sub-question has both evidence and an adversarial check, or a budget runs out.

```powershell
.venv/Scripts/python -m rett research start "Are there studies focused on improving communication in adult women with Rett syndrome?" --max-cost 2 --max-minutes 30
.venv/Scripts/python -m rett research status
.venv/Scripts/python -m rett research resume 20261223T101500Z-a1b2c3
.venv/Scripts/python -m rett eval score 20261223T101500Z-a1b2c3 --scenario adult-communication
```

- Models: `RETT_MODEL_ORCHESTRATOR` (orchestrator and critic, default `openai/gpt-6.2-sol`) and `RETT_MODEL_SUBAGENT` (other sub-agents, default `openai/gpt-6-luna`) through OpenRouter.
- Everything a run produces is in `runs/<run_id>/` (git-ignored): the plan and its revision log, the evidence ledger, adversarial checks, the search log, the citation graph, sub-agent notes and `report.md`.
- Every quote in the ledger is verified against the stored source text. The report cites ledger entries; references, the search log and the unexplored frontier are rendered from the run files, and model interpretation is labeled. If the agent cannot finish a checked report, a deterministic report of the verified evidence is written instead.
- Budgets are hard ceilings (cost, wall clock, API calls, citation depth, sub-agent dispatches). The run stops at 110 % of the cost or time budget at the latest.
- `eval score` checks a run against a scenario's properties (citation traceability, quote re-verification, fabrication rate 0, coverage, cost) without an LLM judge.

## Verify

```powershell
.venv/Scripts/python -m unittest discover -s tests -v
cd frontend
npm run build
```

To include the PostgreSQL integration test, set `RETT_TEST_DATABASE_URL` to a development or test database with pgvector available before running the Python suite. The test creates and removes its own schema.

