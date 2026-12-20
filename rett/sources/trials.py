import re

from ..http import HttpGateway
from ..models import Population, Study

TRIALS = "https://clinicaltrials.gov/api/v2"


def search(gateway: HttpGateway, query: str, limit: int = 12) -> list[Study]:
    data = gateway.get(f"{TRIALS}/studies", {"query.term": query, "pageSize": limit}).json()
    return [parse_study(row) for row in data.get("studies", [])]


def parse_study(row: dict) -> Study:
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
    return Study(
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


def details(gateway: HttpGateway, nct_id: str) -> dict:
    if not re.fullmatch(r"NCT[0-9]{8}", nct_id):
        raise ValueError("Expected an NCT trial ID")
    return gateway.get(f"{TRIALS}/studies/{nct_id}").json()
