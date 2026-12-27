"""bioRxiv and medRxiv preprints posted in a date window, filtered for relevance to a disease.

The details endpoint has no keyword search, so the whole window is paged (30 records per
page) and filtered locally on title and abstract by the caller's test.
"""

from collections.abc import Callable
from datetime import date

from ..http import HttpGateway
from ..models import SourceRecord

BIORXIV = "https://api.biorxiv.org"
SERVERS = {"biorxiv": "bioRxiv", "medrxiv": "medRxiv"}
MAX_PAGES = 200


def preprints(
    gateway: HttpGateway,
    start: date,
    end: date,
    relevant: Callable[[str], bool],
    server: str = "biorxiv",
    max_pages: int = MAX_PAGES,
) -> list[SourceRecord]:
    if server not in SERVERS:
        raise ValueError(f"Expected one of {', '.join(SERVERS)}")
    if start > end:
        raise ValueError("The window start must not be after its end")
    studies, cursor = [], 0
    for _ in range(max_pages):
        payload = gateway.get(
            f"{BIORXIV}/details/{server}/{start.isoformat()}/{end.isoformat()}/{cursor}"
        ).json()
        rows = payload["collection"]
        if not rows:
            return studies
        studies.extend(parse_rows(rows, server, relevant))
        message = payload["messages"][0]
        cursor = int(message["cursor"]) + int(message["count"])
        if cursor >= int(message["total"]):
            return studies
    raise ValueError(
        f"The {SERVERS[server]} window {start}..{end} exceeds {max_pages} pages; narrow it."
    )


def parse_rows(
    rows: list[dict], server: str, relevant: Callable[[str], bool]
) -> list[SourceRecord]:
    return [
        SourceRecord(
            title=row["title"],
            source=SERVERS[server],
            doi=row["doi"],
            url=f"https://www.{server}.org/content/{row['doi']}v{row['version']}",
            abstract=row.get("abstract") or None,
        )
        for row in rows
        if relevant(f"{row['title']} {row.get('abstract') or ''}")
    ]
