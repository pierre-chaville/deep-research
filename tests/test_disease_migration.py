"""Migration 009 on a database that already holds data. Records are synthetic (PMIDs 1-4)."""

import os
import unittest

import psycopg
import test_kb  # a module import, so its test classes are not collected twice

from gene_research.database import migrate, run_result, save_studies
from gene_research.models import SourceRecord, StudyExtraction

QUOTE = 'The label "modality": "mecp2_reactivation" is only quoted here.'


def record(pmid, doi=None):
    return SourceRecord(
        title=f"Synthetic study {pmid}",
        source="PubMed" if pmid else "Europe PMC",
        pmid=pmid,
        doi=doi,
        url=f"https://example.org/{pmid or doi}",
    )


@unittest.skipUnless(
    os.getenv("GENE_RESEARCH_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector"
)
class DiseaseMigrationTests(unittest.TestCase):
    setUp = test_kb.KnowledgeBaseDatabaseTests.setUp
    drop_schema = staticmethod(test_kb.KnowledgeBaseDatabaseTests.drop_schema)
    extracted = test_kb.KnowledgeBaseDatabaseTests.extracted

    def diseases(self):
        with psycopg.connect(self.url) as conn:
            return conn.execute(
                "SELECT study_id, disease FROM study_disease ORDER BY study_id, disease"
            ).fetchall()

    def test_existing_data_becomes_rett_and_a_rerun_changes_nothing(self):
        study = self.extracted(
            "1",
            "Synthetic abstract.",
            interventions=[{"name": "drug", "modality": "gene_reactivation"}],
            limitations=QUOTE,
        )
        with psycopg.connect(self.url) as conn:  # back to the state before migration 009
            conn.execute("DROP TABLE study_disease")
            conn.execute("UPDATE extracted_intervention SET modality = 'mecp2_reactivation'")
            conn.execute(
                "UPDATE extraction_run SET result = "
                "jsonb_set(result, '{interventions,0,modality}', '\"mecp2_reactivation\"')"
            )
            run_id, first = conn.execute(
                "SELECT run.id, snapshot.observed_at FROM extraction_run AS run "
                "JOIN source_snapshot AS snapshot ON snapshot.id = run.snapshot_id"
            ).fetchone()
        self.assertIn(
            "mecp2_reactivation", run_result(self.url, run_id)["interventions"][0].values()
        )

        migrate(self.url)
        self.assertEqual(self.diseases(), [(study, "rett")])
        result = StudyExtraction.model_validate(run_result(self.url, run_id))
        self.assertEqual(result.interventions[0].modality, "gene_reactivation")
        self.assertEqual(result.limitations, QUOTE)  # source wording is never rewritten
        with psycopg.connect(self.url) as conn:
            self.assertEqual(
                conn.execute("SELECT modality FROM extracted_intervention").fetchall(),
                [("gene_reactivation",)],
            )
            added = conn.execute("SELECT added_at FROM study_disease").fetchone()[0]
        self.assertEqual(added, first)  # when the study was first stored, not migration time

        [other] = save_studies(self.url, [record("2")], "synthetic")
        migrate(self.url)
        self.assertEqual(self.diseases(), [(study, "rett"), (other.study_id, "synthetic")])

    def test_merged_studies_keep_both_diseases(self):
        [first] = save_studies(self.url, [record("3")], "rett")
        [second] = save_studies(self.url, [record(None, "10.0000/synthetic")], "synthetic")
        self.assertNotEqual(first.study_id, second.study_id)
        # A record with both identifiers shows the two studies are one.
        [merged] = save_studies(self.url, [record("3", "10.0000/synthetic")], "rett")
        self.assertEqual(
            self.diseases(), [(merged.study_id, "rett"), (merged.study_id, "synthetic")]
        )


if __name__ == "__main__":
    unittest.main()
