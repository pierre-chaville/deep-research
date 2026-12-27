"""Tests for the weekly-watch API (`/api/watch/...`).

The weeks replayed here use the synthetic registry of `test_watch` (NCT00000001 to
NCT00000003, PMIDs 1 and 2): placeholders, not real studies.
"""

import os
import unittest
from datetime import UTC, datetime
from unittest import mock

import test_watch  # a module import, so its test classes are not collected twice
from fastapi.testclient import TestClient

from gene_research import api
from gene_research.watch import runner
from gene_research.watch.runner import run_week


class WatchApiWithoutDatabaseTests(unittest.TestCase):
    def test_routes_explain_the_missing_database_and_validate_the_week(self):
        client = TestClient(api.app)
        with mock.patch.object(api, "database_url", return_value=None):
            response = client.get("/api/watch/weeks")
            self.assertEqual(response.status_code, 503)
            self.assertIn("DATABASE_URL", response.json()["detail"])
            self.assertEqual(client.get("/api/watch/weeks/last-week").status_code, 422)
            self.assertEqual(client.get("/api/watch/events?status=done").status_code, 422)


@unittest.skipUnless(
    os.getenv("GENE_RESEARCH_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector"
)
class WatchApiDatabaseTests(unittest.TestCase):
    setUp_replay = test_watch.TwoWeekReplayTests.setUp
    drop_schema = staticmethod(test_watch.TwoWeekReplayTests.drop_schema)
    escalate = test_watch.TwoWeekReplayTests.escalate
    watch = test_watch.TwoWeekReplayTests.watch

    def setUp(self):
        self.setUp_replay()
        for patcher in (
            mock.patch.object(api, "database_url", return_value=self.url),
            mock.patch.object(runner, "REPORTS", self.tmp / "weekly_reports"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(api.app)
        run_week(self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC)))
        self.registry.week = 2
        run_week(self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC)))

    def test_timeline_summarizes_each_week(self):
        overview = self.client.get("/api/watch/weeks").json()
        week2, week1 = overview["weeks"]
        self.assertEqual((week1["week"], week2["week"]), ("2026-W50", "2026-W51"))
        self.assertEqual(week1["status"], "finished")
        self.assertTrue(week1["baseline"])
        # The first registry poll stores the trial; it is not listed as new.
        self.assertEqual(week1["first_registry"], {"ClinicalTrials.gov": 1})
        self.assertEqual(week1["new_records"]["journal_article"], 1)
        self.assertEqual(week1["new_records"]["registry"], 0)
        self.assertEqual(week1["failed_sources"], ["medRxiv"])
        self.assertEqual(week1["sources"]["medrxiv"]["status"], "failed")
        self.assertEqual(week1["trial_changes"], {"changes": 0, "trials": 0})
        self.assertEqual(week2["trial_changes"], {"changes": 2, "trials": 1})
        self.assertEqual(week2["events"], {"escalated": 1})
        self.assertEqual(week2["escalation"]["runs"], 1)
        self.assertIn("pubmed", overview["watermarks"])
        self.assertNotIn("medrxiv", overview["watermarks"])

    def test_week_detail_links_studies_events_and_digest(self):
        detail = self.client.get("/api/watch/weeks/2026-W51").json()
        self.assertEqual([item["identifier"] for item in detail["new_records"]], ["PMID:2"])
        self.assertIsInstance(detail["new_records"][0]["study_id"], int)
        changes = detail["trial_changes"]
        self.assertEqual(
            {item["change"]["change_type"] for item in changes}, {"status_change", "date_shift"}
        )
        self.assertTrue(all(isinstance(item["study_id"], int) for item in changes))
        self.assertIn("RECRUITING", " ".join(item["summary"] for item in changes))
        [event] = detail["events"]
        self.assertEqual((event["status"], event["subject"]), ("escalated", "NCT00000001"))
        self.assertEqual(event["study_id"], changes[0]["study_id"])
        self.assertEqual(event["run_id"], "20261216T120000Z-000001")
        self.assertIn("# Rett syndrome weekly watch: 2026-W51", detail["digest"])
        self.assertEqual(detail["digest_name"], "2026-W51.md")
        medrxiv = next(row for row in detail["coverage"] if row["source"] == "medrxiv")
        self.assertTrue(medrxiv["first_poll"])  # it never succeeded, so its window restarts

        self.assertEqual(self.client.get("/api/watch/weeks/2026-W01").status_code, 404)

    def test_another_disease_has_its_own_weeks(self):
        other = {"disease": "synthetic"}
        with mock.patch.object(api, "list_diseases", return_value=["rett", "synthetic"]):
            overview = self.client.get("/api/watch/weeks", params=other).json()
            self.assertEqual(overview, {"weeks": [], "watermarks": {}})
            detail = self.client.get("/api/watch/weeks/2026-W51", params=other)
            self.assertEqual(detail.status_code, 404)
            self.assertEqual(self.client.get("/api/watch/events", params=other).json(), [])
        self.assertEqual(self.client.get("/api/watch/weeks", params=other).status_code, 422)
        weeks = self.client.get("/api/watch/weeks", params={"disease": "rett"}).json()["weeks"]
        self.assertEqual({week["disease"] for week in weeks}, {"rett"})

    def test_a_digest_written_before_disease_folders_is_still_shown(self):
        reports = self.tmp / "weekly_reports"
        (reports / "rett" / "2026-W50.md").replace(reports / "2026-W50.md")
        detail = self.client.get("/api/watch/weeks/2026-W50").json()
        self.assertIn("weekly watch: 2026-W50", detail["digest"])

    def test_events_across_weeks(self):
        [event] = self.client.get("/api/watch/events").json()
        self.assertEqual(event["week"], "2026-W51")
        self.assertEqual(event["escalation_run_id"], "20261216T120000Z-000001")
        self.assertIsInstance(event["study_id"], int)
        self.assertEqual(self.client.get("/api/watch/events?status=pending").json(), [])


if __name__ == "__main__":
    unittest.main()
