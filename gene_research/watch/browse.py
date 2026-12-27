"""Read side of the weekly watch for the web app: the week timeline and one week's detail.

Everything shown comes from what the watch stored: each step's JSON result (`watch_step`),
the typed trial changes, the materiality events and the digest file. Nothing here writes or
calls a source. A week whose run is unfinished shows the steps it completed.
"""

from datetime import datetime
from pathlib import Path
from typing import Any

from ..diseases import DEFAULT_DISEASE
from ..models import Record
from . import runner, store
from .digest import CLASSES, listing
from .trial_diff import TrialChange

STEP_NAMES = [name for name, _ in runner.STEPS]
# Escalated and failed escalations both started a research run.
RAN = {"escalated", "escalation_failed"}


class WeekSummary(Record):
    disease: str
    week: str
    started_at: datetime
    finished_at: datetime | None
    status: str  # "finished", "failed" (a step failed, run not finished) or "unfinished"
    steps_done: list[str]
    failed_steps: list[dict[str, Any]]  # {"step", "error"}
    new_records: dict[str, int] | None  # publication status -> count; None before the poll
    first_registry: dict[str, int]  # registry label -> records stored by its first poll
    updated_records: int | None
    org_updates: int | None
    trials_refreshed: int | None
    baseline: bool | None
    trial_changes: dict[str, int]  # {"changes", "trials"}
    extraction: dict[str, Any] | None
    events: dict[str, int] | None  # status -> count
    escalation: dict[str, Any] | None  # {"runs", "cost_usd"}
    sources: dict[str, dict[str, Any]]  # source -> {"label", "status", "results", ...}
    failed_sources: list[str]


class WeekDetail(Record):
    summary: WeekSummary
    coverage: list[dict[str, Any]]
    new_records: list[dict[str, Any]]
    updated_records: list[dict[str, Any]]
    org_items: list[dict[str, Any]]
    trials: dict[str, Any] | None
    trial_changes: list[dict[str, Any]]
    extraction: dict[str, Any] | None
    relations: list[dict[str, Any]] | None
    events: list[dict[str, Any]] | None
    watermarks: dict[str, Any] | None
    digest: str | None  # the Markdown digest, None until written
    digest_name: str | None


def _results(row: dict) -> dict:
    return {name: step["result"] for name, step in row["steps"].items() if step["status"] == "done"}


def _sources(results: dict) -> dict[str, dict[str, Any]]:
    """Per configured source: its window, poll status, result and new counts."""
    windows = results.get("windows", {}).get("windows", {})
    polls = results.get("poll", {}).get("polls", {})
    trials = results.get("trials")
    out = {}
    for source, window in windows.items():
        poll = trials if source == "clinicaltrials" else polls.get(source)
        out[source] = {
            "label": runner.SOURCE_LABELS.get(source, source),
            "status": poll["status"] if poll else "not run",
            "results": poll.get("results") if poll else None,
            "new": len(poll.get("new", [])) if poll else None,
            "error": poll.get("error") if poll else None,
            "first_poll": window["first_poll"],
            "start": window["start"],
            "end": window["end"],
        }
    return out


def _listing(results: dict) -> dict | None:
    if "poll" not in results or "trials" not in results:
        return None
    return listing(results)


def summarize(row: dict, changes: dict[str, int] | None = None) -> WeekSummary:
    results = _results(row)
    steps = row["steps"]
    failed = [
        {"step": name, "error": step["error"]}
        for name, step in steps.items()
        if step["status"] == "failed"
    ]
    if row["finished_at"]:
        status = "finished"
    else:
        status = "failed" if failed else "unfinished"
    listed = _listing(results)
    by_class = None
    if listed:
        by_class = {name: 0 for name, _, _ in CLASSES} | {"unclassified": 0}
        for item in listed["new_records"]:
            by_class[item["publication_status"] or "unclassified"] += 1
    polls = results.get("poll", {}).get("polls", {})
    trials = results.get("trials", {})
    extract = results.get("extract")
    events = (results.get("escalate") or results.get("materiality") or {}).get("events")
    escalate = results.get("escalate")
    return WeekSummary(
        disease=row["disease"],
        week=row["week"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        status=status,
        steps_done=[name for name in STEP_NAMES if name in results],
        failed_steps=failed,
        new_records=by_class,
        first_registry=listed["first_registry"] if listed else {},
        updated_records=(
            sum(
                1
                for poll in polls.values()
                for item in poll.get("updated", [])
                if "identifier" in item
            )
            if "poll" in results
            else None
        ),
        org_updates=len(listed["org_items"]) if listed else None,
        trials_refreshed=trials.get("results") if "trials" in results else None,
        baseline=trials.get("baseline") if "trials" in results else None,
        trial_changes=changes or {"changes": 0, "trials": 0},
        extraction=(
            {
                "accepted": len(extract["accepted"]),
                "quarantined": len(extract["quarantined"]),
                "failed": len(extract["failed"]),
                "not_extracted": len(extract["overflow"]),
                "cost_usd": extract["cost_usd"],
            }
            if extract
            else None
        ),
        events=(
            {
                name: sum(event["status"] == name for event in events)
                for name in sorted({event["status"] for event in events})
            }
            if events is not None
            else None
        ),
        escalation=(
            {"runs": escalate["runs"], "cost_usd": escalate["cost_usd"]} if escalate else None
        ),
        sources=_sources(results),
        failed_sources=listed["failed_sources"] if listed else [],
    )


def list_weeks(url: str, disease: str) -> list[WeekSummary]:
    changes = store.change_counts(url, disease)
    return [summarize(row, changes.get(row["week"])) for row in store.week_runs(url, disease)]


def _digest(disease: str, week: str, reports: Path | None) -> tuple[str | None, str | None]:
    """The week's digest, read by name from the reports folder (never a stored path)."""
    root = reports or runner.REPORTS
    path = root / disease / f"{week}.md"
    if disease == DEFAULT_DISEASE and not path.exists():
        path = root / f"{week}.md"  # weeks written before each disease had its folder
    if not path.exists():
        return None, None
    return path.read_text(encoding="utf-8"), path.name


def _with_study(items: list[dict], ids: dict[str, int], key: str = "identifier") -> list[dict]:
    return [item | {"study_id": item.get("study_id") or ids.get(item.get(key))} for item in items]


def _event_identifier(event: dict) -> str:
    """The record an event concerns; a contradiction's subject is a composite key."""
    fact = (event.get("facts") or [{}])[0]  # facts grouped under one subject share it
    return fact.get("trial_id") or fact.get("identifier") or event["subject"]


def week_detail(
    url: str, disease: str, week: str, reports: Path | None = None
) -> WeekDetail | None:
    """One recorded week, or None. Raises OSError when the digest cannot be read."""
    [row] = store.week_runs(url, disease, week) or [None]
    if row is None:
        return None
    results = _results(row)
    changes = [
        item | {"summary": TrialChange.model_validate(item["change"]).summary()}
        for item in store.week_trial_changes(url, disease, week)
    ]
    trials_changed = {
        "changes": len(changes),
        "trials": len({item["trial_id"] for item in changes}),
    }
    listed = _listing(results)
    polls = results.get("poll", {}).get("polls", {})
    updated = [
        item for poll in polls.values() for item in poll.get("updated", []) if "identifier" in item
    ]
    events = (results.get("escalate") or results.get("materiality") or {}).get("events")
    identifiers = [item["trial_id"] for item in changes] + [
        _event_identifier(event) for event in events or []
    ]
    ids = store.study_ids_for(url, identifiers)
    digest, digest_name = _digest(disease, week, reports)
    summary = summarize(row, trials_changed)
    return WeekDetail(
        summary=summary,
        coverage=[{"source": source} | item for source, item in summary.sources.items()],
        new_records=listed["new_records"] if listed else [],
        updated_records=updated,
        org_items=listed["org_items"] if listed else [],
        trials=results.get("trials"),
        trial_changes=_with_study(changes, ids, "trial_id"),
        extraction=results.get("extract"),
        relations=results["compare"]["relations"] if "compare" in results else None,
        events=(
            [event | {"study_id": ids.get(_event_identifier(event))} for event in events]
            if events is not None
            else None
        ),
        watermarks=results.get("watermarks"),
        digest=digest,
        digest_name=digest_name,
    )


def list_events(url: str, disease: str, status: str | None = None) -> list[dict]:
    """Materiality events across weeks, with the study each concerns when it is stored."""
    rows = store.events(url, disease, status)
    ids = store.study_ids_for(url, [_event_identifier(row) for row in rows])
    return [row | {"study_id": ids.get(_event_identifier(row))} for row in rows]
