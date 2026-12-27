"""Tests for the evaluation read API (`/api/eval`).

Scenarios, runs and scores are synthetic; the run 20261202T120000Z-def456 does not exist.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from test_runs_api import RUN_ID, make_run

from gene_research import api, evaluation
from gene_research.agents import browse

MISSING_RUN = "20261202T120000Z-def456"
SCENARIO = """name = "synthetic"
question = "Synthetic question?"

[checks]
min_ledger_entries = 3
max_fabrication_rate = 0.0
"""


class EvalApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        make_run(root)  # its score predates `expected` and `details`
        (root / "scenarios").mkdir()
        (root / "scenarios" / "synthetic.toml").write_text(SCENARIO, encoding="utf-8")
        score = {
            "scenario": "synthetic",
            "passed": False,
            "metrics": {"ledger_entries": 2, "fabrication_rate": 0.25},
            "checks": {"min_ledger_entries": False, "max_fabrication_rate": False},
            "expected": {"min_ledger_entries": 3, "max_fabrication_rate": 0.0},
            "details": {"failed_quotes": ["E2"], "unresolved_markers": ["E9"]},
        }
        results = root / "results"
        (results / f"{MISSING_RUN}-synthetic.json").write_text(json.dumps(score))
        (results / "notes.txt").write_text("not a score")  # ignored
        for target, name, value in (
            (browse, "RUNS", root),
            (browse, "RESULTS", results),
            (evaluation, "RESULTS", results),
            (evaluation, "SCENARIOS", root / "scenarios"),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(api.app)

    def test_overview_lists_scenarios_and_results(self):
        overview = self.client.get("/api/eval").json()
        [scenario] = overview["scenarios"]
        self.assertEqual(scenario["disease"], "rett")  # the scenario file names none
        self.assertEqual(
            (scenario["name"], scenario["checks"]["min_ledger_entries"]), ("synthetic", 3)
        )
        old, new = overview["results"]
        self.assertEqual((old["run_id"], old["question"]), (RUN_ID, "Synthetic question?"))
        self.assertIsNone(old["expected"])  # not recorded then, not filled in now
        self.assertEqual(
            (new["run_id"], new["question"], new["passed"]), (MISSING_RUN, None, False)
        )
        self.assertIsNone(overview["runs_error"])

    def test_result_detail_and_errors(self):
        result = self.client.get(f"/api/eval/results/{MISSING_RUN}/synthetic").json()
        self.assertEqual(result["details"]["failed_quotes"], ["E2"])
        self.assertEqual(result["expected"]["min_ledger_entries"], 3)
        self.assertIsInstance(result["scored_at"], float)
        self.assertEqual(self.client.get(f"/api/eval/results/{RUN_ID}/synthetic").status_code, 404)
        self.assertEqual(self.client.get(f"/api/eval/results/{RUN_ID}/Bad_Name").status_code, 422)


if __name__ == "__main__":
    unittest.main()
