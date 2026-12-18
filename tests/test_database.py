import os
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from rett.database import (
    latest_extraction,
    load_snapshot,
    migrate,
    recent_snapshots,
    save_extraction,
    save_studies,
    urls_with_extractions,
)
from rett.models import Study


@unittest.skipUnless(os.getenv("RETT_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector")
class PersistenceTests(unittest.TestCase):
    def test_merge_and_snapshot_versions(self):
        base_url = os.environ["RETT_TEST_DATABASE_URL"]
        schema = f"rett_test_{uuid4().hex}"
        with psycopg.connect(base_url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            self.addCleanup(self.drop_schema, base_url, schema)

        url = make_conninfo(base_url, options=f"-csearch_path={schema},public")
        migrate(url)
        migrate(url)
        pubmed = Study(
            title="Communication",
            source="PubMed",
            pmid="123",
            url="https://pubmed.ncbi.nlm.nih.gov/123/",
            abstract="Initial abstract",
        )
        europe = Study(
            title="Communication",
            source="Europe PMC",
            doi="10.1234/Example",
            url="https://europepmc.org/article/MED/123",
            abstract="Initial abstract",
        )
        save_studies(url, [pubmed, europe])
        save_studies(url, [pubmed, europe])
        save_studies(
            url,
            [pubmed.model_copy(update={"doi": "10.1234/example", "abstract": "Revised abstract"})],
        )

        with psycopg.connect(url) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM study").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT count(*) FROM study_identifier").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM source_snapshot").fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT count(*) FROM evidence_passage").fetchone()[0], 3)

        snapshot_id, _, _ = recent_snapshots(url)[0]
        snapshot = load_snapshot(url, snapshot_id)
        self.assertEqual(snapshot.abstract, "Revised abstract")
        study_urls = [str(pubmed.url), str(europe.url), "https://example.org/missing"]
        self.assertEqual(urls_with_extractions(url, study_urls), [])
        extraction_id = save_extraction(
            url,
            snapshot_id,
            "synthetic/model",
            "test",
            [{"locator": "Abstract", "text": snapshot.abstract}],
            {"study": snapshot.model_dump(mode="json"), "field_evidence": {}},
        )
        with psycopg.connect(url) as conn:
            row = conn.execute(
                "SELECT snapshot_id, model, result FROM study_extraction WHERE id = %s",
                (extraction_id,),
            ).fetchone()
        self.assertEqual(row[:2], (snapshot_id, "synthetic/model"))
        self.assertIsNone(latest_extraction(url, "https://example.org/missing"))
        self.assertEqual(
            urls_with_extractions(url, study_urls), sorted([str(pubmed.url), str(europe.url)])
        )
        # Either source URL can resolve the extraction after the studies are merged.
        latest = latest_extraction(url, str(europe.url))
        self.assertEqual(latest["id"], extraction_id)
        self.assertEqual(latest["study"]["abstract"], "Revised abstract")

    @staticmethod
    def drop_schema(url, schema):
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
