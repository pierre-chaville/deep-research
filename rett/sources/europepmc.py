from datetime import date

from ..http import HttpGateway
from ..models import CitationEdge, CitationResult, SourceRecord, WorkRef

EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PAGE = 25
LISTS = {"references": ("referenceList", "reference"), "citations": ("citationList", "citation")}


def search(gateway: HttpGateway, query: str, limit: int = 12) -> list[SourceRecord]:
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


def recent(
    gateway: HttpGateway, query: str, start: date, end: date, max_pages: int = 20
) -> list[SourceRecord]:
    """Records first indexed by Europe PMC (FIRST_IDATE) between `start` and `end`, inclusive.

    Includes Europe PMC preprints (source PPR). Pages with cursorMark and raises past
    `max_pages` instead of truncating.
    """
    if start > end:
        raise ValueError("The window start must not be after its end")
    params = {
        "query": f"({query}) AND FIRST_IDATE:[{start.isoformat()} TO {end.isoformat()}]",
        "format": "json",
        "resultType": "core",
        "pageSize": 100,
        "cursorMark": "*",
    }
    studies = []
    for _ in range(max_pages):
        payload = gateway.get(f"{EUROPE_PMC}/search", params).json()
        studies.extend(parse_search(payload))
        cursor = payload.get("nextCursorMark")
        if not payload["resultList"]["result"] or not cursor or cursor == params["cursorMark"]:
            return studies
        params = params | {"cursorMark": cursor}
    raise ValueError(f"More than {max_pages} pages of Europe PMC records; narrow the window.")


def parse_search(payload: dict) -> list[SourceRecord]:
    return [
        SourceRecord(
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


def citations(
    gateway: HttpGateway, pmid: str, direction: str, limit: int = 100, max_pages: int = 40
) -> CitationResult:
    """`references` (works cited by) or `citations` (works citing) for one PubMed record."""
    if direction not in {"references", "citations"} or not pmid.isdecimal():
        raise ValueError("Expected a numeric PMID and a citation direction")
    work = WorkRef(pmid=pmid)
    list_key, row_key = LISTS[direction]
    edges, unresolved, total = [], 0, 0
    for page in range(1, max_pages + 1):
        payload = gateway.get(
            f"{EUROPE_PMC}/MED/{pmid}/{direction}",
            {"format": "json", "page": page, "pageSize": PAGE},
        ).json()
        total = payload["hitCount"]
        rows = (payload.get(list_key) or {}).get(row_key, [])
        for row in rows:
            if (ref := work_ref(row)) is None:
                unresolved += 1
            elif direction == "references":
                edges.append(CitationEdge(citing=work, cited=ref, source="Europe PMC"))
            else:
                edges.append(CitationEdge(citing=ref, cited=work, source="Europe PMC"))
        if len(rows) < PAGE or len(edges) + unresolved >= min(limit, total):
            break
    edges = edges[:limit]
    return CitationResult(
        work=work,
        edges=edges,
        total=total,
        truncated=len(edges) + unresolved < total,
        unresolved=unresolved,
    )


def work_ref(row: dict) -> WorkRef | None:
    """Identifiers of a reference or citation row; None when it has no usable identifier."""
    source, row_id = row.get("source"), row.get("id")
    title = row.get("title") or None
    doi = row.get("doi") or None
    if source == "MED" and row_id and row_id.isdecimal():
        return WorkRef(title=title, pmid=row_id, doi=doi)
    if source == "PMC" and row_id:
        return WorkRef(title=title, pmcid=row_id, doi=doi)
    if source and row_id:
        return WorkRef(title=title, doi=doi, europepmc=f"{source}:{row_id}")
    return WorkRef(title=title, doi=doi) if doi else None


def full_text(gateway: HttpGateway, pmcid: str) -> str:
    if not pmcid.startswith("PMC") or not pmcid[3:].isdecimal():
        raise ValueError("Expected a PMCID")
    return gateway.get(f"{EUROPE_PMC}/{pmcid}/fullTextXML").text
