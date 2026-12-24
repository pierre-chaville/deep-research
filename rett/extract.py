import argparse
import json
from dataclasses import asdict
from xml.etree import ElementTree

import httpx
import psycopg

from .archive import configured_archive
from .database import database_url, load_snapshot, recent_snapshots, save_extraction, setting
from .extraction import DEFAULT_MODEL, PROMPT_VERSION, ExtractionError, extract
from .passages import abstract_passages, full_text_passages, trial_passages
from .sources import Sources


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract evidence from a saved public source.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--list", action="store_true", help="List recent source snapshots")
    target.add_argument("--snapshot", type=int, help="ID of the source snapshot to extract")
    parser.add_argument("--pmcid", help="Fetch matching open-access full text from Europe PMC")
    args = parser.parse_args()
    if args.list and args.pmcid:
        parser.error("--pmcid requires --snapshot")

    url = database_url()
    if not url:
        parser.error("Set DATABASE_URL in the environment or repository .env.")
    try:
        if args.list:
            for snapshot_id, source, title in recent_snapshots(url):
                print(f"{snapshot_id}\t{source}\t{title}")
            return
        study = load_snapshot(url, args.snapshot)
    except (psycopg.Error, ValueError):
        raise SystemExit("Could not read the snapshot. Check the database and migration.") from None

    if study is None:
        parser.error("Snapshot not found. Use --list to find saved records.")
    key = setting("OPENROUTER_API_KEY")
    if not key:
        parser.error("Set OPENROUTER_API_KEY in the environment or repository .env.")
    if args.pmcid and study.trial_id:
        parser.error("--pmcid applies to a literature snapshot.")

    passages = abstract_passages(study)
    try:
        archive = configured_archive()
    except ValueError as error:
        parser.error(str(error))
    try:
        with httpx.Client(timeout=12) as client:
            sources = Sources(client, archive, ncbi_api_key=setting("NCBI_API_KEY"))
            if args.pmcid:
                passages.extend(
                    full_text_passages(sources.full_text(args.pmcid), study, args.pmcid)
                )
            if study.trial_id:
                passages.extend(trial_passages(sources.trial_details(study.trial_id), study))
    except (httpx.HTTPError, ElementTree.ParseError, KeyError, TypeError, ValueError):
        raise SystemExit("Could not load matching full text or registry details.") from None

    try:
        with httpx.Client(timeout=90) as client:
            result = extract(
                client, key, setting("OPENROUTER_MODEL") or DEFAULT_MODEL, study, passages
            )
    except httpx.HTTPStatusError as error:
        raise SystemExit(
            f"OpenRouter request failed with HTTP {error.response.status_code}."
        ) from None
    except httpx.RequestError:
        raise SystemExit("Could not connect to OpenRouter or the request timed out.") from None
    except ExtractionError as error:
        raise SystemExit(str(error)) from None

    payload = {
        "study": result.study.model_dump(mode="json"),
        "field_evidence": {
            field: evidence.model_dump(mode="json")
            for field, evidence in result.field_evidence.items()
        },
    }
    try:
        run_id = save_extraction(
            url,
            args.snapshot,
            result.model,
            PROMPT_VERSION,
            [asdict(passage) for passage in passages],
            payload,
        )
    except psycopg.Error:
        raise SystemExit(
            "Could not save extraction. Check the database and run rett.migrate."
        ) from None
    print(json.dumps({"extraction_id": run_id, **payload}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
