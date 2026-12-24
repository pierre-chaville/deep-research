"""Module B jobs: gather a snapshot's passages, extract, and store the run."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from xml.etree import ElementTree

import httpx
from pydantic import ValidationError

from .database import load_snapshot, reusable_run, run_passages, save_extraction_run
from .extraction import PROMPT_VERSION, SCHEMA_VERSION, ExtractionError, extract, source_digest
from .llm import OpenRouter
from .models import SourceRecord
from .passages import Passage, abstract_passages, full_text_passages, trial_passages
from .sources import Sources


@dataclass(frozen=True)
class RunSummary:
    snapshot_id: int
    run_id: int
    status: Literal["accepted", "quarantined", "reused"]
    cost_usd: float | None
    rejected: int = 0
    reason: str | None = None


def gather_passages(sources: Sources, record: SourceRecord, pmcid: str | None = None):
    """Abstract or summary, plus Europe PMC full text when a PMCID is given, plus the full
    ClinicalTrials.gov record for registry snapshots. Fetch failures propagate."""
    passages = abstract_passages(record)
    if pmcid:
        if record.trial_id:
            raise ExtractionError("--pmcid applies to a literature snapshot.")
        passages.extend(full_text_passages(sources.full_text(pmcid), record, pmcid))
    if record.source == "ClinicalTrials.gov" and record.trial_id:
        passages.extend(trial_passages(sources.trial_details(record.trial_id), record))
    return passages


def extract_snapshot(
    db_url: str,
    snapshot_id: int,
    llm: OpenRouter,
    model: str,
    passages: list[Passage],
    force: bool = False,
) -> RunSummary:
    record = load_snapshot(db_url, snapshot_id)
    if record is None:
        raise ExtractionError(f"Snapshot {snapshot_id} not found. Use --list.")
    digest = source_digest(passages)
    if not force and (
        existing := reusable_run(db_url, snapshot_id, digest, SCHEMA_VERSION, PROMPT_VERSION, model)
    ):
        return RunSummary(snapshot_id, existing, "reused", 0.0)
    started = datetime.now(UTC)
    outcome = extract(llm, model, record, passages)
    run_id = save_extraction_run(
        db_url,
        snapshot_id,
        passages,
        status=outcome.status,
        schema_version=SCHEMA_VERSION,
        prompt_version=PROMPT_VERSION,
        requested_model=model,
        model=outcome.model,
        source_text_sha256=digest,
        attempts=outcome.attempts,
        input_tokens=outcome.usage.input_tokens,
        output_tokens=outcome.usage.output_tokens,
        cost_usd=outcome.usage.cost_usd,
        started_at=started,
        extraction=outcome.extraction,
        quarantine=(outcome.reason, outcome.raw_output, outcome.errors)
        if outcome.status == "quarantined"
        else None,
    )
    return RunSummary(
        snapshot_id,
        run_id,
        outcome.status,
        outcome.usage.cost_usd,
        len(outcome.extraction.rejected) if outcome.extraction else 0,
        outcome.reason,
    )


def retry_run(db_url: str, run_id: int, llm: OpenRouter, model: str) -> RunSummary:
    """Re-extract the exact passages an earlier (typically quarantined) run read."""
    found = run_passages(db_url, run_id)
    if found is None:
        raise ExtractionError(f"Extraction run {run_id} not found.")
    snapshot_id, rows = found
    return extract_snapshot(
        db_url, snapshot_id, llm, model, [Passage(**row) for row in rows], force=True
    )


# Same per-source failures the API reports as unavailable sources.
SOURCE_ERRORS = (httpx.HTTPError, ElementTree.ParseError, ValidationError, KeyError, ValueError)


def describe_error(error: Exception) -> str:
    """Name a source failure so the agent can react (e.g. shorten a rejected query).

    For HTTP status errors this includes the status and a short excerpt of the server's
    message, which is untrusted text, kept short and labelled as the server's.
    """
    if isinstance(error, httpx.HTTPStatusError):
        status = f"{type(error).__name__} {error.response.status_code}"
        if "html" in error.response.headers.get("content-type", ""):
            return f"{status}; the server returned an HTML error page"
        message = " ".join(error.response.text.split())[:120]
        detail = f'; server said: "{message}"' if message else ""
        return f"{status}{detail}"
    return type(error).__name__


INGEST_SOURCES = {
    "pubmed": "PubMed",
    "europe-pmc": "Europe PMC",
    "trials": "ClinicalTrials.gov",
    "ctis": "CTIS",
}


def ingest(
    sources: Sources, query: str, names: list[str], limit: int
) -> tuple[list[SourceRecord], list[str]]:
    """Search each named source. Returns the records and the sources that failed.

    `limit` caps PubMed, Europe PMC and ClinicalTrials.gov results. CTIS is searched by
    medical condition and returns every match (it pages to its own cap and raises beyond it).
    """
    connectors = {
        "pubmed": lambda: sources.pubmed(query, limit),
        "europe-pmc": lambda: sources.europe_pmc(query, limit),
        "trials": lambda: sources.trials(query, limit),
        "ctis": lambda: sources.ctis(query),
    }
    records, unavailable = [], []
    for name in names:
        try:
            records.extend(connectors[name]())
        except SOURCE_ERRORS:
            unavailable.append(INGEST_SOURCES[name])
    return records, unavailable
