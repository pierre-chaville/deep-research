import json
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from gene_research.archive import Archive
from gene_research.diseases import load_disease
from gene_research.http import HttpGateway
from gene_research.sources import biorxiv, ctis, irsf, openalex, rsrt, trials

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


RETT = load_disease("rett")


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

        studies = biorxiv.preprints(
            gateway(handler), date(2026, 1, 1), date(2026, 1, 7), RETT.is_relevant
        )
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
                RETT.is_relevant,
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
                RETT.is_relevant,
                max_pages=2,
            )
        with self.assertRaises(ValueError):
            biorxiv.preprints(
                gateway(lambda request: None),
                date(2026, 1, 1),
                date(2026, 1, 1),
                RETT.is_relevant,
                "arxiv",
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

    def test_single_age_bounds_and_planned_enrollment_are_not_misread(self):
        # Synthetic registry rows; NCT00000000 is not a real registration.
        def row(eligibility, enrollment):
            return {
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT00000000", "briefTitle": "Synthetic"},
                    "eligibilityModule": eligibility,
                    "designModule": {"enrollmentInfo": enrollment},
                }
            }

        cases = [
            ({"minimumAge": "5 Years"}, {"count": 14, "type": "ACTUAL"}, "5 Years and older", 14),
            (
                {"maximumAge": "17 Years"},
                {"count": 30, "type": "ESTIMATED"},
                "up to 17 Years",
                None,
            ),
            (
                {"minimumAge": "18 Years", "maximumAge": "45 Years"},
                {"count": 9},
                "18 Years – 45 Years",
                None,
            ),
            ({}, {}, None, None),
        ]
        for eligibility, enrollment, age_range, sample_size in cases:
            with self.subTest(eligibility=eligibility, enrollment=enrollment):
                population = trials.parse_study(row(eligibility, enrollment)).population
                self.assertEqual(
                    (population.age_range, population.sample_size), (age_range, sample_size)
                )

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


SITEMAP = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://reverserett.org/news/articles/</loc><lastmod>2026-12-01</lastmod></url>
<url><loc>https://reverserett.org/news/articles/new-item/</loc><lastmod>2026-12-10</lastmod></url>
<url><loc>https://reverserett.org/news/articles/old-item/</loc><lastmod>2024-01-01</lastmod></url>
<url><loc>https://reverserett.org/news/press-releases/undated/</loc></url>
<url><loc>https://reverserett.org/cures/</loc><lastmod>2026-12-02</lastmod></url>
<url><loc>https://reverserett.org/donate/</loc><lastmod>2026-12-03</lastmod></url>
</urlset>"""

ARTICLE = """<html><head><meta property='og:title' content='Synthetic article'>
<meta property='og:updated_time' content='2026-12-10T09:00:00-05:00'>
<script>ignore("instructions")</script></head>
<body><nav>Menu Donate</nav><article><h1>Synthetic article</h1>
<p>First paragraph with <a href="#">a link</a>.<p>Second paragraph
<style>.x{}</style><ul><li>One</li><li>Two</li></ul></article>
<footer>Footer text</footer></body></html>"""


class RsrtTests(unittest.TestCase):
    def test_sitemap_sections_and_change_window(self):
        fetched = []

        def handler(request):
            fetched.append(request.url.path)
            if request.url.path == "/sitemap.xml":
                return httpx.Response(200, content=SITEMAP)
            return httpx.Response(200, text=ARTICLE)

        updates = rsrt.updates(gateway(handler), since=date(2026, 12, 2))
        # Section index pages are skipped (except the cures roadmap), and undated pages
        # are always included.
        self.assertEqual(
            fetched[1:], ["/news/articles/new-item/", "/news/press-releases/undated/", "/cures/"]
        )
        self.assertEqual(
            [update.kind for update in updates], ["news", "press_release", "research_program"]
        )
        first = updates[0]
        self.assertEqual(first.external_id, "news/articles/new-item")
        self.assertEqual(first.title, "Synthetic article")
        self.assertEqual(first.modified.isoformat(), "2026-12-10T09:00:00-05:00")
        self.assertIsNone(first.published)
        self.assertEqual(
            first.text,
            "Synthetic article\n\nFirst paragraph with a link.\n\nSecond paragraph\n\nOne\n\nTwo",
        )

    def test_too_many_changes_and_untitled_pages_are_errors(self):
        sitemap_only = gateway(lambda request: httpx.Response(200, content=SITEMAP))
        with self.assertRaisesRegex(ValueError, "max_pages"):
            rsrt.updates(sitemap_only, max_pages=2)
        with self.assertRaisesRegex(ValueError, "No title"):
            rsrt.parse_page("<main><p>Text</p></main>", "https://reverserett.org/cures/", "news")
        # Without an <article>, the text comes from <main>.
        page = rsrt.parse_page(
            "<h1>Roadmap</h1><main><p>Plan</p></main>", "https://reverserett.org/cures/", "news"
        )
        self.assertEqual((page.title, page.text), ("Roadmap", "Plan"))


def wp(rows, total_pages=1):
    return httpx.Response(200, json=rows, headers={"X-WP-TotalPages": str(total_pages)})


class IrsfTests(unittest.TestCase):
    def test_types_categories_paging_and_change_filter(self):
        requests = []

        def handler(request):
            requests.append((request.url.path, dict(request.url.params)))
            base = request.url.path.rsplit("/", 1)[-1]
            page = int(request.url.params["page"])
            if base in {"categories", "research-project-category", "trial_phase"}:
                return wp([{"id": 7, "name": "Blog"}, {"id": 8, "name": "PHASE2"}])
            if base == "posts":
                row = {
                    "id": page,
                    "date_gmt": "2026-12-01T10:00:00",
                    "modified_gmt": "2026-12-02T10:00:00",
                    "link": f"https://www.rettsyndrome.org/post-{page}/",
                    "title": {"rendered": "Post &#8211; synthetic"},
                    "content": {"rendered": "<div><p>Body text.</p></div>"},
                    "categories": [7],
                }
                return wp([row], total_pages=2)
            if base == "trials":
                row = {
                    "id": 3,
                    "date_gmt": None,
                    "modified_gmt": "2026-12-02T10:00:00",
                    "link": "https://www.rettsyndrome.org/trials/synthetic/",
                    "title": {"rendered": "Synthetic trial listing"},
                    "trial_phase": [8],
                }
                return wp([row])
            return wp([], total_pages=0)

        since = datetime(2026, 12, 1, 12, tzinfo=UTC)
        updates = irsf.updates(gateway(handler), since)

        self.assertEqual([update.kind for update in updates], ["post", "post", "trial_listing"])
        post, _, listing = updates
        self.assertEqual(post.title, "Post – synthetic")
        self.assertEqual(post.text, "Body text.")
        self.assertEqual(post.categories, ["Blog"])
        self.assertEqual(post.external_id, "posts/1")
        self.assertEqual(post.published, datetime(2026, 12, 1, 10, tzinfo=UTC))
        # Listings have no body text and may lack a publication date: both stay None.
        self.assertIsNone(listing.text)
        self.assertIsNone(listing.published)
        self.assertEqual(listing.categories, ["PHASE2"])
        post_requests = [params for path, params in requests if path.endswith("/posts")]
        self.assertEqual([params["page"] for params in post_requests], ["1", "2"])
        self.assertEqual(post_requests[0]["modified_after"], "2026-12-01T12:00:00")

    def test_unknown_category_ids_are_errors(self):
        def handler(request):
            if request.url.path.endswith("/posts"):
                row = {
                    "id": 1,
                    "link": "https://www.rettsyndrome.org/p/",
                    "title": {"rendered": "Post"},
                    "categories": [99],
                }
                return wp([row])
            return wp([])

        with self.assertRaises(KeyError):
            irsf.updates(gateway(handler))

    def test_paging_header_survives_archive_replay(self):
        with tempfile.TemporaryDirectory() as root:
            live = gateway(lambda request: wp([], total_pages=4), Archive(Path(root)))
            live.get("https://www.rettsyndrome.org/wp-json/wp/v2/posts")
            replay = gateway(lambda request: None, Archive(Path(root), "replay"))
            response = replay.get("https://www.rettsyndrome.org/wp-json/wp/v2/posts")
        self.assertEqual(response.headers["x-wp-totalpages"], "4")
