# Project Specification: Genetic Disease Research Assistant

Build **Genetic Disease Research Assistant**, a hybrid scientific research system for genetic diseases, starting with Rett syndrome, combining:
1. A **true Deep Agent** for open-ended, multi-hop bibliographic literature reviews (Module A).
2. A **deterministic, schema-enforced ETL pipeline** for the evolving structured knowledge base (Module B).
3. A **deterministic scheduled weekly batch pipeline** with **conditional Deep Agent escalation** for high-impact discoveries (Module C).

**Core Design Principle:** This is **not** a generic medical Q&A chatbot, and **not** everything should be agentic. Reserve autonomous multi-step reasoning strictly for open-ended research exploration (Module A) and rare targeted follow-up investigations triggered by Module C. Keep ingestion, structured extraction, deduplication, and trial diffing deterministic, reproducible, and auditable.

---

## Hybrid Architecture & Module Specifications

### A. Deep Scientific Literature Review Agent (True Deep Agent)
Design an autonomous deep-research orchestrator capable of long-horizon bibliographic investigation rather than shallow top-10 keyword retrieval or a flat single-loop ReAct prompt. Explicitly implement the following four Deep Agent primitives:

1. **Dynamic, Revisable Research Plan:**
   - Before running broad searches, decompose the user's research question into an explicit structured plan (`plan.json` / `plan.md`) tracking sub-questions, competing hypotheses, search strategies, current confidence, and unresolved gaps.
   - Re-evaluate and rewrite the plan after each research wave (e.g., when encountering contradictory lab findings, an unexpected biological pathway, a terminated trial, or a novel cross-disease analogy).
   - Maintain a brief revision log explaining why branches were added, reprioritized, or pruned.

2. **Isolated Sub-Agents with Bounded Contexts:**
   - Keep the orchestrator context lean by delegating heavy reading and graph traversal to specialized sub-agents, each running in its own isolated context window and returning only compact, strictly cited artifacts (never raw full-text dumps):
     - **Citation Graph Explorer:** Traverses backward citations (foundational references) and forward citations (newer citing studies) via NCBI E-utilities, Europe PMC, OpenAlex, or Semantic Scholar to detect seminal papers and follow-up replications.
     - **Deep Reader & Evidence Extractor:** Reads targeted open-access full texts or structured abstracts and extracts key quantitative findings, methodology details, limitations, and verbatim quotes with provenance IDs.
     - **Contradiction & Replication Critic (Adversarial Verifier):** Actively searches for null results, failed replications, methodological flaws, competing hypotheses, and translational gaps (e.g., mouse-to-human or pediatric-to-adult extrapolation failures).
     - **Cross-Disease Analogist (invoked when relevant):** Investigates adjacent neurodevelopmental disorders (e.g., Angelman, Fragile X, *CDKL5*, *SYNGAP1*) for transferable mechanisms or modalities.

3. **Externalized Working Memory (Per-Run Filesystem Workspace):**
   - Persist intermediate state on disk under a dedicated run directory (e.g., `runs/<run_id>/`) rather than holding 50–100 papers inside the conversation window:
     - `plan.json` / `plan.md` — live research plan and revision history.
     - `evidence_ledger.jsonl` — deduplicated findings linked to `PMID`, `DOI`, `NCT`/`EU-CT` ID, verbatim quotes, and source metadata.
     - `citation_graph.json` — explored nodes, citation edges, and frontier queue (unexplored leads scored by relevance).
     - `contradictions.md` — conflicting evidence pairs, replication status, and unresolved debates.
     - `notes/` — compact per-cluster or per-sub-agent synthesis notes.
     - `report.md` — final synthesized research briefing with inline provenance citations.
   - Orchestrator and sub-agents read selectively from disk and support clean crash-recovery / resuming of long runs.

4. **Autonomous Convergence, Saturation & Budget Controls:**
   - Do **not** terminate after a fixed arbitrary count like "10 articles."
   - Stop based on explicit hybrid criteria:
     - **Bibliographic saturation:** New citation hops yield diminishing marginal novel papers or novel claims (ratio falls below a configurable threshold).
     - **Hypothesis coverage:** Every active sub-question has both supporting evidence and an adversarial check recorded (or is explicitly marked as an evidence gap).
     - **Hard budget guardrails:** Configurable ceilings on wall-clock time, total tokens/cost, max search/API calls, max citation-hop depth, and max sub-agent spawns. If a budget ceiling is reached, stop expanding, flag unexplored frontier items explicitly, and synthesize cleanly from verified evidence.
   - At the end of a run, optionally flag newly discovered high-value papers/trials for ingestion into Module B's deterministic pipeline.

**Target Benchmark Queries (Use these as core evaluation scenarios):**
1. *Which biological pathways could be targeted to improve cognitive abilities in adults with Rett syndrome?*
2. *Which treatments have shown promising results in mouse models but have not yet entered clinical trials?*
3. *What are the comparative outcomes of different approaches to gene therapy, MECP2 reactivation, and RNA editing?*
4. *Are there studies focused on improving communication in adult women with Rett syndrome?*
5. *Which techniques from research on other neurodevelopmental disorders warrant investigation in the context of Rett syndrome?*

---

### B. Evolving Structured Knowledge Base (Deterministic Pipeline — Non-Agentic)
Build a strict, reproducible, versioned ETL and extraction pipeline (**not** an autonomous agent) that parses papers and trial records into a normalized schema backed by a relational + vector database so studies can be systematically queried, compared, and mapped over time.

**Extraction & Quality Rules:**
- Use fixed, versioned extraction templates and strict schema validation (e.g., Pydantic models) with explicit `null` / `"Not reported"` semantics for missing fields—never infer or hallucinate unstated values.
- Bound schema-validation retries deterministically (max N repair passes); quarantine failed extractions for review instead of silently accepting malformed records.
- Verify every extracted verbatim quote against the actual retrieved abstract or full-text source (exact or normalized substring check) and store verification status alongside the record.
- Deduplicate deterministically on canonical identifiers (`DOI`, `PMID`, `PMCID`, `NCT`, `EU-CT`, bioRxiv DOI + version).
- Support schema/prompt versioning so records can be re-extracted deterministically when the extraction schema evolves.
- Track extraction provenance (source text hash, model ID, prompt version, timestamp) and field-level confidence indicators.

**Normalized Study Record Schema:**
| Field | Extracted Content |
| :--- | :--- |
| **Study Type** | Clinical trial (with phase), observational study, preclinical (in vivo / in vitro), review, etc. |
| **Population** | Age range, sex, *MECP2* (or other) mutation profile, sample size ($N$), animal model strain |
| **Intervention** | Small molecule, gene therapy vector, RNA editor, behavioral/assistive device, dosage/regimen |
| **Biological Mechanism** | Target gene, protein, neurotransmitter system, or signaling pathway |
| **Endpoints / Outcomes** | Primary and secondary measures (communication, motor function, breathing/autonomic, cognition, etc.) |
| **Results** | Measured effect sizes, statistical significance ($p$-values/CIs), confidence/uncertainty levels |
| **Limitations** | Selection/reporting bias, small sample size, model limitations, lack of independent replication |
| **Evidence & Provenance** | DOI, PMID, NCT/EU-CT ID, verbatim supporting quotes, quote-verification flag, and extracted quantitative table data |
| **Adult Relevance** | Direct applicability to adult patients and explicit biological/clinical limits of extrapolation from pediatric or animal data |

**Knowledge Base Capabilities:**
- Hybrid retrieval (structured SQL/metadata filtering + semantic vector search over abstracts, full texts, and verified quotes).
- Comparative matrix generation across therapeutic modalities, endpoints, and developmental stages (pediatric vs. adult).
- Progressive construction of a structured research landscape/map of Rett syndrome targets, interventions, and maturity stages.

---

### C. Automated Weekly Scientific Watch (Deterministic DAG + Conditional Deep-Agent Trigger)
Implement a scheduled weekly batch/cron DAG designed to run on local or self-hosted infrastructure:

1. **Deterministic Ingestion & Diff Stage (Default Path):**
   - Poll all configured sources incrementally using persisted watermarks/checkpoints.
   - Deduplicate against the existing knowledge base and store raw API payloads for replayability.
   - Run deterministic structural diffs on previously tracked clinical trials (status changes, phase transitions, enrollment changes, primary completion date shifts, newly posted results, protocol/endpoint edits).
   - Route newly discovered publications and preprints through Module B's deterministic extraction pipeline.
   - Generate a baseline weekly delta digest (`weekly_reports/YYYY-WW.md`) answering: *"What have we genuinely learned that is new this week, and how does it shift or reinforce existing evidence?"*

2. **Conditional Deep-Agent Escalation (Bounded Mini-Investigation):**
   - Invoke a tightly budgeted Module A Deep Agent **only** when a deterministic materiality rule fires, such as:
     - New clinical trial results posted or Phase 2/3 status transition (active, halted, terminated, completed).
     - First-in-human milestone or major regulatory update.
     - Preprint or publication reporting substantial *MECP2* gene therapy, reactivation, or RNA editing outcomes.
     - Extracted finding flagged as potentially contradicting an established record in the knowledge base.
   - Append the mini-investigation's cited findings as a dedicated section of the weekly digest without letting routine weeks trigger unnecessary LLM exploration spend.

**Data Sources to Integrate:**
| Source | Content & Integration Notes |
| :--- | :--- |
| **PubMed** | Peer-reviewed biomedical literature (automate via NCBI E-utilities public APIs; respect API key/rate limits) |
| **Europe PMC** | Open-access full-text articles, abstracts, and citation metadata (REST API) |
| **ClinicalTrials.gov** | Global clinical trial protocols, status changes, and posted results (REST API v2) |
| **CTIS** | European Union Clinical Trials Information System records (check current public portal/API structure during implementation) |
| **bioRxiv** | Neuroscience and biology preprints (bioRxiv API, handling version updates cleanly) |
| **Rett Syndrome Research Trust (RSRT)** | Funded research programs, translational consortia, and pipeline updates (polite, rate-limited parser/fetcher) |
| **International Rett Syndrome Foundation (IRSF)** | Clinical studies, research news, plus a modular ingestion hook for authorized exports from the **IRSF Rett Syndrome Natural History Study** database |

---

## Engineering & Execution Instructions

1. **Architecture Proposal First:** Before writing implementation code, inspect the current workspace and propose a clean, modular architecture covering:
   - Storage layer (relational study records + full-text/quote embeddings + citation graph edges + raw snapshot archive).
   - Rate-limited, retry-safe API clients & parsers (NCBI/PubMed, Europe PMC, OpenAlex/Semantic Scholar for citation graphs if used, ClinicalTrials.gov, CTIS, bioRxiv, RSRT/IRSF, plus the authorized NHS export hook).
   - Module A Deep Agent orchestrator, sub-agent contracts, filesystem workspace schema (`runs/<run_id>/`), saturation metrics, and budget enforcement.
   - Module B deterministic extraction pipeline, quote verifier, versioning strategy, and hybrid query interface.
   - Module C weekly DAG, watermark state, trial diff engine, and conditional escalation rules.
   - CLI entrypoints for running Module A deep reviews, Module B ingestion/KB querying/comparison, and the Module C weekly watch job.
2. **Design for Reliability, Cost Control & Observability:**
   - Every synthesized claim must trace back to a `PMID`, `DOI`, or trial ID with quote-verified provenance.
   - Emit structured run traces (agent step tree, sub-agent calls, API latency/cache hits, token and cost accounting per run, stopping reason) to local JSONL/SQLite logs compatible with self-hosted/open-source tracing backends.
   - Cache external API responses deterministically so development, tests, and re-runs are fast and reproducible.
3. **Evaluation & Verification:**
   - Include a lightweight evaluation harness using the 5 target benchmark queries (starting with 1 end-to-end scenario for initial integration testing) checking: citation traceability rate, verbatim quote match rate, contradiction surfacing, schema completeness / explicit `null` handling, and token/cost footprint per run.
4. **Incremental Implementation:** Once the architecture is approved, scaffold the repository and implement incrementally:
   1. Core schemas, storage layer, caching, and API connectors (with unit tests).
   2. Module B deterministic extraction pipeline + quote verifier + hybrid search CLI.
   3. Module A Deep Agent (plan manager, filesystem workspace, isolated sub-agents, saturation & budget controls) tested on one benchmark query.
   4. Module C weekly batch DAG, trial differ, baseline delta reporter, and conditional Module A escalation hook.