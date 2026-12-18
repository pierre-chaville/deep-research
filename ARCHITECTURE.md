# Rett Research Assistant architecture proposal

Rett Research Assistant is an evidence-grounded literature research engine for Rett syndrome. It combines multi-hop bibliographic exploration, a structured knowledge base, and a weekly evidence watch. A Vue 3 web app uses Tailwind CSS and Headless UI for Vue and calls a Python FastAPI backend. PostgreSQL and pgvector support independently runnable ingestion, extraction, research, and watch modules.

## Storage and provenance

- **PostgreSQL** stores normalized study records, populations, interventions, mechanisms, endpoints, results, limitations, and adult relevance. Separate tables track publications, preprint versions, registry snapshots, and directed citation edges. DOI, PMID, NCT, and EU CT numbers support exact matching. Explicit links connect records that describe the same study while preserving each source and version.
- **PostgreSQL full-text search and pgvector** combine metadata filters with lexical and semantic ranking over abstracts, available full text, and evidence passages. Comparative matrices and the research landscape draw from the same structured records. Users can filter by modality, endpoint, developmental stage, or evidence type and inspect the underlying studies.
- **Versioned source snapshots** preserve the URL, retrieval time, content hash, and source location for every evidence passage. Each synthesized claim carries a PMID, DOI, or trial ID and a verified verbatim excerpt. Quantitative results also retain their table cell or registry field, comparator, units, and time point where reported.

## Source connectors

| Source | Proposed integration |
| --- | --- |
| PubMed | Use ESearch and batched EFetch for discovery and records. Configure NCBI request limits according to API-key availability. [NCBI E-utilities documentation](https://www.ncbi.nlm.nih.gov/books/NBK25501/) |
| Europe PMC | Retrieve backward references, forward citations, abstracts, and available open-access XML. Preserve unresolved references for later lookup. [Europe PMC REST documentation](https://dev.europepmc.org/RestfulWebService) |
| ClinicalTrials.gov | Use API v2 for discovery and tracked-study refreshes. Store snapshots and compare status, protocol fields, outcomes, and posted results. [ClinicalTrials.gov API](https://clinicaltrials.gov/data-api/api) |
| CTIS | Start with public CSV search exports and trial-detail downloads. The watch job ingests newly supplied exports and reports their freshness. Verify a supported automated retrieval route before depending on unattended CTIS coverage. [EMA search export guide](https://www.ema.europa.eu/en/documents/other/faqs-introduction-ctis-public-users-ctis-training-programme-module-22_en.pdf#page=6) · [EMA trial details guide](https://www.ema.europa.eu/en/documents/other/clinical-trial-information-system-ctis-public-portal-full-trial-information_en.pdf) |
| bioRxiv | Page through date windows, filter for Rett relevance, and retain version history and published-article links when supplied. [bioRxiv API](https://api.biorxiv.org/) |
| RSRT and IRSF | Use source-specific parsers for public research and pipeline updates. Add a local import adapter for authorized IRSF Natural History Study exports, with access controls and source provenance. [RSRT research roadmap](https://reverserett.org/cures/) · [IRSF researcher resources](https://www.rettsyndrome.org/researchers/) |

Each connector uses a shared HTTP client with per-source rate limits, timeouts, bounded retries, and checkpointed pagination. A failed source keeps its previous checkpoint and appears as a coverage gap in the run report.

## Extraction and multi-hop research

1. **Parse, extract, validate.** Parse bibliographic metadata, structured registry fields, and available article XML deterministically. Use an LLM for fields that require interpretation, with strict Pydantic validation and explicit `null` values for missing data. Verify excerpts against the stored source and require locators for extracted numbers before accepting them as evidence.
2. **Search, traverse, follow leads.** Turn each question into search facets for population, intervention, mechanism, and endpoint. Rank seed papers, traverse both directions of the citation graph, and issue follow-up searches for promising leads. Bound the run by query, document, and hop budgets. Record why each branch was pursued and what remained unexplored.
3. **Compare and synthesize.** Compare results by population, model, intervention, comparator, endpoint, and time point before flagging disagreement. Distinguish conflicting findings, failed replications, and findings for which no replication was located. Label adult relevance explicitly and surface the limits of extrapolating from pediatric or animal evidence. For the mouse-to-trial benchmark, report registry coverage and the search date when no matching trial is located.

## Web interface and weekly watch

| Surface | Output |
| --- | --- |
| Research workspace | Submit questions, follow run progress, and inspect cited evidence, conflicting findings, and coverage gaps |
| Knowledge base | Filter study records, inspect source excerpts, and compare interventions, endpoints, and populations |
| Weekly watch | Browse dated briefings and inspect source and registry changes |
| Operator jobs | Run scheduled watches, targeted backfills, and CTIS or authorized IRSF export imports |

Store long-running research requests and their progress so the browser can reconnect to a run. Keep source credentials and scheduling on the server. The watch job runs under cron or Windows Task Scheduler. Each run compares incoming evidence against a pre-run baseline, classifies new studies and registry changes, and explains whether the evidence reinforces, challenges, or extends prior findings. Overlapping date windows catch late indexing. Idempotent writes and per-source checkpoints make retries safe. The first run establishes the baseline and reports its coverage.

## First implementation increment

The Vue interface connects literature search to the typed FastAPI endpoint and the PubMed, Europe PMC, and ClinicalTrials.gov connectors. The adult communication benchmark tests discovery, deduplication, citation lookups, excerpt verification, and preservation of unknown adult relevance with synthetic source fixtures.

## Persistence increment

When `DATABASE_URL` is configured, the search endpoint saves normalized source records and associated text passages to PostgreSQL. Exact identifiers reconcile studies across sources, while content hashes preserve changed versions and deduplicate unchanged records.

## Extraction increment

An explicit operator job reads one saved snapshot and parses the abstract, matching open-access article XML when supplied, or public trial registry details. OpenRouter returns structured excerpt selections. Local validation verifies each excerpt against the exact passage and builds the normalized result. The extraction is stored separately from source metadata, with its source snapshot, input passages, field-level evidence, model, and prompt version. Automated traversal and synthesis, knowledge-base views, and the weekly job remain subsequent increments.
