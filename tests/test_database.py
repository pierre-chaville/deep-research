import os
import unittest
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from gene_research.archive import ArchiveEntry
from gene_research.database import (
    external_id,
    latest_extraction,
    load_snapshot,
    migrate,
    quarantined_runs,
    recent_snapshots,
    reusable_run,
    run_passages,
    save_citation_edges,
    save_extraction_run,
    save_org_updates,
    save_raw_responses,
    save_studies,
    snapshots_to_extract,
    study_identifiers,
    urls_with_extractions,
)
from gene_research.models import CitationEdge, OrgUpdate, SourceRecord, StudyExtraction, WorkRef
from gene_research.passages import Passage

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


@unittest.skipUnless(
    os.getenv("GENE_RESEARCH_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector"
)
class PersistenceTests(unittest.TestCase):
    def test_merge_and_snapshot_versions(self):
        base_url = os.environ["GENE_RESEARCH_TEST_DATABASE_URL"]
        schema = f"gene_research_test_{uuid4().hex}"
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
        save_studies(url, [pubmed, europe], "rett")
        save_studies(url, [pubmed, europe], "rett")
        save_studies(
            url,
            [pubmed.model_copy(update={"doi": "10.1234/example", "abstract": "Revised abstract"})],
            "rett",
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
        # One snapshot per study is chosen: the newest with text.
        self.assertEqual(snapshots_to_extract(url, 2, 10), [snapshot_id])

        abstract = Passage("Abstract", snapshot.abstract, str(pubmed.url))
        table = Passage("Table 1, row 1", "Score | 2", str(pubmed.url), True, "full_text_tables")
        run = {
            "schema_version": 2,
            "prompt_version": "2",
            "requested_model": "synthetic/model",
            "source_text_sha256": "synthetic-digest",
            "attempts": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_usd": 0.001,
            "started_at": datetime(2026, 1, 1, tzinfo=UTC),
        }
        quarantined = save_extraction_run(
            url,
            snapshot_id,
            [abstract],
            status="quarantined",
            model=None,
            quarantine=("The output failed schema validation.", "{", ["x: invalid"]),
            **run,
        )
        self.assertEqual(snapshots_to_extract(url, 2, 10), [])  # retried only explicitly
        self.assertEqual([row["id"] for row in quarantined_runs(url)], [quarantined])
        extraction = StudyExtraction.model_validate(
            {
                "study_design": "observational",
                "population": {"sample_size": 2},
                "interventions": [{"name": "Device", "modality": "assistive_device"}],
                "findings": [
                    {
                        "endpoint": "Score",
                        "endpoint_domain": "communication",
                        "evidence": [
                            {
                                "identifier": "PMID:123",
                                "url": str(pubmed.url),
                                "locator": "Table 1, row 1",
                                "quote": "Score",
                            }
                        ],
                    }
                ],
                "examined_sections": ["abstract", "full_text_tables"],
                "field_evidence": {
                    "findings.0.endpoint": {
                        "identifier": "PMID:123",
                        "url": str(pubmed.url),
                        "locator": "Table 1, row 1",
                        "quote": "Score",
                        "basis": "quoted",
                        "verification": "exact",
                        "char_start": 0,
                        "char_end": 5,
                    }
                },
            }
        )
        accepted = save_extraction_run(
            url,
            snapshot_id,
            [abstract, table],
            status="accepted",
            model="synthetic/model-2026",
            extraction=extraction,
            **run,
        )
        self.assertEqual(quarantined_runs(url), [])
        self.assertEqual(
            reusable_run(url, snapshot_id, "synthetic-digest", 2, "2", "synthetic/model"), accepted
        )
        self.assertIsNone(
            reusable_run(url, snapshot_id, "synthetic-digest", 3, "2", "synthetic/model")
        )
        self.assertEqual(snapshots_to_extract(url, 3, 10), [snapshot_id])  # stale at v3
        found_snapshot, passages = run_passages(url, accepted)
        self.assertEqual(found_snapshot, snapshot_id)
        self.assertEqual([Passage(**row) for row in passages], [abstract, table])

        with psycopg.connect(url) as conn:
            # The abstract passage was reused, the table passage added.
            self.assertEqual(conn.execute("SELECT count(*) FROM evidence_passage").fetchone()[0], 4)
            self.assertEqual(
                conn.execute(
                    "SELECT study_design, sample_size, examined_sections FROM extracted_study"
                ).fetchone(),
                ("observational", 2, ["abstract", "full_text_tables"]),
            )
            self.assertEqual(
                conn.execute(
                    """
                    SELECT finding.endpoint_domain, passage.locator, evidence.basis
                    FROM extracted_finding AS finding
                    JOIN field_evidence AS evidence ON evidence.run_id = finding.run_id
                    JOIN evidence_passage AS passage ON passage.id = evidence.passage_id
                    """
                ).fetchone(),
                ("communication", "Table 1, row 1", "quoted"),
            )
            self.assertEqual(
                conn.execute("SELECT modality FROM extracted_intervention").fetchone(),
                ("assistive_device",),
            )

        self.assertIsNone(latest_extraction(url, "https://example.org/missing"))
        self.assertEqual(
            urls_with_extractions(url, study_urls), sorted([str(pubmed.url), str(europe.url)])
        )
        # Either source URL resolves the extraction after the studies are merged.
        latest = latest_extraction(url, str(europe.url))
        self.assertEqual((latest["id"], latest["schema_version"]), (accepted, 2))
        self.assertEqual(latest["record"]["abstract"], "Revised abstract")
        self.assertEqual(StudyExtraction.model_validate(latest["extraction"]), extraction)

    def test_archive_index_citation_edges_and_identity_migration(self):
        base_url = os.environ["GENE_RESEARCH_TEST_DATABASE_URL"]
        schema = f"gene_research_test_{uuid4().hex}"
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
        save_studies(url, [TRIAL], "rett")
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
