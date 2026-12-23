import hashlib
import json
import os
import re
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
from dotenv import dotenv_values
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .models import CitationEdge, OrgUpdate, SourceRecord

if TYPE_CHECKING:
    from .archive import ArchiveEntry

ROOT = Path(__file__).resolve().parents[1]
# Use the same lock for migrations and all writers that reconcile study IDs.
WRITE_LOCK = 867341205


def database_url() -> str | None:
    return setting("DATABASE_URL")


def setting(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        value = dotenv_values(ROOT / ".env", interpolate=False).get(name)
    return (value or "").strip() or None


def study_identifiers(study: SourceRecord) -> set[tuple[str, str]]:
    return {
        (kind, value.lower())
        for kind, value in [
            ("pmid", study.pmid),
            ("doi", study.doi),
            (trial_scheme(study.trial_id), study.trial_id),
        ]
        if value
    }


def trial_scheme(trial_id: str | None) -> str:
    return "nct" if trial_id and re.fullmatch(r"NCT\d{8}", trial_id, re.IGNORECASE) else "euct"


EUROPE_PMC_ARTICLE = "https://europepmc.org/article/"


def external_id(study: SourceRecord) -> str:
    """The source's native identifier for a record, falling back to its URL."""
    url = str(study.url)
    if study.source == "PubMed" and study.pmid:
        return study.pmid
    if study.source in {"ClinicalTrials.gov", "CTIS"} and study.trial_id:
        return study.trial_id
    if study.source == "Europe PMC" and url.startswith(EUROPE_PMC_ARTICLE):
        return url.removeprefix(EUROPE_PMC_ARTICLE)
    if study.source in {"bioRxiv", "medRxiv"} and "/content/" in url:
        return url.split("/content/", 1)[1]  # DOI plus version, e.g. 10.1101/xv2
    return url


def migrate(url: str) -> None:
    with psycopg.connect(url, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        for path in sorted((ROOT / "migrations").glob("[0-9][0-9][0-9]_*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))


def recent_snapshots(url: str) -> list:
    with psycopg.connect(url, connect_timeout=5) as conn:
        return conn.execute(
            "SELECT id, source, payload->>'title' FROM source_snapshot ORDER BY id DESC LIMIT 25"
        ).fetchall()


def load_snapshot(url: str, snapshot_id: int) -> SourceRecord | None:
    with psycopg.connect(url, connect_timeout=5) as conn:
        row = conn.execute(
            "SELECT payload FROM source_snapshot WHERE id = %s", (snapshot_id,)
        ).fetchone()
    return SourceRecord.model_validate(row[0]) if row else None


def urls_with_extractions(url: str, study_urls: list[str]) -> list[str]:
    with psycopg.connect(url, connect_timeout=5) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT matched.url
            FROM source_snapshot AS matched
            WHERE matched.url = ANY(%s)
              AND EXISTS (
                  SELECT 1
                  FROM source_snapshot AS origin
                  JOIN study_extraction AS run ON run.snapshot_id = origin.id
                  WHERE origin.study_id = matched.study_id
              )
            ORDER BY matched.url
            """,
            (study_urls,),
        )
        return [row[0] for row in rows]


def latest_extraction(url: str, study_url: str) -> dict | None:
    with (
        psycopg.connect(url, connect_timeout=5) as conn,
        conn.cursor(row_factory=dict_row) as cursor,
    ):
        return cursor.execute(
            """
            SELECT run.id, run.snapshot_id, run.model, run.prompt_version, run.extracted_at,
                   run.result->'study' AS study, run.result->'field_evidence' AS field_evidence
            FROM study_extraction AS run
            JOIN source_snapshot AS origin ON origin.id = run.snapshot_id
            WHERE origin.study_id IN (
                SELECT study_id FROM source_snapshot WHERE url = %s
            )
            ORDER BY run.extracted_at DESC, run.id DESC
            LIMIT 1
            """,
            (study_url,),
        ).fetchone()


def save_extraction(
    url: str,
    snapshot_id: int,
    model: str,
    prompt_version: str,
    passages: list[dict],
    result: dict,
) -> int:
    with psycopg.connect(url, connect_timeout=5) as conn:
        return conn.execute(
            """
            INSERT INTO study_extraction (snapshot_id, model, prompt_version, passages, result)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (snapshot_id, model, prompt_version, Jsonb(passages), Jsonb(result)),
        ).fetchone()[0]


def save_studies(url: str, studies: list[SourceRecord]) -> None:
    with psycopg.connect(url, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        for study in studies:
            _save_study(conn, study)


def _save_study(conn: psycopg.Connection, study: SourceRecord) -> None:
    identifiers = sorted(study_identifiers(study))
    schemes, values = zip(*identifiers)
    matching_ids = [
        row[0]
        for row in conn.execute(
            """
            SELECT DISTINCT study_id FROM study_identifier
            WHERE (scheme, identifier) IN (SELECT * FROM unnest(%s::text[], %s::text[]))
            ORDER BY study_id
            """,
            (list(schemes), list(values)),
        )
    ]
    payload = study.model_dump(mode="json")
    metadata = {key: value for key, value in payload.items() if value is not None}
    if matching_ids:
        study_id, *duplicates = matching_ids
        for duplicate in duplicates:
            _merge_studies(conn, study_id, duplicate)
        conn.execute(
            "UPDATE study SET metadata = %s || metadata WHERE id = %s", (Jsonb(metadata), study_id)
        )
    else:
        study_id = conn.execute(
            "INSERT INTO study (metadata) VALUES (%s) RETURNING id", (Jsonb(metadata),)
        ).fetchone()[0]

    for scheme, value in identifiers:
        conn.execute(
            """
            INSERT INTO study_identifier (scheme, identifier, study_id)
            VALUES (%s, %s, %s) ON CONFLICT (scheme, identifier) DO NOTHING
            """,
            (scheme, value, study_id),
        )

    url = str(study.url)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    snapshot = conn.execute(
        """
        INSERT INTO source_snapshot (study_id, source, external_id, url, content_hash, payload)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (source, external_id, content_hash) DO NOTHING
        RETURNING id
        """,
        (study_id, study.source, external_id(study), url, digest, Jsonb(payload)),
    ).fetchone()
    if snapshot and study.abstract:
        locator = "Brief summary" if study.trial_id else "Abstract"
        conn.execute(
            "INSERT INTO evidence_passage (snapshot_id, locator, passage) VALUES (%s, %s, %s)",
            (snapshot[0], locator, study.abstract),
        )


def save_raw_responses(url: str, entries: Iterable["ArchiveEntry"]) -> None:
    """Index archived response bodies. Re-saving the same request and body is a no-op."""
    rows = [asdict(entry) | {"body_path": entry.body_path} for entry in entries]
    if not rows:
        return
    with psycopg.connect(url, connect_timeout=5) as conn, conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO raw_response (request_key, body_sha256, source, url, params, status,
                                      content_type, fetched_at, bytes, body_path, method,
                                      request_body)
            VALUES (%(request_key)s, %(body_sha256)s, %(source)s, %(url)s, %(params)s,
                    %(status)s, %(content_type)s, %(fetched_at)s, %(bytes)s, %(body_path)s,
                    %(method)s, %(request_body)s)
            ON CONFLICT (request_key, body_sha256) DO NOTHING
            """,
            [
                row
                | {
                    "params": Jsonb(row["params"]),
                    "request_body": Jsonb(row["request_body"])
                    if row["request_body"] is not None
                    else None,
                }
                for row in rows
            ],
        )


def save_citation_edges(url: str, edges: Iterable[CitationEdge]) -> None:
    """Store citation edges idempotently; the first observation time is kept."""
    rows = []
    for edge in edges:
        citing, cited = edge.citing.key(), edge.cited.key()
        rows.append(
            (
                *citing,
                *cited,
                edge.source,
                Jsonb(edge.citing.model_dump(mode="json", exclude_none=True)),
                Jsonb(edge.cited.model_dump(mode="json", exclude_none=True)),
            )
        )
    if not rows:
        return
    with psycopg.connect(url, connect_timeout=5) as conn, conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO citation_edge (citing_scheme, citing_id, cited_scheme, cited_id, source,
                                       citing, cited)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            """,
            rows,
        )


def save_org_updates(url: str, updates: Iterable[OrgUpdate]) -> None:
    """Store organization pages; a page whose content is unchanged is not stored again."""
    rows = []
    for update in updates:
        payload = update.model_dump(mode="json")
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        rows.append(
            (
                update.source,
                update.external_id,
                update.kind,
                str(update.url),
                update.title,
                update.published,
                update.modified,
                Jsonb(update.categories),
                update.text,
                digest,
            )
        )
    if not rows:
        return
    with psycopg.connect(url, connect_timeout=5) as conn, conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO org_update (source, external_id, kind, url, title, published_at,
                                    modified_at, categories, text, content_hash)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (source, external_id, content_hash) DO NOTHING
            """,
            rows,
        )


def _merge_studies(conn: psycopg.Connection, target: int, duplicate: int) -> None:
    conn.execute(
        """
        UPDATE study AS target SET metadata = duplicate.metadata || target.metadata
        FROM study AS duplicate WHERE target.id = %s AND duplicate.id = %s
        """,
        (target, duplicate),
    )
    conn.execute(
        "UPDATE study_identifier SET study_id = %s WHERE study_id = %s", (target, duplicate)
    )
    conn.execute(
        "UPDATE source_snapshot SET study_id = %s WHERE study_id = %s", (target, duplicate)
    )
    conn.execute(
        """
        INSERT INTO citation (citing_study_id, cited_study_id, snapshot_id)
        SELECT CASE WHEN citing_study_id = %(duplicate)s THEN %(target)s ELSE citing_study_id END,
               CASE WHEN cited_study_id = %(duplicate)s THEN %(target)s ELSE cited_study_id END,
               snapshot_id
        FROM citation WHERE citing_study_id = %(duplicate)s OR cited_study_id = %(duplicate)s
        ON CONFLICT DO NOTHING
        """,
        {"target": target, "duplicate": duplicate},
    )
    conn.execute(
        "DELETE FROM citation WHERE citing_study_id = %s OR cited_study_id = %s",
        (duplicate, duplicate),
    )
    conn.execute("DELETE FROM study WHERE id = %s", (duplicate,))
