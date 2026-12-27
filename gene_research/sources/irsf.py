"""International Rett Syndrome Foundation (rettsyndrome.org) through its WordPress REST API.

News posts carry their text. Research-project and trial listings carry only a title, link,
dates and categories: their public pages have no body text (checked 2026-12-20).
"""

from datetime import UTC, datetime

from ..http import HttpGateway
from ..models import OrgUpdate
from .html_text import extract

IRSF = "https://www.rettsyndrome.org/wp-json/wp/v2"
# (REST base, kind, taxonomy REST base holding the item's categories)
TYPES = (
    ("posts", "post", "categories"),
    ("research-project", "research_project", "research-project-category"),
    ("trials", "trial_listing", "trial_phase"),
)
PAGE = 100  # WordPress per_page maximum


def updates(
    gateway: HttpGateway, since: datetime | None = None, max_pages: int = 20
) -> list[OrgUpdate]:
    """Posts, research projects and trial listings modified after `since` (all when None)."""
    found = []
    for rest_base, kind, taxonomy in TYPES:
        terms = {
            term["id"]: term["name"]
            for term in _paged(gateway, taxonomy, {"_fields": "id,name"}, max_pages)
        }
        params = {
            "orderby": "modified",
            "order": "desc",
            "_fields": f"id,date_gmt,modified_gmt,link,title,content,{taxonomy}",
        }
        if since:
            params["modified_after"] = since.astimezone(UTC).replace(tzinfo=None).isoformat()
        for row in _paged(gateway, rest_base, params, max_pages):
            found.append(parse_item(row, rest_base, kind, [terms[i] for i in row[taxonomy]]))
    return found


def parse_item(row: dict, rest_base: str, kind: str, categories: list[str]) -> OrgUpdate:
    title, _, _ = extract(row["title"]["rendered"])
    if not title:
        raise ValueError(f"IRSF {rest_base} {row['id']} has no title")
    content = (row.get("content") or {}).get("rendered") or ""
    return OrgUpdate(
        source="IRSF",
        external_id=f"{rest_base}/{row['id']}",
        kind=kind,
        url=row["link"],
        title=title,
        published=_gmt(row.get("date_gmt")),
        modified=_gmt(row.get("modified_gmt")),
        categories=categories,
        text=extract(content)[0],
    )


def _paged(gateway: HttpGateway, rest_base: str, params: dict, max_pages: int) -> list[dict]:
    rows = []
    for page in range(1, max_pages + 1):
        response = gateway.get(f"{IRSF}/{rest_base}", params | {"per_page": PAGE, "page": page})
        rows.extend(response.json())
        if page >= int(response.headers["x-wp-totalpages"]):
            return rows
    raise ValueError(f"More than {max_pages} pages of IRSF {rest_base}; narrow the window.")


def _gmt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value).replace(tzinfo=UTC) if value else None
