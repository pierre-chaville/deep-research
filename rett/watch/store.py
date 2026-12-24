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


def records_cutoff(url: str, week: str) -> datetime | None:
    """When an earlier week last finished saving records (its poll or trials step).

    A record first stored after this moment is new to the watch, whoever stored it: a dry
    run records no step, so what it saved still counts as new for the next real run.
    None when no earlier week saved records: everything retrieved is new.
    """
    with _connect(url) as conn:
        row = conn.execute(
            """
            SELECT max(finished_at) AS cutoff FROM watch_step
            WHERE week < %s AND status = 'done' AND step IN ('poll', 'trials')
            """,
            (week,),
        ).fetchone()
    return row["cutoff"]


def study_first_observed(url: str, study_ids: list[int]) -> dict[int, datetime]:
    """When each study's first snapshot was stored."""
    with _connect(url) as conn:
        rows = conn.execute(
            """
            SELECT study_id, min(observed_at) AS first FROM source_snapshot
            WHERE study_id = ANY(%s) GROUP BY study_id
            """,
            (study_ids,),
        ).fetchall()
    return {row["study_id"]: row["first"] for row in rows}


def snapshot_observed(url: str, snapshot_ids: list[int]) -> dict[int, datetime]:
    """When each snapshot (one distinct content of a source record) was first stored."""
    with _connect(url) as conn:
        rows = conn.execute(
            "SELECT id, observed_at FROM source_snapshot WHERE id = ANY(%s)", (snapshot_ids,)
        ).fetchall()
    return {row["id"]: row["observed_at"] for row in rows}


def org_observed(
    url: str, keys: list[tuple[str, str]]
) -> dict[tuple[str, str], tuple[datetime, datetime]]:
    """(first, latest) storage time of the versions of each (source, external_id) page."""
    if not keys:
        return {}
    sources, external_ids = (list(column) for column in zip(*keys, strict=True))
    with _connect(url) as conn:
        rows = conn.execute(
            """
            SELECT source, external_id, min(observed_at) AS first, max(observed_at) AS latest
            FROM org_update
            WHERE (source, external_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))
            GROUP BY source, external_id
            """,
            (sources, external_ids),
        ).fetchall()
    return {(row["source"], row["external_id"]): (row["first"], row["latest"]) for row in rows}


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


def trial_history(url: str, trial_id: str) -> dict:
    """Every stored version of one trial, oldest first, and the typed changes between them."""
    with _connect(url) as conn:
        versions = conn.execute(
            """
            SELECT id, fields, last_update_posted, observed_at, observed_week, last_observed_at
            FROM trial_version WHERE trial_id = %s ORDER BY observed_at, id
            """,
            (trial_id,),
        ).fetchall()
        changes = conn.execute(
            """
            SELECT id, from_version, to_version, change_type, field, locator, old_value,
                   new_value, detail, detected_week
            FROM trial_change WHERE trial_id = %s ORDER BY id
            """,
            (trial_id,),
        ).fetchall()
    return {
        "versions": versions,
        "changes": [
            row
            | {
                "summary": TrialChange(
                    change_type=row["change_type"],
                    field=row["field"],
                    locator=row["locator"],
                    old=row["old_value"],
                    new=row["new_value"],
                    detail=row["detail"],
                ).summary()
            }
            for row in changes
        ],
    }


def weeks_listing_study(url: str, study_id: int) -> list[dict]:
    """Watch weeks whose poll or trials step listed the study as new or updated."""
    with _connect(url) as conn:
        return conn.execute(
            """
            SELECT week, array_agg(step ORDER BY step) AS steps FROM watch_step
            WHERE status = 'done' AND step IN ('poll', 'trials')
              AND jsonb_path_exists(result, '$.**.study_id ? (@ == $id)',
                                    jsonb_build_object('id', %s::bigint))
            GROUP BY week ORDER BY week DESC
            """,
            (study_id,),
        ).fetchall()


def week_runs(url: str, week: str | None = None, limit: int = 52) -> list[dict]:
    """Recorded weeks, newest first (or the one `week`), each with all its steps."""
    with _connect(url) as conn:
        weeks = conn.execute(
            """
            SELECT week, started_at, finished_at, digest_path FROM watch_run
            WHERE %(week)s::text IS NULL OR week = %(week)s
            ORDER BY week DESC LIMIT %(limit)s
            """,
            {"week": week, "limit": limit},
        ).fetchall()
        steps = conn.execute(
            """
            SELECT week, step, status, finished_at, result, error FROM watch_step
            WHERE week = ANY(%s) ORDER BY finished_at
            """,
            ([row["week"] for row in weeks],),
        ).fetchall()
    by_week = {row["week"]: row | {"steps": {}} for row in weeks}
    for step in steps:
        by_week[step.pop("week")]["steps"][step["step"]] = step
    return list(by_week.values())


def change_counts(url: str) -> dict[str, dict]:
    """Per detection week: typed trial changes and the trials they concern."""
    with _connect(url) as conn:
        rows = conn.execute(
            """
            SELECT detected_week, count(*) AS changes, count(DISTINCT trial_id) AS trials
            FROM trial_change GROUP BY detected_week
            """
        ).fetchall()
    return {
        row["detected_week"]: {"changes": row["changes"], "trials": row["trials"]} for row in rows
    }


def events(url: str, status: str | None = None, limit: int = 200) -> list[dict]:
    """Stored materiality events, newest week first, optionally with one status."""
    with _connect(url) as conn:
        return conn.execute(
            """
            SELECT * FROM materiality_event
            WHERE %(status)s::text IS NULL OR status = %(status)s
            ORDER BY week DESC, id LIMIT %(limit)s
            """,
            {"status": status, "limit": limit},
        ).fetchall()


def study_ids_for(url: str, identifiers: list[str]) -> dict[str, int]:
    """Knowledge-base study of each record identifier (NCT…, EU-CT:…, PMID:…, DOI:…)."""
    schemes = {"PMID:": "pmid", "DOI:": "doi", "EU-CT:": "euct"}
    keys = {}
    for identifier in identifiers:
        prefix = next((p for p in schemes if identifier.upper().startswith(p)), None)
        if prefix:
            keys[identifier] = (schemes[prefix], identifier[len(prefix) :].lower())
        elif identifier.upper().startswith("NCT"):
            keys[identifier] = ("nct", identifier.lower())
    if not keys:
        return {}
    pairs = list(keys.values())
    with _connect(url) as conn:
        rows = conn.execute(
            """
            SELECT scheme, identifier, min(study_id) AS study_id FROM study_identifier
            WHERE (scheme, identifier) IN (SELECT * FROM unnest(%s::text[], %s::text[]))
            GROUP BY scheme, identifier
            """,
            ([scheme for scheme, _ in pairs], [value for _, value in pairs]),
        ).fetchall()
    found = {(row["scheme"], row["identifier"]): row["study_id"] for row in rows}
    return {identifier: found[key] for identifier, key in keys.items() if key in found}


def extraction_cost_since(url: str, since: datetime) -> float:
    """Extraction spend of watch weeks whose extract step finished since `since`."""
    with _connect(url) as conn:
        row = conn.execute(
            """
            SELECT coalesce(sum((result->>'cost_usd')::double precision), 0) AS cost
            FROM watch_step WHERE step = 'extract' AND status = 'done' AND finished_at >= %s
            """,
            (since,),
        ).fetchone()
    return row["cost"]
