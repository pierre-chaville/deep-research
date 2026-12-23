from datetime import datetime
from typing import Annotated
from xml.etree import ElementTree

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Query
from pydantic import Field, HttpUrl, ValidationError

from .archive import configured_archive
from .database import (
    database_url,
    latest_extraction,
    save_raw_responses,
    save_studies,
    setting,
    study_identifiers,
    urls_with_extractions,
)
from .models import Record, SourceRecord, StudyExtraction
from .sources import Sources

app = FastAPI(title="Rett Research Assistant")


class SearchResponse(Record):
    studies: list[SourceRecord]
    unavailable_sources: list[str]
    extraction_urls: list[str] = Field(default_factory=list)
    extraction_availability_error: str | None = None


class ExtractionResponse(Record):
    id: int
    snapshot_id: int
    model: str
    prompt_version: str
    schema_version: int
    extracted_at: datetime
    record: SourceRecord = Field(description="The snapshot as retrieved from its source.")
    extraction: StudyExtraction = Field(description="What Module B extracted from it.")


@app.get("/api/literature/extraction", response_model=ExtractionResponse | None)
def get_extraction(study_url: Annotated[HttpUrl, Query()]) -> ExtractionResponse | None:
    if not (url := database_url()):
        return None
    try:
        row = latest_extraction(url, str(study_url))
        if row is None:
            return None
        return ExtractionResponse.model_validate(
            row | {"record": SourceRecord.from_payload(row["record"])}
        )
    except (psycopg.Error, KeyError, ValueError):  # ValidationError is a ValueError
        raise HTTPException(
            503, "Could not load the saved extraction. Check database setup."
        ) from None


@app.get("/api/literature", response_model=SearchResponse)
def search(
    q: str = Query(min_length=2, max_length=400),
    source: str = Query(pattern=r"^(all|pubmed|europe-pmc|trials)$", default="all"),
):
    try:
        archive = configured_archive()
    except ValueError as error:
        raise HTTPException(500, str(error)) from None
    with httpx.Client(timeout=12) as client:
        sources = Sources(client, archive, ncbi_api_key=setting("NCBI_API_KEY"))
        connectors = {
            "pubmed": ("PubMed", sources.pubmed),
            "europe-pmc": ("Europe PMC", sources.europe_pmc),
            "trials": ("ClinicalTrials.gov", sources.trials),
        }
        studies, unavailable = [], []
        discovered = []
        seen = set()
        for key, (name, connector) in connectors.items():
            if source not in {"all", key}:
                continue
            try:
                records = connector(q)
            except (httpx.HTTPError, ElementTree.ParseError, ValidationError, KeyError, ValueError):
                unavailable.append(name)
                continue
            discovered.extend(records)
            for record in records:
                identifiers = study_identifiers(record)
                duplicate = bool(seen & identifiers)
                seen.update(identifiers)
                if not duplicate:
                    studies.append(record)
        if len(unavailable) == (len(connectors) if source == "all" else 1):
            raise HTTPException(502, f"Could not search {', '.join(unavailable)}. Try again.")
    result = SearchResponse(studies=studies, unavailable_sources=unavailable)
    if discovered and (url := database_url()):
        try:
            save_studies(url, discovered)
            save_raw_responses(url, sources.gateway.archived)
        except psycopg.Error:
            raise HTTPException(
                503, "Could not save search results. Check the database setup."
            ) from None
        try:
            result.extraction_urls = urls_with_extractions(
                url, [str(study.url) for study in studies]
            )
        except psycopg.errors.UndefinedTable:
            result.extraction_availability_error = (
                "Saved extractions are unavailable. Run the database migrations."
            )
        except psycopg.Error:
            result.extraction_availability_error = (
                "Could not check for saved extractions. Try the search again."
            )
    return result
