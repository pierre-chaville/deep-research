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

Set `OPENROUTER_API_KEY` in the repository `.env`. Extraction defaults to `openai/gpt-6-luna`. To use another OpenRouter model with structured output support, set `OPENROUTER_MODEL`. [OpenRouter structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs)

Apply the migrations, run a literature search to save a record, then choose its snapshot ID. The example uses snapshot `42`.

```powershell
.venv/Scripts/python -m rett.migrate
.venv/Scripts/python -m rett.extract --list
.venv/Scripts/python -m rett.extract --snapshot 42
```

Literature extraction uses the saved abstract by default. Add `--pmcid` with the matching article's PMCID to include Europe PMC open-access XML. Trial extraction fetches public ClinicalTrials.gov protocol and posted results fields. The job submits the parsed passages to OpenRouter, then saves accepted excerpts, source locations, the model and prompt version, and the normalized extraction in PostgreSQL. It prints the saved extraction as JSON. Each successful invocation records a separate run. Web searches do not trigger OpenRouter calls.

Sources over the input budget are rejected with an actionable error. Excerpt validation checks the quoted text and source location. Evaluating whether the source supports a broader scientific interpretation still requires review.

## Verify

```powershell
.venv/Scripts/python -m unittest discover -s tests -v
cd frontend
npm run build
```

To include the PostgreSQL integration test, set `RETT_TEST_DATABASE_URL` to a development or test database with pgvector available before running the Python suite. The test creates and removes its own schema.

