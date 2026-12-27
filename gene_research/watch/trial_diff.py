"""Trial diff engine: normalize a ClinicalTrials.gov v2 record and diff two versions.

Pure functions, no I/O. Every change names the registry field it comes from (`locator`), so
together with the two stored version IDs it is verifiable evidence in its own right. Values
are copied from the registry as they are; a field the record does not contain is None.
"""

import hashlib
import json
import re
from datetime import date
from typing import Any, Literal

from pydantic import Field

from ..models import Record

ChangeType = Literal[
    "status_change",
    "phase_change",
    "enrollment_change",
    "date_shift",
    "date_type_change",
    "date_change",
    "results_posted",
    "outcome_added",
    "outcome_removed",
    "outcome_modified",
    "eligibility_change",
    "intervention_change",
    "site_count_change",
]

STATUS = "protocolSection.statusModule"
LOCATORS = {
    "overall_status": f"{STATUS}.overallStatus",
    "why_stopped": f"{STATUS}.whyStopped",
    "phases": "protocolSection.designModule.phases",
    "enrollment": "protocolSection.designModule.enrollmentInfo",
    "start_date": f"{STATUS}.startDateStruct",
    "primary_completion_date": f"{STATUS}.primaryCompletionDateStruct",
    "completion_date": f"{STATUS}.completionDateStruct",
    "results_first_posted": f"{STATUS}.resultsFirstPostDateStruct.date",
    "has_results": "hasResults",
    "primary_outcomes": "protocolSection.outcomesModule.primaryOutcomes",
    "secondary_outcomes": "protocolSection.outcomesModule.secondaryOutcomes",
    "interventions": "protocolSection.armsInterventionsModule.interventions",
    "minimum_age": "protocolSection.eligibilityModule.minimumAge",
    "maximum_age": "protocolSection.eligibilityModule.maximumAge",
    "sex": "protocolSection.eligibilityModule.sex",
    "site_count": "protocolSection.contactsLocationsModule.locations",
}
DATE_FIELDS = ("start_date", "primary_completion_date", "completion_date")
ELIGIBILITY_FIELDS = ("minimum_age", "maximum_age", "sex")
REGISTRY_DATE = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$")


class TrialChange(Record):
    change_type: ChangeType
    field: str = Field(description="Tracked field name.")
    locator: str = Field(description="Registry field path (CT.gov v2), with an outcome index.")
    old: Any = None
    new: Any = None
    detail: dict = Field(default_factory=dict)

    def summary(self) -> str:
        if self.change_type == "date_shift":
            return f"{self.field} moved {self.detail['days']:+d} days ({self.old} -> {self.new})"
        if self.change_type in {"outcome_added", "outcome_removed", "outcome_modified"}:
            return f"{self.change_type.replace('_', ' ')}: {self.detail['measure']}"
        return f"{self.field}: {_short(self.old)} -> {_short(self.new)}"


def _short(value) -> str:
    if value is None:
        return "not stated"
    if isinstance(value, dict):
        return ", ".join(f"{key} {item}" for key, item in value.items() if item is not None)
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "none"
    return str(value)


def _date(struct: dict | None) -> dict | None:
    if not struct or not struct.get("date"):
        return None
    return {"date": struct["date"], "type": struct.get("type")}


def _outcomes(rows: list[dict] | None) -> list[dict]:
    return [
        {
            "measure": row.get("measure"),
            "time_frame": row.get("timeFrame"),
            "description": row.get("description"),
        }
        for row in rows or []
    ]


def tracked_fields(row: dict) -> dict:
    """The tracked field set of one full CT.gov v2 study record."""
    protocol = row["protocolSection"]
    identity = protocol["identificationModule"]
    status = protocol.get("statusModule", {})
    design = protocol.get("designModule", {})
    eligibility = protocol.get("eligibilityModule", {})
    outcomes = protocol.get("outcomesModule", {})
    arms = protocol.get("armsInterventionsModule", {})
    locations = protocol.get("contactsLocationsModule")
    enrollment = design.get("enrollmentInfo")
    return {
        "trial_id": identity["nctId"],
        "title": identity.get("briefTitle"),
        "overall_status": status.get("overallStatus"),
        "why_stopped": status.get("whyStopped"),
        "phases": sorted(design.get("phases", [])),
        "enrollment": {"count": enrollment.get("count"), "type": enrollment.get("type")}
        if enrollment
        else None,
        "start_date": _date(status.get("startDateStruct")),
        "primary_completion_date": _date(status.get("primaryCompletionDateStruct")),
        "completion_date": _date(status.get("completionDateStruct")),
        "results_first_posted": (status.get("resultsFirstPostDateStruct") or {}).get("date"),
        "has_results": bool(row.get("hasResults")),
        "primary_outcomes": _outcomes(outcomes.get("primaryOutcomes")),
        "secondary_outcomes": _outcomes(outcomes.get("secondaryOutcomes")),
        "interventions": sorted(
            (
                {"type": item.get("type"), "name": item.get("name")}
                for item in arms.get("interventions", [])
            ),
            key=lambda item: (item["name"] or "", item["type"] or ""),
        ),
        "minimum_age": eligibility.get("minimumAge"),
        "maximum_age": eligibility.get("maximumAge"),
        "sex": eligibility.get("sex"),
        # None when the record has no locations module, not zero sites.
        "site_count": len(locations.get("locations", [])) if locations is not None else None,
        "last_update_posted": (status.get("lastUpdatePostDateStruct") or {}).get("date"),
    }


def content_hash(fields: dict) -> str:
    """Hash of the tracked fields, ignoring the last-update stamp (it changes on every edit)."""
    tracked = {key: value for key, value in fields.items() if key != "last_update_posted"}
    return hashlib.sha256(json.dumps(tracked, sort_keys=True).encode()).hexdigest()


def parse_registry_date(value: str) -> tuple[date, bool]:
    """A CT.gov date ("2026-03" or "2026-03-15") and whether it has day precision."""
    match = REGISTRY_DATE.match(value)
    if not match:
        raise ValueError(f"Unexpected registry date {value!r}")
    year, month, day = match.groups()
    return date(int(year), int(month), int(day or 1)), day is not None


def _measure_key(outcome: dict) -> str:
    return " ".join((outcome["measure"] or "").casefold().split())


def diff(old: dict, new: dict) -> list[TrialChange]:
    """Typed changes from version `old` to version `new` of the same trial."""
    if old["trial_id"] != new["trial_id"]:
        raise ValueError("Cannot diff two different trials")
    changes = []

    def add(change_type, name, old_value, new_value, locator=None, **detail):
        changes.append(
            TrialChange(
                change_type=change_type,
                field=name,
                locator=locator or LOCATORS[name],
                old=old_value,
                new=new_value,
                detail=detail,
            )
        )

    if old["overall_status"] != new["overall_status"]:
        add(
            "status_change",
            "overall_status",
            old["overall_status"],
            new["overall_status"],
            why_stopped=new["why_stopped"],
            phases=new["phases"],
        )
    elif old["why_stopped"] != new["why_stopped"]:
        add("status_change", "why_stopped", old["why_stopped"], new["why_stopped"])
    if old["phases"] != new["phases"]:
        add("phase_change", "phases", old["phases"], new["phases"])
    if old["enrollment"] != new["enrollment"]:
        add("enrollment_change", "enrollment", old["enrollment"], new["enrollment"])
    for name in DATE_FIELDS:
        before, after = old[name], new[name]
        if before == after:
            continue
        if before and after and before["date"] != after["date"]:
            (start, start_day), (end, end_day) = (
                parse_registry_date(before["date"]),
                parse_registry_date(after["date"]),
            )
            add(
                "date_shift",
                name,
                before["date"],
                after["date"],
                days=(end - start).days,
                precision="day" if start_day and end_day else "month",
                old_type=before["type"],
                new_type=after["type"],
            )
        elif before and after:
            add("date_type_change", name, before["type"], after["type"], date=after["date"])
        else:
            add("date_change", name, before, after)  # a date was added or removed
    if (new["results_first_posted"] and not old["results_first_posted"]) or (
        new["has_results"] and not old["has_results"]
    ):
        add(
            "results_posted",
            "results_first_posted",
            old["results_first_posted"],
            new["results_first_posted"],
            has_results=new["has_results"],
        )
    for name, kind in (("primary_outcomes", "primary"), ("secondary_outcomes", "secondary")):
        before = {_measure_key(item): (index, item) for index, item in enumerate(old[name])}
        after = {_measure_key(item): (index, item) for index, item in enumerate(new[name])}
        for key, (index, item) in after.items():
            locator = f"{LOCATORS[name]}[{index}]"
            if key not in before:
                add("outcome_added", name, None, item, locator, kind=kind, measure=item["measure"])
            elif before[key][1] != item:
                add(
                    "outcome_modified",
                    name,
                    before[key][1],
                    item,
                    locator,
                    kind=kind,
                    measure=item["measure"],
                )
        for key, (index, item) in before.items():
            if key not in after:
                locator = f"{LOCATORS[name]}[{index}]"
                add(
                    "outcome_removed", name, item, None, locator, kind=kind, measure=item["measure"]
                )
    for name in ELIGIBILITY_FIELDS:
        if old[name] != new[name]:
            add("eligibility_change", name, old[name], new[name])
    if old["interventions"] != new["interventions"]:
        add("intervention_change", "interventions", old["interventions"], new["interventions"])
    if old["site_count"] != new["site_count"]:
        add("site_count_change", "site_count", old["site_count"], new["site_count"])
    return changes
