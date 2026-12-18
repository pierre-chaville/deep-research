import re
import time
from xml.etree import ElementTree

import httpx

from .models import Population, Study

PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
TRIALS = "https://clinicaltrials.gov/api/v2"


class Sources:
    def __init__(self, client: httpx.Client):
        self.client = client
        self.last_request = {}

    def get(self, url, params=None):
        host = httpx.URL(url).host
        for attempt in range(3):
            time.sleep(max(0, self.last_request.get(host, 0) + 0.4 - time.monotonic()))
            self.last_request[host] = time.monotonic()
            try:
                response = self.client.get(url, params=params)
                if response.status_code not in {429, 500, 502, 503, 504}:
                    return response.raise_for_status()
                if attempt == 2:
                    response.raise_for_status()
                retry = response.headers.get("Retry-After", "")
                if retry.isdecimal() and int(retry) > 10:
                    response.raise_for_status()
                delay = int(retry) if retry.isdecimal() else 2**attempt
            except httpx.TransportError:
                if attempt == 2:
                    raise
                delay = 2**attempt
            time.sleep(delay)

    def pubmed(self, query, limit=12):
        ids = self.get(
            f"{PUBMED}/esearch.fcgi",
            {
                "db": "pubmed",
                "term": query,
                "retmode": "json",
                "retmax": limit,
            },
        ).json()["esearchresult"]["idlist"]
        if not ids:
            return []
        root = ElementTree.fromstring(
            self.get(
                f"{PUBMED}/efetch.fcgi",
                {
                    "db": "pubmed",
                    "id": ",".join(ids),
                    "retmode": "xml",
                },
            ).content
        )
        studies = []
        for record in root.findall("PubmedArticle"):
            citation = record.find("MedlineCitation")
            pmid = citation.findtext("PMID")
            title = citation.find("Article/ArticleTitle")
            abstract = citation.findall("Article/Abstract/AbstractText")
            studies.append(
                Study(
                    title="".join(title.itertext()),
                    source="PubMed",
                    pmid=pmid,
                    doi=record.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']"),
                    url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    abstract="\n".join("".join(section.itertext()) for section in abstract) or None,
                )
            )
        return studies

    def europe_pmc(self, query, limit=12):
        results = self.get(
            f"{EUROPE_PMC}/search",
            {
                "query": query,
                "format": "json",
                "resultType": "core",
                "pageSize": limit,
            },
        ).json()["resultList"]["result"]
        return [
            Study(
                title=row["title"],
                source="Europe PMC",
                pmid=row.get("pmid"),
                doi=row.get("doi"),
                abstract=row.get("abstractText"),
                url=f"https://europepmc.org/article/{row['source']}/{row['id']}",
            )
            for row in results
            if row.get("pmid") or row.get("doi")
        ]

    def citations(self, pmid, direction, page=1):
        if direction not in {"references", "citations"} or not pmid.isdecimal():
            raise ValueError("Expected a numeric PMID and a citation direction")
        return self.get(
            f"{EUROPE_PMC}/MED/{pmid}/{direction}",
            {
                "format": "json",
                "page": page,
                "pageSize": 25,
            },
        ).json()

    def full_text(self, pmcid):
        if not pmcid.startswith("PMC") or not pmcid[3:].isdecimal():
            raise ValueError("Expected a PMCID")
        return self.get(f"{EUROPE_PMC}/{pmcid}/fullTextXML").text

    def trials(self, query, limit=12):
        data = self.get(f"{TRIALS}/studies", {"query.term": query, "pageSize": limit}).json()
        studies = []
        for row in data.get("studies", []):
            protocol = row["protocolSection"]
            identity = protocol["identificationModule"]
            nct = identity["nctId"]
            design = protocol.get("designModule", {})
            eligibility = protocol.get("eligibilityModule", {})
            age_range = " – ".join(
                filter(
                    None,
                    [
                        eligibility.get("minimumAge"),
                        eligibility.get("maximumAge"),
                    ],
                )
            )
            studies.append(
                Study(
                    title=identity["briefTitle"],
                    source="ClinicalTrials.gov",
                    trial_id=nct,
                    url=f"https://clinicaltrials.gov/study/{nct}",
                    abstract=protocol.get("descriptionModule", {}).get("briefSummary"),
                    study_type=design.get("studyType"),
                    phase=", ".join(design.get("phases", [])) or None,
                    population=Population(
                        age_range=age_range or None,
                        sex=eligibility.get("sex"),
                        sample_size=design.get("enrollmentInfo", {}).get("count"),
                    ),
                )
            )
        return studies

    def trial_details(self, nct_id: str) -> dict:
        if not re.fullmatch(r"NCT[0-9]{8}", nct_id):
            raise ValueError("Expected an NCT trial ID")
        return self.get(f"{TRIALS}/studies/{nct_id}").json()
