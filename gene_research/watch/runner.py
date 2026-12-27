"""Module C: the weekly watch, a fixed list of idempotent steps.

Each step's result is stored in `watch_step` (JSON), so a rerun of the same ISO week skips
the steps that finished and resumes at the first that did not. Steps:

1. windows      per source: [watermark - overlap, now], or the first window for a new source
2. poll         literature, preprints, CTIS and organization pages -> saved, deduplicated
3. trials       refresh every tracked ClinicalTrials.gov record -> versions -> typed changes
4. extract      new publications and preprints through Module B, within the weekly budget
5. compare      new findings against stored ones (deterministic: reinforces/challenges/...)
6. materiality  declarative rules -> materiality_event
7. escalate     bounded Module A runs for events, within the weekly escalation budget
8. digest       weekly_reports/<disease>/YYYY-WW.md
9. watermarks   advanced only for sources whose poll succeeded

Each disease has its own weeks, watermarks, trial history and events, and its own weekly
budgets; `max_cost_all_diseases_usd` caps what the watches of one week spend together.

Model calls happen only in `extract` and `escalate`, through injected callables, so the
watch itself is deterministic and testable without a provider.
"""

import json
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from ..database import ROOT, SavedRecord, save_org_updates, save_studies
from ..diseases import DiseaseProfile
from ..extraction import ExtractionError, evidence_identifier, publication_status
from ..llm import LLMError
from ..models import OrgUpdate, SourceRecord
from ..pipeline import SOURCE_ERRORS, RunSummary, describe_error
from ..sources import Sources
from ..sources.trials import parse_study
from . import digest, store
from .rules import EscalationLimits, Rule, evaluate, relate
from .trial_diff import TrialChange, diff, tracked_fields

CONFIG_FILE = ROOT / "config" / "watch.toml"
REPORTS = ROOT / "weekly_reports"
WATCH_RUNS = ROOT / "watch_runs"
LITERATURE_SOURCES = {"pubmed", "europe-pmc", "biorxiv", "medrxiv"}
ORG_SOURCES = {"rsrt", "irsf"}
ALL_SOURCES = [*sorted(LITERATURE_SOURCES), "ctis", *sorted(ORG_SOURCES), "clinicaltrials"]
SOURCE_LABELS = {
    "pubmed": "PubMed",
    "europe-pmc": "Europe PMC",
    "biorxiv": "bioRxiv",
    "medrxiv": "medRxiv",
    "ctis": "CTIS",
    "rsrt": "RSRT",
    "irsf": "IRSF",
    "clinicaltrials": "ClinicalTrials.gov",
}


@dataclass(frozen=True)
class WatchConfig:
    disease: DiseaseProfile
    overlap_days: int
    first_window_days: int
    sources: list[str]
    max_tracked_details: int
    extraction_max_records: int
    extraction_max_cost_usd: float
    escalation_max_runs: int
    escalation_max_cost_usd: float
    escalation_preset: EscalationLimits
    max_cost_all_diseases_usd: float  # per week, extraction and escalations together


def load_config(disease: DiseaseProfile, path: Path = CONFIG_FILE) -> WatchConfig:
    with path.open("rb") as file:
        raw = tomllib.load(file)
    # Organization sources belong to a disease, so its profile names them.
    unknown = set(raw["sources"]) - (set(ALL_SOURCES) - ORG_SOURCES)
    if unknown:
        raise ValueError(f"Unknown watch sources in {path}: {', '.join(sorted(unknown))}")
    return WatchConfig(
        disease=disease,
        overlap_days=raw["overlap_days"],
        first_window_days=raw["first_window_days"],
        sources=[*raw["sources"], *disease.watch.organization_sources],
        max_tracked_details=raw["max_tracked_details"],
        extraction_max_records=raw["extraction"]["max_records"],
        extraction_max_cost_usd=raw["extraction"]["max_cost_usd"],
        escalation_max_runs=raw["escalation"]["max_runs"],
        escalation_max_cost_usd=raw["escalation"]["max_cost_usd"],
        escalation_preset=EscalationLimits.model_validate(raw["escalation"]["preset"]),
        max_cost_all_diseases_usd=raw["max_cost_all_diseases_usd"],
    )


@dataclass(frozen=True)
class EscalationResult:
    run_id: str
    stop_reason: str
    cost_usd: float
    report_path: Path
    report_accepted: bool  # False: the run ended with the deterministic fallback report


# extractor(snapshot_id) runs Module B on one stored snapshot.
Extractor = Callable[[int], RunSummary]
# escalator(question, sub_questions, limits) runs a bounded Module A investigation.
Escalator = Callable[[str, list[str], EscalationLimits], EscalationResult]


@dataclass
class Watch:
    url: str
    sources: Sources
    week: str
    now: datetime
    config: WatchConfig
    rules: list[Rule]
    extractor: Extractor | None = None  # None: extraction disabled (listed as overflow)
    escalator: Escalator | None = None  # None: escalation disabled (events listed)
    dry_run: bool = False
    reports: Path = REPORTS
    disabled: dict[str, str] = field(default_factory=dict)  # why extract/escalate are off

    @property
    def disease(self) -> str:
        return self.config.disease.id


def run_folder(disease: str, week: str) -> Path:
    """Trace and process log of one disease's week."""
    return WATCH_RUNS / disease / week


def iso_week(moment: datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


def week_bounds(week: str) -> tuple[datetime, datetime]:
    """[Monday 00:00 UTC, next Monday 00:00 UTC) of an ISO week such as 2026-W52."""
    try:
        year, number = week.split("-W")
        monday = date.fromisocalendar(int(year), int(number), 1)
    except ValueError:
        raise ValueError(f"Expected an ISO week such as 2026-W52, got {week!r}") from None
    start = datetime.combine(monday, time(), UTC)
    return start, start + timedelta(days=7)


def _jsonable(value):
    """What is stored is what a resumed run reads back, so both paths see the same data."""
    return json.loads(json.dumps(value, default=str))


# Step 1.
def step_windows(watch: Watch, results: dict) -> dict:
    week_start, week_end = week_bounds(watch.week)
    if watch.now < week_start:
        raise ValueError(f"Week {watch.week} has not started yet.")
    end = min(watch.now, week_end)
    marks = store.watermarks(watch.url, watch.disease)
    windows = {}
    for source in watch.config.sources:
        if mark := marks.get(source):
            start = mark - timedelta(days=watch.config.overlap_days)
        else:
            start = end - timedelta(days=watch.config.first_window_days)
        windows[source] = {
            "start": min(start, end).isoformat(),
            "end": end.isoformat(),
            "first_poll": source not in marks,
        }
    # Fixed here, like the windows, so a resumed week judges "new" the same way.
    cutoff = store.records_cutoff(watch.url, watch.disease, watch.week)
    return {"windows": windows, "new_after": cutoff.isoformat() if cutoff else None}


def _new_after(results: dict) -> datetime | None:
    cutoff = results["windows"].get("new_after")
    return datetime.fromisoformat(cutoff) if cutoff else None


def _after(moment: datetime | None, cutoff: datetime | None) -> bool:
    """Stored after the cutoff; a moment that cannot be read counts as new."""
    return cutoff is None or moment is None or moment > cutoff


def _classify(watch: Watch, results: dict, records, saved) -> tuple[list, list]:
    """(new, updated) items. New: first stored for this disease after the cutoff. Updated: an
    older study whose current snapshot was first stored after it. Judged from storage times,
    not from whether this call inserted the row, so records saved by a dry run, an
    interrupted attempt or a search in the web app since the last week still count."""
    cutoff = _new_after(results)
    first = store.study_first_collected(watch.url, watch.disease, [s.study_id for s in saved])
    stored = store.snapshot_observed(watch.url, [s.snapshot_id for s in saved])
    new, updated = [], []
    for record, item in zip(records, saved, strict=True):
        if _after(first.get(item.study_id), cutoff):
            new.append(_record_item(record, item))
        elif _after(stored.get(item.snapshot_id), cutoff):
            updated.append(_record_item(record, item))
    return new, updated


def _window(results: dict, source: str) -> tuple[datetime, datetime]:
    window = results["windows"]["windows"][source]
    return datetime.fromisoformat(window["start"]), datetime.fromisoformat(window["end"])


def _record_item(record: SourceRecord, saved: SavedRecord) -> dict:
    return {
        "identifier": evidence_identifier(record),
        "title": record.title,
        "url": str(record.url),
        "source": record.source,
        "publication_status": publication_status(record),
        "snapshot_id": saved.snapshot_id,
        "study_id": saved.study_id,
    }


def _poll_literature(watch: Watch, source: str, start: datetime, end: datetime):
    disease = watch.config.disease
    if source == "pubmed":
        return watch.sources.pubmed_window(disease.watch.pubmed_query, start.date(), end.date())
    if source == "europe-pmc":
        query = disease.watch.europe_pmc_query
        return watch.sources.europe_pmc_window(query, start.date(), end.date())
    return watch.sources.preprints(start.date(), end.date(), disease.is_relevant, source)


# Step 2.
def step_poll(watch: Watch, results: dict) -> dict:
    polls = {}
    claimed: set[int] = set()  # studies already listed this week by an earlier source
    for source in watch.config.sources:
        if source == "clinicaltrials":
            continue  # the trials step polls and diffs ClinicalTrials.gov
        start, end = _window(results, source)
        try:
            if source in ORG_SOURCES:
                fetched = (
                    watch.sources.rsrt_updates(since=start.date())
                    if source == "rsrt"
                    else watch.sources.irsf_updates(since=start)
                )
            elif source == "ctis":
                fetched = watch.sources.ctis(watch.config.disease.watch.condition)
            else:
                fetched = _poll_literature(watch, source, start, end)
        except SOURCE_ERRORS as error:
            polls[source] = {"status": "failed", "error": describe_error(error), "results": 0}
            continue
        polls[source] = {"status": "ok", "results": len(fetched)} | (
            _save_org(watch, results, fetched)
            if source in ORG_SOURCES
            else _save_records(watch, results, fetched, claimed)
        )
    return {"polls": polls}


def _save(watch: Watch, records: list[SourceRecord]) -> list[SavedRecord]:
    return save_studies(watch.url, records, watch.config.disease.id)


def _save_records(
    watch: Watch, results: dict, records: list[SourceRecord], claimed: set[int]
) -> dict:
    """A study found by several sources (PubMed and Europe PMC) is listed, and extracted,
    once: under the first source that reports it."""
    new, updated = _classify(watch, results, records, _save(watch, records))
    new = [item for item in new if item["study_id"] not in claimed]
    updated = [item for item in updated if item["study_id"] not in claimed]
    claimed.update(item["study_id"] for item in new + updated)
    return {"new": new, "updated": updated}


def _org_status(first: datetime | None, latest: datetime | None, cutoff) -> str:
    if _after(first, cutoff):
        return "new"
    return "changed" if _after(latest, cutoff) else "unchanged"


def _save_org(watch: Watch, results: dict, updates: list[OrgUpdate]) -> dict:
    save_org_updates(watch.url, updates)
    cutoff = _new_after(results)
    observed = store.org_observed(watch.url, [(u.source, u.external_id) for u in updates])
    statuses = [
        _org_status(*observed.get((u.source, u.external_id), (None, None)), cutoff) for u in updates
    ]
    items = [
        {
            "source": update.source,
            "kind": update.kind,
            "title": update.title,
            "url": str(update.url),
            "published": update.published,
            "status": status,
        }
        for update, status in zip(updates, statuses, strict=True)
        if status != "unchanged"
    ]
    return {
        "new": [i for i in items if i["status"] == "new"],
        "updated": [i for i in items if i["status"] == "changed"],
    }


# Step 3.
def step_trials(watch: Watch, results: dict) -> dict:
    if "clinicaltrials" not in watch.config.sources:
        return {"status": "skipped", "results": 0}
    baseline = store.is_baseline(watch.url, watch.disease, watch.week)
    try:
        rows = watch.sources.trial_records(watch.config.disease.watch.condition)
    except SOURCE_ERRORS as error:
        return {"status": "failed", "error": describe_error(error), "results": 0}
    seen = {row["protocolSection"]["identificationModule"]["nctId"] for row in rows}
    outside = [
        trial for trial in store.tracked_trial_ids(watch.url, watch.disease) if trial not in seen
    ]
    refreshed, failed = outside[: watch.config.max_tracked_details], []
    for trial in refreshed:
        try:
            rows.append(watch.sources.trial_details(trial))
        except SOURCE_ERRORS as error:
            failed.append({"trial_id": trial, "error": describe_error(error)})
    records = [parse_study(row) for row in rows]
    new, _ = _classify(watch, results, records, _save(watch, records))
    changed = 0
    for row in rows:
        fields = tracked_fields(row)
        version, previous = store.save_trial_version(watch.url, watch.disease, watch.week, fields)
        if previous is not None:
            changes = diff(previous, fields)
            changed += bool(changes)
            store.save_trial_changes(
                watch.url, watch.week, fields["trial_id"], previous["version_id"], version, changes
            )
    return {
        "status": "ok",
        "results": len(rows),
        "baseline": baseline,
        "new": new,
        "trials_changed": changed,
        "failed": failed,
        "not_refreshed": outside[watch.config.max_tracked_details :],
    }


# Step 4.
def step_extract(watch: Watch, results: dict) -> dict:
    candidates = [
        item
        for source, poll in results["poll"]["polls"].items()
        if source in LITERATURE_SOURCES and poll["status"] == "ok"
        for item in poll["new"]
    ]
    outcome = {"accepted": [], "quarantined": [], "failed": [], "overflow": [], "cost_usd": 0.0}
    if watch.extractor is None:
        reason = watch.disabled.get("extract", "extraction disabled")
        outcome["overflow"] = [item | {"reason": reason} for item in candidates]
        return outcome
    budget = min(
        watch.config.extraction_max_cost_usd,
        watch.config.max_cost_all_diseases_usd
        - store.other_diseases_cost(watch.url, watch.disease, watch.week),
    )
    for item in candidates:
        if (
            len(outcome["accepted"]) + len(outcome["quarantined"])
            >= (watch.config.extraction_max_records)
            or outcome["cost_usd"] >= budget
        ):
            outcome["overflow"].append(item | {"reason": "weekly extraction budget reached"})
            continue
        try:
            summary = watch.extractor(item["snapshot_id"])
        except (ExtractionError, LLMError, *SOURCE_ERRORS) as error:
            outcome["failed"].append(item | {"error": describe_error(error)})
            continue
        outcome["cost_usd"] += summary.cost_usd or 0.0
        status = "quarantined" if summary.status == "quarantined" else "accepted"
        outcome[status].append(item | {"run_id": summary.run_id, "reason": summary.reason})
    return outcome


def _compact(finding: dict) -> dict:
    keys = ("run_id", "ordinal", "identifier", "title", "endpoint", "result", "significance")
    return {key: finding.get(key) for key in keys}


# Step 5.
def step_compare(watch: Watch, results: dict) -> dict:
    run_ids = [item["run_id"] for item in results["extract"]["accepted"]]
    if not run_ids:
        return {"relations": [], "extractions": []}
    new = store.findings(watch.url, watch.disease, run_ids)
    relations = [
        {
            "relation": item["relation"],
            "intervention": item["key"][0],
            "endpoint_domain": item["key"][1],
            "evidence_basis": item["key"][2],
            "new": _compact(item["new"]),
            "existing": [_compact(other) for other in item["existing"]],
        }
        for item in relate(new, store.findings(watch.url, watch.disease))
    ]
    extractions = {}
    for finding in new:
        entry = extractions.setdefault(
            finding["run_id"],
            {
                "run_id": finding["run_id"],
                "identifier": finding["identifier"],
                "title": finding["title"],
                "interventions": finding["interventions"],
                "modalities": finding["modalities"],
                "results": [],
            },
        )
        if finding.get("result"):
            entry["results"].append(_compact(finding))
    return {"relations": relations, "extractions": list(extractions.values())}


def _facts(watch: Watch, results: dict) -> list[dict]:
    facts = []
    for item in store.week_trial_changes(watch.url, watch.disease, watch.week):
        change = item["change"]
        facts.append(
            {
                "kind": "trial_change",
                "subject": item["trial_id"],
                "change_type": change["change_type"],
                "change": f"{change['field']}: {change['old']} -> {change['new']}",
                **{key: item[key] for key in ("trial_id", "title", "phases", "interventions")},
                **{key: item[key] for key in ("change_id", "from_version", "to_version")},
            }
        )
    if not results["trials"].get("baseline", True):
        # A trial already in the knowledge base before this week (from a search, or one
        # whose refresh failed earlier) is new to the version history, not a new registration.
        added = {item["identifier"] for item in results["trials"].get("new", [])}
        for row in store.first_seen_this_week(watch.url, watch.disease, watch.week):
            if row["trial_id"] not in added:
                continue
            fields = row["fields"]
            known = store.known_interventions(watch.url, watch.disease, row["trial_id"])
            names = [item["name"] for item in fields["interventions"] if item["name"]]
            facts.append(
                {
                    "kind": "new_trial",
                    "subject": row["trial_id"],
                    "trial_id": row["trial_id"],
                    "title": fields["title"],
                    "phases": fields["phases"],
                    "interventions": names,
                    "new_interventions": [
                        name for name in names if " ".join(name.casefold().split()) not in known
                    ],
                    "version_id": row["version_id"],
                }
            )
    for entry in results["compare"]["extractions"]:
        facts.append({"kind": "extraction", "subject": entry["identifier"], **entry})
    for relation in results["compare"]["relations"]:
        if relation["relation"] != "challenges":
            continue
        new = relation["new"]
        facts.append(
            {
                "kind": "contradiction",
                "subject": "|".join(
                    [
                        new["identifier"],
                        relation["intervention"],
                        relation["endpoint_domain"],
                        relation["evidence_basis"],
                    ]
                ),
                "identifier": new["identifier"],
                "title": new["title"],
                "other_identifiers": sorted({item["identifier"] for item in relation["existing"]}),
                **{key: relation[key] for key in ("intervention", "endpoint_domain")},
                "evidence_basis": relation["evidence_basis"],
            }
        )
    return facts


# Step 6.
def step_materiality(watch: Watch, results: dict) -> dict:
    events = evaluate(watch.rules, _facts(watch, results))
    details = {(event.rule_id, event.subject): event for event in events}
    if watch.dry_run:
        rows = [
            {"id": None, "status": "pending", **event.model_dump(exclude={"budget"})}
            for event in events
        ]
    else:
        rows = store.save_events(watch.url, watch.disease, watch.week, events)
    out = []
    for row in rows:
        event = details.get((row["rule_id"], row["subject"]))
        out.append(
            {key: row[key] for key in ("id", "rule_id", "subject", "question", "facts", "status")}
            | {
                "sub_questions": event.sub_questions if event else [],
                "budget": (event.budget or watch.config.escalation_preset).model_dump()
                if event
                else watch.config.escalation_preset.model_dump(),
            }
        )
    return {"events": out}


# Step 7.
def step_escalate(watch: Watch, results: dict) -> dict:
    events = [dict(event) for event in results["materiality"]["events"]]
    if not watch.dry_run:
        # A resumed step must see what earlier attempts already escalated.
        current = {
            row["id"]: row for row in store.save_events(watch.url, watch.disease, watch.week, [])
        }
        for event in events:
            row = current[event["id"]]
            event |= {
                "status": row["status"],
                "run_id": row["escalation_run_id"],
                "stop_reason": row["escalation_stop_reason"],
                "cost_usd": row["escalation_cost_usd"],
                "report_path": row["escalation_report_path"],
            }
    spent = sum(event.get("cost_usd") or 0.0 for event in events)
    elsewhere = results["extract"]["cost_usd"] + store.other_diseases_cost(
        watch.url, watch.disease, watch.week
    )
    runs = sum(event["status"] in {"escalated", "escalation_failed"} for event in events)
    for event in events:
        if event["status"] != "pending":
            continue
        limits = EscalationLimits.model_validate(event["budget"])
        if watch.escalator is None:
            event["status"] = "skipped_disabled"
            event["reason"] = watch.disabled.get("escalate", "escalation disabled")
        elif runs >= watch.config.escalation_max_runs or (
            spent + limits.max_cost_usd > watch.config.escalation_max_cost_usd
        ):
            event["status"] = "skipped_budget"
            event["reason"] = "weekly escalation budget reached"
        elif elsewhere + spent + limits.max_cost_usd > watch.config.max_cost_all_diseases_usd:
            event["status"] = "skipped_budget"
            event["reason"] = "weekly budget across all diseases reached"
        else:
            result = watch.escalator(event["question"], event["sub_questions"], limits)
            runs += 1
            spent += result.cost_usd
            failed = not result.report_accepted
            event |= {
                "status": "escalation_failed" if failed else "escalated",
                "run_id": result.run_id,
                "stop_reason": result.stop_reason,
                "cost_usd": result.cost_usd,
                "report_path": str(result.report_path),
            }
        if not watch.dry_run and event["id"] is not None:
            store.update_event(
                watch.url,
                event["id"],
                event["status"],
                event.get("run_id"),
                event.get("stop_reason"),
                event.get("cost_usd"),
                event.get("report_path"),
            )
    return {"events": events, "runs": runs, "cost_usd": spent}


# Step 8.
def step_digest(watch: Watch, results: dict) -> dict:
    folder = watch.reports / watch.disease
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{watch.week}.dry-run.md" if watch.dry_run else f"{watch.week}.md"
    path = folder / name
    reports = {}
    for event in results["escalate"]["events"]:
        if event.get("report_path") and Path(event["report_path"]).exists():
            reports[event["run_id"]] = Path(event["report_path"]).read_text(encoding="utf-8")
    changes = [
        item | {"summary": TrialChange.model_validate(item["change"]).summary()}
        for item in store.week_trial_changes(watch.url, watch.disease, watch.week)
    ]
    view = results | {"trial_changes": _jsonable(changes)}
    text = digest.render(watch.week, view, watch.config, watch.now, watch.dry_run, reports)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return {"path": str(path)}


def _source_ok(results: dict, source: str) -> bool:
    if source == "clinicaltrials":
        return results["trials"]["status"] == "ok"
    return results["poll"]["polls"].get(source, {}).get("status") == "ok"


# Step 9.
def step_watermarks(watch: Watch, results: dict) -> dict:
    if watch.dry_run:
        return {"advanced": {}, "kept": watch.config.sources, "reason": "dry run"}
    advanced = {
        source: _window(results, source)[1]
        for source in watch.config.sources
        if _source_ok(results, source)
    }
    store.advance_watermarks(watch.url, watch.disease, advanced)
    return {
        "advanced": {source: moment.isoformat() for source, moment in advanced.items()},
        "kept": [source for source in watch.config.sources if source not in advanced],
    }


STEPS = [
    ("windows", step_windows),
    ("poll", step_poll),
    ("trials", step_trials),
    ("extract", step_extract),
    ("compare", step_compare),
    ("materiality", step_materiality),
    ("escalate", step_escalate),
    ("digest", step_digest),
    ("watermarks", step_watermarks),
]


def run_week(watch: Watch) -> dict:
    """Run (or resume) the watch for `watch.week`. Returns every step's result.

    A dry run makes no model calls, records no steps and leaves the watermarks; it still
    saves the retrieved records and trial versions (idempotent writes to the knowledge base)
    and writes `weekly_reports/<disease>/YYYY-WW.dry-run.md`. Because "new" is judged from storage
    times against the previous week's run (`windows.new_after`), the real run of the week
    still reports what the dry run saved. Raises ValueError while another watch is running.
    """
    with store.exclusive_run(watch.url):
        return _run_steps(watch)


def _run_steps(watch: Watch) -> dict:
    results = {} if watch.dry_run else store.done_steps(watch.url, watch.disease, watch.week)
    if not watch.dry_run:
        store.start_run(watch.url, watch.disease, watch.week)
    for name, step in STEPS:
        if name in results:
            continue
        try:
            result = _jsonable(step(watch, results))
        except Exception as error:
            if not watch.dry_run:
                store.save_step(
                    watch.url, watch.disease, watch.week, name, None, describe_error(error)
                )
            raise
        results[name] = result
        if not watch.dry_run:
            store.save_step(watch.url, watch.disease, watch.week, name, result, None)
    if not watch.dry_run:
        store.finish_run(watch.url, watch.disease, watch.week, results["digest"]["path"])
    return results
