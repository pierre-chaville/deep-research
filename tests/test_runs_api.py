"""Tests for the research-run read API (`/api/runs`).

The run, its question, PMID 1 and its quote are synthetic placeholders.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gene_research import api
from gene_research.agents import browse

RUN_ID = "20261201T120000Z-abc123"
ENTRY = {
    "id": "E1",
    "identifier": "PMID:1",
    "title": "Synthetic study",
    "url": "https://pubmed.ncbi.nlm.nih.gov/1/",
    "locator": "Abstract",
    "section": "abstract",
    "passage_id": "P0000000001",
    "quote": "Communication scores improved.",
    "verification": "exact",
    "source": "PubMed",
    "publication_status": "journal_article",
    "evidence_basis": "human",
    "study_design": "observational",
    "subject": "eye-gaze device",
    "condition": "Rett syndrome",
    "endpoint_domain": "communication",
    "direction": "positive",
    "sub_question_ids": ["Q1"],
    "recorded_by": "deep-reader",
    "wave": 1,
    "recorded_at": "2026-12-01T12:01:00Z",
}
SEARCH = {
    "id": "S1",
    "tool": "search_literature",
    "source": "PubMed",
    "query": "Rett adult communication",
    "at": "2026-12-01T12:00:30Z",
    "results": 1,
}
SPAWN = {
    "subagent": "deep-reader",
    "description": "Q1: read adult studies",
    "wave": 1,
    "started_at": "2026-12-01T12:00:10Z",
    "finished_at": "2026-12-01T12:02:00Z",
    "status": "accepted",
    "note": "notes/deep-reader-1.md",
    "entry_ids": ["E1"],
}


def make_run(root: Path) -> Path:
    run = root / RUN_ID
    (run / "notes").mkdir(parents=True)
    (run / "sources").mkdir()
    files = {
        "run.json": {"run_id": RUN_ID, "question": "Synthetic question?", "started_at": "x"},
        "state.json": {
            "stop_reason": "saturated and covered",
            "report_accepted": True,
            "waves": [{"wave": 1, "summary": "One study.", "saturated": False}],
        },
        "budget.json": {"cost_usd": 0.01, "spawns": 1, "fractions": {"cost": 0.1}},
        "plan.json": {
            "question": "Synthetic question?",
            "version": 1,
            "sub_questions": [{"id": "Q1", "question": "Adult communication?"}],
            "revisions": [],
        },
        "citation_graph.json": {
            "nodes": {"PMID:1": {"key": "PMID:1", "seed": True, "read": True}},
            "edges": [["PMID:1", "PMID:2", "OpenAlex"]],
        },
    }
    for name, value in files.items():
        (run / name).write_text(json.dumps(value), encoding="utf-8")
    (run / "evidence_ledger.jsonl").write_text(json.dumps(ENTRY) + "\n", encoding="utf-8")
    # The second search is still being written: no final newline.
    (run / "searches.jsonl").write_text(
        json.dumps(SEARCH) + "\n" + '{"id": "S2", "to', encoding="utf-8"
    )
    (run / "spawns.jsonl").write_text(json.dumps(SPAWN) + "\n", encoding="utf-8")
    report = {"sub_question_ids": ["Q1"], "entry_ids": ["E1"]}
    (run / "notes" / "deep-reader-1.md").write_text(
        f"# deep-reader report 1\n\n```json\n{json.dumps(report)}\n```\n", encoding="utf-8"
    )
    (run / "report.md").write_text("# Synthetic report\n\nOne study [E1].\n", encoding="utf-8")
    results = root / "results"
    results.mkdir()
    score = {"scenario": "adult-communication", "passed": True, "metrics": {}, "checks": {}}
    (results / f"{RUN_ID}-adult-communication.json").write_text(json.dumps(score))
    return run


class RunsApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = make_run(self.root)
        for name, value in (("RUNS", self.root), ("RESULTS", self.root / "results")):
            patcher = mock.patch.object(browse, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(api.app)

    def test_list_and_detail(self):
        [summary] = self.client.get("/api/runs").json()
        self.assertEqual(
            (summary["run_id"], summary["status"], summary["ledger_entries"]),
            (RUN_ID, "finished", 1),
        )
        self.assertEqual(summary["disease"], "rett")  # run.json predates the field
        self.assertEqual(
            summary["evaluations"], [{"scenario": "adult-communication", "passed": True}]
        )
        detail = self.client.get(f"/api/runs/{RUN_ID}").json()
        self.assertEqual([s["id"] for s in detail["searches"]], ["S1"])  # partial line left out
        self.assertEqual(detail["spawns"][0]["note"], "notes/deep-reader-1.md")
        [note] = detail["notes"]
        self.assertEqual((note["subagent"], note["number"]), ("deep-reader", 1))
        self.assertEqual(note["report"]["entry_ids"], ["E1"])
        self.assertEqual(detail["plan"]["sub_questions"][0]["status"], "open")
        self.assertEqual(detail["graph_size"], {"nodes": 1, "edges": 1})

    def test_report_and_graph(self):
        report = self.client.get(f"/api/runs/{RUN_ID}/report").json()
        self.assertIn("[E1]", report["markdown"])
        graph = self.client.get(f"/api/runs/{RUN_ID}/graph").json()
        self.assertEqual(graph["edges"], [["PMID:1", "PMID:2", "OpenAlex"]])
        (self.run / "report.md").unlink()
        self.assertIsNone(self.client.get(f"/api/runs/{RUN_ID}/report").json()["markdown"])

    def test_unknown_malformed_and_unsafe_run_ids(self):
        response = self.client.get("/api/runs/20261201T120000Z-000000")
        self.assertEqual(response.status_code, 404)
        self.assertIn("No research run", response.json()["detail"])
        for unsafe in ("..", "x", "20261201T120000Z-abc123..%2F"):
            with self.subTest(run_id=unsafe):
                self.assertIn(self.client.get(f"/api/runs/{unsafe}").status_code, {404, 422})
        (self.run / "plan.json").write_text("{not json", encoding="utf-8")
        response = self.client.get(f"/api/runs/{RUN_ID}")
        self.assertEqual(response.status_code, 500)
        self.assertIn("may be malformed", response.json()["detail"])

    def test_unfinished_run_status(self):
        (self.run / "state.json").write_text(json.dumps({"waves": []}), encoding="utf-8")
        [summary] = self.client.get("/api/runs").json()
        self.assertEqual(summary["status"], "active")  # files were just written
        with mock.patch.object(browse, "ACTIVE_SECONDS", -1):
            [summary] = self.client.get("/api/runs").json()
        self.assertEqual(summary["status"], "unfinished")


if __name__ == "__main__":
    unittest.main()
