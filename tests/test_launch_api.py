"""Tests for starting jobs from the web app (`/api/launch/...`, `/api/eval/score`).

No process is started: a fake spawner records the command. Runs, questions, costs and the
OpenRouter key are synthetic.
"""

import json
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from test_runs_api import RUN_ID, SEARCH, make_run

from gene_research import api, diseases, evaluation, jobs
from gene_research.agents import browse
from gene_research.watch import runner

HEADERS = {"X-Gene-Research-Request": "1"}
LIMITS = {
    "max_minutes": 10,
    "max_cost_usd": 2.0,
    "max_api_calls": 50,
    "max_depth": 1,
    "max_spawns": 4,
}
QUESTION = "Synthetic question about adult communication?"


class FakeProcess:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = 1

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


class LaunchApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spawned = []

        def spawner(args, log):
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("synthetic log line\n", encoding="utf-8")
            self.spawned.append(args)
            return FakeProcess()

        (self.root / "scenarios").mkdir()
        (self.root / "scenarios" / "synthetic.toml").write_text(
            'name = "synthetic"\nquestion = "Synthetic?"\n\n[checks]\nmin_ledger_entries = 1\n'
        )
        # Two profiles: the real default and a copy of it under a synthetic ID.
        profile = (diseases.DISEASES / "rett.toml").read_bytes()
        (self.root / "diseases").mkdir()
        for name in ("rett", "other"):
            (self.root / "diseases" / f"{name}.toml").write_bytes(profile)
        env = {
            "GENE_RESEARCH_WEB_LAUNCH": "1",
            "OPENROUTER_API_KEY": "synthetic-key",
            "GENE_RESEARCH_WEB_MAX_COST_USD": "5",
            "GENE_RESEARCH_WEB_DAILY_COST_USD": "10",
        }
        for patcher in (
            mock.patch.dict(os.environ, env),
            mock.patch.object(jobs, "JOBS", jobs.Jobs(spawner)),
            mock.patch.object(diseases, "DISEASES", self.root / "diseases"),
            mock.patch.object(browse, "RUNS", self.root),
            mock.patch.object(browse, "RESULTS", self.root / "results"),
            mock.patch.object(evaluation, "RESULTS", self.root / "results"),
            mock.patch.object(evaluation, "SCENARIOS", self.root / "scenarios"),
            mock.patch.object(runner, "WATCH_RUNS", self.root / "watch_runs"),
            mock.patch.object(api, "database_url", return_value=None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(api.app, client=("127.0.0.1", 50000))

    def finished_run(self, cost: float, started_at: str = "2026-12-01T12:00:00+00:00"):
        run = make_run(self.root)
        meta = json.loads((run / "run.json").read_text())
        (run / "run.json").write_text(
            json.dumps(meta | {"started_at": started_at, "limits": LIMITS})
        )
        (run / "searches.jsonl").write_text(json.dumps(SEARCH) + "\n")  # finished: complete
        (run / "budget.json").write_text(json.dumps({"cost_usd": cost}))
        return run

    def start(self, **body):
        payload = {"question": QUESTION, "limits": LIMITS} | body
        return self.client.post("/api/launch/research", json=payload, headers=HEADERS)

    def test_off_by_default_local_only_and_header_required(self):
        with mock.patch.dict(os.environ, {"GENE_RESEARCH_WEB_LAUNCH": ""}):
            response = self.start()
            self.assertFalse(self.client.get("/api/launch").json()["enabled"])
        self.assertEqual(response.status_code, 403)
        self.assertIn("GENE_RESEARCH_WEB_LAUNCH=1", response.json()["detail"])
        self.assertTrue(self.client.get("/api/launch").json()["enabled"])
        self.assertEqual(
            self.client.post(
                "/api/launch/research", json={"question": QUESTION, "limits": LIMITS}
            ).status_code,
            403,
        )
        remote = TestClient(api.app, client=("203.0.113.5", 50000))  # documentation address
        self.assertEqual(remote.post("/api/launch/stop", headers=HEADERS).status_code, 403)
        foreign = self.client.post(
            "/api/launch/stop", headers=HEADERS | {"Origin": "https://example.org"}
        )
        self.assertEqual(foreign.status_code, 403)
        self.assertEqual(self.spawned, [])

    def test_start_follow_and_stop_a_research_run(self):
        response = self.start()
        self.assertEqual(response.status_code, 200, response.json())
        launched = response.json()
        run_id = launched["key"]
        self.assertAlmostEqual(launched["max_cost_usd"], 2.2)  # the 110 % hard stop
        self.assertEqual(self.spawned, [["research", "launch", run_id]])
        meta = json.loads((self.root / run_id / "run.json").read_text())
        self.assertEqual((meta["question"], meta["limits"]["max_cost_usd"]), (QUESTION, 2.0))
        self.assertEqual(meta["disease"], "rett")  # the default

        status = self.client.get("/api/launch").json()
        self.assertTrue(status["job"]["running"])
        self.assertEqual(status["job"]["log_tail"], ["synthetic log line"])
        self.assertEqual(
            self.client.get(f"/api/runs/{run_id}/log").json()["lines"], ["synthetic log line"]
        )
        self.assertEqual(self.start().status_code, 409)  # one job at a time

        stopped = self.client.post("/api/launch/stop", headers=HEADERS).json()
        self.assertFalse(stopped["running"])
        self.assertEqual(self.client.post("/api/launch/stop", headers=HEADERS).status_code, 409)

    def test_the_chosen_disease_reaches_the_run_and_its_job(self):
        self.assertEqual(self.start(disease="missing").status_code, 422)
        self.assertEqual(self.spawned, [])
        response = self.start(disease="other")
        self.assertEqual(response.status_code, 200, response.json())
        run_id = response.json()["key"]
        meta = json.loads((self.root / run_id / "run.json").read_text())
        self.assertEqual(meta["disease"], "other")
        self.assertEqual(self.client.get("/api/launch").json()["job"]["disease"], "other")
        [run] = self.client.get("/api/runs").json()
        self.assertEqual((run["run_id"], run["disease"]), (run_id, "other"))

    def test_launch_status_is_about_the_chosen_disease(self):
        finished = [{"finished_at": "2026-12-01T12:00:00Z"}]
        with (
            mock.patch.object(api, "database_url", return_value="postgresql://synthetic"),
            mock.patch.object(api.watch_store, "extraction_cost_since", return_value=0.0),
            mock.patch.object(
                api.watch_store,
                "week_runs",
                side_effect=lambda url, disease, week: finished if disease == "rett" else [],
            ),
        ):
            default = self.client.get("/api/launch").json()
            other = self.client.get("/api/launch?disease=other").json()
        self.assertEqual((default["disease"], default["watch_week_finished"]), ("rett", True))
        self.assertEqual((other["disease"], other["watch_week_finished"]), ("other", False))
        self.assertEqual(self.client.get("/api/launch?disease=missing").status_code, 422)

    def test_ceilings_per_run_and_per_day(self):
        too_much = self.start(limits=LIMITS | {"max_cost_usd": 6})
        self.assertEqual(too_much.status_code, 422)
        self.finished_run(9.0, started_at=datetime.now(UTC).isoformat())
        over = self.start()
        self.assertEqual(over.status_code, 409)
        self.assertIn("daily ceiling", over.json()["detail"])
        self.assertAlmostEqual(self.client.get("/api/launch").json()["spent_today_usd"], 9.0)
        self.assertEqual(self.spawned, [])

    def test_resume_an_unfinished_run(self):
        run = self.finished_run(0.5)
        state = json.loads((run / "state.json").read_text())
        (run / "state.json").write_text(json.dumps(state | {"stop_reason": None}))
        old = time.time() - 3600  # no recent writes: unfinished, not active
        for path in run.rglob("*"):
            os.utime(path, (old, old))
        with mock.patch.object(browse, "ACTIVE_SECONDS", 600):
            response = self.client.post(f"/api/launch/research/{RUN_ID}/resume", headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(self.spawned, [["research", "resume", RUN_ID]])

    def test_score_a_finished_run_without_the_launch_flag(self):
        self.finished_run(0.5)
        with mock.patch.dict(os.environ, {"GENE_RESEARCH_WEB_LAUNCH": ""}):
            response = self.client.post(
                "/api/eval/score", json={"run_id": RUN_ID, "scenario": "synthetic"}, headers=HEADERS
            )
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(response.json()["expected"], {"min_ledger_entries": 1})
        self.assertTrue((self.root / "results" / f"{RUN_ID}-synthetic.json").exists())

    def test_watch_week(self):
        self.assertEqual(
            self.client.post("/api/launch/watch", json={}, headers=HEADERS).status_code, 503
        )
        week = runner.iso_week(datetime.now(UTC))
        with (
            mock.patch.object(api, "database_url", return_value="postgresql://synthetic"),
            mock.patch.object(api.watch_store, "week_runs", return_value=[]),
            mock.patch.object(api.watch_store, "extraction_cost_since", return_value=0.0),
        ):
            future = self.client.post(
                "/api/launch/watch", json={"week": "2099-W01"}, headers=HEADERS
            )
            unknown = self.client.post(
                "/api/launch/watch", json={"disease": "missing"}, headers=HEADERS
            )
            response = self.client.post("/api/launch/watch", json={}, headers=HEADERS)
        self.assertEqual(unknown.status_code, 422)
        self.assertEqual(future.status_code, 422)
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(self.spawned, [["watch", "run", "--disease", "rett", "--week", week]])


if __name__ == "__main__":
    unittest.main()
