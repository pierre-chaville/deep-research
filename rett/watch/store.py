"""SQL for the weekly watch: run steps, watermarks, trial versions and changes, events.

Watch-specific persistence lives here so `runner.py` holds no SQL (as `kb.py` does for
the read side). Study and organization records are still written by `database.py`.
"""

from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..extraction import evidence_identifier
from ..models import SourceRecord
from .rules import Event
from .trial_diff import TrialChange, content_hash


def _connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, connect_timeout=5, row_factory=dict_row)


def start_run(url: str, week: str) -> None:
    with _connect(url) as conn:
        conn.execute("INSERT INTO watch_run (week) VALUES (%s) ON CONFLICT DO NOTHING", (week,))


def finish_run(url: str, week: str, digest_path: str) -> None:
    with _connect(url) as conn:
        conn.execute(
            "UPDATE watch_run SET finished_at = now(), digest_path = %s WHERE week = %s",
            (digest_path, week),
        )


def done_steps(url: str, week: str) -> dict[str, dict]:
    with _connect(url) as conn:
        rows = conn.execute(
            "SELECT step, result FROM watch_step WHERE week = %s AND status = 'done'", (week,)
        ).fetchall()
    return {row["step"]: row["result"] for row in rows}


def save_step(url: str, week: str, step: str, result: dict | None, error: str | None) -> None:
    with _connect(url) as conn:
        conn.execute(
            """
            INSERT INTO watch_step (week, step, status, result, error)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (week, step) DO UPDATE
            SET status = EXCLUDED.status, result = EXCLUDED.result, error = EXCLUDED.error,
                finished_at = now()
            """,
            (week, step, "failed" if error else "done", Jsonb(result), error),
        )


def runs(url: str, limit: int = 10) -> list[dict]:
    with _connect(url) as conn:
        return conn.execute(
            """
            SELECT run.week, run.started_at, run.finished_at, run.digest_path,
                   count(step.step) FILTER (WHERE step.status = 'done') AS steps_done,
                   array_remove(array_agg(step.step) FILTER (WHERE step.status = 'failed'),
                                NULL) AS steps_failed
            FROM watch_run AS run LEFT JOIN watch_step AS step USING (week)
            GROUP BY run.week ORDER BY run.week DESC LIMIT %s
            """,
            (limit,),
        ).fetchall()


def watermarks(url: str) -> dict[str, datetime]:
    with _connect(url) as conn:
        rows = conn.execute("SELECT source, polled_through FROM watch_watermark").fetchall()
    return {row["source"]: row["polled_through"] for row in rows}


def advance_watermarks(url: str, polled_through: dict[str, datetime]) -> None:
    """Never moves a watermark backwards (a rerun of an older week cannot rewind it)."""
    with _connect(url) as conn:
        for source, moment in polled_through.items():
            conn.execute(
                """
                INSERT INTO watch_watermark (source, polled_through) VALUES (%s, %s)
                ON CONFLICT (source) DO UPDATE
                SET polled_through = GREATEST(watch_watermark.polled_through,
                                              EXCLUDED.polled_through),
                    updated_at = now()
                """,
                (source, moment),
            )


def tracked_trial_ids(url: str) -> list[str]:
    """ClinicalTrials.gov IDs of every trial in the knowledge base."""
    with _connect(url) as conn:
        rows = conn.execute(
            "SELECT identifier FROM study_identifier WHERE scheme = 'nct' ORDER BY identifier"
        ).fetchall()
    return [row["identifier"].upper() for row in rows]


def save_trial_version(url: str, week: str, fields: dict) -> tuple[int, dict | None]:
    """Store one observation. Returns its version ID and the previous version's fields
    (with "version_id") when the tracked fields changed; None when unchanged or first seen."""
    digest = content_hash(fields)
    with _connect(url) as conn:
        latest = conn.execute(
            """
            SELECT id, content_hash, fields FROM trial_version WHERE trial_id = %s
            ORDER BY last_observed_at DESC, id DESC LIMIT 1
            """,
            (fields["trial_id"],),
        ).fetchone()
        if latest and latest["content_hash"] == digest:
            conn.execute(
                "UPDATE trial_version SET last_observed_at = now() WHERE id = %s", (latest["id"],)
            )
            return latest["id"], None
        version = conn.execute(
            """
            INSERT INTO trial_version (trial_id, content_hash, fields, last_update_posted,
                                       observed_week)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (trial_id, content_hash) DO UPDATE SET last_observed_at = now()
            RETURNING id
            """,
            (fields["trial_id"], digest, Jsonb(fields), fields["last_update_posted"], week),
        ).fetchone()["id"]
    return version, (latest["fields"] | {"version_id": latest["id"]}) if latest else None


def first_seen_this_week(url: str, week: str) -> list[dict]:
    """Trials whose first stored version was observed in `week`."""
    with _connect(url) as conn:
        return conn.execute(
            """
            SELECT DISTINCT ON (trial_id) id AS version_id, trial_id, fields FROM trial_version
            WHERE trial_id IN (
                SELECT trial_id FROM trial_version GROUP BY trial_id
                HAVING min(observed_week) = %s
            )
            ORDER BY trial_id, id
            """,
            (week,),
        ).fetchall()


def is_baseline(url: str, week: str) -> bool:
    """True when no trial was observed before `week`: every trial is new to the watch."""
    with _connect(url) as conn:
        earlier = conn.execute(
            "SELECT 1 FROM trial_version WHERE observed_week < %s LIMIT 1", (week,)
        ).fetchone()
    return earlier is None


def save_trial_changes(
    url: str, week: str, trial_id: str, from_version: int, to_version: int, changes
) -> None:
    with _connect(url) as conn:
        for change in changes:
            conn.execute(
                """
                INSERT INTO trial_change (trial_id, from_version, to_version, change_type, field,
                                          locator, old_value, new_value, detail, detected_week)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (
                    trial_id,
                    from_version,
                    to_version,
                    change.change_type,
                    change.field,
                    change.locator,
                    Jsonb(change.old),
                    Jsonb(change.new),
                    Jsonb(change.detail),
                    week,
                ),
            )


def week_trial_changes(url: str, week: str) -> list[dict]:
    """Changes detected in `week`, with the new version's title, phases and interventions."""
    with _connect(url) as conn:
        rows = conn.execute(
            """
            SELECT change.*, version.fields AS fields FROM trial_change AS change
            JOIN trial_version AS version ON version.id = change.to_version
            WHERE change.detected_week = %s ORDER BY change.trial_id, change.id
            """,
            (week,),
        ).fetchall()
    return [
        {
            "change_id": row["id"],
            "trial_id": row["trial_id"],
            "from_version": row["from_version"],
            "to_version": row["to_version"],
            "title": row["fields"]["title"],
            "phases": row["fields"]["phases"],
            "interventions": [item["name"] for item in row["fields"]["interventions"]],
            "change": TrialChange(
                change_type=row["change_type"],
                field=row["field"],
                locator=row["locator"],
                old=row["old_value"],
                new=row["new_value"],
                detail=row["detail"],
            ).model_dump(mode="json"),
        }
        for row in rows
    ]


def known_interventions(url: str, exclude_trial: str) -> set[str]:
    """Lowercased intervention names in other trials and in accepted extractions."""
    with _connect(url) as conn:
        trial_rows = conn.execute(
            """
            SELECT DISTINCT lower(item->>'name') AS name
            FROM trial_version, jsonb_array_elements(fields->'interventions') AS item
            WHERE trial_id <> %s AND item->>'name' IS NOT NULL
            """,
            (exclude_trial,),
        ).fetchall()
        extracted = conn.execute(
            """
            SELECT DISTINCT lower(intervention.name) AS name
            FROM extracted_intervention AS intervention
            JOIN current_extraction AS run ON run.id = intervention.run_id
            """
        ).fetchall()
    return {" ".join(row["name"].split()) for row in [*trial_rows, *extracted]}


def findings(url: str, run_ids: list[int] | None = None) -> list[dict]:
    """Findings of current accepted extractions (or of the given runs), one row each, with
    the record identifier, evidence basis, intervention names and modalities."""
    with _connect(url) as conn:
        rows = conn.execute(
            """
            SELECT run.id AS run_id, snapshot.payload, study.evidence_basis,
                   finding.ordinal, finding.endpoint, finding.endpoint_domain, finding.result,
                   finding.significance,
                   coalesce((SELECT array_agg(name ORDER BY ordinal) FROM extracted_intervention
                             WHERE run_id = run.id), '{}') AS interventions,
                   coalesce((SELECT array_agg(DISTINCT modality) FROM extracted_intervention
                             WHERE run_id = run.id AND modality IS NOT NULL), '{}') AS modalities
            FROM extraction_run AS run
            JOIN source_snapshot AS snapshot ON snapshot.id = run.snapshot_id
            JOIN extracted_study AS study ON study.run_id = run.id
            LEFT JOIN extracted_finding AS finding ON finding.run_id = run.id
            WHERE run.status = 'accepted'
              AND (%(runs)s::bigint[] IS NULL OR run.id = ANY(%(runs)s::bigint[]))
              AND (%(runs)s::bigint[] IS NOT NULL
                   OR run.id IN (SELECT id FROM current_extraction))
            ORDER BY run.id, finding.ordinal
            """,
            {"runs": run_ids},
        ).fetchall()
    result = []
    for row in rows:
        record = SourceRecord.from_payload(row.pop("payload"))
        result.append(row | {"identifier": evidence_identifier(record), "title": record.title})
    return result


def save_events(url: str, week: str, events: list[Event]) -> list[dict]:
    """Insert new events (a rerun keeps existing ones and their status); return the week's."""
    with _connect(url) as conn:
        for event in events:
            conn.execute(
                """
                INSERT INTO materiality_event (week, rule_id, subject, question, facts, status)
                VALUES (%s, %s, %s, %s, %s, 'pending')
                ON CONFLICT (week, rule_id, subject) DO NOTHING
                """,
                (week, event.rule_id, event.subject, event.question, Jsonb(event.facts)),
            )
        return conn.execute(
            "SELECT * FROM materiality_event WHERE week = %s ORDER BY id", (week,)
        ).fetchall()


def update_event(
    url: str,
    event_id: int,
    status: str,
    run_id: str | None = None,
    stop_reason: str | None = None,
    cost_usd: float | None = None,
    report_path: str | None = None,
) -> None:
    with _connect(url) as conn:
        conn.execute(
            """
            UPDATE materiality_event SET status = %s, escalation_run_id = %s,
                   escalation_stop_reason = %s, escalation_cost_usd = %s,
                   escalation_report_path = %s
            WHERE id = %s
            """,
            (status, run_id, stop_reason, cost_usd, report_path, event_id),
        )
