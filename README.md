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

## Verify

```powershell
.venv/Scripts/python -m unittest discover -s tests -v
cd frontend
npm run build
```

To include the PostgreSQL integration test, set `RETT_TEST_DATABASE_URL` to a development or test database with pgvector available before running the Python suite. The test creates and removes its own schema.

