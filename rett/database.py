import hashlib
import json
import os
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg.types.json import Jsonb

from .models import Study

ROOT = Path(__file__).resolve().parents[1]
# Use the same lock for migrations and all writers that reconcile study IDs.
WRITE_LOCK = 867341205


def database_url() -> str | None:
    url = os.environ.get("DATABASE_URL")
    if url is None:
        url = dotenv_values(ROOT / ".env", interpolate=False).get("DATABASE_URL")
    return (url or "").strip() or None


def study_identifiers(study: Study) -> set[tuple[str, str]]:
    return {(kind, value.lower()) for kind, value in [
        ("pmid", study.pmid), ("doi", study.doi), ("trial", study.trial_id),
    ] if value}


def migrate(url: str) -> None:
    with psycopg.connect(url, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        conn.execute((ROOT / "migrations" / "001_initial.sql").read_text(encoding="utf-8"))


def save_studies(url: str, studies: list[Study]) -> None:
    with psycopg.connect(url, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        for study in studies:
            _save_study(conn, study)


def _save_study(conn: psycopg.Connection, study: Study) -> None:
    identifiers = sorted(study_identifiers(study))
    schemes, values = zip(*identifiers)
    matching_ids = [
        row[0] for row in conn.execute(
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
        conn.execute("UPDATE study SET metadata = %s || metadata WHERE id = %s",
                     (Jsonb(metadata), study_id))
    else:
        study_id = conn.execute("INSERT INTO study (metadata) VALUES (%s) RETURNING id",
                                (Jsonb(metadata),)).fetchone()[0]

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
        (study_id, study.source, url, url, digest, Jsonb(payload)),
    ).fetchone()
    if snapshot and study.abstract:
        locator = "Brief summary" if study.trial_id else "Abstract"
        conn.execute(
            "INSERT INTO evidence_passage (snapshot_id, locator, passage) VALUES (%s, %s, %s)",
            (snapshot[0], locator, study.abstract),
        )


def _merge_studies(conn: psycopg.Connection, target: int, duplicate: int) -> None:
    conn.execute(
        """
        UPDATE study AS target SET metadata = duplicate.metadata || target.metadata
        FROM study AS duplicate WHERE target.id = %s AND duplicate.id = %s
        """,
        (target, duplicate),
    )
    conn.execute("UPDATE study_identifier SET study_id = %s WHERE study_id = %s", (target, duplicate))
    conn.execute("UPDATE source_snapshot SET study_id = %s WHERE study_id = %s", (target, duplicate))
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
    conn.execute("DELETE FROM citation WHERE citing_study_id = %s OR cited_study_id = %s",
                 (duplicate, duplicate))
    conn.execute("DELETE FROM study WHERE id = %s", (duplicate,))

