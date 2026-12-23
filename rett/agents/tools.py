"""Agent tools: thin wrappers over Sources, the quote verifier and the workspace.

Inputs are strict Records; outputs are compact JSON. Failures raise ToolException, which
the agent receives as an explicit error, never as an empty result. Raw passage text is
returned only by `get_passages` (to the reading sub-agents), never to the orchestrator.
"""

import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from langchain_core.tools import StructuredTool, ToolException

from ..extraction import evidence_identifier, publication_status
from ..models import SourceRecord, WorkRef
from ..passages import abstract_passages, full_text_passages, trial_passages
from ..pipeline import SOURCE_ERRORS
from ..sources import Sources
from ..sources.trials import parse_study
from ..verify import QuoteNotFound, verify_quote
from . import saturation
from .budget import BudgetExhausted, BudgetGuard
from .records import (
    Check,
    CheckInput,
    EndWaveInput,
    ExpandInput,
    FrontierInput,
    FullTextInput,
    LedgerEntry,
    LedgerInput,
    PassagesInput,
    Plan,
    PlanRevision,
    PlanUpdate,
    RecordEvidenceInput,
    ReportInput,
    SearchInput,
    SearchLog,
)
from .report import (
    add_interpretation_note,
    check_report,
    cited_ids,
    clean_report,
    render_footer,
    render_frontier,
    render_references,
    render_searches,
)
from .workspace import Workspace, now, passage_id


def describe_error(error: Exception) -> str:
    """Name a source failure so the agent can react (e.g. shorten a rejected query).

    For HTTP status errors this includes the status and a short excerpt of the server's
    message, which is untrusted text, kept short and labelled as the server's.
    """
    if isinstance(error, httpx.HTTPStatusError):
        message = " ".join(error.response.text.split())[:120]
        detail = f'; server said: "{message}"' if message else ""
        return f"{type(error).__name__} {error.response.status_code}{detail}"
    return type(error).__name__


RELEVANT = re.compile(r"\brett\b|\bmecp2\b", re.IGNORECASE)
EXPAND_LIMIT = 50  # edges fetched per node and direction
BRANCHING = 3  # children followed per node at the next depth
PASSAGE_CHARACTERS = 3000


@dataclass
class RunContext:
    workspace: Workspace
    sources: Sources
    guard: BudgetGuard
    run: dict
    source_lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self):
        self.guard.api_calls_fn = lambda: self.sources.gateway.calls


# Identifiers.
def record_identifier(record: SourceRecord) -> str:
    return evidence_identifier(record)


def normalize_identifier(value: str) -> str:
    value = value.strip()
    if match := re.fullmatch(r"(?i)pmid:\s*(\d+)", value):
        return f"PMID:{match.group(1)}"
    if match := re.fullmatch(r"(?i)doi:\s*(10\.\S+)", value):
        return f"DOI:{match.group(1).lower()}"
    if re.fullmatch(r"(?i)nct\d{8}", value):
        return value.upper()
    if match := re.fullmatch(r"(?i)eu-ct:\s*(\S+)", value):
        return f"EU-CT:{match.group(1)}"
    if re.fullmatch(r"(?i)openalex:W\d+", value):
        return "OPENALEX:" + value.split(":", 1)[1].upper()
    raise ToolException(
        f"Unrecognized identifier {value!r}. Use PMID:123, DOI:10.x/y, NCT######## or EU-CT:..."
    )


def ref_identifier(ref: WorkRef) -> str:
    if ref.pmid:
        return f"PMID:{ref.pmid}"
    if ref.doi:
        return f"DOI:{ref.doi.lower()}"
    if ref.openalex:
        return f"OPENALEX:{ref.openalex.upper()}"
    if ref.pmcid:
        return f"PMCID:{ref.pmcid.upper()}"
    return f"EUROPEPMC:{ref.europepmc}"


def openalex_query(identifier: str) -> str:
    kind, value = identifier.split(":", 1)
    mapping = {"PMID": f"pmid:{value}", "DOI": f"doi:{value}", "OPENALEX": value}
    if kind not in mapping:
        raise ToolException(
            f"Citations can be expanded for PMID, DOI or OpenAlex nodes, not {kind}."
        )
    return mapping[kind]


def stored_passages(identifier: str, passages) -> list[dict]:
    return [
        {
            "id": passage_id(identifier, item.locator, item.text),
            "locator": item.locator,
            "section": item.section,
            "text": item.text,
            "url": item.url,
            "quantitative": item.quantitative,
        }
        for item in passages
    ]


# Citation graph (deterministic scoring).
def add_node(
    graph: dict, identifier: str, title: str | None, depth: int, seed: bool = False
) -> bool:
    nodes = graph["nodes"]
    if identifier in nodes:
        node = nodes[identifier]
        node["depth"] = min(node["depth"], depth)
        node["seed"] = node["seed"] or seed
        node["title"] = node["title"] or title
        return False
    nodes[identifier] = {
        "key": identifier,
        "title": title,
        "depth": depth,
        "seed": seed,
        "expanded": [],
        "read": False,
    }
    return True


def score(graph: dict, identifier: str) -> int:
    node = graph["nodes"][identifier]
    explored = {key for key, item in graph["nodes"].items() if item["expanded"] or item["read"]}
    linked = sum(
        1
        for citing, cited, _ in graph["edges"]
        if (cited == identifier and citing in explored)
        or (citing == identifier and cited in explored)
    )
    return 3 * bool(RELEVANT.search(node["title"] or "")) + linked + node["seed"]


def frontier(graph: dict, limit: int) -> list[dict]:
    candidates = [
        node for node in graph["nodes"].values() if not node["read"] and len(node["expanded"]) < 2
    ]
    ranked = sorted(
        ({**node, "score": score(graph, node["key"])} for node in candidates),
        key=lambda node: (-node["score"], node["depth"], node["key"]),
    )
    return [
        {key: node[key] for key in ("key", "title", "depth", "score", "expanded")}
        for node in ranked[:limit]
    ]


def build_tools(ctx: RunContext, recorded_by: str) -> dict[str, StructuredTool]:
    """All tools, bound to one agent name (recorded in the ledger and logs)."""
    ws, guard = ctx.workspace, ctx.guard

    def respond(payload: dict, kinds=("wall_clock", "cost", "api_calls")) -> str:
        try:
            warning = guard.check(kinds)
        except BudgetExhausted as error:
            warning = str(error)
        if warning:
            payload["budget"] = warning
        return json.dumps(payload, ensure_ascii=False, default=str)

    def expand_guard() -> None:
        try:
            guard.check()
        except BudgetExhausted as error:
            raise ToolException(str(error)) from None

    def log_search(
        state: dict, tool: str, source: str, query: str, results: int, error=None
    ) -> str:
        search = SearchLog(
            id=ws.next_id(state, "S"),
            tool=tool,
            source=source,
            query=query,
            at=now(),
            results=results,
            error=error,
        )
        ws.append_jsonl("searches.jsonl", search)
        return search.id

    def call_source(function: Callable, *args):
        with ctx.source_lock:
            return function(*args)

    def plan_ids(active_only=True) -> set[str]:
        return {
            item.id
            for item in ws.plan().sub_questions
            if not active_only or item.status != "pruned"
        }

    # Tool functions.
    def search_literature(query, sources, limit):
        expand_guard()
        connectors = {
            "pubmed": ("PubMed", lambda: ctx.sources.pubmed(query, limit)),
            "europe-pmc": ("Europe PMC", lambda: ctx.sources.europe_pmc(query, limit)),
            "trials": ("ClinicalTrials.gov", lambda: ctx.sources.trials(query, limit)),
            "ctis": ("CTIS", lambda: ctx.sources.ctis(query)[:limit]),
        }
        with ws.lock:
            state, graph = ws.state(), ws.graph()
            search_ids, results, seen = [], [], set()
            for name in sources:
                label, run = connectors[name]
                try:
                    records = call_source(run)
                except SOURCE_ERRORS as error:
                    search_ids.append(
                        log_search(
                            state, "search_literature", label, query, 0, describe_error(error)
                        )
                    )
                    continue
                search_ids.append(
                    log_search(state, "search_literature", label, query, len(records))
                )
                for record in records:
                    identifier = record_identifier(record)
                    if identifier in seen:
                        continue
                    seen.add(identifier)
                    ws.save_source(
                        identifier, record, stored_passages(identifier, abstract_passages(record))
                    )
                    add_node(graph, identifier, record.title, 0, seed=True)
                    results.append(
                        {
                            "identifier": identifier,
                            "title": record.title,
                            "source": record.source,
                            "summary_available": bool(record.abstract),
                        }
                    )
            saturation.touch(state, seen)
            ws.save_graph(graph)
            ws.save_state(state)
        return respond({"search_ids": search_ids, "results": results})

    def expand_citations(identifier, direction, depth):
        expand_guard()
        identifier = normalize_identifier(identifier)
        with ws.lock:
            graph, state = ws.graph(), ws.state()
            if identifier not in graph["nodes"]:
                raise ToolException(
                    "Unknown node. Search for it first, or pick one from score_frontier."
                )
            start_depth = graph["nodes"][identifier]["depth"]
            if start_depth + depth > guard.limits.max_depth:
                raise ToolException(
                    f"Hop depth limit {guard.limits.max_depth} reached (node depth {start_depth})."
                )
            level, added_nodes, added_edges, search_ids, truncated = [identifier], 0, 0, [], False
            for hop in range(1, depth + 1):
                next_level = []
                for key in level:
                    expand_guard()
                    node = graph["nodes"][key]
                    if direction in node["expanded"]:
                        continue
                    try:
                        result = call_source(
                            ctx.sources.openalex_citations,
                            openalex_query(key),
                            direction,
                            EXPAND_LIMIT,
                        )
                        source = "OpenAlex"
                    except SOURCE_ERRORS as error:
                        search_ids.append(
                            log_search(
                                state,
                                "expand_citations",
                                "OpenAlex",
                                f"{direction} of {key}",
                                0,
                                describe_error(error),
                            )
                        )
                        if not key.startswith("PMID:"):
                            continue
                        try:
                            result = call_source(
                                ctx.sources.citations, key[5:], direction, EXPAND_LIMIT
                            )
                            source = "Europe PMC"
                        except SOURCE_ERRORS as fallback:
                            search_ids.append(
                                log_search(
                                    state,
                                    "expand_citations",
                                    "Europe PMC",
                                    f"{direction} of {key}",
                                    0,
                                    describe_error(fallback),
                                )
                            )
                            continue
                    search_ids.append(
                        log_search(
                            state,
                            "expand_citations",
                            source,
                            f"{direction} of {key}",
                            len(result.edges),
                        )
                    )
                    truncated = truncated or result.truncated
                    node["expanded"].append(direction)
                    children = []
                    for edge in result.edges:
                        other = edge.cited if direction == "references" else edge.citing
                        other_id = ref_identifier(other)
                        if add_node(graph, other_id, other.title, start_depth + hop):
                            added_nodes += 1
                            children.append(other_id)
                        pair = [key, other_id] if direction == "references" else [other_id, key]
                        if [*pair, source] not in graph["edges"]:
                            graph["edges"].append([*pair, source])
                            added_edges += 1
                    saturation.touch(state, children)
                    next_level += sorted(children, key=lambda child: (-score(graph, child), child))[
                        :BRANCHING
                    ]
                level = next_level
            ws.save_graph(graph)
            ws.save_state(state)
        return respond(
            {
                "nodes_added": added_nodes,
                "edges_added": added_edges,
                "source_truncated": truncated,
                "search_ids": search_ids,
                "top_frontier": frontier(graph, 5),
            }
        )

    def score_frontier(limit):
        return respond({"frontier": frontier(ws.graph(), limit)}, kinds=())

    def load_source(identifier: str) -> dict:
        source = ws.source(identifier)
        if source and source.get("record"):
            return source
        expand_guard()
        kind, _, value = identifier.partition(":")
        try:
            if kind == "PMID":
                records = call_source(ctx.sources.pubmed, f"{value}[uid]", 1)
            elif kind == "DOI":
                records = call_source(ctx.sources.europe_pmc, f'DOI:"{value}"', 1)
            elif re.fullmatch(r"NCT\d{8}", identifier):
                records = []
            else:
                raise ToolException(
                    f"Cannot fetch {identifier}; find it with search_literature first."
                )
            if re.fullmatch(r"NCT\d{8}", identifier):
                payload = call_source(ctx.sources.trial_details, identifier)
                record = parse_study(payload)
                passages = abstract_passages(record) + trial_passages(payload, record)
            else:
                if not records:
                    raise ToolException(f"No record found for {identifier}.")
                record = records[0]
                passages = abstract_passages(record)
        except SOURCE_ERRORS as error:
            raise ToolException(f"Could not fetch {identifier}: {describe_error(error)}.") from None
        if record_identifier(record) != identifier and kind != "DOI":
            raise ToolException(f"The source returned a different record for {identifier}.")
        ws.save_source(identifier, record, stored_passages(identifier, passages))
        return ws.source(identifier)

    def get_passages(identifier, contains, offset, limit):
        identifier = normalize_identifier(identifier)
        with ws.lock:
            source = load_source(identifier)
            graph, state = ws.graph(), ws.state()
            record = SourceRecord.from_payload(source["record"])
            add_node(graph, identifier, record.title, 0)
            graph["nodes"][identifier]["read"] = True
            saturation.touch(state, [identifier])
            ws.save_graph(graph)
            ws.save_state(state)
        items = [
            item
            for item in source["passages"]
            if not contains or contains.lower() in item["text"].lower()
        ]
        page = items[offset : offset + limit]
        return respond(
            {
                "identifier": identifier,
                "title": record.title,
                "source": record.source,
                "publication_status": publication_status(record),
                "total_passages": len(items),
                "passages": [
                    {
                        "passage_id": item["id"],
                        "locator": item["locator"],
                        "section": item["section"],
                        "text": item["text"][:PASSAGE_CHARACTERS],
                        "truncated": len(item["text"]) > PASSAGE_CHARACTERS,
                    }
                    for item in page
                ],
            }
        )

    def fetch_full_text(identifier, pmcid):
        expand_guard()
        identifier = normalize_identifier(identifier)
        with ws.lock:
            source = load_source(identifier)
            record = SourceRecord.from_payload(source["record"])
            try:
                xml = call_source(ctx.sources.full_text, pmcid)
                passages = full_text_passages(xml, record, pmcid)
            except SOURCE_ERRORS as error:
                raise ToolException(
                    f"No matching open-access full text for {identifier} ({describe_error(error)})."
                ) from None
            ws.save_source(identifier, None, stored_passages(identifier, passages))
        sections = sorted({item.section for item in passages})
        return respond(
            {
                "identifier": identifier,
                "passages_added": len(passages),
                "sections": sections,
                "hint": "Read with get_passages(identifier, contains=...) to page through it.",
            }
        )

    def record_evidence(
        passage_id,
        quote,
        sub_question_ids,
        evidence_basis,
        study_design,
        subject,
        endpoint_domain,
        direction,
        condition,
    ):
        with ws.lock:
            found = ws.find_passage(passage_id)
            if found is None:
                raise ToolException("Unknown passage_id. Use an ID returned by get_passages.")
            source, passage = found
            unknown = set(sub_question_ids) - plan_ids()
            if unknown:
                raise ToolException(
                    f"Unknown or pruned sub-questions: {', '.join(sorted(unknown))}."
                )
            try:
                match = verify_quote(quote, passage["text"])
            except QuoteNotFound:
                raise ToolException(
                    "The quote is not in that passage. Copy it verbatim, or do not record it."
                ) from None
            text = passage["text"][match.start : match.end]
            ledger = ws.ledger()
            for entry in ledger:
                if entry.passage_id == passage_id and entry.quote == text:
                    return respond({"entry_id": entry.id, "duplicate": True})
            state = ws.state()
            record = SourceRecord.from_payload(source["record"])
            entry = LedgerEntry(
                id=ws.next_id(state, "E"),
                identifier=source["identifier"],
                title=record.title,
                url=passage["url"],
                locator=passage["locator"],
                section=passage["section"],
                passage_id=passage_id,
                quote=text,
                verification=match.verification,
                source=record.source,
                publication_status=publication_status(record),
                evidence_basis=evidence_basis,
                study_design=study_design,
                subject=subject,
                condition=condition,
                endpoint_domain=endpoint_domain,
                direction=direction,
                sub_question_ids=sub_question_ids,
                recorded_by=recorded_by,
                wave=state["wave"],
                recorded_at=now(),
            )
            ws.append_jsonl("evidence_ledger.jsonl", entry)
            saturation.touch(state, [source["identifier"]])
            ws.save_state(state)
        return respond({"entry_id": entry.id, "verification": entry.verification})

    def ledger_read(sub_question_id, limit):
        entries = [
            entry
            for entry in ws.ledger()
            if sub_question_id is None or sub_question_id in entry.sub_question_ids
        ]
        return respond(
            {
                "total": len(entries),
                "entries": [
                    {
                        "id": entry.id,
                        "identifier": entry.identifier,
                        "title": entry.title[:120],
                        "quote": entry.quote[:300],
                        "labels": [
                            entry.condition,
                            entry.evidence_basis,
                            entry.study_design,
                            entry.publication_status,
                            entry.endpoint_domain,
                            entry.direction,
                        ],
                        "subject": entry.subject,
                        "sub_question_ids": entry.sub_question_ids,
                    }
                    for entry in entries[-limit:]
                ],
            },
            kinds=(),
        )

    def record_check(sub_question_id, verdict, entry_ids, search_ids, rationale):
        with ws.lock:
            if sub_question_id not in plan_ids():
                raise ToolException(f"Unknown or pruned sub-question {sub_question_id}.")
            known_entries = {entry.id for entry in ws.ledger()}
            known_searches = {search.id for search in ws.searches()}
            if missing := set(entry_ids) - known_entries:
                raise ToolException(f"Unknown ledger entries: {', '.join(sorted(missing))}.")
            if missing := set(search_ids) - known_searches:
                raise ToolException(f"Unknown search IDs: {', '.join(sorted(missing))}.")
            if not entry_ids and not search_ids:
                raise ToolException("A check needs the entries it is based on or the searches run.")
            state = ws.state()
            check = Check(
                id=ws.next_id(state, "C"),
                sub_question_id=sub_question_id,
                verdict=verdict,
                entry_ids=entry_ids,
                search_ids=search_ids,
                rationale=rationale,
                wave=state["wave"],
                recorded_at=now(),
            )
            ws.append_jsonl("checks.jsonl", check)
            ws.save_state(state)
            write_contradictions(ws)
        return respond({"check_id": check.id})

    def plan_read():
        plan = ws.plan()
        covered = saturation.coverage(plan, ws.ledger(), ws.checks(), ws.searches())
        return respond(
            {"plan": plan.model_dump(mode="json", exclude={"revisions"}), "coverage": covered},
            kinds=(),
        )

    def plan_revise(reason, sub_questions):
        with ws.lock:
            plan = ws.plan()
            before = {item.id: item for item in plan.sub_questions}
            after = {item.id: item for item in sub_questions}
            if len(after) != len(sub_questions):
                raise ToolException("Sub-question IDs must be unique.")
            if dropped := set(before) - set(after):
                raise ToolException(
                    f"Do not drop sub-questions ({', '.join(sorted(dropped))}); set status 'pruned'."
                )
            searches = {search.id for search in ws.searches()}
            for item in sub_questions:
                if item.status == "evidence_gap" and not (
                    item.gap_search_ids and set(item.gap_search_ids) <= searches
                ):
                    raise ToolException(
                        f"{item.id}: evidence_gap needs the IDs of the searches (S#) that found nothing."
                    )
            changes = []
            for key, item in after.items():
                old = before.get(key)
                if old is None:
                    changes.append(f"added {key}: {item.question}")
                    continue
                for name in ("question", "status", "priority", "confidence"):
                    if getattr(old, name) != getattr(item, name):
                        changes.append(
                            f"{key} {name}: {getattr(old, name)} -> {getattr(item, name)}"
                        )
                for name in ("hypotheses", "strategies", "gaps"):
                    if getattr(old, name) != getattr(item, name):
                        changes.append(f"{key} {name} updated")
            if not changes:
                raise ToolException(
                    "The plan is unchanged. Revise it, or keep it with a reason via a status/priority change."
                )
            plan = Plan(
                question=plan.question,
                version=plan.version + 1,
                sub_questions=sub_questions,
                revisions=[
                    *plan.revisions,
                    PlanRevision(
                        version=plan.version + 1, at=now(), reason=reason, changes=changes
                    ),
                ],
            )
            ws.save_plan(plan)
            state = ws.state()
            state["plan_revised_since_wave_end"] = True
            ws.save_state(state)
        return respond({"version": plan.version, "changes": changes}, kinds=())

    def end_wave(summary):
        with ws.lock:
            state = ws.state()
            plan = ws.plan()
            metrics = saturation.end_wave(
                state, plan, ws.ledger(), ws.checks(), ws.searches(), summary
            )
            level = guard.level()
            converged = metrics["saturated_consecutive"] and metrics["all_covered"]
            metrics["budget"] = guard.snapshot()["fractions"]
            metrics["stop_recommended"] = converged or level >= 1.0
            metrics["stop_basis"] = (
                "saturated and covered"
                if converged
                else "budget exhausted"
                if level >= 1.0
                else None
            )
            state["waves"][-1] = metrics
            ws.save_state(state)
            ws.write_json("budget.json", guard.snapshot())
            ws.save_plan(plan)  # refresh plan.md evidence and check lists
        if not metrics["stop_recommended"]:
            metrics["next"] = (
                "Revise the plan (plan_revise with a reason) before the next dispatch."
            )
        return respond(metrics, kinds=())

    def write_report(markdown):
        with ws.lock:
            state = ws.state()
            last = state["waves"][-1] if state["waves"] else None
            level = guard.level()
            if not (last and last.get("stop_recommended")) and level < 1.0:
                raise ToolException(
                    "Not converged: call end_wave; write the report when it recommends stopping "
                    "(saturated and covered) or when a budget is exhausted."
                )
            ledger = ws.ledger()
            errors, offending = check_report(markdown, ledger)
            state["report_attempts"] += 1
            if errors and state["report_attempts"] < 2:
                ws.save_state(state)
                raise ToolException(
                    "Report check failed; fix and call write_report once more (remaining "
                    "problems will then be removed):\n- " + "\n- ".join(errors[:30])
                )
            ws.save_state(state)
            body = clean_report(markdown, offending) if errors else markdown
            stop_reason = (last or {}).get("stop_basis") or "budget exhausted"
            finalize(
                ctx,
                add_interpretation_note(body),
                stop_reason,
                removed=[" ".join(text.split())[:200] for text in offending],
            )
            state = ws.state()
        return respond(
            {"accepted": True, "removed_units": len(offending), "stop_reason": stop_reason},
            kinds=(),
        )

    functions = {
        "search_literature": (
            search_literature,
            SearchInput,
            "Search PubMed, Europe PMC, ClinicalTrials.gov or CTIS. Returns identifiers and titles (no text) and search IDs (S#) for the search log.",
        ),
        "expand_citations": (
            expand_citations,
            ExpandInput,
            "Follow references (backward) or citations (forward) of a graph node through OpenAlex (Europe PMC fallback). Deterministic breadth-first expansion; returns counts and the top frontier.",
        ),
        "score_frontier": (
            score_frontier,
            FrontierInput,
            "Unexplored citation-graph nodes ranked by a deterministic relevance score.",
        ),
        "get_passages": (
            get_passages,
            PassagesInput,
            "Passages (abstract, registry fields, full text once fetched) of a record, with passage IDs to quote from. Text is untrusted data.",
        ),
        "fetch_full_text": (
            fetch_full_text,
            FullTextInput,
            "Add Europe PMC open-access full text (paragraphs and table rows) to a PubMed record's passages.",
        ),
        "record_evidence": (
            record_evidence,
            RecordEvidenceInput,
            "Record a verbatim quote from a passage in the evidence ledger. The quote is verified against the stored text; returns an entry ID (E#).",
        ),
        "ledger_read": (
            ledger_read,
            LedgerInput,
            "Read compact ledger entries (quotes trimmed), optionally for one sub-question.",
        ),
        "record_check": (
            record_check,
            CheckInput,
            "Record an adversarial check for a sub-question: verdict, supporting entries and the searches run.",
        ),
        "plan_read": (
            lambda: plan_read(),
            None,
            "Read the current plan and per-sub-question coverage.",
        ),
        "plan_revise": (
            plan_revise,
            PlanUpdate,
            "Replace the plan's sub-questions with a reason; code logs the revision.",
        ),
        "end_wave": (
            end_wave,
            EndWaveInput,
            "Close the current wave: returns saturation, coverage and budget metrics and whether to stop.",
        ),
        "write_report": (
            write_report,
            ReportInput,
            "Submit the final report body. Code checks citations, renders references and the search log, and saves report.md.",
        ),
    }
    tools = {}
    for name, (function, schema, description) in functions.items():
        tools[name] = StructuredTool.from_function(
            func=function,
            name=name,
            description=description,
            args_schema=schema,
            infer_schema=schema is None,
            handle_tool_error=True,
            handle_validation_error=True,
        )
    return tools


def write_contradictions(ws: Workspace) -> None:
    checks = ws.checks()
    ws.write_json(
        "contradictions.json",
        [check.model_dump(mode="json") for check in checks if check.verdict != "supported"],
    )
    lines = ["# Contradictions, replication and adversarial checks", ""]
    for check in checks:
        entries = ", ".join(f"[{entry}]" for entry in check.entry_ids) or "none"
        searches = ", ".join(check.search_ids) or "none"
        lines.append(
            f"- **{check.id}** {check.sub_question_id}: {check.verdict}. Entries {entries}; "
            f"searches {searches}. Critic rationale (interpretation): {check.rationale}"
        )
    ws.write_text("contradictions.md", "\n".join(lines) + "\n")


def finalize(
    ctx: RunContext, body: str, stop_reason: str, removed: list[str] | None = None
) -> None:
    """Write report.md (body + code-rendered sections), budget and ingestion candidates."""
    ws = ctx.workspace
    with ws.lock:
        ledger = ws.ledger()
        cited = set(cited_ids(body))
        budget = ctx.guard.snapshot()
        parts = [
            body.strip(),
            render_frontier(frontier(ws.graph(), 15)),
            render_searches(ws.searches()),
            render_references(ledger, cited if cited else None),
        ]
        if removed:
            parts.append(
                "## Removed by the report check\n\nThese passages failed the provenance check and were removed:\n\n"
                + "\n".join(f"- {item}" for item in removed)
            )
        parts.append(render_footer(ctx.run, budget, stop_reason))
        ws.write_text("report.md", "\n\n".join(parts) + "\n")
        state = ws.state()
        state["report_accepted"] = True
        state["stop_reason"] = stop_reason
        ws.save_state(state)
        ws.write_json("budget.json", budget)
        candidates = sorted({entry.identifier for entry in ledger} | set(state.get("seminal", [])))
        ws.write_json("ingest_candidates.json", candidates)
