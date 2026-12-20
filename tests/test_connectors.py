import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import httpx

from rett.archive import Archive
from rett.http import HttpGateway
from rett.sources import biorxiv, ctis, openalex, trials

# Every payload below is synthetic and mirrors the shape of the live APIs
# (checked against real responses on 2026-12-20); identifiers are obviously fake.


def gateway(handler, archive=None):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return HttpGateway(client, archive, sleep=lambda seconds: None)


def oa_work(number, pmid=None, pmcid=None, doi=None, title=None):
    ids = {"openalex": f"https://openalex.org/W{number}"}
    if pmid:
        ids["pmid"] = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}"
    if pmcid:
        ids["pmcid"] = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}"
    if doi:
        ids["doi"] = f"https://doi.org/{doi}"
    return {"id": ids["openalex"], "doi": ids.get("doi"), "ids": ids, "title": title}


class OpenAlexTests(unittest.TestCase):
    def test_references_parse_identifiers_and_keep_unresolved_works(self):
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path == "/works/pmid:1":
                root = oa_work(1, pmid="1", pmcid="2", doi="10.0000/Root", title="Root")
                root["referenced_works"] = ["https://openalex.org/W2", "https://openalex.org/W3"]
                return httpx.Response(200, json=root)
            self.assertEqual(request.url.params["filter"], "ids.openalex:W2|W3")
            return httpx.Response(200, json={"meta": {"count": 1}, "results": [oa_work(2)]})

        result = openalex.citations(gateway(handler), "pmid:1", "references")

        self.assertEqual(result.work.pmid, "1")
        self.assertEqual(result.work.pmcid, "PMC2")
        self.assertEqual(result.work.doi, "10.0000/Root")
        self.assertEqual(result.work.openalex, "W1")
        self.assertEqual([edge.cited.openalex for edge in result.edges], ["W2", "W3"])
        # W3 was not returned by the batch lookup: the edge stays, with no invented fields.
        self.assertIsNone(result.edges[1].cited.title)
        self.assertIsNone(result.edges[1].cited.pmid)
        self.assertEqual((result.total, result.truncated), (2, False))
        self.assertEqual(len(requests), 2)

    def test_forward_citations_without_key_report_truncation(self):
        def handler(request):
            if request.url.path == "/works/W1":
                return httpx.Response(200, json=oa_work(1) | {"referenced_works": []})
            self.assertEqual(request.url.params["filter"], "cites:W1")
            self.assertNotIn("cursor", request.url.params)
            return httpx.Response(
                200,
                json={"meta": {"count": 250, "next_cursor": "c2"}, "results": [oa_work(5)]},
            )

        result = openalex.citations(gateway(handler), "W1", "citations")
        self.assertEqual([edge.citing.openalex for edge in result.edges], ["W5"])
        self.assertEqual(result.edges[0].cited.openalex, "W1")
        self.assertEqual((result.total, result.truncated), (250, True))

    def test_forward_citations_with_key_follow_cursor_and_keep_key_out_of_archive(self):
        cursors = []

        def handler(request):
            self.assertEqual(request.url.params["api_key"], "synthetic-key")
            if request.url.path == "/works/W1":
                return httpx.Response(200, json=oa_work(1) | {"referenced_works": []})
            cursors.append(request.url.params["cursor"])
            if request.url.params["cursor"] == "*":
                meta = {"count": 2, "next_cursor": "c2"}
                return httpx.Response(200, json={"meta": meta, "results": [oa_work(5)]})
            meta = {"count": 2, "next_cursor": None}
            return httpx.Response(200, json={"meta": meta, "results": [oa_work(6)]})

        with tempfile.TemporaryDirectory() as root:
            archive = Archive(Path(root))
            result = openalex.citations(
                gateway(handler, archive), "W1", "citations", api_key="synthetic-key"
            )
            stored = "".join(
                path.read_text(encoding="utf-8") for path in Path(root).rglob("*.json")
            )
        self.assertEqual(cursors, ["*", "c2"])
        self.assertEqual(len(result.edges), 2)
        self.assertFalse(result.truncated)
        self.assertNotIn("synthetic-key", stored)

    def test_rejects_unknown_identifiers_and_directions(self):
        with self.assertRaises(ValueError):
            openalex.citations(gateway(lambda request: None), "1; drop", "references")
        with self.assertRaises(ValueError):
            openalex.citations(gateway(lambda request: None), "W1", "sideways")


def preprint(number, title, abstract="Synthetic abstract.", version="1"):
    return {
        "doi": f"10.0000/synthetic.{number}",
        "title": title,
        "version": version,
        "abstract": abstract,
        "category": "neuroscience",
        "server": "bioRxiv",
    }


class BiorxivTests(unittest.TestCase):
    def test_pages_window_and_keeps_only_rett_relevant_preprints(self):
        paths = []

        def handler(request):
            paths.append(request.url.path)
            if request.url.path.endswith("/0"):
                rows = [preprint(1, "MECP2 reactivation in neurons", version="2")] + [
                    preprint(n, "Unrelated topic") for n in range(2, 31)
                ]
                message = {"status": "ok", "cursor": 0, "count": 30, "total": "31"}
            else:
                rows = [preprint(31, "Unrelated", abstract="A Rett syndrome mouse model.")]
                message = {"status": "ok", "cursor": 30, "count": 1, "total": "31"}
            return httpx.Response(200, json={"messages": [message], "collection": rows})

        studies = biorxiv.preprints(gateway(handler), date(2026, 1, 1), date(2026, 1, 7))
        self.assertEqual(
            paths,
            [
                "/details/biorxiv/2026-01-01/2026-01-07/0",
                "/details/biorxiv/2026-01-01/2026-01-07/30",
            ],
        )
        self.assertEqual(
            [study.doi for study in studies], ["10.0000/synthetic.1", "10.0000/synthetic.31"]
        )
        self.assertEqual(
            str(studies[0].url), "https://www.biorxiv.org/content/10.0000/synthetic.1v2"
        )
        self.assertEqual(studies[0].source, "bioRxiv")
        self.assertIsNone(studies[0].pmid)

    def test_empty_window_and_oversized_window(self):
        empty = {"messages": [{"status": "no posts found"}], "collection": []}
        self.assertEqual(
            biorxiv.preprints(
                gateway(lambda request: httpx.Response(200, json=empty)),
                date(2026, 1, 1),
                date(2026, 1, 1),
                server="medrxiv",
            ),
            [],
        )
        full = {
            "messages": [{"status": "ok", "cursor": 0, "count": 30, "total": "9000"}],
            "collection": [preprint(1, "Unrelated")],
        }
        with self.assertRaisesRegex(ValueError, "narrow"):
            biorxiv.preprints(
                gateway(lambda request: httpx.Response(200, json=full)),
                date(2026, 1, 1),
                date(2026, 6, 1),
                max_pages=2,
            )
        with self.assertRaises(ValueError):
            biorxiv.preprints(
                gateway(lambda request: None), date(2026, 1, 1), date(2026, 1, 1), "arxiv"
            )


def trial(nct):
    return {"protocolSection": {"identificationModule": {"nctId": nct, "briefTitle": "Trial"}}}


class TrialRecordTests(unittest.TestCase):
    def test_pages_full_records_with_update_filter(self):
        params = []

        def handler(request):
            params.append(dict(request.url.params))
            if "pageToken" not in request.url.params:
                body = {"totalCount": 2, "studies": [trial("NCT00000001")], "nextPageToken": "t2"}
            else:
                body = {"totalCount": 2, "studies": [trial("NCT00000002")]}
            return httpx.Response(200, json=body)

        records = trials.records(gateway(handler), "Rett syndrome", date(2026, 12, 1))
        self.assertEqual(
            [row["protocolSection"]["identificationModule"]["nctId"] for row in records],
            ["NCT00000001", "NCT00000002"],
        )
        self.assertEqual(params[0]["query.cond"], "Rett syndrome")
        self.assertEqual(
            params[0]["filter.advanced"], "AREA[LastUpdatePostDate]RANGE[2026-12-01,MAX]"
        )
        self.assertEqual(params[1]["pageToken"], "t2")

    def test_rejects_records_without_nct_id_and_runaway_paging(self):
        broken = {"studies": [{"protocolSection": {"identificationModule": {}}}]}
        with self.assertRaises(ValueError):
            trials.records(gateway(lambda request: httpx.Response(200, json=broken)), "Rett")
        endless = {"studies": [trial("NCT00000001")], "nextPageToken": "again"}
        with self.assertRaisesRegex(ValueError, "pages"):
            trials.records(
                gateway(lambda request: httpx.Response(200, json=endless)), "Rett", max_pages=3
            )


def ctis_row(number, **fields):
    return {
        "ctNumber": f"2024-50000{number}-00-00",
        "ctTitle": f"Synthetic trial {number}",
        "trialPhase": "Therapeutic exploratory (Phase II)",
        "ageGroup": "18-64 years",
        "gender": "Female",
        "totalNumberEnrolled": "24",
    } | fields


class CtisTests(unittest.TestCase):
    def test_search_posts_condition_and_pages(self):
        bodies = []

        def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            page = body["pagination"]["page"]
            rows = [ctis_row(page)] if page == 1 else [ctis_row(page, totalNumberEnrolled="")]
            return httpx.Response(200, json={"pagination": {"nextPage": page == 1}, "data": rows})

        studies = ctis.search(gateway(handler), "Rett syndrome")
        self.assertEqual([body["pagination"]["page"] for body in bodies], [1, 2])
        self.assertEqual(bodies[0]["searchCriteria"]["medicalCondition"], "Rett syndrome")
        self.assertEqual(studies[0].trial_id, "2024-500001-00-00")
        self.assertEqual(studies[0].source, "CTIS")
        self.assertEqual(studies[0].population.sample_size, 24)
        self.assertEqual(studies[0].population.sex, "Female")
        # Missing or blank fields stay None.
        self.assertIsNone(studies[1].population.sample_size)
        self.assertIsNone(studies[0].abstract)

    def test_rejects_malformed_numbers_and_mismatched_details(self):
        with self.assertRaises(ValueError):
            ctis.parse_row(ctis_row(1, ctNumber="NCT00000001"))
        with self.assertRaises(ValueError):
            ctis.details(gateway(lambda request: None), "../2024")
        other = {"ctNumber": "2024-500009-00-00"}
        with self.assertRaisesRegex(ValueError, "does not match"):
            ctis.details(
                gateway(lambda request: httpx.Response(200, json=other)), "2024-500001-00-00"
            )
