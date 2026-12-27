import gzip
import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from gene_research.api import app
from gene_research.archive import Archive, ArchiveMiss, configured_archive, request_key
from gene_research.http import HttpGateway, Policy
from gene_research.telemetry import Tracer

URL = "https://api.example.org/records"
FAST = {"api.example.org": Policy(min_interval=0)}


class Upstream:
    """Mock transport that answers with a queue of synthetic responses and counts requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        return self.responses.pop(0) if self.responses else httpx.Response(200, json={"n": 1})


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sleeps = []

    def gateway(self, mode, upstream, tracer=None, ttl=timedelta(hours=24)):
        client = httpx.Client(transport=httpx.MockTransport(upstream))
        self.addCleanup(client.close)
        archive = Archive(self.root, mode, ttl)
        return HttpGateway(client, archive, tracer, FAST, sleep=self.sleeps.append)

    def test_live_mode_archives_body_and_strips_secret_params(self):
        upstream = Upstream()
        gateway = self.gateway("live", upstream)
        gateway.get(URL, {"q": "rett", "api_key": "synthetic-secret", "mailto": "x@example.org"})

        self.assertEqual(gateway.calls, 1)
        [entry] = gateway.archived
        self.assertEqual(entry.params, {"q": "rett"})
        self.assertEqual(entry.request_key, request_key("GET", URL, {"q": "rett"}))
        self.assertTrue((self.root / entry.body_path).exists())
        index = next((self.root / "requests").rglob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("synthetic-secret", index)
        self.assertNotIn("x@example.org", index)

    def test_replay_serves_archive_offline_and_fails_on_miss(self):
        self.gateway("live", Upstream()).get(URL, {"q": "rett"})

        offline = Upstream()
        replay = self.gateway("replay", offline)
        self.assertEqual(replay.get(URL, {"q": "rett"}).json(), {"n": 1})
        self.assertEqual((offline.requests, replay.calls), ([], 0))
        with self.assertRaises(ArchiveMiss):
            replay.get(URL, {"q": "other"})
        # ArchiveMiss is an httpx.HTTPError, so callers report it as an unavailable source.
        self.assertTrue(issubclass(ArchiveMiss, httpx.HTTPError))

    def test_post_bodies_are_part_of_the_key_and_replayed(self):
        live = self.gateway("live", Upstream())
        live.post(URL, {"page": 1})
        self.assertEqual(live.archived[0].method, "POST")
        self.assertEqual(live.archived[0].request_body, {"page": 1})
        # A GET key is unchanged by POST support, and differs from the POST key.
        self.assertEqual(request_key("GET", URL, None), request_key("GET", URL, {}))
        self.assertNotEqual(
            request_key("POST", URL, None, {"page": 1}), request_key("GET", URL, None)
        )

        replay = self.gateway("replay", Upstream())
        self.assertEqual(replay.post(URL, {"page": 1}).json(), {"n": 1})
        with self.assertRaises(ArchiveMiss):
            replay.post(URL, {"page": 2})

    def test_read_through_refetches_after_ttl(self):
        self.gateway("live", Upstream()).get(URL)

        fresh = Upstream()
        self.gateway("read-through", fresh).get(URL)
        self.assertEqual(len(fresh.requests), 0)

        stale = Upstream()
        self.gateway("read-through", stale, ttl=timedelta(0)).get(URL)
        self.assertEqual(len(stale.requests), 1)

    def test_corrupt_archived_body_is_reported(self):
        gateway = self.gateway("live", Upstream())
        gateway.get(URL)
        body = self.root / gateway.archived[0].body_path
        body.write_bytes(gzip.compress(b"tampered"))
        with self.assertRaisesRegex(ValueError, "corrupt"):
            self.gateway("replay", Upstream()).get(URL)

    def test_retries_server_errors_and_refuses_long_retry_after(self):
        upstream = Upstream(httpx.Response(503), httpx.Response(200, json={"ok": True}))
        gateway = self.gateway("live", upstream)
        self.assertEqual(gateway.get(URL).json(), {"ok": True})
        self.assertEqual(gateway.calls, 2)
        self.assertIn(1, self.sleeps)

        throttled = Upstream(httpx.Response(429, headers={"Retry-After": "60"}))
        with self.assertRaises(httpx.HTTPStatusError):
            self.gateway("live", throttled).get(URL)
        self.assertEqual(len(throttled.requests), 1)

    def test_errors_are_not_archived(self):
        gateway = self.gateway("live", Upstream(httpx.Response(404)))
        with self.assertRaises(httpx.HTTPStatusError):
            gateway.get(URL)
        self.assertEqual(gateway.archived, [])

    def test_tracer_records_http_spans_with_cache_status_and_parent(self):
        trace = self.root / "trace.jsonl"
        tracer = Tracer(trace, run_id="synthetic-run")
        self.gateway("live", Upstream()).get(URL)
        with tracer.span("pipeline_step", "fetch"):
            self.gateway("replay", Upstream(), tracer).get(URL, {"api_key": "synthetic-secret"})

        http_span, step = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertEqual((step["kind"], step["parent_id"]), ("pipeline_step", None))
        self.assertEqual(http_span["parent_id"], step["span_id"])
        self.assertEqual(http_span["name"], "api.example.org")
        self.assertTrue(http_span["attributes"]["cache_hit"])
        self.assertEqual(http_span["attributes"]["params"], {})
        self.assertEqual(http_span["run_id"], "synthetic-run")

    def test_tracer_marks_failed_spans(self):
        tracer = Tracer(self.root / "trace.jsonl")
        with self.assertRaises(ArchiveMiss):
            self.gateway("replay", Upstream(), tracer).get(URL)
        span = json.loads((self.root / "trace.jsonl").read_text())
        self.assertEqual((span["status"], span["error"]), ("error", "ArchiveMiss"))

    def test_settings_select_mode_and_reject_unknown_values(self):
        with patch.dict(os.environ, {"GENE_RESEARCH_HTTP_MODE": "off"}):
            self.assertIsNone(configured_archive())
        with patch.dict(
            os.environ,
            {"GENE_RESEARCH_HTTP_MODE": "replay", "GENE_RESEARCH_ARCHIVE_DIR": str(self.root)},
        ):
            self.assertEqual(configured_archive().mode, "replay")
        with (
            patch.dict(os.environ, {"GENE_RESEARCH_HTTP_MODE": "sometimes"}),
            self.assertRaisesRegex(ValueError, "GENE_RESEARCH_HTTP_MODE"),
        ):
            configured_archive()

    def test_api_reports_replay_misses_as_unavailable_sources(self):
        environment = {
            "GENE_RESEARCH_HTTP_MODE": "replay",
            "GENE_RESEARCH_ARCHIVE_DIR": str(self.root),
        }
        with (
            patch.dict(os.environ, environment),
            patch("gene_research.api.database_url", return_value=None),
            TestClient(app) as browser,
        ):
            response = browser.get("/api/literature", params={"q": "rett", "source": "pubmed"})
        self.assertEqual(response.status_code, 502)
        self.assertIn("PubMed", response.json()["detail"])
