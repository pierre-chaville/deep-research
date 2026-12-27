import argparse
import json
from xml.etree import ElementTree

import httpx
import psycopg

from .archive import configured_archive
from .database import (
    database_url,
    load_snapshot,
    quarantined_runs,
    recent_snapshots,
    reject_renamed_settings,
    run_result,
    save_raw_responses,
    setting,
    snapshots_to_extract,
)
from .diseases import list_diseases
from .extraction import SCHEMA_VERSION, ExtractionError
from .http import HttpGateway
from .llm import DEFAULT_EXTRACTION_MODEL, LLMError, OpenRouter
from .pipeline import RunSummary, extract_snapshot, gather_passages, retry_run
from .sources import Sources

FETCH_ERRORS = (httpx.HTTPError, ElementTree.ParseError, KeyError, TypeError, ValueError)


class SnapshotSkipped(Exception):
    """This snapshot cannot be extracted; a batch reports it and moves on."""


def extraction_model() -> str:
    return (
        setting("GENE_RESEARCH_MODEL_EXTRACTION")
        or setting("OPENROUTER_MODEL")
        or DEFAULT_EXTRACTION_MODEL
    )


def add_arguments(parser: argparse.ArgumentParser) -> None:
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--list", action="store_true", help="List recent source snapshots")
    target.add_argument("--snapshot", type=int, help="ID of the source snapshot to extract")
    target.add_argument(
        "--pending",
        action="store_true",
        help="Extract snapshots with no run at the current schema version (new or stale)",
    )
    target.add_argument("--retry", type=int, metavar="RUN_ID", help="Retry a quarantined run")
    target.add_argument("--quarantined", action="store_true", help="List quarantined runs")
    parser.add_argument("--pmcid", help="With --snapshot: add Europe PMC open-access full text")
    parser.add_argument("--force", action="store_true", help="Re-extract even if unchanged")
    parser.add_argument("--limit", type=int, default=10, help="With --pending (default 10)")
    parser.add_argument(
        "--disease",
        choices=list_diseases(),
        help="With --pending: only studies collected for this disease (default: all)",
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=1.0,
        help="With --pending: stop once this many USD are spent (default 1.0)",
    )


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.pmcid and args.snapshot is None:
        parser.error("--pmcid requires --snapshot")
    if args.disease and not args.pending:
        parser.error("--disease requires --pending")
    url = database_url()
    if not url:
        parser.error("Set DATABASE_URL in the environment or repository .env.")
    try:
        if args.list:
            for snapshot_id, source, title in recent_snapshots(url):
                print(f"{snapshot_id}\t{source}\t{title}")
            return
        if args.quarantined:
            for row in quarantined_runs(url):
                print(
                    f"{row['id']}\tsnapshot {row['snapshot_id']}\t{row['reason']}\t{row['title']}"
                )
            return
        targets = (
            snapshots_to_extract(url, SCHEMA_VERSION, args.limit, args.disease)
            if args.pending
            else [args.snapshot]
        )
    except (psycopg.Error, ValueError):
        raise SystemExit(
            "Could not read snapshots. Check the database and run gene_research.migrate."
        ) from None

    key = setting("OPENROUTER_API_KEY")
    if not key:
        parser.error("Set OPENROUTER_API_KEY in the environment or repository .env.")
    try:
        archive = configured_archive()
    except ValueError as error:
        parser.error(str(error))
    model = extraction_model()
    spent, summaries = 0.0, []
    with httpx.Client(timeout=12) as source_client, httpx.Client(timeout=120) as llm_client:
        sources = Sources(source_client, archive, ncbi_api_key=setting("NCBI_API_KEY"))
        llm = OpenRouter(HttpGateway(llm_client, archive), key)
        try:
            if args.retry is not None:
                try:
                    summaries.append(retry_run(url, args.retry, llm, model))
                except ExtractionError as error:
                    raise SystemExit(str(error)) from None
            for snapshot_id in targets if args.retry is None else []:
                if args.pending and spent >= args.max_cost:
                    print(f"Stopped: spent ${spent:.4f}, the --max-cost limit.")
                    break
                try:
                    summary = extract_one(url, snapshot_id, sources, llm, model, args)
                except SnapshotSkipped as error:
                    if not args.pending:
                        raise SystemExit(str(error)) from None
                    print(json.dumps({"snapshot_id": snapshot_id, "skipped": str(error)}))
                    continue
                summaries.append(summary)
                print(json.dumps(summary.__dict__))
                if summary.cost_usd is None:
                    print("Stopped: the cost is unknown. Add the model to config/models.toml.")
                    break
                spent += summary.cost_usd
        finally:
            try:
                save_raw_responses(url, [*sources.gateway.archived, *llm.gateway.archived])
            except psycopg.Error:
                print("Warning: could not index the archived responses in raw_response.")
    if args.snapshot is not None or args.retry is not None:
        print_run(url, summaries[0])
    elif not summaries:
        print(f"No snapshots need extraction at schema version {SCHEMA_VERSION}.")


def extract_one(url, snapshot_id, sources, llm, model, args) -> RunSummary:
    try:
        record = load_snapshot(url, snapshot_id)
    except (psycopg.Error, ValueError):
        raise SnapshotSkipped(f"Could not read snapshot {snapshot_id}.") from None
    if record is None:
        raise SnapshotSkipped(f"Snapshot {snapshot_id} not found. Use --list.")
    try:
        passages = gather_passages(sources, record, args.pmcid)
    except ExtractionError as error:
        raise SnapshotSkipped(str(error)) from None
    except FETCH_ERRORS:
        raise SnapshotSkipped(
            f"Snapshot {snapshot_id}: could not load matching full text or registry details."
        ) from None
    try:
        return extract_snapshot(url, snapshot_id, llm, model, passages, args.force)
    except ExtractionError as error:
        raise SnapshotSkipped(f"Snapshot {snapshot_id}: {error}") from None
    except httpx.HTTPStatusError as error:
        raise SystemExit(
            f"OpenRouter request failed with HTTP {error.response.status_code}."
        ) from None
    except httpx.RequestError:
        raise SystemExit("Could not connect to OpenRouter or the request timed out.") from None
    except LLMError as error:
        raise SystemExit(str(error)) from None
    except psycopg.Error:
        raise SystemExit("Could not save the extraction. Run gene_research.migrate.") from None


def print_run(url: str, summary: RunSummary) -> None:
    if summary.status == "quarantined":
        print(f"Run {summary.run_id} was quarantined: {summary.reason}")
        return
    result = run_result(url, summary.run_id)
    print(json.dumps({"run_id": summary.run_id, "extraction": result}, ensure_ascii=True, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract evidence from saved public sources.")
    add_arguments(parser)
    args = parser.parse_args()
    try:
        reject_renamed_settings()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    run(args, parser)


if __name__ == "__main__":
    main()
