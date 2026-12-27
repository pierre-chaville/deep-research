"""Read side of research runs for the web app: run summaries and run detail.

Reads `runs/<run_id>/` (written by the orchestrator and its tools) and the scores in
`eval/results/`. Nothing here writes. A run may still be in progress while it is read: JSON
files are replaced atomically, and an unterminated last line of a JSONL log (a write in
progress) is left out rather than failing the read.
"""

import json
import re
import time
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..diseases import DEFAULT_DISEASE
from ..evaluation import RESULTS
from ..models import Record
from .records import Check, LedgerEntry, Plan, SearchLog, SpawnLog
from .workspace import RUN_ID, RUNS, Workspace

ACTIVE_SECONDS = 600  # an unfinished run that wrote within this window is shown as active
NOTE_JSON = re.compile(r"```json\n(.*)\n```", re.DOTALL)
# What a malformed or half-written run raises when read; the API maps these to an error.
READ_ERRORS = (OSError, ValueError, ValidationError, KeyError)


class RunSummary(Record):
    run_id: str
    disease: str  # disease profile ID
    question: str
    started_at: str
    status: str  # "finished", "active" or "unfinished" (no stop reason, no recent writes)
    stop_reason: str | None
    last_activity: float  # Unix time of the newest file in the run
    seeded_by: str | None
    cost_usd: float | None
    spawns: int | None
    ledger_entries: int
    sub_questions: int
    report_accepted: bool
    evaluations: list[dict[str, Any]]  # {"scenario", "passed"}


class Note(Record):
    name: str
    subagent: str
    number: int
    report: dict[str, Any] | None  # the sub-agent's structured report (model-written)
    text: str  # the note as stored, when its JSON block cannot be read


class RunDetail(Record):
    summary: RunSummary
    run: dict[str, Any]
    budget: dict[str, Any]
    plan: Plan | None
    waves: list[dict[str, Any]]
    spawns: list[SpawnLog]  # empty for runs recorded before spawns.jsonl existed
    notes: list[Note]
    ledger: list[LedgerEntry]
    checks: list[Check]
    contradictions: list[dict[str, Any]]
    searches: list[SearchLog]
    ingest_candidates: list[str]
    evaluations: list[dict[str, Any]]  # full scores
    graph_size: dict[str, int]


def _jsonl(ws: Workspace, name: str, model) -> list:
    text = ws.read_text(name)
    if text is None:
        return []
    lines = text.split("\n")
    complete = lines[:-1] if lines and lines[-1] else lines  # drop a line still being written
    return [model.model_validate_json(line) for line in complete if line.strip()]


def _evaluations(run_id: str, results: Path) -> list[dict]:
    scores = []
    for path in sorted(results.glob(f"{run_id}-*.json")):
        scores.append(json.loads(path.read_text(encoding="utf-8")))
    return scores


def _last_activity(root: Path) -> float:
    return max((path.stat().st_mtime for path in root.rglob("*") if path.is_file()), default=0.0)


def _summary(ws: Workspace, results: Path) -> RunSummary:
    run = ws.read_json("run.json", {})
    state, budget = ws.state(), ws.read_json("budget.json", {})
    plan = ws.read_json("plan.json")
    last = _last_activity(ws.root)
    stop = state.get("stop_reason")
    if stop:
        status = "finished"
    else:
        status = "active" if time.time() - last < ACTIVE_SECONDS else "unfinished"
    return RunSummary(
        run_id=ws.root.name,
        disease=run.get("disease", DEFAULT_DISEASE),  # as in diseases.run_disease
        question=run.get("question", ""),
        started_at=str(run.get("started_at", "")),
        status=status,
        stop_reason=stop,
        last_activity=last,
        seeded_by=run.get("seeded_by"),
        cost_usd=budget.get("cost_usd"),
        spawns=budget.get("spawns"),
        ledger_entries=len(_jsonl(ws, "evidence_ledger.jsonl", LedgerEntry)),
        sub_questions=len(plan["sub_questions"]) if plan else 0,
        report_accepted=bool(state.get("report_accepted")),
        evaluations=[
            {"scenario": score["scenario"], "passed": score["passed"]}
            for score in _evaluations(ws.root.name, results)
        ],
    )


def list_runs(runs: Path | None = None, results: Path | None = None) -> list[RunSummary]:
    """Every run under `runs`, newest first. Run IDs start with their UTC start time."""
    runs = runs or RUNS
    results = results or RESULTS
    if not runs.exists():
        return []
    names = sorted((path.name for path in runs.iterdir() if RUN_ID.match(path.name)), reverse=True)
    return [
        _summary(Workspace(runs / name), results)
        for name in names
        if (runs / name / "run.json").exists()
    ]


def _note(path: Path) -> Note:
    text = path.read_text(encoding="utf-8")
    subagent, _, number = path.stem.rpartition("-")
    report = None
    if match := NOTE_JSON.search(text):
        try:
            report = json.loads(match.group(1))
        except ValueError:
            report = None
    return Note(
        name=f"notes/{path.name}",
        subagent=subagent or path.stem,
        number=int(number) if number.isdecimal() else 0,
        report=report if isinstance(report, dict) else None,
        text=text,
    )


def run_detail(run_id: str, runs: Path | None = None, results: Path | None = None) -> RunDetail:
    """Raises FileNotFoundError for an unknown or malformed run ID."""
    runs = runs or RUNS
    results = results or RESULTS
    ws = Workspace.open(run_id, runs)
    plan = ws.read_text("plan.json")
    graph = ws.graph()
    notes = sorted(
        (_note(path) for path in (ws.root / "notes").glob("*.md")), key=lambda n: n.number
    )
    return RunDetail(
        summary=_summary(ws, results),
        run=ws.read_json("run.json", {}),
        budget=ws.read_json("budget.json", {}),
        plan=Plan.model_validate_json(plan) if plan else None,
        waves=ws.state().get("waves", []),
        spawns=_jsonl(ws, "spawns.jsonl", SpawnLog),
        notes=notes,
        ledger=_jsonl(ws, "evidence_ledger.jsonl", LedgerEntry),
        checks=_jsonl(ws, "checks.jsonl", Check),
        contradictions=ws.read_json("contradictions.json", []),
        searches=_jsonl(ws, "searches.jsonl", SearchLog),
        ingest_candidates=ws.read_json("ingest_candidates.json", []),
        evaluations=_evaluations(run_id, results),
        graph_size={"nodes": len(graph["nodes"]), "edges": len(graph["edges"])},
    )


def run_report(run_id: str, runs: Path | None = None) -> str | None:
    """The report Markdown (model-written prose plus code-rendered sections), or None."""
    runs = runs or RUNS
    return Workspace.open(run_id, runs).read_text("report.md")


def run_graph(run_id: str, runs: Path | None = None) -> dict:
    """Citation graph: explored nodes with their flags, and [citing, cited, provider] edges."""
    runs = runs or RUNS
    graph = Workspace.open(run_id, runs).graph()
    return {"nodes": list(graph["nodes"].values()), "edges": graph["edges"]}


def runs_citing(identifiers: list[str], runs: Path | None = None) -> list[dict]:
    """Runs whose evidence ledger quotes any of these identifiers (PMID:1, DOI:..., NCT...).

    Identifiers are compared case-insensitively. Returns run ID, question and entry IDs.
    """
    runs = runs or RUNS
    wanted = {identifier.casefold() for identifier in identifiers}
    if not wanted or not runs.exists():
        return []
    found = []
    for name in sorted(
        (path.name for path in runs.iterdir() if RUN_ID.match(path.name)), reverse=True
    ):
        if not (runs / name / "run.json").exists():
            continue
        ws = Workspace(runs / name)
        entries = [
            entry.id
            for entry in _jsonl(ws, "evidence_ledger.jsonl", LedgerEntry)
            if entry.identifier.casefold() in wanted
        ]
        if entries:
            question = ws.read_json("run.json", {}).get("question", "")
            found.append({"run_id": name, "question": question, "entry_ids": entries})
    return found
