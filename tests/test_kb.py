import json
import os
import unittest
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from gene_research import kb
from gene_research.cli import build_parser
from gene_research.database import (
    load_snapshot,
    migrate,
    recent_snapshots,
    save_extraction_run,
    save_studies,
    snapshots_to_extract,
)
from gene_research.embeddings import MAX_EMBED_CHARACTERS, embed_pending, embedding_input
from gene_research.http import HttpGateway
from gene_research.llm import OpenRouter
from gene_research.models import SourceRecord, StudyExtraction
from gene_research.passages import abstract_passages
from gene_research.pipeline import ingest


class KnowledgeBaseUnitTests(unittest.TestCase):
    def test_rrf_counts_each_study_once_per_ranking(self):
        fused = kb.rrf({"text": [1, 1, 2], "semantic": [2, 3]})
        self.assertEqual([study for study, _, _ in fused], [2, 1, 3])
        self.assertEqual(fused[0][2], ("text", "semantic"))
        self.assertAlmostEqual(fused[0][1], 1 / 62 + 1 / 61)

    def test_matrix_renders_counts_by_basis_and_states_its_scope(self):
        matrix = kb.Matrix("modality", "endpoint_domain", studies=3)
        matrix.cells = {
            ("behavioral", "communication"): {"human": [1, 2], "animal": [3]},
            (kb.UNCLASSIFIED, "motor"): {kb.UNCLASSIFIED: [3]},
        }
        markdown = kb.render_markdown(matrix)
        self.assertIn("| behavioral | 1 animal, 2 human |  |", markdown)
        self.assertIn("not that no study exists", markdown)
        self.assertEqual(markdown.splitlines()[0].split("|")[2].strip(), "communication")
        self.assertIn("behavioral,communication,human,2,1 2\n", kb.render_csv(matrix))

    def test_compare_rejects_identical_or_unknown_dimensions(self):
        for rows, cols in (("modality", "modality"), ("modality", "title; DROP TABLE study")):
            with self.subTest(cols=cols), self.assertRaises(ValueError):
                kb.compare("unused", rows, cols)

    def test_embedding_input_is_truncated(self):
        self.assertEqual(
            len(embedding_input("x" * (MAX_EMBED_CHARACTERS + 5))), MAX_EMBED_CHARACTERS
        )

    def test_ingest_reports_failed_sources(self):
        # Synthetic record; PMID 1 is not a real citation.
        record = SourceRecord(
            title="Synthetic", source="PubMed", pmid="1", url="https://pubmed.ncbi.nlm.nih.gov/1/"
        )
        sources = MagicMock()
        sources.pubmed.return_value = [record]
        sources.ctis.side_effect = httpx.ConnectError("offline")
        records, unavailable = ingest(sources, "rett", ["pubmed", "ctis"], 5)
        self.assertEqual((records, unavailable), ([record], ["CTIS"]))
        sources.pubmed.assert_called_once_with("rett", 5)

    def test_cli_parses_filters_and_commands(self):
        args = build_parser().parse_args(
            ["kb", "query", "--text", "eye gaze", "--age-group", "adult", "--no-semantic"]
        )
        self.assertEqual((args.text, args.age_group, args.no_semantic), ("eye gaze", "adult", True))
        self.assertIs(args.parser.prog.endswith("kb query"), True)
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            build_parser().parse_args(["kb", "query", "--age-group", "elderly"])
        args = build_parser().parse_args(["extract", "--pending", "--max-cost", "0.2"])
        self.assertEqual((args.pending, args.max_cost, args.limit), (True, 0.2, 10))


@unittest.skipUnless(
    os.getenv("GENE_RESEARCH_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector"
)
class KnowledgeBaseDatabaseTests(unittest.TestCase):
    def setUp(self):
        base_url = os.environ["GENE_RESEARCH_TEST_DATABASE_URL"]
        schema = f"gene_research_test_{uuid4().hex}"
        with psycopg.connect(base_url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(self.drop_schema, base_url, schema)
        self.url = make_conninfo(base_url, options=f"-csearch_path={schema},public")
        migrate(self.url)

    @staticmethod
    def drop_schema(url, schema):
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def extracted(self, pmid, abstract, **fields):
        """Save a synthetic record and an accepted extraction; return the study ID."""
        record = SourceRecord(
            title=f"Synthetic study {pmid}",
            source="PubMed",
            pmid=pmid,
            url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            abstract=abstract,
        )
        save_studies(self.url, [record], "rett")
        snapshot_id = next(row[0] for row in recent_snapshots(self.url) if row[2] == record.title)
        save_extraction_run(
            self.url,
            snapshot_id,
            abstract_passages(record),
            status="accepted",
            schema_version=2,
            prompt_version="2",
            requested_model="synthetic/model",
            model="synthetic/model",
            source_text_sha256=f"digest-{pmid}",
            attempts=1,
            input_tokens=1,
            output_tokens=1,
            cost_usd=0.0,
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            extraction=StudyExtraction.model_validate(
                {"examined_sections": ["abstract"], "publication_status": "journal_article"}
                | fields
            ),
        )
        with psycopg.connect(self.url) as conn:
            return conn.execute(
                "SELECT study_id FROM source_snapshot WHERE id = %s", (snapshot_id,)
            ).fetchone()[0]

    def test_hybrid_query_filters_and_comparison_matrix(self):
        # Synthetic studies (PMIDs 1-3 are placeholders, not real citations).
        adult = self.extracted(
            "1",
            "Adults used an eye-gaze communication device for twelve weeks.",
            evidence_basis="human",
            age_group="adult",
            interventions=[{"name": "eye-gaze device", "modality": "assistive_device"}],
            findings=[
                {
                    "endpoint": "communication",
                    "endpoint_domain": "communication",
                    "evidence": [
                        {
                            "identifier": "PMID:1",
                            "url": "https://pubmed.ncbi.nlm.nih.gov/1/",
                            "locator": "Abstract",
                            "quote": "communication",
                        }
                    ],
                }
            ],
        )
        mouse = self.extracted(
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

        hits = kb.query(self.url, text="communication")
        self.assertEqual(len(hits), 2)  # the unextracted study is searched too
        self.assertEqual(hits[0].matched_by, ("text",))
        unextracted = next(hit for hit in hits if hit.study_id not in (adult, mouse))
        self.assertEqual(unextracted.labels, {})
        labelled = next(hit for hit in hits if hit.study_id == adult)
        self.assertEqual(labelled.labels["age_group"], "adult")
        self.assertEqual(labelled.identifiers, {"pmid": "1"})

        filtered = kb.query(self.url, text="communication", filters={"age_group": "adult"})
        self.assertEqual([hit.study_id for hit in filtered], [adult])
        self.assertEqual(kb.query(self.url, filters={"modality": "gene_therapy"}), [])
        by_filter = kb.query(self.url, filters={"evidence_basis": "animal"})
        self.assertEqual([(hit.study_id, hit.matched_by) for hit in by_filter], [(mouse, ())])

        # Semantic ranking through stored embeddings; synthetic 1536-d vectors.
        def respond(request):
            texts = json.loads(request.content)["input"]
            data = [
                {"index": i, "embedding": [1.0 if "mice" in text else 0.0, 1.0] + [0.0] * 1534}
                for i, text in enumerate(texts)
            ]
            return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 3}})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            llm = OpenRouter(HttpGateway(client, sleep=lambda _: None), "synthetic-key")
            summary = embed_pending(self.url, llm, "google/gemini-embedding-001", batch=2)
            self.assertEqual((summary.embedded, summary.requests), (3, 2))
            self.assertEqual(
                embed_pending(self.url, llm, "google/gemini-embedding-001").embedded, 0
            )
            [vector], _ = llm.embed("google/gemini-embedding-001", ["mice"])
        semantic = kb.query(
            self.url, query_vector=vector, embedding_model="google/gemini-embedding-001"
        )
        self.assertEqual(semantic[0].study_id, mouse)
        self.assertEqual(semantic[0].matched_by, ("semantic",))

        matrix = kb.compare(self.url, "modality", "evidence_basis")
        self.assertEqual(matrix.studies, 2)
        self.assertEqual(
            matrix.cells,
            {
                ("assistive_device", "human"): {"human": [adult]},
                ("small_molecule", "animal"): {"animal": [mouse]},
            },
        )
        # Mouse study also collected for a second disease (a synthetic ID): stored once, and
        # each disease sees only its own studies.
        record = load_snapshot(
            self.url, next(r[0] for r in recent_snapshots(self.url) if "2" in r[2])
        )
        [saved] = save_studies(self.url, [record], "synthetic")
        self.assertEqual((saved.study_id, saved.new_study), (mouse, False))
        model = "google/gemini-embedding-001"
        for disease, studies, extracted in ((None, 3, 2), ("rett", 3, 2), ("synthetic", 1, 1)):
            with self.subTest(disease=disease):
                stats = kb.stats(self.url, model, disease)
                self.assertEqual((stats["studies"], stats["extracted"]), (studies, extracted))
                self.assertEqual(stats["embedded"], studies)
                self.assertEqual(stats["not_extracted"], studies - extracted)
        self.assertEqual(
            stats["by_disease"],
            [{"disease": "rett", "studies": 3}, {"disease": "synthetic", "studies": 1}],
        )
        self.assertEqual(kb.query(self.url, text="communication", disease="synthetic"), [])
        self.assertEqual(kb.query(self.url, text="communication", disease="unused"), [])
        near = kb.query(self.url, query_vector=vector, embedding_model=model, disease="synthetic")
        self.assertEqual([hit.study_id for hit in near], [mouse])
        humans = {"evidence_basis": "human"}
        self.assertEqual(kb.query(self.url, filters=humans, disease="synthetic"), [])
        other = kb.compare(self.url, "modality", "evidence_basis", disease="synthetic")
        self.assertEqual(other.cells, {("small_molecule", "animal"): {"animal": [mouse]}})
        self.assertEqual(kb.study_page(self.url, mouse, model)["diseases"], ["rett", "synthetic"])
        self.assertEqual(len(snapshots_to_extract(self.url, 99, 10)), 3)
        self.assertEqual(len(snapshots_to_extract(self.url, 99, 10, "synthetic")), 1)

        adults = kb.compare(self.url, "modality", "endpoint_domain", {"age_group": "adult"})
        self.assertEqual(adults.cells, {("assistive_device", "communication"): {"human": [adult]}})


if __name__ == "__main__":
    unittest.main()
