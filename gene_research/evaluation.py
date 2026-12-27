"""Deterministic scoring of a research run against a scenario's property checks.

No LLM judges pass or fail. Every ledger quote is re-verified against the stored passage,
and every citation marker in the report body is resolved against the ledger.
"""

import json
import re
import tomllib
from pathlib import Path

from .agents.records import LedgerEntry
from .agents.report import cited_ids
from .agents.saturation import coverage
from .agents.workspace import Workspace
from .database import ROOT
from .diseases import DEFAULT_DISEASE
from .verify import QuoteNotFound, verify_quote

SCENARIOS = ROOT / "eval" / "scenarios"
RESULTS = ROOT / "eval" / "results"
CODE_RENDERED = re.compile(
    r"^## (Unexplored frontier|What was searched|References|Run|Removed by)", re.MULTILINE
)


def load_scenario(name: str) -> dict:
    if not re.fullmatch(r"[a-z0-9-]+", name) or not (SCENARIOS / f"{name}.toml").exists():
        raise FileNotFoundError(f"No scenario {name!r} in {SCENARIOS}.")
    with (SCENARIOS / f"{name}.toml").open("rb") as file:
        return tomllib.load(file)


def requote(ws: Workspace, entry: LedgerEntry) -> str:
    found = ws.find_passage(entry.passage_id)
    if found is None:
        return "failed"
    try:
        return verify_quote(entry.quote, found[1]["text"]).verification
    except QuoteNotFound:
        return "failed"


def score_run(ws: Workspace, scenario: dict) -> dict:
    ledger, checks, plan = ws.ledger(), ws.checks(), ws.plan()
    report = (
        ws.path("report.md").read_text(encoding="utf-8") if ws.path("report.md").exists() else ""
    )
    body = CODE_RENDERED.split(report, maxsplit=1)[0]
    markers = cited_ids(body)
    known = {entry.id for entry in ledger}
    resolved = [marker for marker in markers if marker in known]
    quotes = {"exact": 0, "normalized": 0, "failed": 0}
    failed_quotes = []
    for entry in ledger:
        verification = requote(ws, entry)
        quotes[verification] += 1
        if verification == "failed":
            failed_quotes.append(entry.id)
    covered = coverage(plan, ledger, checks, ws.searches())
    labelled = [entry for entry in ledger if entry.study_design and entry.endpoint_domain]
    state, budget = ws.state(), ws.read_json("budget.json", {})
    seeded = scenario.get("seeded_conflicts", [])
    contradiction_ids = {
        identifier
        for check in checks
        if check.verdict not in ("supported", "replicated")
        for entry in ledger
        if entry.id in check.entry_ids
        for identifier in [entry.identifier]
    }
    metrics = {
        "citation_traceability": len(resolved) / len(markers) if markers else None,
        "citation_markers": len(markers),
        "quote_match": quotes,
        "quote_match_rate": (quotes["exact"] + quotes["normalized"]) / len(ledger)
        if ledger
        else None,
        "fabrication_rate": (
            (quotes["failed"] + len(markers) - len(resolved)) / (len(ledger) + len(markers))
            if ledger or markers
            else 0.0
        ),
        "label_completeness": len(labelled) / len(ledger) if ledger else None,
        "coverage": covered,
        "coverage_rate": (
            sum(value in ("covered", "evidence_gap") for value in covered.values()) / len(covered)
            if covered
            else None
        ),
        "contradiction_surfacing": (
            sum(all(identifier in contradiction_ids for identifier in pair) for pair in seeded)
            / len(seeded)
            if seeded
            else None
        ),
        "ledger_entries": len(ledger),
        "adversarial_checks": len(checks),
        "waves": len(state["waves"]),
        "report_accepted": state["report_accepted"],
        "stop_reason": state["stop_reason"],
        "cost_usd": budget.get("cost_usd"),
        "api_calls": budget.get("api_calls"),
        "spawns": budget.get("spawns"),
    }
    expected = scenario.get("checks", {})
    results = {}
    if "min_ledger_entries" in expected:
        results["min_ledger_entries"] = len(ledger) >= expected["min_ledger_entries"]
    if "min_adversarial_checks" in expected:
        results["min_adversarial_checks"] = len(checks) >= expected["min_adversarial_checks"]
    if "max_fabrication_rate" in expected:
        results["max_fabrication_rate"] = (
            metrics["fabrication_rate"] <= expected["max_fabrication_rate"]
        )
    if "min_citation_traceability" in expected:
        results["min_citation_traceability"] = (metrics["citation_traceability"] or 0) >= expected[
            "min_citation_traceability"
        ]
    if "max_cost_usd" in expected:
        results["max_cost_usd"] = (metrics["cost_usd"] or 0) <= expected["max_cost_usd"]
    if expected.get("requires_checked_report"):
        results["requires_checked_report"] = bool(state["report_accepted"])
    for phrase in expected.get("report_mentions", []):
        results[f"report_mentions:{phrase}"] = phrase.lower() in body.lower()
    return {
        "scenario": scenario.get("name"),
        "metrics": metrics,
        "checks": results,
        "passed": all(results.values()),
        "expected": expected,  # the thresholds these checks were scored against
        "details": {
            "failed_quotes": failed_quotes,  # ledger entries whose quote no longer verifies
            "unresolved_markers": sorted(set(markers) - known),  # report markers not in it
        },
    }


def save_score(ws: Workspace, score: dict, results: Path = RESULTS) -> Path:
    results.mkdir(parents=True, exist_ok=True)
    path = results / f"{ws.root.name}-{score['scenario']}.json"
    path.write_text(json.dumps(score, indent=2, default=str), encoding="utf-8")
    return path


# Read side for the web app. Scores written before `expected` and `details` were recorded
# lack them; the reader reports that rather than filling them in.
RESULT_NAME = re.compile(r"^(\d{8}T\d{6}Z-[0-9a-f]{6})-([a-z0-9-]+)\.json$")


def list_scenarios(scenarios: Path | None = None) -> list[dict]:
    root = scenarios or SCENARIOS
    out = []
    for path in sorted(root.glob("*.toml")):
        with path.open("rb") as file:
            scenario = tomllib.load(file)
        out.append(
            {"disease": DEFAULT_DISEASE}
            | scenario
            | {"name": scenario.get("name", path.stem), "file": path.name}
        )
    return out


def _read_result(path: Path, run_id: str, scenario: str) -> dict:
    score = json.loads(path.read_text(encoding="utf-8"))
    return score | {
        "run_id": run_id,
        "scenario": score.get("scenario") or scenario,
        "scored_at": path.stat().st_mtime,
        "expected": score.get("expected"),
        "details": score.get("details"),
    }


def list_results(results: Path | None = None) -> list[dict]:
    """Every saved score, oldest run first (run IDs start with their UTC start time)."""
    root = results or RESULTS
    out = []
    for path in sorted(root.glob("*.json")):
        if match := RESULT_NAME.match(path.name):
            out.append(_read_result(path, *match.groups()))
    return out


def read_result(run_id: str, scenario: str, results: Path | None = None) -> dict:
    """One saved score. Raises FileNotFoundError when there is none."""
    path = (results or RESULTS) / f"{run_id}-{scenario}.json"
    if not RESULT_NAME.match(path.name):
        raise FileNotFoundError(path.name)
    return _read_result(path, run_id, scenario)
