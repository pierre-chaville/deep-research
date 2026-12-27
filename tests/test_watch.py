"""Tests for Module C, the weekly watch.

All identifiers are synthetic (NCT00000001 to NCT00000003, PMID 1, PMID 2), and so are all
payloads.
"""

import copy
import json
import os
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from gene_research.database import migrate, save_studies
from gene_research.diseases import load_disease
from gene_research.http import HttpGateway
from gene_research.sources import Sources, europepmc, pubmed
from gene_research.sources.trials import parse_study
from gene_research.watch import digest, store
from gene_research.watch.rules import (
    EscalationLimits,
    evaluate,
    load_rules,
    relate,
    significance_class,
)
from gene_research.watch.runner import (
    EscalationResult,
    Watch,
    WatchConfig,
    iso_week,
    run_week,
    week_bounds,
)
from gene_research.watch.trial_diff import content_hash, diff, tracked_fields


def trial_row(**status) -> dict:
    """A synthetic ClinicalTrials.gov v2 record (NCT00000001 is not a real trial)."""
    status_module = {
        "overallStatus": "RECRUITING",
        "startDateStruct": {"date": "2026-01", "type": "ACTUAL"},
        "primaryCompletionDateStruct": {"date": "2027-06-30", "type": "ESTIMATED"},
        "completionDateStruct": {"date": "2027-12", "type": "ESTIMATED"},
        "lastUpdatePostDateStruct": {"date": "2026-12-01", "type": "ACTUAL"},
    } | status
    return {
        "hasResults": False,
        "protocolSection": {
            "identificationModule": {"nctId": "NCT00000001", "briefTitle": "Synthetic trial"},
            "statusModule": status_module,
            "designModule": {
                "studyType": "INTERVENTIONAL",
                "phases": ["PHASE3"],
                "enrollmentInfo": {"count": 40, "type": "ESTIMATED"},
            },
            "eligibilityModule": {"minimumAge": "18 Years", "sex": "FEMALE"},
            "outcomesModule": {
                "primaryOutcomes": [{"measure": "Score A", "timeFrame": "Week 12"}],
                "secondaryOutcomes": [{"measure": "Score B", "timeFrame": "Week 12"}],
            },
            "armsInterventionsModule": {"interventions": [{"type": "DRUG", "name": "Drug X"}]},
            "contactsLocationsModule": {"locations": [{"city": "A"}, {"city": "B"}]},
        },
    }


def phase1_row(nct: str, drug: str) -> dict:
    """A synthetic phase 1 record under another synthetic NCT ID."""
    row = copy.deepcopy(trial_row())
    protocol = row["protocolSection"]
    protocol["identificationModule"] = {"nctId": nct, "briefTitle": f"Synthetic trial {nct}"}
    protocol["designModule"]["phases"] = ["PHASE1"]
    protocol["armsInterventionsModule"] = {"interventions": [{"type": "DRUG", "name": drug}]}
    return row


ARTICLE = b"""<PubmedArticle><MedlineCitation><PMID>%s</PMID><Article><ArticleTitle>%s</ArticleTitle>
<Abstract><AbstractText>Synthetic abstract.</AbstractText></Abstract></Article></MedlineCitation>
</PubmedArticle>"""


def pubmed_xml(*pmids: str) -> bytes:
    """Synthetic efetch XML for the given (synthetic) PMIDs."""
    articles = b"".join(ARTICLE % (p.encode(), b"Synthetic paper " + p.encode()) for p in pmids)
    return b"<PubmedArticleSet>%s</PubmedArticleSet>" % articles


class TrialDiffTests(unittest.TestCase):
    def test_typed_changes_cite_their_registry_field(self):
        old = tracked_fields(trial_row())
        row = trial_row(
            overallStatus="ACTIVE_NOT_RECRUITING",
            primaryCompletionDateStruct={"date": "2027-09-30", "type": "ESTIMATED"},
            resultsFirstPostDateStruct={"date": "2026-12-10"},
        )
        protocol = row["protocolSection"]
        protocol["designModule"]["enrollmentInfo"] = {"count": 38, "type": "ACTUAL"}
        protocol["eligibilityModule"]["minimumAge"] = "16 Years"
        protocol["outcomesModule"]["primaryOutcomes"][0]["timeFrame"] = "Week 16"
        protocol["outcomesModule"]["secondaryOutcomes"] = [{"measure": "Score C"}]
        protocol["contactsLocationsModule"]["locations"].append({"city": "C"})
        changes = {(c.change_type, c.field): c for c in diff(old, tracked_fields(row))}
        status = changes["status_change", "overall_status"]
        self.assertEqual((status.old, status.new), ("RECRUITING", "ACTIVE_NOT_RECRUITING"))
        self.assertEqual(status.locator, "protocolSection.statusModule.overallStatus")
        shift = changes["date_shift", "primary_completion_date"]
        self.assertEqual((shift.detail["days"], shift.detail["precision"]), (92, "day"))
        self.assertIn(("results_posted", "results_first_posted"), changes)
        self.assertIn(("enrollment_change", "enrollment"), changes)
        self.assertIn(("eligibility_change", "minimum_age"), changes)
        modified = changes["outcome_modified", "primary_outcomes"]
        self.assertEqual(modified.locator, "protocolSection.outcomesModule.primaryOutcomes[0]")
        self.assertIn(("outcome_added", "secondary_outcomes"), changes)
        self.assertIn(("outcome_removed", "secondary_outcomes"), changes)
        self.assertEqual(changes["site_count_change", "site_count"].new, 3)
        self.assertNotIn(
            "date_shift", {c.change_type for c in changes.values() if c.field == "start_date"}
        )

    def test_unchanged_record_has_no_changes_and_ignores_the_update_stamp(self):
        old = tracked_fields(trial_row())
        new = tracked_fields(trial_row(lastUpdatePostDateStruct={"date": "2026-12-20"}))
        self.assertEqual(diff(old, new), [])
        self.assertEqual(content_hash(old), content_hash(new))

    def test_month_precision_and_date_type_changes(self):
        old = tracked_fields(trial_row())
        new = tracked_fields(
            trial_row(
                completionDateStruct={"date": "2028-01", "type": "ESTIMATED"},
                startDateStruct={"date": "2026-01", "type": "ESTIMATED"},
            )
        )
        changes = {c.field: c for c in diff(old, new)}
        self.assertEqual(changes["completion_date"].detail["precision"], "month")
        self.assertEqual(changes["start_date"].change_type, "date_type_change")

    def test_missing_modules_stay_none(self):
        row = trial_row()
        del row["protocolSection"]["contactsLocationsModule"]
        del row["protocolSection"]["designModule"]["enrollmentInfo"]
        fields = tracked_fields(row)
        self.assertIsNone(fields["site_count"])
        self.assertIsNone(fields["enrollment"])
        self.assertIsNone(fields["maximum_age"])


RETT = load_disease("rett")


class RuleTests(unittest.TestCase):
    rules = load_rules(RETT)

    def fact(self, **values):
        return {
            "kind": "trial_change",
            "subject": "NCT00000001",
            "trial_id": "NCT00000001",
        } | values

    def test_configured_rules_load(self):
        self.assertEqual(
            {rule.id for rule in self.rules},
            {
                "results_posted",
                "phase2_3_status_change",
                "first_in_human",
                "gene_targeted_outcome",
                "contradiction_candidate",
            },
        )

    def test_phase_filter_and_template(self):
        phase3 = self.fact(change_type="status_change", phases=["PHASE3"], title="T")
        phase1 = self.fact(change_type="status_change", phases=["PHASE1"], subject="NCT00000002")
        [event] = evaluate(self.rules, [phase3, phase1])
        self.assertEqual(event.rule_id, "phase2_3_status_change")
        self.assertIn("NCT00000001 (T, PHASE3)", event.question)
        # A missing template value reads "not stated", never a guess.
        self.assertIn("evidence for not stated", event.question)
        self.assertEqual(len(event.sub_questions), 2)

    def test_first_in_human_needs_a_new_intervention(self):
        known = {"kind": "new_trial", "subject": "NCT00000003", "phases": ["PHASE1"]}
        new = known | {"subject": "NCT00000004", "new_interventions": ["Drug Y"]}
        events = evaluate(self.rules, [known | {"new_interventions": []}, new])
        self.assertEqual(
            [(e.rule_id, e.subject) for e in events], [("first_in_human", "NCT00000004")]
        )

    def test_extraction_rule_needs_a_modality_and_a_result(self):
        fact = {"kind": "extraction", "subject": "PMID:1", "modalities": ["gene_therapy"]}
        self.assertEqual(evaluate(self.rules, [fact | {"results": []}]), [])
        [event] = evaluate(self.rules, [fact | {"results": [{"endpoint": "x"}]}])
        self.assertEqual(event.rule_id, "gene_targeted_outcome")

    def test_significance_is_read_from_the_text_only(self):
        cases = {
            "p = 0.03": "significant",
            "p<0.001": "significant",
            "P = 0.21": "not_significant",
            "p > 0.05": "not_significant",
            "not statistically significant": "not_significant",
            "non-significant trend": "not_significant",
            "significantly improved": "significant",
            "improved": None,
            None: None,
            "p < 0.2": None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(significance_class(text), expected)

    def test_relations_between_new_and_stored_findings(self):
        def finding(run_id, significance, intervention="Drug X", domain="communication"):
            return {
                "run_id": run_id,
                "identifier": f"PMID:{run_id}",
                "interventions": [intervention],
                "endpoint_domain": domain,
                "evidence_basis": "human",
                "significance": significance,
            }

        stored = [finding(1, "p = 0.01"), finding(2, "p = 0.40"), finding(3, None)]
        relations = relate([finding(9, "p = 0.02"), finding(8, "p = 0.02", "Drug Z")], stored)
        by_relation = {(r["relation"], r["new"]["run_id"]): r for r in relations}
        self.assertEqual(by_relation["reinforces", 9]["existing"][0]["run_id"], 1)
        self.assertEqual(by_relation["challenges", 9]["existing"][0]["run_id"], 2)
        self.assertEqual(by_relation["related", 9]["existing"][0]["run_id"], 3)
        self.assertEqual(by_relation["extends", 8]["existing"], [])
        # A re-extraction of a stored study is not compared with the study itself.
        again = finding(10, "p = 0.40") | {"identifier": "PMID:1"}
        self.assertEqual([r["existing"] for r in relate([again], [finding(1, "p = 0.01")])], [[]])
        # A finding without an endpoint domain has no key and is not compared.
        self.assertEqual(relate([finding(7, "p = 0.01", domain=None)], stored), [])


class WindowConnectorTests(unittest.TestCase):
    def gateway(self, handler):
        return HttpGateway(httpx.Client(transport=httpx.MockTransport(handler)))

    def test_pubmed_window_uses_entrez_dates_and_refuses_to_truncate(self):
        seen = []

        def handler(request):
            seen.append(request.url)
            if request.url.path.endswith("esearch.fcgi"):
                return httpx.Response(200, json={"esearchresult": {"count": "1", "idlist": ["1"]}})
            return httpx.Response(200, content=pubmed_xml("1"))

        [record] = pubmed.recent(
            self.gateway(handler), "Rett", date(2026, 12, 1), date(2026, 12, 7)
        )
        self.assertEqual(record.pmid, "1")
        params = seen[0].params
        self.assertEqual(
            (params["datetype"], params["mindate"], params["maxdate"]),
            ("edat", "2026/12/01", "2026/12/07"),
        )

        def too_many(request):
            return httpx.Response(200, json={"esearchresult": {"count": "5000", "idlist": []}})

        with self.assertRaisesRegex(ValueError, "narrow the window"):
            pubmed.recent(self.gateway(too_many), "Rett", date(2026, 12, 1), date(2026, 12, 7))

    def test_europe_pmc_window_pages_with_cursor_mark(self):
        cursors = []

        def handler(request):
            cursor = request.url.params["cursorMark"]
            cursors.append(cursor)
            self.assertIn("FIRST_IDATE:[2026-12-01 TO 2026-12-07]", request.url.params["query"])
            rows = (
                [{"id": "1", "source": "MED", "pmid": "1", "title": "A"}] if cursor == "*" else []
            )
            return httpx.Response(
                200, json={"resultList": {"result": rows}, "nextCursorMark": "next"}
            )

        records = europepmc.recent(
            self.gateway(handler), "Rett", date(2026, 12, 1), date(2026, 12, 7)
        )
        self.assertEqual([r.pmid for r in records], ["1"])
        self.assertEqual(cursors, ["*", "next"])


class WeekTests(unittest.TestCase):
    def test_iso_weeks(self):
        self.assertEqual(iso_week(datetime(2026, 12, 24, tzinfo=UTC)), "2026-W52")
        start, end = week_bounds("2026-W52")
        self.assertEqual((start.date(), end.date()), (date(2026, 12, 21), date(2026, 12, 28)))
        with self.assertRaisesRegex(ValueError, "ISO week"):
            week_bounds("2026-52")


CONFIG = WatchConfig(
    disease=RETT,
    overlap_days=14,
    first_window_days=7,
    sources=["pubmed", "europe-pmc", "biorxiv", "medrxiv", "clinicaltrials"],
    max_tracked_details=10,
    extraction_max_records=5,
    extraction_max_cost_usd=0.1,
    escalation_max_runs=2,
    escalation_max_cost_usd=1.2,
    escalation_preset=EscalationLimits(),
    max_cost_all_diseases_usd=5.0,
)


# A synthetic second disease; the replayed sources return the same records for it.
OTHER = copy.replace(
    CONFIG,
    disease=RETT.model_copy(update={"id": "synthetic", "name": "Synthetic disorder"}),
)


def empty_results(config=CONFIG) -> dict:
    window = {"start": "2026-12-14T00:00:00+00:00", "end": "2026-12-16T12:00:00+00:00"}
    polls = {s: {"status": "ok", "results": 0, "new": [], "updated": []} for s in config.sources}
    del polls["clinicaltrials"]
    return {
        "windows": {"windows": {s: window | {"first_poll": False} for s in config.sources}},
        "poll": {"polls": polls},
        "trials": {"status": "ok", "results": 3, "baseline": False, "new": [], "trials_changed": 0},
        "extract": {"accepted": [], "quarantined": [], "failed": [], "overflow": [], "cost_usd": 0},
        "compare": {"relations": [], "extractions": []},
        "escalate": {"events": []},
        "trial_changes": [],
    }


class DigestTests(unittest.TestCase):
    def test_an_empty_week_still_reports_what_was_searched(self):
        text = digest.render(
            "2026-W51", empty_results(), CONFIG, datetime(2026, 12, 16, 12, tzinfo=UTC), False, {}
        )
        self.assertIn("None found in the searched windows (see Coverage).", text)
        self.assertIn("not that nothing was published", text)
        self.assertIn(
            "| PubMed | 2026-12-14 00:00 UTC to 2026-12-16 12:00 UTC | ok | 0 | 0 |", text
        )
        self.assertIn("No materiality rule matched this week.", text)

    def test_failed_sources_are_named(self):
        results = empty_results()
        results["poll"]["polls"]["medrxiv"] = {
            "status": "failed",
            "error": "HTTPStatusError 404",
            "results": 0,
        }
        text = digest.render(
            "2026-W51", results, CONFIG, datetime(2026, 12, 16, tzinfo=UTC), True, {}
        )
        self.assertIn("Sources that failed this week: medRxiv.", text)
        self.assertIn("| medRxiv |", text)
        self.assertIn("HTTPStatusError 404", text)
        self.assertIn("Dry run.", text)


class SyntheticRegistry:
    """MockTransport handler serving synthetic payloads for two weeks."""

    def __init__(self):
        self.week = 1
        self.calls = []
        self.new_trial_in_week2 = False  # NCT00000003, registered between the two weeks

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        host, path = request.url.host, request.url.path
        if host == "eutils.ncbi.nlm.nih.gov" and path.endswith("esearch.fcgi"):
            ids = ["1"] if self.week == 1 else ["1", "2"]
            return httpx.Response(
                200, json={"esearchresult": {"count": str(len(ids)), "idlist": ids}}
            )
        if host == "eutils.ncbi.nlm.nih.gov":
            return httpx.Response(200, content=pubmed_xml(*request.url.params["id"].split(",")))
        if host == "www.ebi.ac.uk":  # Europe PMC also indexes PMID 1
            row = {"id": "1", "source": "MED", "pmid": "1", "title": "Synthetic paper 1"}
            return httpx.Response(
                200, json={"resultList": {"result": [row]}, "nextCursorMark": "*"}
            )
        if host == "api.biorxiv.org" and "/medrxiv/" in path:
            return httpx.Response(404, text="not found")
        if host == "api.biorxiv.org":
            return httpx.Response(
                200, json={"collection": [], "messages": [{"cursor": 0, "count": 0, "total": 0}]}
            )
        if host == "clinicaltrials.gov" and path.endswith("/NCT00000002"):
            # A trial known before the watch whose first refresh fails.
            if self.week == 1:
                return httpx.Response(404, text="synthetic outage")
            return httpx.Response(200, json=phase1_row("NCT00000002", "Drug Y"))
        if host == "clinicaltrials.gov":
            row = trial_row()
            if self.week == 2:
                row = trial_row(
                    overallStatus="ACTIVE_NOT_RECRUITING",
                    primaryCompletionDateStruct={"date": "2027-09-30", "type": "ESTIMATED"},
                )
            rows = [row]
            if self.week == 2 and self.new_trial_in_week2:
                rows.append(phase1_row("NCT00000003", "Drug Z"))
            return httpx.Response(200, json={"studies": rows})
        return httpx.Response(500, text=f"unexpected request {request.url}")


@unittest.skipUnless(
    os.getenv("GENE_RESEARCH_TEST_DATABASE_URL"), "requires PostgreSQL with pgvector"
)
class TwoWeekReplayTests(unittest.TestCase):
    def setUp(self):
        base_url = os.environ["GENE_RESEARCH_TEST_DATABASE_URL"]
        schema = f"gene_research_test_{uuid4().hex}"
        with psycopg.connect(base_url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(self.drop_schema, base_url, schema)
        self.url = make_conninfo(base_url, options=f"-csearch_path={schema},public")
        migrate(self.url)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.registry = SyntheticRegistry()
        client = httpx.Client(transport=httpx.MockTransport(self.registry))
        self.addCleanup(client.close)
        self.sources = Sources(client)
        self.sources.gateway.sleep = lambda _: None  # no politeness delay for synthetic replies
        self.escalations = []

    @staticmethod
    def drop_schema(url, schema):
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def escalate(self, question, sub_questions, limits):
        self.escalations.append((question, sub_questions, limits))
        run_id = f"20261216T120000Z-00000{len(self.escalations)}"
        path = self.tmp / run_id / "report.md"
        path.parent.mkdir()
        path.write_text(
            "# Synthetic report\n\nSynthetic escalation answer.\n\n## Evidence\n\nNone.\n"
        )
        return EscalationResult(run_id, "converged", 0.01, path, True)

    def watch(self, week, now, escalator=None, config=CONFIG):
        return Watch(
            url=self.url,
            sources=self.sources,
            week=week,
            now=now,
            config=config,
            rules=load_rules(config.disease),
            escalator=escalator or self.escalate,
            reports=self.tmp / "weekly_reports",
            disabled={"extract": "extraction disabled in this test"},
        )

    def test_baseline_week_then_a_status_change_that_escalates(self):
        week1 = run_week(self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC)))
        self.assertTrue(week1["trials"]["baseline"])
        self.assertEqual(week1["materiality"]["events"], [])
        self.assertEqual(
            [i["identifier"] for i in week1["poll"]["polls"]["pubmed"]["new"]], ["PMID:1"]
        )
        # Found by both PubMed and Europe PMC: listed (and extracted) once, under PubMed.
        self.assertEqual(week1["poll"]["polls"]["europe-pmc"]["new"], [])
        self.assertEqual(week1["poll"]["polls"]["medrxiv"]["status"], "failed")
        self.assertNotIn("medrxiv", week1["watermarks"]["advanced"])
        self.assertEqual(
            [i["reason"] for i in week1["extract"]["overflow"]],
            ["extraction disabled in this test"],
        )
        text1 = Path(week1["digest"]["path"]).read_text(encoding="utf-8")
        self.assertIn("Baseline week: 1 trial records were stored", text1)
        self.assertIn("**PMID:1** Synthetic paper 1", text1)
        # A first registry poll stores every trial; that is not "new this week".
        self.assertIn("First poll of ClinicalTrials.gov: 1 records stored", text1)
        self.assertNotIn("**NCT00000001**", text1)

        self.registry.week = 2
        week2 = run_week(self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC)))
        windows = week2["windows"]["windows"]
        self.assertEqual(windows["pubmed"]["start"], "2026-11-25T12:00:00+00:00")  # mark - 14 d
        self.assertTrue(windows["medrxiv"]["first_poll"])  # it never succeeded
        self.assertEqual(
            [i["identifier"] for i in week2["poll"]["polls"]["pubmed"]["new"]], ["PMID:2"]
        )
        changes = store.week_trial_changes(self.url, "rett", "2026-W51")
        self.assertEqual(
            {c["change"]["change_type"] for c in changes}, {"status_change", "date_shift"}
        )
        [event] = week2["escalate"]["events"]
        self.assertEqual(
            (event["rule_id"], event["subject"], event["status"]),
            ("phase2_3_status_change", "NCT00000001", "escalated"),
        )
        [(question, sub_questions, limits)] = self.escalations
        self.assertIn("NCT00000001 (Synthetic trial, PHASE3)", question)
        self.assertIn("Drug X", question)
        self.assertEqual(len(sub_questions), 2)
        self.assertIn("NCT00000001", sub_questions[0])
        self.assertEqual(limits.max_cost_usd, 0.5)
        text2 = Path(week2["digest"]["path"]).read_text(encoding="utf-8")
        self.assertIn("| NCT00000001 | overall_status: RECRUITING -> ACTIVE_NOT_RECRUITING", text2)
        self.assertIn("`protocolSection.statusModule.overallStatus`", text2)
        self.assertIn("## Escalation: phase2_3_status_change, NCT00000001", text2)
        self.assertIn("### Synthetic report", text2)  # the run's headings are nested
        self.assertIn("Model-written research report", text2)

        # A finished week is not run again.
        calls = len(self.registry.calls)
        again = run_week(self.watch("2026-W51", datetime(2026, 12, 16, 13, tzinfo=UTC)))
        self.assertEqual(again["digest"], week2["digest"])
        self.assertEqual(len(self.escalations), 1)
        self.assertEqual(len(self.registry.calls), calls)

    def test_a_failed_step_resumes_without_repeating_earlier_steps(self):
        run_week(self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC)))
        self.registry.week = 2

        def broken(question, sub_questions, limits):
            raise RuntimeError("synthetic escalation failure")

        with self.assertRaises(RuntimeError):
            run_week(self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC), broken))
        steps = store.done_steps(self.url, "rett", "2026-W51")
        self.assertIn("materiality", steps)
        self.assertNotIn("escalate", steps)
        calls = len(self.registry.calls)
        resumed = run_week(self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC)))
        self.assertEqual(len(self.registry.calls), calls)  # polling was not repeated
        self.assertEqual(len(self.escalations), 1)
        self.assertEqual(resumed["escalate"]["events"][0]["status"], "escalated")
        # The digest step of the resumed run still includes the escalation report.
        text = Path(resumed["digest"]["path"]).read_text(encoding="utf-8")
        self.assertIn("Synthetic escalation answer.", text)

    def test_escalation_budget_and_dry_run(self):
        run_week(self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC)))
        self.registry.week = 2
        dry = self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC))
        dry.dry_run, dry.escalator = True, None
        dry.disabled["escalate"] = "dry run"
        results = run_week(dry)
        self.assertTrue(results["digest"]["path"].endswith("2026-W51.dry-run.md"))
        self.assertEqual(results["escalate"]["events"][0]["status"], "skipped_disabled")
        self.assertEqual(store.done_steps(self.url, "rett", "2026-W51"), {})
        self.assertEqual(
            store.watermarks(self.url, "rett")["pubmed"], datetime(2026, 12, 9, 12, tzinfo=UTC)
        )
        self.assertEqual(
            [i["identifier"] for i in results["poll"]["polls"]["pubmed"]["new"]], ["PMID:2"]
        )
        # The real run of the same week still sees the change found during the dry run,
        # and still lists as new the record the dry run saved.
        tight = self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC))
        tight.config = copy.replace(CONFIG, escalation_max_cost_usd=0.1)
        results = run_week(tight)
        [event] = results["escalate"]["events"]
        self.assertEqual(event["status"], "skipped_budget")
        self.assertEqual(self.escalations, [])
        self.assertEqual(
            [i["identifier"] for i in results["poll"]["polls"]["pubmed"]["new"]], ["PMID:2"]
        )
        stored = json.dumps(store.save_events(self.url, "rett", "2026-W51", []), default=str)
        self.assertIn("skipped_budget", stored)

    def test_two_diseases_sharing_a_trial_each_see_its_change(self):
        now1, now2 = (datetime(2026, 12, day, 12, tzinfo=UTC) for day in (9, 16))
        run_week(self.watch("2026-W50", now1))
        # The second disease starts later. Its records are already stored for the first one,
        # but they are new to it, and it has its own baseline, watermarks and digest.
        first = run_week(self.watch("2026-W50", now1, config=OTHER))
        self.assertTrue(first["trials"]["baseline"])
        self.assertEqual(
            [i["identifier"] for i in first["poll"]["polls"]["pubmed"]["new"]], ["PMID:1"]
        )
        self.assertEqual(Path(first["digest"]["path"]).parent.name, "synthetic")
        text = Path(first["digest"]["path"]).read_text(encoding="utf-8")
        self.assertIn("# Synthetic disorder weekly watch: 2026-W50", text)

        self.registry.week = 2
        for config in (CONFIG, OTHER):  # the first run must not hide the change
            disease = config.disease.id
            with self.subTest(disease=disease):
                week = run_week(self.watch("2026-W51", now2, config=config))
                self.assertEqual(week["trials"]["trials_changed"], 1)
                [event] = week["escalate"]["events"]
                self.assertEqual(event["status"], "escalated")
                self.assertIn(config.disease.name, event["question"])
                self.assertEqual(len(store.week_trial_changes(self.url, disease, "2026-W51")), 2)
                history = store.trial_history(self.url, disease, "NCT00000001")
                self.assertEqual((len(history["versions"]), len(history["changes"])), (2, 2))
                self.assertEqual(
                    store.change_counts(self.url, disease)["2026-W51"], {"changes": 2, "trials": 1}
                )
                self.assertEqual(store.watermarks(self.url, disease)["pubmed"], now2)
                self.assertEqual(len(store.events(self.url, disease)), 1)
        self.assertEqual(len(store.runs(self.url)), 4)
        self.assertEqual(len(store.runs(self.url, "synthetic")), 2)
        self.assertEqual(store.other_diseases_cost(self.url, "rett", "2026-W51"), 0.01)

    def test_weekly_budget_is_shared_by_all_diseases(self):
        now1, now2 = (datetime(2026, 12, day, 12, tzinfo=UTC) for day in (9, 16))
        # Room for one escalation of up to $0.50: the first run spends $0.01 of it.
        cap = {"max_cost_all_diseases_usd": 0.505}
        configs = [copy.replace(config, **cap) for config in (CONFIG, OTHER)]
        for config in configs:
            run_week(self.watch("2026-W50", now1, config=config))
        self.registry.week = 2
        first, second = (
            run_week(self.watch("2026-W51", now2, config=config))["escalate"]["events"][0]
            for config in configs
        )
        self.assertEqual(first["status"], "escalated")
        self.assertEqual(second["status"], "skipped_budget")
        self.assertEqual(second["reason"], "weekly budget across all diseases reached")
        self.assertEqual(len(self.escalations), 1)

    def test_extraction_stops_at_what_other_diseases_left(self):
        config = copy.replace(CONFIG, max_cost_all_diseases_usd=0.02)
        store.start_run(self.url, "synthetic", "2026-W50")
        store.save_step(self.url, "synthetic", "2026-W50", "extract", {"cost_usd": 0.02}, None)
        watch = self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC), config=config)
        watch.extractor = lambda snapshot_id: self.fail("nothing may be extracted")
        week = run_week(watch)
        self.assertEqual(
            [i["reason"] for i in week["extract"]["overflow"]], ["weekly extraction budget reached"]
        )

    def test_watch_runs_do_not_overlap(self):
        watch = self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC), config=OTHER)
        with (
            store.exclusive_run(self.url),
            self.assertRaisesRegex(ValueError, "Another watch run is in progress"),
        ):
            run_week(watch)
        self.assertEqual(store.runs(self.url), [])
        run_week(watch)  # the lock is released

    def test_only_trials_new_to_the_knowledge_base_count_as_new_registrations(self):
        # NCT00000002 was stored before the watch began; its week-1 refresh fails.
        save_studies(self.url, [parse_study(phase1_row("NCT00000002", "Drug Y"))], "rett")
        week1 = run_week(self.watch("2026-W50", datetime(2026, 12, 9, 12, tzinfo=UTC)))
        self.assertEqual([f["trial_id"] for f in week1["trials"]["failed"]], ["NCT00000002"])
        self.assertIn("HTTPStatusError 404", week1["trials"]["failed"][0]["error"])
        self.registry.week, self.registry.new_trial_in_week2 = 2, True
        week2 = run_week(self.watch("2026-W51", datetime(2026, 12, 16, 12, tzinfo=UTC)))
        self.assertEqual([i["identifier"] for i in week2["trials"]["new"]], ["NCT00000003"])
        first_in_human = [
            event["subject"]
            for event in week2["materiality"]["events"]
            if event["rule_id"] == "first_in_human"
        ]
        # NCT00000002 is first versioned this week but was already known: not new.
        self.assertEqual(first_in_human, ["NCT00000003"])


if __name__ == "__main__":
    unittest.main()
