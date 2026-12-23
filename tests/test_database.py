import os
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from rett.archive import ArchiveEntry
from rett.database import (
    external_id,
    latest_extraction,
    load_snapshot,
    migrate,
    recent_snapshots,
    save_citation_edges,
    save_extraction,
    save_org_updates,
    save_raw_responses,
    save_studies,
    study_identifiers,
    urls_with_extractions,
)
from rett.models import CitationEdge, OrgUpdate, SourceRecord, WorkRef

# All identifiers below are synthetic.
TRIAL = SourceRecord(
    title="Trial",
    source="ClinicalTrials.gov",
    trial_id="NCT00000001",
    url="https://clinicaltrials.gov/study/NCT00000001",
)


class IdentityTests(unittest.TestCase):
    def test_trial_identifiers_are_split_by_registry(self):
        self.assertEqual(study_identifiers(TRIAL), {("nct", "nct00000001")})
        euct = TRIAL.model_copy(update={"trial_id": "2024-000001-01-00"})
        self.assertEqual(study_identifiers(euct), {("euct", "2024-000001-01-00")})

    def test_snapshots_use_native_external_ids(self):
        self.assertEqual(external_id(TRIAL), "NCT00000001")
        ctis_trial = TRIAL.model_copy(update={"source": "CTIS", "trial_id": "2024-500001-00-00"})
        self.assertEqual(external_id(ctis_trial), "2024-500001-00-00")
        pubmed = SourceRecord(
            title="Paper", source="PubMed", pmid="1", url="https://pubmed.ncbi.nlm.nih.gov/1/"
        )
        self.assertEqual(external_id(pubmed), "1")
        europe = pubmed.model_copy(
            update={"source": "Europe PMC", "url": "https://europepmc.org/article/MED/1"}
        )
        self.assertEqual(external_id(europe), "MED/1")

    def test_work_ref_key_prefers_pmid_then_doi(self):
        self.assertEqual(WorkRef(pmid="1", doi="10.1/X").key(), ("pmid", "1"))
        self.assertEqual(WorkRef(doi="10.1/X", openalex="W1").key(), ("doi", "10.1/x"))
        self.assertEqual(WorkRef(openalex="W1").key(), ("openalex", "w1"))
        with self.assertRaises(ValueError):
            WorkRef(title="No identifier")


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
        pubmed = SourceRecord(
            title="Communication",
            source="PubMed",
            pmid="123",
            url="https://pubmed.ncbi.nlm.nih.gov/123/",
            abstract="Initial abstract",
        )
        europe = SourceRecord(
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

    def test_archive_index_citation_edges_and_identity_migration(self):
        base_url = os.environ["RETT_TEST_DATABASE_URL"]
        schema = f"rett_test_{uuid4().hex}"
        with psycopg.connect(base_url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            self.addCleanup(self.drop_schema, base_url, schema)
        url = make_conninfo(base_url, options=f"-csearch_path={schema},public")
        migrate(url)

        # Rows written before migration 003: a generic trial scheme and URL external IDs.
        with psycopg.connect(url) as conn:
            study_id = conn.execute(
                "INSERT INTO study (metadata) VALUES ('{}') RETURNING id"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO study_identifier VALUES ('trial', 'nct00000001', %s)", (study_id,)
            )
            conn.execute(
                """
                INSERT INTO source_snapshot (study_id, source, external_id, url, content_hash,
                                             payload)
                VALUES (%s, 'ClinicalTrials.gov', %s, %s, 'synthetic', %s)
                """,
                (study_id, str(TRIAL.url), str(TRIAL.url), Jsonb(TRIAL.model_dump(mode="json"))),
            )
        migrate(url)
        save_studies(url, [TRIAL])
        with psycopg.connect(url) as conn:
            self.assertEqual(
                conn.execute("SELECT scheme, study_id FROM study_identifier").fetchall(),
                [("nct", study_id)],
            )
            self.assertEqual(
                conn.execute("SELECT DISTINCT external_id FROM source_snapshot").fetchall(),
                [("NCT00000001",)],
            )

        entry = ArchiveEntry(
            request_key="a" * 64,
            source="clinicaltrials.gov",
            url="https://clinicaltrials.gov/api/v2/studies",
            params={"query.term": "rett"},
            status=200,
            content_type="application/json",
            fetched_at="2026-01-01T00:00:00+00:00",
            body_sha256="b" * 64,
            bytes=2,
        )
        save_raw_responses(url, [entry, entry])
        save_raw_responses(url, [])
        edge = CitationEdge(
            citing=WorkRef(pmid="1", openalex="W1"), cited=WorkRef(openalex="W2"), source="OpenAlex"
        )
        save_citation_edges(url, [edge, edge])
        update = OrgUpdate(
            source="IRSF",
            external_id="posts/1",
            kind="post",
            url="https://www.rettsyndrome.org/synthetic/",
            title="Synthetic post",
            text="Version one.",
        )
        save_org_updates(url, [update, update])
        save_org_updates(url, [update.model_copy(update={"text": "Version two."})])
        with psycopg.connect(url) as conn:
            self.assertEqual(
                conn.execute("SELECT text FROM org_update ORDER BY id").fetchall(),
                [("Version one.",), ("Version two.",)],
            )
            self.assertEqual(
                conn.execute("SELECT body_path, params FROM raw_response").fetchall(),
                [(entry.body_path, {"query.term": "rett"})],
            )
            self.assertEqual(
                conn.execute(
                    "SELECT citing_scheme, citing_id, cited_scheme, cited_id FROM citation_edge"
                ).fetchall(),
                [("pmid", "1", "openalex", "w2")],
            )

    @staticmethod
    def drop_schema(url, schema):
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
