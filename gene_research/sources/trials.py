import re
from datetime import date

from ..http import HttpGateway
from ..models import Population, SourceRecord

TRIALS = "https://clinicaltrials.gov/api/v2"


def search(gateway: HttpGateway, query: str, limit: int = 12) -> list[SourceRecord]:
    data = gateway.get(f"{TRIALS}/studies", {"query.term": query, "pageSize": limit}).json()
    return [parse_study(row) for row in data.get("studies", [])]


def parse_study(row: dict) -> SourceRecord:
    protocol = row["protocolSection"]
    identity = protocol["identificationModule"]
    nct = identity["nctId"]
    design = protocol.get("designModule", {})
    eligibility = protocol.get("eligibilityModule", {})
    minimum, maximum = eligibility.get("minimumAge"), eligibility.get("maximumAge")
    if minimum and maximum:
        age_range = f"{minimum} – {maximum}"
    else:
        # A single bound is a limit, not an age: say which side it is on.
        age_range = f"{minimum} and older" if minimum else f"up to {maximum}" if maximum else None
    enrollment = design.get("enrollmentInfo", {})
    return SourceRecord(
        title=identity["briefTitle"],
        source="ClinicalTrials.gov",
        trial_id=nct,
        url=f"https://clinicaltrials.gov/study/{nct}",
        abstract=protocol.get("descriptionModule", {}).get("briefSummary"),
        study_type=design.get("studyType"),
        phase=", ".join(design.get("phases", [])) or None,
        population=Population(
            age_range=age_range,
            sex=eligibility.get("sex"),
            # ESTIMATED counts are planned enrollment, not participants.
            sample_size=enrollment.get("count") if enrollment.get("type") == "ACTUAL" else None,
        ),
    )


def records(
    gateway: HttpGateway,
    condition: str,
    updated_since: date | None = None,
    max_pages: int = 50,
) -> list[dict]:
    """Full registry records for a condition, optionally only those updated since a date."""
    params = {"query.cond": condition, "pageSize": 100, "countTotal": "true"}
    if updated_since:
        params["filter.advanced"] = (
            f"AREA[LastUpdatePostDate]RANGE[{updated_since.isoformat()},MAX]"
        )
    studies = []
    for _ in range(max_pages):
        page = gateway.get(f"{TRIALS}/studies", params).json()
        for row in page.get("studies", []):
            if not row["protocolSection"]["identificationModule"].get("nctId"):
                raise ValueError("ClinicalTrials.gov returned a record without an NCT ID")
            studies.append(row)
        if not (token := page.get("nextPageToken")):
            return studies
        params = params | {"pageToken": token}
    raise ValueError(f"More than {max_pages} pages of trials; narrow the query.")


def details(gateway: HttpGateway, nct_id: str) -> dict:
    if not re.fullmatch(r"NCT[0-9]{8}", nct_id):
        raise ValueError("Expected an NCT trial ID")
    return gateway.get(f"{TRIALS}/studies/{nct_id}").json()
