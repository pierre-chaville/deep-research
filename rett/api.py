from xml.etree import ElementTree

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Query
from pydantic import ValidationError

from .database import database_url, save_studies, study_identifiers
from .models import Record, Study
from .sources import Sources

app = FastAPI(title="Rett Research Assistant")


class SearchResponse(Record):
    studies: list[Study]
    unavailable_sources: list[str]


@app.get("/api/literature", response_model=SearchResponse)
def search(q: str = Query(min_length=2, max_length=400),
           source: str = Query(pattern=r"^(all|pubmed|europe-pmc|trials)$", default="all")):
    with httpx.Client(timeout=12) as client:
        sources = Sources(client)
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
    if discovered and (url := database_url()):
        try:
            save_studies(url, discovered)
        except psycopg.Error:
            raise HTTPException(503, "Could not save search results. Check the database setup.") from None
    return SearchResponse(studies=studies, unavailable_sources=unavailable)

