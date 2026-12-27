"""Module A entry points: start, resume and run a research investigation.

The orchestrator is a LangChain Deep Agent with four declarative sub-agents. Tools are the
wrappers in tools.py; all state lives in the run workspace (workspace.py), so a run resumes
from its files. Budgets are enforced by BudgetGuard (tools, task) and BudgetMiddleware
(every model call).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass

from deepagents import (
    FilesystemPermission,
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    SubAgent,
    create_deep_agent,
    register_harness_profile,
)
from deepagents.backends import FilesystemBackend
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from .. import extraction
from ..diseases import DiseaseProfile, run_disease
from ..sources import Sources
from . import prompts
from .budget import BudgetExhausted, BudgetGuard, BudgetLimits, BudgetMiddleware
from .records import (
    AnalogyReport,
    CritiqueReport,
    ExplorationReport,
    Plan,
    PlanRevision,
    ReadingReport,
    SpawnLog,
    SubQuestion,
)
from .report import fallback_report
from .tools import RunContext, build_tools, finalize, write_contradictions
from .workspace import RUNS, Workspace, new_run_id, now

RECURSION_LIMIT = 2000

# Agents may write only their own notes; every structured file is written by code.
PERMISSIONS = [
    FilesystemPermission(operations=["write"], paths=["/notes/**"], mode="allow"),
    FilesystemPermission(operations=["write"], paths=["/**"], mode="deny"),
]


@dataclass(frozen=True)
class RoleModel:
    model: BaseChatModel
    model_id: str  # OpenRouter ID, used for pricing and run.json


@dataclass(frozen=True)
class SubAgentRole:
    name: str
    description: str  # may name {disease} and {related_field}
    prompt: Callable[[DiseaseProfile], str]
    tools: tuple[str, ...]
    report: type
    role: str  # "orchestrator" (sol) or "subagent" (luna)


ROLES = (
    SubAgentRole(
        "citation-explorer",
        "Searches sources and traverses citation graphs (backward and forward) to find seminal "
        "papers, follow-ups and replications. Returns graph counts and frontier identifiers.",
        prompts.explorer,
        ("search_literature", "expand_citations", "score_frontier", "plan_read"),
        ExplorationReport,
        "subagent",
    ),
    SubAgentRole(
        "deep-reader",
        "Reads abstracts, registry fields and open-access full text of named records and "
        "records verified quotes in the evidence ledger. Returns entry IDs and key findings.",
        prompts.reader,
        (
            "search_literature",
            "get_passages",
            "fetch_full_text",
            "record_evidence",
            "ledger_read",
            "plan_read",
        ),
        ReadingReport,
        "subagent",
    ),
    SubAgentRole(
        "critic",
        "Adversarial verifier: searches for null results, failed replications, methodological "
        "flaws and translational gaps for named sub-questions, and records checks.",
        prompts.critic,
        (
            "search_literature",
            "expand_citations",
            "get_passages",
            "record_evidence",
            "ledger_read",
            "record_check",
            "plan_read",
        ),
        CritiqueReport,
        "orchestrator",
    ),
    SubAgentRole(
        "cross-disease-analogist",
        "Investigates adjacent {related_field} for mechanisms or modalities that "
        "could transfer to {disease}. Use only when an analogy is relevant.",
        prompts.analogist,
        ("search_literature", "expand_citations", "get_passages", "record_evidence", "plan_read"),
        AnalogyReport,
        "subagent",
    ),
)
ORCHESTRATOR_TOOLS = (
    "plan_read",
    "plan_revise",
    "ledger_read",
    "score_frontier",
    "end_wave",
    "write_report",
)


class TaskGuard(AgentMiddleware):
    """Wraps the `task` tool: budget for spawns, plan revision between waves, report checks."""

    name = "TaskGuard"

    def __init__(self, ctx: RunContext):
        super().__init__()
        self.ctx = ctx

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        if call["name"] != "task":
            return handler(request)
        ws = self.ctx.workspace
        state = ws.state()
        subagent = call["args"].get("subagent_type", "unknown")
        log = {
            "subagent": subagent,
            "description": str(call["args"].get("description", "")),
            "wave": state["wave"],
            "started_at": now(),
        }

        def refuse(reason: str) -> ToolMessage:
            self.log(log | {"status": "refused", "reason": reason})
            return self.reject(call, reason)

        if not ws.plan().sub_questions:
            return refuse("Create the plan with plan_revise before dispatching.")
        if not state["plan_revised_since_wave_end"]:
            return refuse("A wave ended: call plan_revise with a reason before dispatching.")
        try:
            self.ctx.guard.spawn()
        except BudgetExhausted as error:
            return refuse(str(error))
        try:
            result = handler(request)
        except Exception as error:
            self.log(log | {"status": "failed", "reason": type(error).__name__})
            raise
        message = result.update["messages"][-1] if isinstance(result, Command) else result
        verdict, note, report = self.validate(subagent, message.content)
        self.log(
            log
            | {
                "status": "accepted" if verdict is None else "rejected",
                "reason": verdict,
                "note": note,
                **{
                    key: [str(item) for item in report.get(key, [])]
                    for key in ("entry_ids", "check_ids", "search_ids")
                },
            }
        )
        if verdict is None:
            return result
        replaced = ToolMessage(verdict, tool_call_id=call["id"], status="error")
        if isinstance(result, Command):
            return Command(update={**result.update, "messages": [replaced]})
        return replaced

    def log(self, fields: dict) -> None:
        self.ctx.workspace.append_jsonl(
            "spawns.jsonl", SpawnLog.model_validate(fields | {"finished_at": now()})
        )

    @staticmethod
    def reject(call, reason: str) -> ToolMessage:
        return ToolMessage(f"Error: {reason}", tool_call_id=call["id"], status="error")

    def validate(self, subagent: str, content) -> tuple[str | None, str | None, dict]:
        """(rejection or None, note file, report). The rejection is sent to the orchestrator."""
        ws = self.ctx.workspace
        try:
            report = json.loads(content if isinstance(content, str) else json.dumps(content))
        except ValueError:
            report = None
        if not isinstance(report, dict):
            reason = (
                f"Rejected: {subagent} returned no structured report. It counts against the budget."
            )
            return reason, None, {}
        entries = {entry.id for entry in ws.ledger()}
        checks = {check.id for check in ws.checks()}
        searches = {search.id for search in ws.searches()}
        cited = set(report.get("entry_ids", [])) | {
            item["entry_id"] for item in report.get("key_findings", [])
        }
        problems = [f"unknown entries {sorted(cited - entries)}"] if cited - entries else []
        if unknown := set(report.get("check_ids", [])) - checks:
            problems.append(f"unknown checks {sorted(unknown)}")
        if unknown := set(report.get("search_ids", [])) - searches:
            problems.append(f"unknown searches {sorted(unknown)}")
        with ws.lock:
            state = ws.state()
            number = state.setdefault("notes", 0) + 1
            state["notes"] = number
            state.setdefault("seminal", [])
            state["seminal"] += [
                item["identifier"] for item in report.get("seminal_candidates", [])
            ]
            ws.save_state(state)
            note = f"notes/{subagent}-{number}.md"
            ws.write_text(
                note,
                f"# {subagent} report {number}\n\n```json\n{json.dumps(report, indent=2, ensure_ascii=False)}\n```\n",
            )
        if problems:
            reason = f"Rejected report from {subagent}: {'; '.join(problems)}. Do not use it."
            return reason, note, report
        return None, note, report


def build_agent(ctx: RunContext, orchestrator: RoleModel, subagent: RoleModel, analogist: bool):
    for role_model in (orchestrator, subagent):
        provider = role_model.model._get_ls_params().get("ls_provider")
        if provider:
            # No general-purpose sub-agent and no shell: only the declared roles.
            register_harness_profile(
                provider,
                HarnessProfile(
                    excluded_tools=frozenset({"execute"}),
                    general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
                ),
            )
    models = {"orchestrator": orchestrator, "subagent": subagent}
    subagents = []
    for role in ROLES:
        if role.name == "cross-disease-analogist" and not analogist:
            continue
        role_model = models[role.role]
        tools = build_tools(ctx, role.name)
        subagents.append(
            SubAgent(
                name=role.name,
                description=role.description.format(
                    disease=ctx.disease.name, related_field=ctx.disease.related_field
                ),
                system_prompt=role.prompt(ctx.disease),
                tools=[tools[name] for name in role.tools],
                model=role_model.model,
                middleware=[BudgetMiddleware(ctx.guard, role_model.model_id, role.name)],
                response_format=ToolStrategy(role.report),
            )
        )
    tools = build_tools(ctx, "orchestrator")
    return create_deep_agent(
        model=orchestrator.model,
        tools=[tools[name] for name in ORCHESTRATOR_TOOLS],
        system_prompt=prompts.orchestrator(ctx.disease),
        subagents=subagents,
        backend=FilesystemBackend(root_dir=ctx.workspace.root, virtual_mode=True),
        permissions=PERMISSIONS,
        middleware=[
            BudgetMiddleware(ctx.guard, orchestrator.model_id, "orchestrator"),
            TaskGuard(ctx),
        ],
        name="gene-research",
    )


def start(
    question: str,
    limits: BudgetLimits,
    model_ids: dict,
    analogist: bool,
    disease: DiseaseProfile,
    runs=RUNS,
    seed_sub_questions: list[str] | None = None,
    seeded_by: str | None = None,
) -> Workspace:
    """Create the run workspace. `seed_sub_questions` pre-seeds the plan (escalation runs
    from the weekly watch); the seed is recorded as plan revision 1, naming `seeded_by`."""
    run_id = new_run_id()
    ws = Workspace(runs / run_id)
    ws.write_json(
        "run.json",
        {
            "run_id": run_id,
            "disease": disease.id,
            "question": question,
            "limits": limits.model_dump(),
            "models": model_ids,
            "analogist": analogist,
            "prompt_version": prompts.PROMPT_VERSION,
            "extraction_schema_version": extraction.SCHEMA_VERSION,
            "started_at": now().isoformat(),
            "seeded_by": seeded_by,
        },
    )
    plan = Plan(question=question)
    if seed_sub_questions:
        plan = Plan(
            question=question,
            version=1,
            sub_questions=[
                SubQuestion(id=f"Q{number}", question=text, priority=1)
                for number, text in enumerate(seed_sub_questions, 1)
            ],
            revisions=[
                PlanRevision(
                    version=1,
                    at=now(),
                    reason=f"Seeded by {seeded_by or 'the caller'}",
                    changes=[f"added Q{n}" for n in range(1, len(seed_sub_questions) + 1)],
                )
            ],
        )
    ws.save_plan(plan)
    ws.save_state(ws.state())
    return ws


def run(
    ws: Workspace,
    sources: Sources,
    orchestrator: RoleModel,
    subagent: RoleModel,
    resume: bool = False,
    provider_errors: tuple[type[Exception], ...] = (),
) -> str:
    """Run (or resume) the investigation; always leaves a report.md. Returns the stop reason.

    provider_errors are the model client's failure types (the caller knows the provider). Such
    a failure ends the run with a recorded stop reason and the fallback report instead of a
    traceback; the run can be resumed.
    """
    meta = ws.read_json("run.json")
    guard = BudgetGuard(BudgetLimits.model_validate(meta["limits"]), ws.read_json("budget.json"))
    ctx = RunContext(ws, sources, guard, meta, run_disease(meta))
    agent = build_agent(ctx, orchestrator, subagent, meta["analogist"])
    if resume:
        state = ws.state()
        last = state["waves"][-1] if state["waves"] else "none"
        message = (
            f"Resume the investigation of: {meta['question']}\n\nThe run was interrupted. Current "
            f"plan (plan.md):\n\n{ws.path('plan.md').read_text(encoding='utf-8')}\n\nLast wave "
            f"metrics: {json.dumps(last, default=str)}\nContinue from here; use ledger_read and "
            "score_frontier rather than redoing work."
        )
    else:
        message = (
            f"Research question: {meta['question']}\n\nBudgets: {json.dumps(meta['limits'])}. "
            f"Cross-disease analogist available: {meta['analogist']}. Start with plan_revise."
        )
    stop_reason = None
    try:
        agent.invoke(
            {"messages": [HumanMessage(message)]},
            config={"recursion_limit": RECURSION_LIMIT},
        )
    except GraphRecursionError:
        stop_reason = "fallback: step limit reached"
    except provider_errors as error:
        detail = " ".join(str(error).split())[:200]
        stop_reason = (
            f"fallback: model provider error ({type(error).__name__}: {detail}); "
            "resume with research resume"
        )
    except KeyboardInterrupt:
        stop_reason = "interrupted (resume with research resume)"
        raise
    finally:
        ws.write_json("budget.json", guard.snapshot())
        meta_state = ws.state()
        if not meta_state["report_accepted"]:
            stop_reason = (
                stop_reason
                or guard.hard_stop()
                or "fallback: the agent ended without an accepted report"
            )
            write_contradictions(ws)
            finalize(ctx, fallback_report(ws.plan(), ws.ledger(), ws.checks()), stop_reason)
            meta_state = ws.state()
            meta_state["report_accepted"] = False  # the report is the fallback, not the agent's
            meta_state["fallback"] = True
            ws.save_state(meta_state)
    return ws.state()["stop_reason"]
