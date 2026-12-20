"""OpenAlex citation graph: backward references and forward citations of one work.

Without an API key OpenAlex serves only the first page of a list, so forward citations
beyond one page are reported as truncated instead of being silently dropped.
"""

import re

from ..http import HttpGateway
from ..models import CitationEdge, Record, WorkRef

OPENALEX = "https://api.openalex.org"
FIELDS = "id,doi,ids,title"
PAGE = 100  # OpenAlex per_page and OR-filter maximum
IDENTIFIER = re.compile(r"^(pmid:\d+|pmcid:PMC\d+|doi:10\.\S+|W\d+)$", re.IGNORECASE)


class CitationResult(Record):
    work: WorkRef
    edges: list[CitationEdge]
    total: int  # edges the source reports for this work and direction
    truncated: bool  # True when fewer edges were returned than the source reports


def citations(
    gateway: HttpGateway,
    identifier: str,
    direction: str,
    limit: int = PAGE,
    api_key: str | None = None,
) -> CitationResult:
    """Return `references` (works cited by) or `citations` (works citing) for one work.

    `identifier` is `pmid:<n>`, `pmcid:PMC<n>`, `doi:<doi>` or an OpenAlex ID `W<n>`.
    """
    if direction not in {"references", "citations"} or not IDENTIFIER.match(identifier):
        raise ValueError("Expected pmid:, pmcid:, doi: or W identifier and a citation direction")
    auth = {"api_key": api_key} if api_key else {}
    work = gateway.get(
        f"{OPENALEX}/works/{identifier}", {"select": f"{FIELDS},referenced_works", **auth}
    ).json()
    root = work_ref(work)
    if direction == "references":
        ids = [_tail(url) for url in work["referenced_works"]]
        found = {}
        for start in range(0, min(limit, len(ids)), PAGE):
            batch = ids[start : min(start + PAGE, limit)]
            page = gateway.get(
                f"{OPENALEX}/works",
                {
                    "filter": f"ids.openalex:{'|'.join(batch)}",
                    "per_page": PAGE,
                    "select": FIELDS,
                    **auth,
                },
            ).json()
            found.update({ref.openalex: ref for ref in map(work_ref, page["results"])})
        # A reference the batch lookup did not return is still a reported edge.
        cited = [found.get(work_id) or WorkRef(openalex=work_id) for work_id in ids[:limit]]
        edges = [CitationEdge(citing=root, cited=ref, source="OpenAlex") for ref in cited]
        return CitationResult(
            work=root, edges=edges, total=len(ids), truncated=len(edges) < len(ids)
        )

    edges, total, cursor = [], 0, "*"
    while cursor and len(edges) < limit:
        params = {
            "filter": f"cites:{root.openalex}",
            "per_page": min(PAGE, limit),
            "select": FIELDS,
            "sort": "publication_date:desc",
            **auth,
        }
        if api_key:
            params["cursor"] = cursor
        page = gateway.get(f"{OPENALEX}/works", params).json()
        total = page["meta"]["count"]
        edges.extend(
            CitationEdge(citing=work_ref(row), cited=root, source="OpenAlex")
            for row in page["results"]
        )
        # Cursor paging past the first page requires an API key.
        cursor = page["meta"].get("next_cursor") if api_key and page["results"] else None
    edges = edges[:limit]
    return CitationResult(work=root, edges=edges, total=total, truncated=len(edges) < total)


def work_ref(work: dict) -> WorkRef:
    ids = work.get("ids") or {}
    pmcid = _tail(ids.get("pmcid"))
    if pmcid and pmcid.isdecimal():
        pmcid = f"PMC{pmcid}"
    doi = ids.get("doi") or work.get("doi")
    return WorkRef(
        title=work.get("title") or None,
        openalex=_tail(ids.get("openalex") or work.get("id")),
        pmid=_tail(ids.get("pmid")),
        pmcid=pmcid,
        doi=re.sub(r"^https?://(dx\.)?doi\.org/", "", doi) if doi else None,
    )


def _tail(url: str | None) -> str | None:
    """Last path segment of an identifier URL, e.g. https://openalex.org/W1 -> W1."""
    return url.rstrip("/").rsplit("/", 1)[-1] if url else None
