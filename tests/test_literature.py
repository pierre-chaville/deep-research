import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
import psycopg
from fastapi.testclient import TestClient

from rett.api import app
from rett.models import Evidence
from rett.sources import Sources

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
        return httpx.Response(200, json={"referenceList": {"reference": [{"id": "2"}]}})
    if request.url.path.endswith("/citations"):
        return httpx.Response(200, json={"citationList": {"citation": [{"id": "3"}]}})
    return httpx.Response(200, json={"studies": []})


def setUpModule():
    # Keep archived responses from API tests out of the repository's data/raw.
    archive = tempfile.TemporaryDirectory()
    environment = patch.dict(
        os.environ, {"RETT_ARCHIVE_DIR": archive.name, "RETT_HTTP_MODE": "live"}
    )
    environment.start()
    unittest.addModuleCleanup(environment.stop)
    unittest.addModuleCleanup(archive.cleanup)


class LiteratureTests(unittest.TestCase):
    def test_extraction_endpoint_has_empty_and_database_error_states(self):
        params = {"study_url": "https://example.org/study"}
        with TestClient(app) as browser, patch("rett.api.database_url", return_value=None):
            response = browser.get("/api/literature/extraction", params=params)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json())

        with (
            TestClient(app) as browser,
            patch("rett.api.database_url", return_value="test-connection"),
            patch("rett.api.latest_extraction", return_value={"schema": "invalid"}),
        ):
            response = browser.get("/api/literature/extraction", params=params)
        self.assertEqual(response.status_code, 503)

    def test_benchmark_query_deduplicates_and_preserves_unknown_adult_relevance(self):
        upstream = httpx.Client(
            transport=httpx.MockTransport(source_response),
        )
        with (
            TestClient(app) as browser,
            patch("rett.api.httpx.Client", return_value=upstream),
            patch("rett.api.database_url", return_value=None),
        ):
            response = browser.get("/api/literature", params={"q": QUERY})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["unavailable_sources"], [])
        self.assertEqual(data["extraction_urls"], [])
        self.assertEqual(len(data["studies"]), 1)
        self.assertEqual(data["studies"][0]["abstract"], ABSTRACT)
        self.assertIsNone(data["studies"][0]["adult_relevance"])

    def test_citation_directions(self):
        with httpx.Client(transport=httpx.MockTransport(source_response)) as upstream:
            sources = Sources(upstream)
            self.assertIn("referenceList", sources.citations("1", "references"))
            self.assertIn("citationList", sources.citations("1", "citations"))

    def test_api_persists_each_source_record_before_display_deduplication(self):
        upstream = httpx.Client(transport=httpx.MockTransport(source_response))
        with (
            TestClient(app) as browser,
            patch("rett.api.httpx.Client", return_value=upstream),
            patch("rett.api.database_url", return_value="test-connection"),
            patch("rett.api.save_studies") as save,
            patch("rett.api.save_raw_responses") as save_raw,
            patch(
                "rett.api.urls_with_extractions",
                return_value=["https://pubmed.ncbi.nlm.nih.gov/1/"],
            ) as availability,
        ):
            response = browser.get("/api/literature", params={"q": QUERY})
        self.assertEqual(response.status_code, 200)
        url, records = save.call_args.args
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
            patch("rett.api.httpx.Client", return_value=upstream),
            patch("rett.api.database_url", return_value="test-connection"),
            patch("rett.api.save_studies"),
            patch("rett.api.save_raw_responses"),
            patch("rett.api.urls_with_extractions", side_effect=psycopg.errors.UndefinedTable),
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
