"""Tests for the knowledge-base API (`/api/kb/...`).

All records are synthetic: PMIDs 1-3 and NCT00000001 are placeholders, not real studies.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import psycopg
import test_kb  # a module import, so its test classes are not collected twice
from fastapi.testclient import TestClient
from test_runs_api import make_run
from test_watch import trial_row

from gene_research import api
from gene_research.agents import browse
from gene_research.database import save_studies
from gene_research.models import SourceRecord
from gene_research.sources.trials import parse_study
from gene_research.watch import store
from gene_research.watch.trial_diff import diff, tracked_fields


class KbApiWithoutDatabaseTests(unittest.TestCase):
    def test_routes_explain_the_missing_database(self):
        client = TestClient(api.app)
        with mock.patch.object(api, "database_url", return_value=None):
            response = client.get("/api/kb/stats")
        self.assertEqual(response.status_code, 503)
        self.assertIn("DATABASE_URL", response.json()["detail"])

    def test_vocabularies_and_validation(self):
        client = TestClient(api.app)
        vocabularies = client.get("/api/kb/vocabularies").json()
        self.assertIn("adult", vocabularies["age_group"])
        self.assertEqual(
            client.get("/api/kb/search", params={"age_group": "elderly"}).status_code, 422
        )
        response = client.get("/api/kb/compare", params={"rows": "title", "cols": "age_group"})
        self.assertEqual(response.status_code, 422)


@unittest.skipUnless(
    os.getenv("GENE_RESEARCH_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector"
)
class KbApiDatabaseTests(unittest.TestCase):
    setUp_schema = test_kb.KnowledgeBaseDatabaseTests.setUp
    drop_schema = staticmethod(test_kb.KnowledgeBaseDatabaseTests.drop_schema)
    extracted = test_kb.KnowledgeBaseDatabaseTests.extracted

    def setUp(self):
        self.setUp_schema()
        patcher = mock.patch.object(api, "database_url", return_value=self.url)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(api.app)
        self.adult = self.extracted(
            "1",
            "Adults used an eye-gaze communication device for twelve weeks.",
            evidence_basis="human",
            age_group="adult",
            interventions=[{"name": "eye-gaze device", "modality": "assistive_device"}],
        )
        self.mouse = self.extracted(
            "2",
            "Mecp2-null mice treated with a small molecule showed improved breathing.",
            evidence_basis="animal",
            interventions=[{"name": "small molecule", "modality": "small_molecule"}],
        )
        save_studies(
            self.url,
            [
                SourceRecord(
                    title="Synthetic unextracted study",
                    source="PubMed",
                    pmid="3",
                    url="https://pubmed.ncbi.nlm.nih.gov/3/",
                    abstract="Communication outcomes in girls with Rett syndrome.",
                )
            ],
            "rett",
        )

    def test_search_modes_and_filters(self):
        response = self.client.get(
            "/api/kb/search", params={"q": "communication", "semantic": "false"}
        )
        body = response.json()
        self.assertEqual((body["semantic"], len(body["hits"])), ("off", 2))
        self.assertEqual(body["hits"][0]["matched_by"], ["text"])
        with mock.patch.object(api, "setting", return_value=None):  # no OpenRouter key
            body = self.client.get("/api/kb/search", params={"q": "communication"}).json()
        self.assertEqual(body["semantic"], "unavailable")
        self.assertIn("text matching only", body["semantic_note"])
        body = self.client.get("/api/kb/search", params={"evidence_basis": "animal"}).json()
        self.assertEqual([hit["study_id"] for hit in body["hits"]], [self.mouse])
        self.assertEqual(body["searched"], {"evidence_basis": "animal"})
        self.assertEqual(self.client.get("/api/kb/search").status_code, 422)

    def test_compare_csv_and_stats(self):
        params = {"rows": "modality", "cols": "evidence_basis"}
        body = self.client.get("/api/kb/compare", params=params).json()
        self.assertEqual(body["studies"], 2)
        self.assertEqual(body["row_values"], ["assistive_device", "small_molecule"])
        cell = next(c for c in body["cells"] if c["row"] == "assistive_device")
        self.assertEqual(cell["by_basis"], {"human": [self.adult]})
        self.assertEqual(body["titles"][str(self.adult)]["title"], "Synthetic study 1")
        csv = self.client.get("/api/kb/compare.csv", params=params | {"evidence_basis": "animal"})
        self.assertEqual(
            csv.text.splitlines()[1:], [f"small_molecule,animal,animal,1,{self.mouse}"]
        )
        stats = self.client.get("/api/kb/stats").json()
        self.assertEqual((stats["studies"], stats["extracted"], stats["not_extracted"]), (3, 2, 1))
        self.assertEqual(stats["by_label"]["evidence_basis"], {"human": 1, "animal": 1})

    def test_disease_scope(self):
        body = self.client.get(
            "/api/kb/search", params={"evidence_basis": "animal", "disease": "rett"}
        ).json()
        self.assertEqual([hit["study_id"] for hit in body["hits"]], [self.mouse])
        self.assertEqual(body["searched"], {"evidence_basis": "animal", "disease": "rett"})
        stats = self.client.get("/api/kb/stats", params={"disease": "rett"}).json()
        self.assertEqual((stats["disease"], stats["studies"]), ("rett", 3))
        for path in ("search?q=communication", "stats?", "compare?rows=modality&cols=age_group"):
            response = self.client.get(f"/api/kb/{path}&disease=missing")
            self.assertEqual(response.status_code, 422)
            self.assertIn("No disease profile", response.json()["detail"])

    def test_study_page_links_runs_weeks_and_trial_history(self):
        page = self.client.get(f"/api/kb/studies/{self.adult}").json()
        self.assertEqual(page["diseases"], ["rett"])
        self.assertEqual(page["identifiers"], [{"scheme": "pmid", "identifier": "1"}])
        [run] = page["extraction_runs"]
        self.assertEqual((run["status"], run["current"]), ("accepted", True))
        self.assertEqual(page["passage_total"], len(page["passages"]))
        self.assertIsNone(page["trial"])

        # A research run quoting PMID:1, and a watch week that listed the study.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        make_run(Path(tmp.name))
        store.start_run(self.url, "rett", "2026-W50")
        store.save_step(
            self.url,
            "rett",
            "2026-W50",
            "poll",
            {"polls": {"pubmed": {"new": [{"study_id": self.adult}]}}},
            None,
        )
        with mock.patch.object(browse, "RUNS", Path(tmp.name)):
            page = self.client.get(f"/api/kb/studies/{self.adult}").json()
        self.assertEqual(page["research_runs"][0]["entry_ids"], ["E1"])
        self.assertEqual(
            page["watch_weeks"], [{"disease": "rett", "week": "2026-W50", "steps": ["poll"]}]
        )

        # A trial with two stored versions and one typed change.
        row = trial_row()
        save_studies(self.url, [parse_study(row)], "rett")
        store.save_trial_version(self.url, "rett", "2026-W50", tracked_fields(row))
        changed = trial_row(overallStatus="COMPLETED")
        version, previous = store.save_trial_version(
            self.url, "rett", "2026-W51", tracked_fields(changed)
        )
        changes = diff(previous, tracked_fields(changed))
        store.save_trial_changes(
            self.url, "2026-W51", "NCT00000001", previous["version_id"], version, changes
        )
        with psycopg.connect(self.url) as conn:  # the record has no text, so look it up by ID
            trial_study = conn.execute(
                "SELECT study_id FROM study_identifier WHERE scheme = 'nct'"
            ).fetchone()[0]
        page = self.client.get(f"/api/kb/studies/{trial_study}").json()
        self.assertEqual(len(page["trial"]["versions"]), 2)
        self.assertEqual(page["trial"]["changes"][0]["change_type"], "status_change")
        self.assertIn("RECRUITING", page["trial"]["changes"][0]["summary"])

    def test_unknown_study(self):
        response = self.client.get("/api/kb/studies/999999")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
