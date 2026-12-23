"""`python -m rett <command>`: operator commands for ingestion, extraction and the KB."""

import argparse
import json
import sys
from dataclasses import asdict
from typing import get_args

import httpx
import psycopg

from . import extract, kb, models
from .archive import configured_archive
from .database import database_url, migrate, save_raw_responses, save_studies, setting
from .embeddings import embed_pending
from .http import HttpGateway
from .llm import DEFAULT_EMBEDDING_MODEL, LLMError, OpenRouter
from .pipeline import INGEST_SOURCES, ingest
from .sources import Sources

MAX_INGEST = 200


def embedding_model() -> str:
    return setting("RETT_MODEL_EMBEDDING") or DEFAULT_EMBEDDING_MODEL


def require_database(parser: argparse.ArgumentParser) -> str:
    if not (url := database_url()):
        parser.error("Set DATABASE_URL in the environment or repository .env.")
    return url


def require_key(parser: argparse.ArgumentParser) -> str:
    if not (key := setting("OPENROUTER_API_KEY")):
        parser.error("Set OPENROUTER_API_KEY in the environment or repository .env.")
    return key


def archive_or_error(parser: argparse.ArgumentParser):
    try:
        return configured_archive()
    except ValueError as error:
        parser.error(str(error))


def cmd_migrate(args, parser) -> None:
    try:
        migrate(require_database(parser))
    except psycopg.Error as error:
        raise SystemExit(f"Migration failed: {error.sqlstate or 'connection error'}.") from None
    print("Migrations applied.")


def cmd_ingest(args, parser) -> None:
    url = require_database(parser)
    names = list(INGEST_SOURCES) if args.source == ["all"] else args.source
    if not 1 <= args.limit <= MAX_INGEST:
        parser.error(f"--limit must be between 1 and {MAX_INGEST}.")
    archive = archive_or_error(parser)
    with httpx.Client(timeout=30) as client:
        sources = Sources(client, archive, ncbi_api_key=setting("NCBI_API_KEY"))
        records, unavailable = ingest(sources, args.query, names, args.limit)
    if len(unavailable) == len(names):
        raise SystemExit(f"Could not search {', '.join(unavailable)}. Nothing was saved.")
    try:
        save_studies(url, records)
        save_raw_responses(url, sources.gateway.archived)
    except psycopg.Error:
        raise SystemExit("Could not save the records. Run `python -m rett migrate`.") from None
    by_source = {}
    for record in records:
        by_source[record.source] = by_source.get(record.source, 0) + 1
    print(json.dumps({"saved": by_source, "unavailable_sources": unavailable}))


def cmd_embed(args, parser) -> None:
    url, key = require_database(parser), require_key(parser)
    archive = archive_or_error(parser)
    with httpx.Client(timeout=120) as client:
        llm = OpenRouter(HttpGateway(client, archive), key)
        try:
            summary = embed_pending(url, llm, embedding_model(), args.limit, args.batch)
        except httpx.HTTPStatusError as error:
            raise SystemExit(f"OpenRouter returned HTTP {error.response.status_code}.") from None
        except httpx.RequestError:
            raise SystemExit("Could not connect to OpenRouter or the request timed out.") from None
        except LLMError as error:
            raise SystemExit(str(error)) from None
        except psycopg.Error:
            raise SystemExit("Could not store embeddings. Run `python -m rett migrate`.") from None
        finally:
            try:
                save_raw_responses(url, llm.gateway.archived)
            except psycopg.Error:
                print("Warning: could not index the archived responses in raw_response.")
    print(
        json.dumps(
            {
                "embedded": summary.embedded,
                "requests": summary.requests,
                "input_tokens": summary.usage.input_tokens,
                "cost_usd": summary.usage.cost_usd,
            }
        )
    )


def filters_from(args) -> dict[str, str]:
    return {name: getattr(args, name) for name in kb.FILTER_NAMES if getattr(args, name)}


def cmd_kb_query(args, parser) -> None:
    url = require_database(parser)
    filters = filters_from(args)
    if not args.text and not filters:
        parser.error("Give --text, at least one filter, or both.")
    vector = None
    if args.text and not args.no_semantic:
        key = require_key(parser)
        with httpx.Client(timeout=60) as client:
            llm = OpenRouter(HttpGateway(client, archive_or_error(parser)), key)
            try:
                [vector], _ = llm.embed(embedding_model(), [args.text])
            except (httpx.HTTPError, LLMError):
                raise SystemExit(
                    "Could not embed the query. Retry, or use --no-semantic for text search only."
                ) from None
    try:
        hits = kb.query(url, args.text, vector, embedding_model(), filters, args.limit)
    except psycopg.Error:
        raise SystemExit(
            "Could not query the knowledge base. Run `python -m rett migrate`."
        ) from None
    if args.json:
        print(json.dumps([asdict(hit) for hit in hits], ensure_ascii=False, indent=2))
        return
    searched = ", ".join(
        filter(
            None,
            [
                args.text and f"text {args.text!r}",
                *(f"{name}={value}" for name, value in filters.items()),
            ],
        )
    )
    if not hits:
        print(
            f"No stored study matched ({searched}). Only ingested, extracted records are searched."
        )
        return
    for hit in hits:
        ids = ", ".join(f"{key} {value}" for key, value in hit.identifiers.items())
        labels = (
            " | ".join(f"{name}: {value or 'not found'}" for name, value in hit.labels.items())
            if hit.labels
            else "not extracted yet"
        )
        print(f"[{hit.study_id}] {hit.title}\n    {ids} | {hit.url}\n    {labels}")
        if hit.locator:
            print(f"    {hit.locator} ({'+'.join(hit.matched_by)}): {hit.snippet}")


def cmd_kb_compare(args, parser) -> None:
    url = require_database(parser)
    try:
        matrix = kb.compare(url, args.rows, args.cols, filters_from(args))
    except ValueError as error:
        parser.error(str(error))
    except psycopg.Error:
        raise SystemExit(
            "Could not query the knowledge base. Run `python -m rett migrate`."
        ) from None
    print(kb.render_csv(matrix) if args.format == "csv" else kb.render_markdown(matrix), end="")
    if args.format != "csv":
        print()


def add_filters(parser: argparse.ArgumentParser) -> None:
    vocabularies = {
        "modality": models.Modality,
        "endpoint_domain": models.EndpointDomain,
        "study_design": models.StudyDesign,
        "evidence_basis": models.EvidenceBasis,
        "publication_status": models.PublicationStatus,
        "age_group": models.AgeGroup,
    }
    group = parser.add_argument_group("filters (current extraction)")
    for name, vocabulary in vocabularies.items():
        group.add_argument(f"--{name.replace('_', '-')}", dest=name, choices=get_args(vocabulary))


DEFAULT_ORCHESTRATOR_MODEL = "openai/gpt-6.2-sol"
DEFAULT_SUBAGENT_MODEL = "openai/gpt-6-luna"


def research_models() -> dict[str, str]:
    return {
        "orchestrator": setting("RETT_MODEL_ORCHESTRATOR") or DEFAULT_ORCHESTRATOR_MODEL,
        "subagent": setting("RETT_MODEL_SUBAGENT") or DEFAULT_SUBAGENT_MODEL,
    }


def run_research(ws, parser, resume: bool) -> None:
    # Imported here so the other commands do not load LangChain.
    from langchain_openrouter import ChatOpenRouter
    from openrouter.errors import OpenRouterError

    from .agents import orchestrator

    key = require_key(parser)
    archive = archive_or_error(parser)
    models = ws.read_json("run.json")["models"]

    def role(model_id: str):
        model = ChatOpenRouter(
            model=model_id,
            api_key=key,
            app_title="Rett Research Assistant",
            app_url="",
            # langchain-openrouter takes the timeout in milliseconds (SDK timeout_ms).
            timeout=180_000,
            max_retries=2,
        )
        return orchestrator.RoleModel(model, model_id)

    print(f"Run {ws.root.name}: {ws.root}", flush=True)
    with httpx.Client(timeout=30) as client:
        sources = Sources(
            client,
            archive,
            ncbi_api_key=setting("NCBI_API_KEY"),
            openalex_api_key=setting("OPENALEX_API_KEY"),
        )
        try:
            stop = orchestrator.run(
                ws,
                sources,
                role(models["orchestrator"]),
                role(models["subagent"]),
                resume,
                provider_errors=(OpenRouterError, httpx.HTTPError),
            )
        finally:
            if url := database_url():
                try:
                    save_raw_responses(url, sources.gateway.archived)
                except psycopg.Error:
                    print("Warning: could not index the archived responses in raw_response.")
    budget = ws.read_json("budget.json")
    print(
        json.dumps(
            {
                "run_id": ws.root.name,
                "stop_reason": stop,
                "report": str(ws.path("report.md")),
                "cost_usd": budget["cost_usd"],
                "api_calls": budget["api_calls"],
                "spawns": budget["spawns"],
            }
        )
    )


def limits_from(args):
    from .agents.budget import BudgetLimits

    return BudgetLimits(
        max_minutes=args.max_minutes,
        max_cost_usd=args.max_cost,
        max_api_calls=args.max_api_calls,
        max_depth=args.max_depth,
        max_spawns=args.max_spawns,
    )


def cmd_research_start(args, parser) -> None:
    from .agents import orchestrator

    ws = orchestrator.start(
        args.question, limits_from(args), research_models(), not args.no_analogist
    )
    run_research(ws, parser, resume=False)


def cmd_research_resume(args, parser) -> None:
    from .agents.workspace import Workspace

    try:
        ws = Workspace.open(args.run_id)
    except FileNotFoundError as error:
        parser.error(str(error))
    run_research(ws, parser, resume=True)


def cmd_research_status(args, parser) -> None:
    from .agents.workspace import RUN_ID, RUNS, Workspace

    run_ids = (
        [args.run_id]
        if args.run_id
        else sorted(
            (path.name for path in RUNS.glob("*") if RUN_ID.match(path.name)), reverse=True
        )[:10]
    )
    for run_id in run_ids:
        try:
            ws = Workspace.open(run_id)
        except FileNotFoundError as error:
            parser.error(str(error))
        state, budget = ws.state(), ws.read_json("budget.json", {})
        print(
            f"{run_id}\twaves {len(state['waves'])}\tentries {len(ws.ledger())}\t"
            f"checks {len(ws.checks())}\tcost ${budget.get('cost_usd', 0):.4f}\t"
            f"{state['stop_reason'] or 'not finished'}\t{ws.read_json('run.json')['question']}"
        )


def cmd_eval_score(args, parser) -> None:
    from . import evaluation
    from .agents.workspace import Workspace

    try:
        ws = Workspace.open(args.run_id)
        scenario = evaluation.load_scenario(args.scenario)
    except FileNotFoundError as error:
        parser.error(str(error))
    score = evaluation.score_run(ws, scenario)
    path = evaluation.save_score(ws, score)
    print(json.dumps(score, indent=2, default=str))
    print(f"Saved {path}")


def cmd_eval_run(args, parser) -> None:
    from . import evaluation
    from .agents import orchestrator
    from .agents.budget import BudgetLimits

    try:
        scenario = evaluation.load_scenario(args.scenario)
    except FileNotFoundError as error:
        parser.error(str(error))
    ws = orchestrator.start(
        scenario["question"], BudgetLimits(**scenario["budget"]), research_models(), True
    )
    run_research(ws, parser, resume=False)
    score = evaluation.score_run(ws, scenario)
    print(json.dumps(score, indent=2, default=str))
    print(f"Saved {evaluation.save_score(ws, score)}")


def add_budget_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("budgets (hard ceilings)")
    group.add_argument("--max-cost", type=float, default=5.0, help="USD (default 5)")
    group.add_argument("--max-minutes", type=float, default=45)
    group.add_argument("--max-api-calls", type=int, default=600)
    group.add_argument("--max-depth", type=int, default=3, help="Citation hops (1-5)")
    group.add_argument("--max-spawns", type=int, default=24, help="Sub-agent dispatches")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m rett", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    migrate_parser = commands.add_parser("migrate", help="Apply the database migrations")
    migrate_parser.set_defaults(handler=cmd_migrate, parser=migrate_parser)

    ingest_parser = commands.add_parser("ingest", help="Search sources and save the records")
    ingest_parser.add_argument("--query", required=True, help="Search terms (CTIS: condition)")
    ingest_parser.add_argument(
        "--source",
        nargs="+",
        default=["all"],
        choices=["all", *INGEST_SOURCES],
        help="Sources to search (default: all)",
    )
    ingest_parser.add_argument("--limit", type=int, default=50, help="Results per source")
    ingest_parser.set_defaults(handler=cmd_ingest, parser=ingest_parser)

    extract_parser = commands.add_parser("extract", help="Extract evidence (Module B)")
    extract.add_arguments(extract_parser)
    extract_parser.set_defaults(handler=extract.run, parser=extract_parser)

    embed_parser = commands.add_parser("embed", help="Embed stored passages")
    embed_parser.add_argument("--limit", type=int, default=500)
    embed_parser.add_argument("--batch", type=int, default=64)
    embed_parser.set_defaults(handler=cmd_embed, parser=embed_parser)

    kb_parser = commands.add_parser("kb", help="Query the knowledge base")
    kb_commands = kb_parser.add_subparsers(dest="kb_command", required=True)
    query_parser = kb_commands.add_parser("query", help="Hybrid search over stored passages")
    query_parser.add_argument("--text", help="Search text")
    query_parser.add_argument(
        "--no-semantic", action="store_true", help="Text ranking only (no embedding call)"
    )
    query_parser.add_argument("--limit", type=int, default=20)
    query_parser.add_argument("--json", action="store_true")
    add_filters(query_parser)
    query_parser.set_defaults(handler=cmd_kb_query, parser=query_parser)
    compare_parser = kb_commands.add_parser("compare", help="Comparison matrix")
    compare_parser.add_argument("--rows", required=True, choices=kb.FILTER_NAMES)
    compare_parser.add_argument("--cols", required=True, choices=kb.FILTER_NAMES)
    compare_parser.add_argument("--format", choices=["markdown", "csv"], default="markdown")
    add_filters(compare_parser)
    compare_parser.set_defaults(handler=cmd_kb_compare, parser=compare_parser)

    research_parser = commands.add_parser("research", help="Deep research agent (Module A)")
    research_commands = research_parser.add_subparsers(dest="research_command", required=True)
    start_parser = research_commands.add_parser("start", help="Start a new investigation")
    start_parser.add_argument("question")
    start_parser.add_argument(
        "--no-analogist", action="store_true", help="Do not offer the cross-disease analogist"
    )
    add_budget_arguments(start_parser)
    start_parser.set_defaults(handler=cmd_research_start, parser=start_parser)
    resume_parser = research_commands.add_parser("resume", help="Resume a run from its files")
    resume_parser.add_argument("run_id")
    resume_parser.set_defaults(handler=cmd_research_resume, parser=resume_parser)
    status_parser = research_commands.add_parser("status", help="List runs or show one")
    status_parser.add_argument("run_id", nargs="?")
    status_parser.set_defaults(handler=cmd_research_status, parser=status_parser)

    eval_parser = commands.add_parser("eval", help="Score research runs against scenarios")
    eval_commands = eval_parser.add_subparsers(dest="eval_command", required=True)
    score_parser = eval_commands.add_parser("score", help="Score an existing run")
    score_parser.add_argument("run_id")
    score_parser.add_argument("--scenario", required=True)
    score_parser.set_defaults(handler=cmd_eval_score, parser=score_parser)
    eval_run_parser = eval_commands.add_parser("run", help="Run a scenario live, then score it")
    eval_run_parser.add_argument("--scenario", required=True)
    eval_run_parser.set_defaults(handler=cmd_eval_run, parser=eval_run_parser)
    return parser


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # titles and quotes are often non-ASCII
    args = build_parser().parse_args(argv)
    args.handler(args, args.parser)  # usage errors name the subcommand that was run
