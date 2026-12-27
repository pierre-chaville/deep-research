import os
import tempfile
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
import psycopg
from fastapi.testclient import TestClient

from gene_research.api import app
from gene_research.models import Evidence
from gene_research.sources import Sources

QUERY = "Rett syndrome AND (communication OR eye gaze) AND adult"
# Synthetic identifiers and payloads exercise the source contracts offline.
ABSTRACT = "Adults and children used an eye-gaze communication device."
XML = f"""<PubmedArticleSet><PubmedArticle><MedlineCitation>
<PMID>1</PMID><Article><ArticleTitle>Communication in Rett syndrome</ArticleTitle>
<Abstract><AbstractText>{ABSTRACT}</AbstractText></Abstract></Article>
</MedlineCitation></PubmedArticle></PubmedArticleSet>"""


def source_response(request):
    if request.url.path.endswith("esearch.fcgi"):
        assert request.url.params["term"] == QUERY
        return httpx.Response(200, json={"esearchresult": {"idlist": ["1"]}})
    if request.url.path.endswith("efetch.fcgi"):
        return httpx.Response(200, text=XML)
    if request.url.path.endswith("/search"):
        return httpx.Response(
            200,
            json={
                "resultList": {
                    "result": [
                        {
                            "title": "Communication in Rett syndrome",
                            "source": "MED",
                            "id": "1",
                            "pmid": "1",
                        },
                    ]
                }
            },
        )
    if request.url.path.endswith("/references"):
        rows = [
            {"source": "MED", "id": "2", "title": "Reference"},
            {"source": "PMC", "id": "PMC4"},
            {"citationType": "BOOK", "title": "Reference without an identifier"},
        ]
        return httpx.Response(200, json={"hitCount": 3, "referenceList": {"reference": rows}})
    if request.url.path.endswith("/citations"):
        rows = [{"source": "MED", "id": "3"}, {"source": "PPR", "id": "PPR5"}]
        return httpx.Response(200, json={"hitCount": 30, "citationList": {"citation": rows}})
    return httpx.Response(200, json={"studies": []})


def setUpModule():
    # Keep archived responses from API tests out of the repository's data/raw.
    archive = tempfile.TemporaryDirectory()
    environment = patch.dict(
        os.environ, {"GENE_RESEARCH_ARCHIVE_DIR": archive.name, "GENE_RESEARCH_HTTP_MODE": "live"}
    )
    environment.start()
    unittest.addModuleCleanup(environment.stop)
    unittest.addModuleCleanup(archive.cleanup)


class LiteratureTests(unittest.TestCase):
    def test_extraction_endpoint_has_empty_and_database_error_states(self):
        params = {"study_url": "https://example.org/study"}
        with TestClient(app) as browser, patch("gene_research.api.database_url", return_value=None):
            response = browser.get("/api/literature/extraction", params=params)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json())

        with (
            TestClient(app) as browser,
            patch("gene_research.api.database_url", return_value="test-connection"),
            patch("gene_research.api.latest_extraction", return_value={"schema": "invalid"}),
        ):
            response = browser.get("/api/literature/extraction", params=params)
        self.assertEqual(response.status_code, 503)

    def test_extraction_endpoint_returns_record_and_extraction_separately(self):
        # Synthetic stored run; PMID 1 is not a real record.
        record = {
            "title": "Synthetic study",
            "source": "PubMed",
            "url": "https://pubmed.ncbi.nlm.nih.gov/1/",
            "pmid": "1",
            "abstract": "Adults used an eye-gaze device.",
            "findings": [],  # legacy payloads still carry empty extraction fields
        }
        row = {
            "id": 7,
            "snapshot_id": 3,
            "model": "synthetic/model",
            "prompt_version": "2",
            "schema_version": 2,
            "extracted_at": datetime(2026, 1, 1, tzinfo=UTC),
            "record": record,
            "extraction": {
                "age_group": "adult",
                "examined_sections": ["abstract"],
                "field_evidence": {
                    "age_group": {
                        "identifier": "PMID:1",
                        "url": "https://pubmed.ncbi.nlm.nih.gov/1/",
                        "locator": "Abstract",
                        "quote": "Adults",
                        "basis": "classified",
                        "verification": "exact",
                        "char_start": 0,
                        "char_end": 6,
                    }
                },
            },
        }
        with (
            TestClient(app) as browser,
            patch("gene_research.api.database_url", return_value="test-connection"),
            patch("gene_research.api.latest_extraction", return_value=row),
        ):
            response = browser.get(
                "/api/literature/extraction", params={"study_url": record["url"]}
            )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertNotIn("findings", data["record"])
        self.assertEqual(data["extraction"]["age_group"], "adult")
        self.assertEqual(data["extraction"]["field_evidence"]["age_group"]["basis"], "classified")
        self.assertIsNone(data["extraction"]["study_design"])

    def test_benchmark_query_deduplicates_and_carries_no_extracted_fields(self):
        upstream = httpx.Client(
            transport=httpx.MockTransport(source_response),
        )
        with (
            TestClient(app) as browser,
            patch("gene_research.api.httpx.Client", return_value=upstream),
            patch("gene_research.api.database_url", return_value=None),
        ):
            response = browser.get("/api/literature", params={"q": QUERY})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["unavailable_sources"], [])
        self.assertEqual(data["extraction_urls"], [])
        self.assertEqual(len(data["studies"]), 1)
        self.assertEqual(data["studies"][0]["abstract"], ABSTRACT)
        # Search results are retrieved records; adult relevance is only ever extracted.
        self.assertNotIn("adult_relevance", data["studies"][0])

    def test_citation_directions(self):
        with httpx.Client(transport=httpx.MockTransport(source_response)) as upstream:
            sources = Sources(upstream)
            references = sources.citations("1", "references")
            citations = sources.citations("1", "citations")
        self.assertEqual(
            [(edge.citing.pmid, edge.cited.key()) for edge in references.edges],
            [("1", ("pmid", "2")), ("1", ("pmcid", "pmc4"))],
        )
        self.assertEqual(references.edges[0].cited.title, "Reference")
        self.assertEqual((references.unresolved, references.truncated), (1, False))
        self.assertEqual(
            [edge.citing.key() for edge in citations.edges],
            [("pmid", "3"), ("europepmc", "ppr:ppr5")],
        )
        self.assertTrue(all(edge.cited.pmid == "1" for edge in citations.edges))
        # One synthetic page holds 2 of the 30 reported citations: the rest are reported missing.
        self.assertEqual((citations.total, citations.truncated), (30, True))

    def test_ncbi_api_key_is_sent_and_speeds_up_the_ncbi_policy(self):
        keys = []

        def handler(request):
            keys.append(request.url.params.get("api_key"))
            return source_response(request)

        with httpx.Client(transport=httpx.MockTransport(handler)) as upstream:
            keyed = Sources(upstream, ncbi_api_key="synthetic-key")
            keyed.pubmed(QUERY)
            self.assertEqual(keys, ["synthetic-key", "synthetic-key"])
            policy = keyed.gateway.policies["eutils.ncbi.nlm.nih.gov"]
            self.assertEqual(policy.min_interval, 0.1)
            self.assertEqual(
                Sources(upstream).gateway.policies["eutils.ncbi.nlm.nih.gov"].min_interval, 0.34
            )

    def test_api_persists_each_source_record_before_display_deduplication(self):
        upstream = httpx.Client(transport=httpx.MockTransport(source_response))
        with (
            TestClient(app) as browser,
            patch("gene_research.api.httpx.Client", return_value=upstream),
            patch("gene_research.api.database_url", return_value="test-connection"),
            patch("gene_research.api.save_studies") as save,
            patch("gene_research.api.save_raw_responses") as save_raw,
            patch(
                "gene_research.api.urls_with_extractions",
                return_value=["https://pubmed.ncbi.nlm.nih.gov/1/"],
            ) as availability,
        ):
            response = browser.get("/api/literature", params={"q": QUERY})
        self.assertEqual(response.status_code, 200)
        url, records, disease = save.call_args.args
        self.assertEqual(disease, "rett")  # the default when the search names none
        self.assertEqual(url, "test-connection")
        self.assertEqual([record.source for record in records], ["PubMed", "Europe PMC"])
        raw_url, entries = save_raw.call_args.args
        self.assertEqual(raw_url, "test-connection")
        # esearch, efetch, Europe PMC search and ClinicalTrials.gov search were archived.
        self.assertEqual(len(entries), 4)
        availability.assert_called_once_with(url, ["https://pubmed.ncbi.nlm.nih.gov/1/"])
        self.assertEqual(response.json()["extraction_urls"], ["https://pubmed.ncbi.nlm.nih.gov/1/"])

    def test_search_still_returns_studies_when_availability_check_fails(self):
        upstream = httpx.Client(transport=httpx.MockTransport(source_response))
        with (
            TestClient(app) as browser,
            patch("gene_research.api.httpx.Client", return_value=upstream),
            patch("gene_research.api.database_url", return_value="test-connection"),
            patch("gene_research.api.save_studies"),
            patch("gene_research.api.save_raw_responses"),
            patch(
                "gene_research.api.urls_with_extractions", side_effect=psycopg.errors.UndefinedTable
            ),
        ):
            response = browser.get("/api/literature", params={"q": QUERY})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["studies"]), 1)
        self.assertEqual(data["extraction_urls"], [])
        self.assertIn("migrations", data["extraction_availability_error"])

    def test_evidence_requires_excerpts_from_the_source(self):
        evidence = Evidence(
            identifier="PMID:1",
            url="https://pubmed.ncbi.nlm.nih.gov/1/",
            locator="Abstract",
            quote="eye-gaze communication device",
        )
        evidence.verify(ABSTRACT)
        with self.assertRaises(ValueError):
            evidence.verify("An unrelated passage")
