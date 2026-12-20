import httpx

from ..archive import Archive
from ..http import HttpGateway
from ..telemetry import Tracer
from . import europepmc, pubmed, trials


class Sources:
    """Connector facade. Every request goes through one shared HttpGateway."""

    def __init__(
        self, client: httpx.Client, archive: Archive | None = None, tracer: Tracer | None = None
    ):
        self.gateway = HttpGateway(client, archive, tracer)

    def pubmed(self, query, limit=12):
        return pubmed.search(self.gateway, query, limit)

    def europe_pmc(self, query, limit=12):
        return europepmc.search(self.gateway, query, limit)

    def citations(self, pmid, direction, page=1):
        return europepmc.citations(self.gateway, pmid, direction, page)

    def full_text(self, pmcid):
        return europepmc.full_text(self.gateway, pmcid)

    def trials(self, query, limit=12):
        return trials.search(self.gateway, query, limit)

    def trial_details(self, nct_id: str) -> dict:
        return trials.details(self.gateway, nct_id)
