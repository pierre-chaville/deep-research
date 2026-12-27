import hashlib
import json
import os
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
from dotenv import dotenv_values
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .models import CitationEdge, OrgUpdate, SourceRecord, StudyExtraction
from .passages import Passage, abstract_passages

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


def reject_renamed_settings() -> None:
    """Raise if a setting still uses its old RETT_ name.

    Ignoring it would silently restore a default, e.g. for a spending ceiling or HTTP mode.
    """
    names = {*os.environ, *dotenv_values(ROOT / ".env", interpolate=False)}
    if old := sorted(name for name in names if name.startswith("RETT_")):
        renamed = ", ".join(f"{name} -> GENE_RESEARCH_{name.removeprefix('RETT_')}" for name in old)
        raise ValueError(f"Rename these settings in the environment or .env: {renamed}")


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
    return SourceRecord.from_payload(row[0]) if row else None


def urls_with_extractions(url: str, study_urls: list[str]) -> list[str]:
    """Source URLs, among those given, whose study has an accepted extraction."""
    with psycopg.connect(url, connect_timeout=5) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT matched.url
            FROM source_snapshot AS matched
            JOIN current_extraction AS run ON run.study_id = matched.study_id
            WHERE matched.url = ANY(%s)
            ORDER BY matched.url
            """,
            (study_urls,),
        )
        return [row[0] for row in rows]


def latest_extraction(url: str, study_url: str) -> dict | None:
    """The current accepted extraction of the study a source URL belongs to."""
    with (
        psycopg.connect(url, connect_timeout=5) as conn,
        conn.cursor(row_factory=dict_row) as cursor,
    ):
        return cursor.execute(
            """
            SELECT run.id, run.snapshot_id, run.model, run.prompt_version, run.schema_version,
                   run.finished_at AS extracted_at, snapshot.payload AS record,
                   run.result AS extraction
            FROM current_extraction AS run
            JOIN source_snapshot AS snapshot ON snapshot.id = run.snapshot_id
            WHERE run.study_id IN (SELECT study_id FROM source_snapshot WHERE url = %s)
            """,
            (study_url,),
        ).fetchone()


def run_result(url: str, run_id: int) -> dict | None:
    with psycopg.connect(url, connect_timeout=5) as conn:
        row = conn.execute("SELECT result FROM extraction_run WHERE id = %s", (run_id,)).fetchone()
    return row[0] if row else None


def snapshots_to_extract(
    url: str, schema_version: int, limit: int, disease: str | None = None
) -> list[int]:
    """One snapshot per study (the newest with text) that has no run at this schema version.

    Covers never-extracted studies, stale extractions from older schema versions and new
    snapshot versions. Quarantined runs count as runs: retry them explicitly. `disease` limits
    the batch to studies collected for it.
    """
    with psycopg.connect(url, connect_timeout=5) as conn:
        rows = conn.execute(
            """
            SELECT chosen.id FROM (
                SELECT DISTINCT ON (study_id) id, study_id
                FROM source_snapshot
                ORDER BY study_id, (payload->>'abstract' IS NULL), observed_at DESC, id DESC
            ) AS chosen
            WHERE NOT EXISTS (
                SELECT 1 FROM extraction_run AS run
                WHERE run.snapshot_id = chosen.id AND run.schema_version = %(version)s
            )
            AND (%(disease)s::text IS NULL OR EXISTS (
                SELECT 1 FROM study_disease AS collected
                WHERE collected.study_id = chosen.study_id AND collected.disease = %(disease)s
            ))
            ORDER BY chosen.id
            LIMIT %(limit)s
            """,
            {"version": schema_version, "disease": disease, "limit": limit},
        )
        return [row[0] for row in rows]


def reusable_run(
    url: str,
    snapshot_id: int,
    source_text_sha256: str,
    schema_version: int,
    prompt_version: str,
    model: str,
) -> int | None:
    """An accepted run of this snapshot over the same input, versions and model, if any."""
    with psycopg.connect(url, connect_timeout=5) as conn:
        row = conn.execute(
            """
            SELECT id FROM extraction_run
            WHERE status = 'accepted' AND snapshot_id = %s AND source_text_sha256 = %s
              AND schema_version = %s AND prompt_version = %s AND requested_model = %s
            ORDER BY id DESC LIMIT 1
            """,
            (snapshot_id, source_text_sha256, schema_version, prompt_version, model),
        ).fetchone()
    return row[0] if row else None


def quarantined_runs(url: str, limit: int = 50) -> list[dict]:
    with (
        psycopg.connect(url, connect_timeout=5) as conn,
        conn.cursor(row_factory=dict_row) as cursor,
    ):
        return cursor.execute(
            """
            SELECT run.id, run.snapshot_id, snapshot.payload->>'title' AS title,
                   run.requested_model, run.finished_at, quarantine.reason, quarantine.errors
            FROM extraction_run AS run
            JOIN extraction_quarantine AS quarantine ON quarantine.run_id = run.id
            JOIN source_snapshot AS snapshot ON snapshot.id = run.snapshot_id
            WHERE NOT EXISTS (
                SELECT 1 FROM extraction_run AS later
                WHERE later.snapshot_id = run.snapshot_id AND later.status = 'accepted'
                  AND later.id > run.id
            )
            ORDER BY run.id DESC LIMIT %s
            """,
            (limit,),
        ).fetchall()


def run_passages(url: str, run_id: int) -> tuple[int, list[dict]] | None:
    """The snapshot and the exact passages an earlier run read, in their original order."""
    with (
        psycopg.connect(url, connect_timeout=5) as conn,
        conn.cursor(row_factory=dict_row) as cursor,
    ):
        run = cursor.execute(
            "SELECT snapshot_id, passage_ids FROM extraction_run WHERE id = %s", (run_id,)
        ).fetchone()
        if run is None:
            return None
        rows = cursor.execute(
            """
            SELECT passage.id, passage.locator, passage.passage AS text, passage.url,
                   passage.quantitative, passage.section
            FROM unnest(%s::bigint[]) WITH ORDINALITY AS wanted(id, position)
            JOIN evidence_passage AS passage ON passage.id = wanted.id
            ORDER BY wanted.position
            """,
            (run["passage_ids"],),
        ).fetchall()
    return run["snapshot_id"], [{k: v for k, v in row.items() if k != "id"} for row in rows]


def save_extraction_run(
    url: str,
    snapshot_id: int,
    passages: list[Passage],
    *,
    status: str,
    schema_version: int,
    prompt_version: str,
    requested_model: str,
    model: str | None,
    source_text_sha256: str,
    attempts: int,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float | None,
    started_at,
    extraction: StudyExtraction | None = None,
    quarantine: tuple[str, str | None, list[str]] | None = None,
) -> int:
    """Store one run in a transaction: its passages, the run, and typed rows or quarantine."""
    with psycopg.connect(url, connect_timeout=5) as conn:
        passage_ids = [_save_passage(conn, snapshot_id, passage) for passage in passages]
        run_id = conn.execute(
            """
            INSERT INTO extraction_run (snapshot_id, status, schema_version, prompt_version,
                                        requested_model, model, source_text_sha256, passage_ids,
                                        attempts, input_tokens, output_tokens, cost_usd,
                                        started_at, result)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                snapshot_id,
                status,
                schema_version,
                prompt_version,
                requested_model,
                model,
                source_text_sha256,
                passage_ids,
                attempts,
                input_tokens,
                output_tokens,
                cost_usd,
                started_at,
                Jsonb(extraction.model_dump(mode="json")) if extraction else None,
            ),
        ).fetchone()[0]
        if extraction is not None:
            by_locator = {p.locator: i for p, i in zip(passages, passage_ids, strict=True)}
            _save_typed_extraction(conn, run_id, extraction, by_locator)
        if quarantine is not None:
            reason, raw_output, errors = quarantine
            conn.execute(
                """
                INSERT INTO extraction_quarantine (run_id, reason, raw_output, errors)
                VALUES (%s, %s, %s, %s)
                """,
                (run_id, reason, raw_output, Jsonb(errors)),
            )
        return run_id


def _save_passage(conn: psycopg.Connection, snapshot_id: int, passage: Passage) -> int:
    digest = hashlib.sha256(passage.text.encode()).hexdigest()
    return conn.execute(
        """
        INSERT INTO evidence_passage (snapshot_id, locator, passage, text_sha256, url, section,
                                      quantitative)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (snapshot_id, locator, text_sha256)
        DO UPDATE SET quantitative = EXCLUDED.quantitative
        RETURNING id
        """,
        (
            snapshot_id,
            passage.locator,
            passage.text,
            digest,
            passage.url,
            passage.section,
            passage.quantitative,
        ),
    ).fetchone()[0]


def _save_typed_extraction(
    conn: psycopg.Connection, run_id: int, extraction: StudyExtraction, passage_ids: dict
) -> None:
    population = extraction.population.model_dump() if extraction.population else {}
    conn.execute(
        """
        INSERT INTO extracted_study (run_id, study_design, evidence_basis, publication_status,
                                     age_group, age_range, sex, mutation, sample_size,
                                     model_strain, limitations, adult_relevance,
                                     examined_sections)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            extraction.study_design,
            extraction.evidence_basis,
            extraction.publication_status,
            extraction.age_group,
            population.get("age_range"),
            population.get("sex"),
            population.get("mutation"),
            population.get("sample_size"),
            population.get("model_strain"),
            extraction.limitations,
            extraction.adult_relevance,
            list(extraction.examined_sections),
        ),
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO extracted_intervention (run_id, ordinal, name, regimen, modality)
            VALUES (%s, %s, %s, %s, %s)
            """,
            [
                (run_id, index, item.name, item.regimen, item.modality)
                for index, item in enumerate(extraction.interventions)
            ],
        )
        cursor.executemany(
            "INSERT INTO extracted_mechanism (run_id, ordinal, description) VALUES (%s, %s, %s)",
            [(run_id, index, item.description) for index, item in enumerate(extraction.mechanisms)],
        )
        cursor.executemany(
            """
            INSERT INTO extracted_finding (run_id, ordinal, endpoint, endpoint_domain, result,
                                           effect_size, significance, uncertainty, table_locator)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    run_id,
                    index,
                    item.endpoint,
                    item.endpoint_domain,
                    item.result,
                    item.effect_size,
                    item.significance,
                    item.uncertainty,
                    item.table_locator,
                )
                for index, item in enumerate(extraction.findings)
            ],
        )
        cursor.executemany(
            """
            INSERT INTO field_evidence (run_id, field_path, passage_id, identifier, url, locator,
                                        quote, basis, verification, char_start, char_end)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    run_id,
                    path,
                    passage_ids.get(item.locator) if item.basis != "structured" else None,
                    item.identifier,
                    str(item.url),
                    item.locator,
                    item.quote,
                    item.basis,
                    item.verification,
                    item.char_start,
                    item.char_end,
                )
                for path, item in extraction.field_evidence.items()
            ],
        )


@dataclass(frozen=True)
class SavedRecord:
    study_id: int
    snapshot_id: int
    new_study: bool  # no stored record shared any of its identifiers
    new_snapshot: bool  # this content was not stored before for this source record


def save_studies(url: str, studies: list[SourceRecord], disease: str) -> list[SavedRecord]:
    """Store records collected for a disease (a profile ID). A study already stored for
    another disease is kept once and linked to both."""
    with psycopg.connect(url, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        return [_save_study(conn, study, disease) for study in studies]


def _save_study(conn: psycopg.Connection, study: SourceRecord, disease: str) -> SavedRecord:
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

    conn.execute(
        "INSERT INTO study_disease (study_id, disease) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (study_id, disease),
    )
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
    if snapshot:
        for passage in abstract_passages(study):
            _save_passage(conn, snapshot[0], passage)
        return SavedRecord(study_id, snapshot[0], not matching_ids, True)
    existing = conn.execute(
        "SELECT id FROM source_snapshot WHERE source = %s AND external_id = %s AND content_hash = %s",
        (study.source, external_id(study), digest),
    ).fetchone()
    return SavedRecord(study_id, existing[0], not matching_ids, False)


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


def save_org_updates(url: str, updates: Iterable[OrgUpdate]) -> list[str]:
    """Store organization pages; a page whose content is unchanged is not stored again.

    Returns one status per page, in order: "new", "changed" or "unchanged".
    """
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
        return []
    statuses = []
    with psycopg.connect(url, connect_timeout=5) as conn:
        for row in rows:
            seen = conn.execute(
                "SELECT 1 FROM org_update WHERE source = %s AND external_id = %s LIMIT 1",
                row[:2],
            ).fetchone()
            stored = conn.execute(
                """
                INSERT INTO org_update (source, external_id, kind, url, title, published_at,
                                        modified_at, categories, text, content_hash)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source, external_id, content_hash) DO NOTHING
                RETURNING id
                """,
                row,
            ).fetchone()
            statuses.append("unchanged" if not stored else "changed" if seen else "new")
    return statuses


def vector_literal(vector: list[float]) -> str:
    """pgvector text input, so no client-side vector adapter is needed."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def passages_without_embedding(
    url: str, model: str, min_characters: int, limit: int
) -> list[tuple[int, str]]:
    with psycopg.connect(url, connect_timeout=5) as conn:
        return conn.execute(
            """
            SELECT passage.id, passage.passage FROM evidence_passage AS passage
            WHERE length(passage.passage) >= %s
              AND NOT EXISTS (
                  SELECT 1 FROM passage_embedding AS embedding
                  WHERE embedding.passage_id = passage.id AND embedding.model = %s
              )
            ORDER BY passage.id LIMIT %s
            """,
            (min_characters, model, limit),
        ).fetchall()


def save_embeddings(
    url: str, model: str, dimensions: int, rows: list[tuple[int, str, list[float]]]
) -> None:
    """Store (passage_id, input_sha256, vector) rows; an existing embedding is kept."""
    with psycopg.connect(url, connect_timeout=5) as conn, conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO passage_embedding (passage_id, model, embedding, dimensions, input_sha256)
            VALUES (%s, %s, %s::vector, %s, %s)
            ON CONFLICT (passage_id, model) DO NOTHING
            """,
            [
                (passage_id, model, vector_literal(vector), dimensions, digest)
                for passage_id, digest, vector in rows
            ],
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
    conn.execute(
        """
        INSERT INTO study_disease (study_id, disease, added_at)
        SELECT %s, disease, added_at FROM study_disease WHERE study_id = %s
        ON CONFLICT (study_id, disease)
        DO UPDATE SET added_at = least(study_disease.added_at, excluded.added_at)
        """,
        (target, duplicate),
    )
    conn.execute("DELETE FROM study_disease WHERE study_id = %s", (duplicate,))
    conn.execute("DELETE FROM study WHERE id = %s", (duplicate,))
