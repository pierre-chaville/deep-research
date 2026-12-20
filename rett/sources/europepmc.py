from ..http import HttpGateway
from ..models import Study

EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def search(gateway: HttpGateway, query: str, limit: int = 12) -> list[Study]:
    return parse_search(
        gateway.get(
            f"{EUROPE_PMC}/search",
            {
                "query": query,
                "format": "json",
                "resultType": "core",
                "pageSize": limit,
            },
        ).json()
    )


def parse_search(payload: dict) -> list[Study]:
    return [
        Study(
            title=row["title"],
            source="Europe PMC",
            pmid=row.get("pmid"),
            doi=row.get("doi"),
            abstract=row.get("abstractText"),
            url=f"https://europepmc.org/article/{row['source']}/{row['id']}",
        )
        for row in payload["resultList"]["result"]
        if row.get("pmid") or row.get("doi")
    ]


def citations(gateway: HttpGateway, pmid: str, direction: str, page: int = 1) -> dict:
    if direction not in {"references", "citations"} or not pmid.isdecimal():
        raise ValueError("Expected a numeric PMID and a citation direction")
    return gateway.get(
        f"{EUROPE_PMC}/MED/{pmid}/{direction}",
        {
            "format": "json",
            "page": page,
            "pageSize": 25,
        },
    ).json()


def full_text(gateway: HttpGateway, pmcid: str) -> str:
    if not pmcid.startswith("PMC") or not pmcid[3:].isdecimal():
        raise ValueError("Expected a PMCID")
    return gateway.get(f"{EUROPE_PMC}/{pmcid}/fullTextXML").text
