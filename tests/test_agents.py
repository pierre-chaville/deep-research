"""Module A tests: tools, budgets, report check, and a scripted end-to-end run.

All records, identifiers and quotes are synthetic (PMID 1 and 2 are placeholders).
"""

import json
import tempfile
import threading
import unittest
from itertools import count
from pathlib import Path

import httpx
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import ToolException

from gene_research import evaluation
from gene_research.agents import orchestrator
from gene_research.agents.budget import BudgetExhausted, BudgetGuard, BudgetLimits
from gene_research.agents.records import Plan, SubQuestion
from gene_research.agents.report import check_report, fallback_report
from gene_research.agents.tools import RunContext, build_tools
from gene_research.agents.workspace import Workspace
from gene_research.diseases import load_disease
from gene_research.models import CitationEdge, CitationResult, SourceRecord, WorkRef
from gene_research.pipeline import describe_error

ADULT = SourceRecord(
    title="Synthetic eye-gaze communication study in adult women with Rett syndrome",
    source="PubMed",
    pmid="1",
    url="https://pubmed.ncbi.nlm.nih.gov/1/",
    abstract=(
        "Twelve adult women with Rett syndrome used an eye-gaze device for 12 weeks. "
        "Communication scores improved by 3 points (p = 0.02)."
    ),
)
MOUSE = SourceRecord(
    title="Synthetic Mecp2 mouse study",
    source="PubMed",
    pmid="2",
    url="https://pubmed.ncbi.nlm.nih.gov/2/",
    abstract="Mecp2-null mice showed no change in social behaviour after training.",
)


class StubGateway:
    calls = 0


class StubSources:
    """Synthetic stand-in for gene_research.sources.Sources."""

    def __init__(self):
        self.gateway = StubGateway()
        self.queries = []

    def pubmed(self, query, limit=12):
        self.gateway.calls += 1
        self.queries.append(query)
        if "no effect" in query:
            return []
        return [ADULT, MOUSE][:limit]

    def europe_pmc(self, query, limit=12):
        self.gateway.calls += 1
        raise OSError("unused")  # not caught: tests never select it

    def openalex_citations(self, identifier, direction, limit=100):
        self.gateway.calls += 1
        work = WorkRef(pmid="1")
        cited = WorkRef(pmid="3", title="Synthetic Rett syndrome communication review")
        return CitationResult(
            work=work,
            edges=[CitationEdge(citing=work, cited=cited, source="OpenAlex")],
            total=1,
            truncated=False,
        )


class ScriptedModel(GenericFakeChatModel):
    """Replays scripted AI messages in call order, for the orchestrator and sub-agents."""

    def bind_tools(self, tools, **kwargs):
        return self


ids = count(1)
RETT = load_disease("rett")


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call_{next(ids)}"}])


def make_context(root: Path, limits=None) -> RunContext:
    ws = orchestrator.start(
        "Are there studies on communication in adult women with Rett syndrome?",
        limits or BudgetLimits(),
        {"orchestrator": "synthetic/sol", "subagent": "synthetic/luna"},
        analogist=False,
        disease=RETT,
        runs=root,
    )
    meta = ws.read_json("run.json")
    return RunContext(
        ws, StubSources(), BudgetGuard(BudgetLimits.model_validate(meta["limits"])), meta, RETT
    )


def plan_with(ws: Workspace, *questions):
    ws.save_plan(
        Plan(
            question="q",
            version=1,
            sub_questions=[SubQuestion(id=f"Q{i}", question=q) for i, q in enumerate(questions, 1)],
        )
    )


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctx = make_context(Path(self.tmp.name))
        self.tools = build_tools(self.ctx, "deep-reader")
        plan_with(self.ctx.workspace, "Communication in adults")

    def run_tool(self, name, **args):
        return json.loads(
            self.tools[name].func(**self.tools[name].args_schema.model_validate(args).model_dump())
        )

    def test_search_logs_every_query_and_stores_passages(self):
        result = self.run_tool(
            "search_literature", query="Rett adult communication", sources=["pubmed"]
        )
        self.assertEqual([item["identifier"] for item in result["results"]], ["PMID:1", "PMID:2"])
        self.assertNotIn("abstract", json.dumps(result))  # titles and IDs only
        [search] = self.ctx.workspace.searches()
        self.assertEqual((search.id, search.results, search.source), ("S1", 2, "PubMed"))
        passages = self.run_tool("get_passages", identifier="pmid:1")["passages"]
        self.assertEqual(passages[0]["locator"], "Abstract")

    def test_source_failures_name_the_status_and_server_message(self):
        request = httpx.Request("GET", "https://example.test/studies")
        response = httpx.Response(400, text="Error parsing query:\n Too complicated query")
        error = httpx.HTTPStatusError("400", request=request, response=response)
        self.assertEqual(
            describe_error(error),
            'HTTPStatusError 400; server said: "Error parsing query: Too complicated query"',
        )
        self.assertEqual(describe_error(httpx.ReadTimeout("slow")), "ReadTimeout")
        page = httpx.Response(
            429, html="<!doctype html><title>429</title>", request=request
        )  # an HTML error page is named, not quoted
        error = httpx.HTTPStatusError("429", request=request, response=page)
        self.assertEqual(
            describe_error(error), "HTTPStatusError 429; the server returned an HTML error page"
        )

    def test_evidence_is_verified_deduplicated_and_labelled(self):
        self.run_tool("search_literature", query="Rett", sources=["pubmed"])
        [passage] = self.run_tool("get_passages", identifier="PMID:1")["passages"]
        args = {
            "passage_id": passage["passage_id"],
            "quote": "Communication scores improved by 3 points (p = 0.02).",
            "sub_question_ids": ["Q1"],
            "evidence_basis": "human",
            "subject": "eye-gaze device",
            "endpoint_domain": "communication",
            "direction": "positive",
            "condition": "Rett syndrome",
        }
        # No default: evidence is never labelled with a condition the agent did not state.
        with self.assertRaisesRegex(ValueError, "condition"):
            self.run_tool("record_evidence", **{k: args[k] for k in args if k != "condition"})
        self.assertEqual(self.run_tool("record_evidence", **args)["entry_id"], "E1")
        self.assertTrue(self.run_tool("record_evidence", **args)["duplicate"])
        [entry] = self.ctx.workspace.ledger()
        self.assertEqual(
            (entry.identifier, entry.publication_status, entry.condition, entry.recorded_by),
            ("PMID:1", "journal_article", "Rett syndrome", "deep-reader"),
        )
        for bad in (
            {"quote": "Communication scores improved by 8 points."},
            {"sub_question_ids": ["Q9"]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ToolException):
                self.run_tool("record_evidence", **(args | bad))

    def test_expansion_respects_depth_and_unknown_nodes(self):
        self.run_tool("search_literature", query="Rett", sources=["pubmed"])
        result = self.run_tool(
            "expand_citations", identifier="PMID:1", direction="references", depth=1
        )
        self.assertEqual((result["nodes_added"], result["edges_added"]), (1, 1))
        graph = self.ctx.workspace.graph()
        self.assertEqual(graph["nodes"]["PMID:3"]["depth"], 1)
        self.assertEqual(graph["edges"], [["PMID:1", "PMID:3", "OpenAlex"]])
        with self.assertRaises(ToolException):
            self.run_tool("expand_citations", identifier="PMID:3", direction="references", depth=3)
        with self.assertRaises(ToolException):
            self.run_tool("expand_citations", identifier="PMID:99", direction="citations", depth=1)

    def test_plan_revisions_keep_ids_and_require_gap_searches(self):
        tools = build_tools(self.ctx, "orchestrator")
        revise = tools["plan_revise"].func
        with self.assertRaises(ToolException):
            revise(reason="drop it", sub_questions=[SubQuestion(id="Q2", question="Other")])
        with self.assertRaises(ToolException):
            revise(
                reason="nothing found",
                sub_questions=[
                    SubQuestion(
                        id="Q1",
                        question="Communication in adults",
                        status="evidence_gap",
                        gap_search_ids=["S7"],
                    )
                ],
            )
        result = json.loads(
            revise(
                reason="add a branch",
                sub_questions=[
                    SubQuestion(id="Q1", question="Communication in adults", priority=1),
                    SubQuestion(id="Q2", question="Assistive devices"),
                ],
            )
        )
        self.assertEqual(result["version"], 2)
        self.assertIn("added Q2: Assistive devices", result["changes"])
        self.assertIn(
            "add a branch", self.ctx.workspace.path("plan.md").read_text(encoding="utf-8")
        )


class WorkspaceTests(unittest.TestCase):
    def test_parallel_reads_and_writes_do_not_collide(self):
        # Sub-agents run tools in threads; on Windows an open reader blocks os.replace.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Workspace(Path(tmp.name))
        ws.write_json("state.json", {"n": 0})
        errors = []

        def write():
            try:
                for n in range(200):
                    ws.write_json("state.json", {"n": n})
            except OSError as error:
                errors.append(error)

        def read():
            try:
                for _ in range(200):
                    self.assertIn("n", ws.read_json("state.json"))
            except (OSError, ValueError) as error:
                errors.append(error)

        threads = [threading.Thread(target=f) for f in (write, write, read, read)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])


class SeededPlanTests(unittest.TestCase):
    def test_escalation_runs_start_with_a_recorded_seed_plan(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = orchestrator.start(
            "What changed for trial NCT00000001?",  # synthetic trial ID
            BudgetLimits(max_cost_usd=0.5, max_depth=1, max_spawns=4),
            {"orchestrator": "synthetic/sol", "subagent": "synthetic/luna"},
            analogist=False,
            disease=RETT,
            runs=Path(tmp.name),
            seed_sub_questions=["What does the record state?", "Which papers report it?"],
            seeded_by="weekly watch 2026-W51",
        )
        plan = ws.plan()
        self.assertEqual([item.id for item in plan.sub_questions], ["Q1", "Q2"])
        self.assertEqual(plan.revisions[0].reason, "Seeded by weekly watch 2026-W51")
        self.assertEqual(ws.read_json("run.json")["seeded_by"], "weekly watch 2026-W51")
        self.assertEqual(ws.read_json("run.json")["disease"], "rett")
        self.assertIn("What does the record state?", ws.path("plan.md").read_text(encoding="utf-8"))


class BudgetAndReportTests(unittest.TestCase):
    def test_budget_levels(self):
        guard = BudgetGuard(BudgetLimits(max_cost_usd=1.0, max_spawns=1), clock=lambda: 0)
        self.assertIsNone(guard.check())
        guard.cost_usd = 0.85
        self.assertIn("cost 85%", guard.check())
        guard.spawn()
        with self.assertRaises(BudgetExhausted):
            guard.spawn()
        guard.cost_usd = 1.2
        self.assertIn("cost", guard.hard_stop())

    def test_model_costs_use_reported_cost_or_price_table(self):
        guard = BudgetGuard(BudgetLimits())
        reported = AIMessage(
            "",
            usage_metadata={"input_tokens": 10, "output_tokens": 1, "total_tokens": 11},
            response_metadata={"cost": 0.5},
        )
        guard.record_model_call("openai/gpt-6.2-sol", reported)
        priced = AIMessage(
            "",
            usage_metadata={
                "input_tokens": 1_000_000,
                "output_tokens": 0,
                "total_tokens": 1_000_000,
            },
        )
        guard.record_model_call("openai/gpt-6.2-sol", priced)
        guard.record_model_call("synthetic/unpriced", priced)
        self.assertAlmostEqual(guard.cost_usd, 2.5)
        self.assertEqual(guard.cost_unknown_calls, 1)

    def test_report_check(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = make_context(Path(tmp.name))
        good = (
            "# Title\n\nSummary.\n\n## Evidence\n\n- Adults improved [E1].\n\n"
            "## Contradictions and replication\n\nNo replication found [E1].\n\n"
            "## Interpretation and hypotheses\n\nMaybe.\n\n"
            "## Adult relevance and extrapolation limits\n\nSmall adult cohort [E1].\n\n"
            "## Gaps and unexplored frontier\n\nMany."
        )
        self.assertEqual(
            check_report(good, [])[0][0], 'unknown entries E1: "- Adults improved [E1]."'
        )
        bad = good.replace("[E1].\n\n## Contradictions", ".\n\n## Contradictions").replace(
            "Maybe.", "See PMID: 12345."
        )
        errors, _ = check_report(bad, [])
        self.assertTrue(any("no citation in section 'Evidence'" in error for error in errors))
        self.assertTrue(any("identifier typed" in error for error in errors))
        fallback = fallback_report(ctx.workspace.plan(), [], [])
        self.assertTrue(fallback.startswith("# Are there studies"))
        self.assertIn("without interpretation", fallback)


class EndToEndTests(unittest.TestCase):
    def test_scripted_run_converges_and_writes_a_checked_report(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = make_context(Path(tmp.name))
        ws = ctx.workspace
        # Passage IDs are deterministic, so the script can name them.
        from gene_research.agents.tools import stored_passages
        from gene_research.passages import abstract_passages

        adult_passage = stored_passages("PMID:1", abstract_passages(ADULT))[0]["id"]
        q1 = {"id": "Q1", "question": "Communication interventions in adult women"}
        report_body = (
            "# Communication in adult women with Rett syndrome\n\nOne small adult study.\n\n"
            "## Evidence\n\n- Human, journal article: scores improved in adult women [E1].\n\n"
            "## Contradictions and replication\n\nNo replication was found (critic check) [E1].\n\n"
            "## Interpretation and hypotheses\n\nEye-gaze access may help some adults.\n\n"
            "## Adult relevance and extrapolation limits\n\nTwelve adults only [E1].\n\n"
            "## Gaps and unexplored frontier\n\nNo controlled trials."
        )
        script = [
            call("plan_revise", reason="initial plan", sub_questions=[q1]),
            call(
                "task",
                subagent_type="deep-reader",
                description="Q1: search and read adult communication studies",
            ),
            # deep-reader
            call(
                "search_literature", query="Rett syndrome adult communication", sources=["pubmed"]
            ),
            call("get_passages", identifier="PMID:1"),
            call(
                "record_evidence",
                passage_id=adult_passage,
                quote="Communication scores improved by 3 points (p = 0.02).",
                sub_question_ids=["Q1"],
                evidence_basis="human",
                subject="eye-gaze device",
                endpoint_domain="communication",
                direction="positive",
                condition="Rett syndrome",
            ),
            call(
                "ReadingReport",
                sub_question_ids=["Q1"],
                entry_ids=["E1"],
                key_findings=[{"entry_id": "E1", "statement": "Scores improved in 12 adults."}],
                limitations=["Single small cohort"],
                sections_examined=["abstract"],
            ),
            call(
                "task",
                subagent_type="critic",
                description="Q1: look for null results and replications",
            ),
            # critic
            call("search_literature", query="eye-gaze Rett syndrome no effect", sources=["pubmed"]),
            call(
                "record_check",
                sub_question_id="Q1",
                verdict="no_replication_found",
                entry_ids=["E1"],
                search_ids=["S2"],
                rationale="No independent replication was found.",
            ),
            call(
                "CritiqueReport",
                sub_question_ids=["Q1"],
                check_ids=["C1"],
                search_ids=["S2"],
                notes="One check.",
            ),
            call("end_wave", summary="Read one adult study; no replication."),
            call(
                "task", subagent_type="critic", description="Dispatch without revising"
            ),  # rejected
            call(
                "plan_revise",
                reason="Q1 answered; confirm saturation",
                sub_questions=[q1 | {"status": "answered", "confidence": "low"}],
            ),
            call("end_wave", summary="No new papers or claims."),
            call(
                "plan_revise",
                reason="keep priority",
                sub_questions=[q1 | {"status": "answered", "confidence": "low", "priority": 1}],
            ),
            call("end_wave", summary="Still saturated."),
            call(
                "write_report",
                markdown=report_body.replace(
                    "[E1].\n\n## Contradictions", ".\n\n## Contradictions"
                ),
            ),
            call("write_report", markdown=report_body),
            AIMessage("Done."),
        ]
        model = ScriptedModel(messages=iter(script))
        role = orchestrator.RoleModel(model, "synthetic/sol")
        stop = orchestrator.run(
            ws, ctx.sources, role, orchestrator.RoleModel(model, "synthetic/luna")
        )

        self.assertEqual(stop, "saturated and covered")
        state = ws.state()
        self.assertTrue(state["report_accepted"])
        self.assertEqual(state["report_attempts"], 2)
        self.assertEqual([wave["saturated"] for wave in state["waves"]], [False, True, True])
        report = ws.path("report.md").read_text(encoding="utf-8")
        self.assertIn("**[E1]** PMID:1", report)  # references rendered from the ledger
        self.assertIn("| S2 |", report)  # search log, including the empty search
        self.assertIn("model interpretation", report)
        self.assertIn("Stop reason: saturated and covered", report)
        self.assertEqual(ws.read_json("ingest_candidates.json"), ["PMID:1"])
        notes = sorted(path.name for path in ws.path("notes").iterdir())
        self.assertEqual(notes, ["critic-2.md", "deep-reader-1.md"])
        self.assertEqual(
            ws.read_json("budget.json")["spawns"], 2
        )  # the rejected task is not spawned
        spawns = ws.spawns()  # every task call is logged, including the refused one
        self.assertEqual(
            [(s.subagent, s.status, s.wave, s.note) for s in spawns],
            [
                ("deep-reader", "accepted", 1, "notes/deep-reader-1.md"),
                ("critic", "accepted", 1, "notes/critic-2.md"),
                ("critic", "refused", 2, None),
            ],
        )
        self.assertEqual((spawns[0].entry_ids, spawns[1].check_ids), (["E1"], ["C1"]))
        self.assertIn("plan_revise", spawns[2].reason)
        self.assertLessEqual(spawns[0].started_at, spawns[0].finished_at)
        self.assertIn("C1", ws.path("contradictions.md").read_text(encoding="utf-8"))

        # Replay evaluation of the same run: deterministic property checks.
        scenario = evaluation.load_scenario("adult-communication")
        scenario["checks"] = scenario["checks"] | {"min_ledger_entries": 1, "max_cost_usd": 0}
        scenario["seeded_conflicts"] = [["PMID:1"]]
        score = evaluation.score_run(ws, scenario)
        self.assertTrue(score["passed"], score["checks"])
        metrics = score["metrics"]
        self.assertEqual(
            (metrics["citation_traceability"], metrics["fabrication_rate"]), (1.0, 0.0)
        )
        self.assertEqual(metrics["quote_match"], {"exact": 1, "normalized": 0, "failed": 0})
        self.assertEqual((metrics["contradiction_surfacing"], metrics["coverage_rate"]), (1.0, 1.0))

        # A quote that no longer matches its stored passage counts as fabrication.
        source = ws.source("PMID:1")
        source["passages"][0]["text"] = "Different text."
        ws.write_json("sources/PMID_1.json", source)
        tampered = evaluation.score_run(ws, scenario)
        self.assertEqual(tampered["metrics"]["quote_match"]["failed"], 1)
        self.assertGreater(tampered["metrics"]["fabrication_rate"], 0)
        self.assertFalse(tampered["checks"]["max_fabrication_rate"])
        self.assertEqual(tampered["details"]["failed_quotes"], ["E1"])
        self.assertEqual(tampered["details"]["unresolved_markers"], [])
        self.assertEqual(tampered["expected"]["max_cost_usd"], 0)

    def test_hard_budget_stop_writes_the_fallback_report(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = make_context(Path(tmp.name), BudgetLimits(max_cost_usd=0.001))
        priced = {"input_tokens": 1000, "output_tokens": 1000, "total_tokens": 2000}
        script = [
            AIMessage(
                "",
                tool_calls=[
                    {
                        "name": "plan_revise",
                        "args": {
                            "reason": "initial plan",
                            "sub_questions": [{"id": "Q1", "question": "Anything"}],
                        },
                        "id": "x1",
                    }
                ],
                usage_metadata=priced,
                response_metadata={"cost": 0.01},
            ),
            AIMessage("never reached"),
        ]
        model = ScriptedModel(messages=iter(script))
        stop = orchestrator.run(
            ctx.workspace,
            ctx.sources,
            orchestrator.RoleModel(model, "synthetic/sol"),
            orchestrator.RoleModel(model, "synthetic/luna"),
        )
        self.assertIn("hard budget stop: cost", stop)
        report = ctx.workspace.path("report.md").read_text(encoding="utf-8")
        self.assertIn("Deterministic fallback report", report)
        self.assertTrue(ctx.workspace.state()["fallback"])

    def test_provider_error_ends_the_run_with_the_fallback_report(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = make_context(Path(tmp.name))

        class FailingModel(ScriptedModel):
            def _generate(self, *args, **kwargs):
                raise httpx.ReadTimeout("The read operation timed out")

        model = FailingModel(messages=iter([]))
        stop = orchestrator.run(
            ctx.workspace,
            ctx.sources,
            orchestrator.RoleModel(model, "synthetic/sol"),
            orchestrator.RoleModel(model, "synthetic/luna"),
            provider_errors=(httpx.HTTPError,),
        )
        self.assertIn("model provider error (ReadTimeout", stop)
        self.assertEqual(ctx.workspace.state()["stop_reason"], stop)
        report = ctx.workspace.path("report.md").read_text(encoding="utf-8")
        self.assertIn("Deterministic fallback report", report)
        self.assertTrue(ctx.workspace.state()["fallback"])

    def test_unlisted_errors_still_propagate_after_the_fallback_report(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = make_context(Path(tmp.name))

        class FailingModel(ScriptedModel):
            def _generate(self, *args, **kwargs):
                raise RuntimeError("unexpected")

        model = FailingModel(messages=iter([]))
        with self.assertRaises(RuntimeError):
            orchestrator.run(
                ctx.workspace,
                ctx.sources,
                orchestrator.RoleModel(model, "synthetic/sol"),
                orchestrator.RoleModel(model, "synthetic/luna"),
                provider_errors=(httpx.HTTPError,),
            )
        self.assertTrue(ctx.workspace.path("report.md").exists())


if __name__ == "__main__":
    unittest.main()
