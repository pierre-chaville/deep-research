"""EU Clinical Trials Information System (CTIS) public records.

CTIS publishes no documented API. These endpoints are the JSON API behind the public portal
(https://euclinicaltrials.eu), checked against live responses on 2026-12-20. Treat a change
in their shape as a source failure, never as an empty result.
"""

import re

from ..http import HttpGateway
from ..models import Population, SourceRecord

CTIS = "https://euclinicaltrials.eu/ctis-public-api"
PORTAL = "https://euclinicaltrials.eu/search-for-clinical-trials/?lang=en&EUCT="
CT_NUMBER = re.compile(r"^\d{4}-\d{6}-\d{2}-\d{2}$")
PAGE = 50


def search(gateway: HttpGateway, condition: str, max_pages: int = 20) -> list[SourceRecord]:
    """Trials whose medical condition matches `condition`, newest decision first."""
    studies = []
    for page in range(1, max_pages + 1):
        payload = gateway.post(
            f"{CTIS}/search",
            {
                "pagination": {"page": page, "size": PAGE},
                "sort": {"property": "decisionDate", "direction": "DESC"},
                "searchCriteria": {
                    "containAll": None,
                    "containAny": None,
                    "containNot": None,
                    "medicalCondition": condition,
                },
            },
        ).json()
        studies.extend(parse_row(row) for row in payload["data"])
        if not payload["pagination"]["nextPage"]:
            return studies
    raise ValueError(f"More than {max_pages} pages of CTIS trials; narrow the condition.")


def parse_row(row: dict) -> SourceRecord:
    ct_number = row["ctNumber"]
    if not CT_NUMBER.match(ct_number):
        raise ValueError(f"Unexpected CTIS trial number {ct_number!r}")
    enrolled = row.get("totalNumberEnrolled")
    return SourceRecord(
        title=row["ctTitle"],
        source="CTIS",
        trial_id=ct_number,
        url=f"{PORTAL}{ct_number}",
        phase=row.get("trialPhase") or None,
        population=Population(
            # CTIS reports age groups (e.g. "18-64 years"), not the eligibility range.
            age_range=row.get("ageGroup") or None,
            sex=row.get("gender") or None,
            sample_size=int(enrolled)
            if isinstance(enrolled, str) and enrolled.isdecimal()
            else None,
        ),
    )


def details(gateway: HttpGateway, ct_number: str) -> dict:
    """Full public record of one trial, for snapshots and diffing."""
    if not CT_NUMBER.match(ct_number):
        raise ValueError("Expected a CTIS trial number such as 2024-500000-00-00")
    record = gateway.get(f"{CTIS}/retrieve/{ct_number}").json()
    if record.get("ctNumber") != ct_number:
        raise ValueError("The CTIS response does not match the requested trial number.")
    return record
