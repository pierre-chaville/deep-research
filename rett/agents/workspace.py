"""Per-run working memory on disk: `runs/<run_id>/`.

Code owns every structured file. The agents' built-in file tools may write only under
`notes/` (see orchestrator.PERMISSIONS). JSON files are replaced atomically; JSONL logs are
append-only. One lock serializes all reads and writes, because sub-agents run tools in
parallel threads, and on Windows a file another thread is reading cannot be replaced.
"""

import hashlib
import json
import os
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from ..database import ROOT
from ..models import SourceRecord
from .records import Check, LedgerEntry, Plan, SearchLog, SpawnLog

RUNS = ROOT / "runs"
RUN_ID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
# Other processes (indexers, antivirus, editors) may hold a file open briefly on Windows.
REPLACE_ATTEMPTS = 5
REPLACE_DELAY_SECONDS = 0.2


def new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{os.urandom(3).hex()}"


def now() -> datetime:
    return datetime.now(UTC)


def store_key(identifier: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", identifier)[:120]


def passage_id(identifier: str, locator: str, text: str) -> str:
    digest = hashlib.sha256(f"{identifier}\0{locator}\0{text}".encode()).hexdigest()
    return "P" + digest[:10]


class Workspace:
    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.RLock()
        (root / "notes").mkdir(parents=True, exist_ok=True)
        (root / "sources").mkdir(exist_ok=True)

    @classmethod
    def open(cls, run_id: str, runs: Path = RUNS) -> "Workspace":
        if not RUN_ID.match(run_id) or not (runs / run_id / "run.json").exists():
            raise FileNotFoundError(f"No research run {run_id!r} under {runs}.")
        return cls(runs / run_id)

    # Generic file helpers.
    def path(self, name: str) -> Path:
        return self.root / name

    def read_text(self, name: str) -> str | None:
        with self.lock:
            path = self.path(name)
            return path.read_text(encoding="utf-8") if path.exists() else None

    def read_json(self, name: str, default=None):
        text = self.read_text(name)
        return default if text is None else json.loads(text)

    def write_json(self, name: str, value) -> None:
        self.write_text(name, json.dumps(value, ensure_ascii=False, indent=2, default=str))

    def write_text(self, name: str, text: str) -> None:
        with self.lock:
            path = self.path(name)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(text, encoding="utf-8")
            for attempt in range(REPLACE_ATTEMPTS):
                try:
                    os.replace(temporary, path)
                    return
                except PermissionError:
                    if attempt == REPLACE_ATTEMPTS - 1:
                        raise
                    time.sleep(REPLACE_DELAY_SECONDS)

    def append_jsonl(self, name: str, record) -> None:
        with self.lock, self.path(name).open("a", encoding="utf-8") as file:
            file.write(record.model_dump_json() + "\n")

    def read_jsonl(self, name: str, model) -> list:
        text = self.read_text(name)
        if text is None:
            return []
        return [model.model_validate_json(line) for line in text.splitlines() if line.strip()]

    # State shared by tools (wave counters, IDs, saturation history).
    def state(self) -> dict:
        return self.read_json(
            "state.json",
            {
                "wave": 1,
                "next": {"E": 1, "C": 1, "S": 1},
                "plan_revised_since_wave_end": True,
                "first_seen": {},
                "claim_keys": [],
                "waves": [],
                "report_attempts": 0,
                "report_accepted": False,
                "stop_reason": None,
            },
        )

    def save_state(self, state: dict) -> None:
        self.write_json("state.json", state)

    def next_id(self, state: dict, prefix: str) -> str:
        number = state["next"][prefix]
        state["next"][prefix] = number + 1
        return f"{prefix}{number}"

    # Plan.
    def plan(self) -> Plan:
        text = self.read_text("plan.json")
        if text is None:
            raise FileNotFoundError(f"No plan.json in {self.root}.")
        return Plan.model_validate_json(text)

    def save_plan(self, plan: Plan) -> None:
        self.write_text("plan.json", plan.model_dump_json(indent=2))
        self.write_text("plan.md", render_plan(plan, self.ledger(), self.checks()))

    # Ledger, checks and searches.
    def ledger(self) -> list[LedgerEntry]:
        return self.read_jsonl("evidence_ledger.jsonl", LedgerEntry)

    def checks(self) -> list[Check]:
        return self.read_jsonl("checks.jsonl", Check)

    def searches(self) -> list[SearchLog]:
        return self.read_jsonl("searches.jsonl", SearchLog)

    def spawns(self) -> list[SpawnLog]:
        """Sub-agent launches in completion order (`spawns.jsonl`; absent in older runs)."""
        return self.read_jsonl("spawns.jsonl", SpawnLog)

    # Retrieved records and their passages, so quotes verify against stored text.
    def save_source(self, identifier: str, record: SourceRecord | None, passages: list) -> None:
        with self.lock:
            existing = self.source(identifier) or {"identifier": identifier, "passages": []}
            if record is not None:
                existing["record"] = record.model_dump(mode="json")
            known = {item["id"] for item in existing["passages"]}
            for item in passages:
                if item["id"] not in known:
                    existing["passages"].append(item)
            self.write_json(f"sources/{store_key(identifier)}.json", existing)

    def source(self, identifier: str) -> dict | None:
        return self.read_json(f"sources/{store_key(identifier)}.json")

    def find_passage(self, wanted: str) -> tuple[dict, dict] | None:
        with self.lock:
            names = sorted(path.name for path in (self.root / "sources").glob("*.json"))
        for name in names:
            source = self.read_json(f"sources/{name}")
            for item in source["passages"]:
                if item["id"] == wanted:
                    return source, item
        return None

    def graph(self) -> dict:
        return self.read_json("citation_graph.json", {"nodes": {}, "edges": []})

    def save_graph(self, graph: dict) -> None:
        self.write_json("citation_graph.json", graph)


def render_plan(plan: Plan, ledger: list[LedgerEntry], checks: list[Check]) -> str:
    lines = [f"# Research plan (version {plan.version})", "", f"**Question:** {plan.question}", ""]
    for item in plan.sub_questions:
        entries = [entry.id for entry in ledger if item.id in entry.sub_question_ids]
        item_checks = [check.id for check in checks if check.sub_question_id == item.id]
        lines += [
            f"## {item.id}. {item.question}",
            "",
            (
                f"- Status: {item.status} · priority {item.priority} · confidence "
                f"{item.confidence or 'not assessed'}"
            ),
            f"- Evidence: {', '.join(entries) or 'none yet'}",
            f"- Adversarial checks: {', '.join(item_checks) or 'none yet'}",
        ]
        for label, values in (
            ("Hypotheses (interpretation)", item.hypotheses),
            ("Strategies", item.strategies),
            ("Gaps", item.gaps),
        ):
            if values:
                lines.append(f"- {label}: " + "; ".join(values))
        if item.gap_search_ids:
            lines.append("- Searches with no usable result: " + ", ".join(item.gap_search_ids))
        lines.append("")
    lines += ["## Revision log", ""]
    for revision in plan.revisions:
        lines.append(f"- v{revision.version} ({revision.at:%Y-%m-%d %H:%M} UTC): {revision.reason}")
        lines += [f"  - {change}" for change in revision.changes]
    return "\n".join(lines) + "\n"
