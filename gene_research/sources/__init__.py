from collections.abc import Callable
from datetime import date, datetime

import httpx

from ..archive import Archive
from ..http import NCBI_WITH_KEY, POLICIES, HttpGateway
from ..telemetry import Tracer
from . import biorxiv, ctis, europepmc, irsf, openalex, pubmed, rsrt, trials


class Sources:
    """Connector facade. Every request goes through one shared HttpGateway."""

    def __init__(
        self,
        client: httpx.Client,
        archive: Archive | None = None,
        tracer: Tracer | None = None,
        openalex_api_key: str | None = None,
        ncbi_api_key: str | None = None,
    ):
        policies = POLICIES | NCBI_WITH_KEY if ncbi_api_key else POLICIES
        self.gateway = HttpGateway(client, archive, tracer, policies)
        self.openalex_api_key = openalex_api_key
        self.ncbi_api_key = ncbi_api_key

    def pubmed(self, query, limit=12):
        return pubmed.search(self.gateway, query, limit, self.ncbi_api_key)

    def europe_pmc(self, query, limit=12):
        return europepmc.search(self.gateway, query, limit)

    def pubmed_window(self, query: str, start: date, end: date):
        return pubmed.recent(self.gateway, query, start, end, self.ncbi_api_key)

    def europe_pmc_window(self, query: str, start: date, end: date):
        return europepmc.recent(self.gateway, query, start, end)

    def citations(self, pmid, direction, limit=100):
        return europepmc.citations(self.gateway, pmid, direction, limit)

    def full_text(self, pmcid):
        return europepmc.full_text(self.gateway, pmcid)

    def trials(self, query, limit=12):
        return trials.search(self.gateway, query, limit)

    def trial_details(self, nct_id: str) -> dict:
        return trials.details(self.gateway, nct_id)

    def trial_records(self, condition: str, updated_since: date | None = None) -> list[dict]:
        return trials.records(self.gateway, condition, updated_since)

    def openalex_citations(self, identifier: str, direction: str, limit: int = 100):
        return openalex.citations(self.gateway, identifier, direction, limit, self.openalex_api_key)

    def preprints(
        self, start: date, end: date, relevant: Callable[[str], bool], server: str = "biorxiv"
    ):
        return biorxiv.preprints(self.gateway, start, end, relevant, server)

    def ctis(self, condition: str):
        return ctis.search(self.gateway, condition)

    def ctis_details(self, ct_number: str) -> dict:
        return ctis.details(self.gateway, ct_number)

    def rsrt_updates(self, since: date | None = None, max_pages: int = 50):
        return rsrt.updates(self.gateway, since, max_pages)

    def irsf_updates(self, since: datetime | None = None):
        return irsf.updates(self.gateway, since)
