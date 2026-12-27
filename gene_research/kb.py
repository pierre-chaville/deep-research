"""Knowledge-base read side: hybrid passage search and comparison matrices.

Everything here reads the current accepted extraction of each study (`current_extraction`).
Counts and results cover what has been ingested and extracted, nothing more: an empty cell
or an empty result is not evidence that no study exists. `disease` limits a read to the
studies collected for that disease (`study_disease`); None covers every disease.
"""

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from .database import vector_literal

RRF_K = 60  # reciprocal rank fusion constant
CANDIDATES = 200  # passages taken from each ranking before fusion

# Comparison dimensions: fixed SQL fragments yielding (run_id, value). Never user text.
DIMENSIONS = {
    "modality": "SELECT run_id, modality AS value FROM extracted_intervention",
    "endpoint_domain": "SELECT run_id, endpoint_domain AS value FROM extracted_finding",
    "study_design": "SELECT run_id, study_design AS value FROM extracted_study",
    "evidence_basis": "SELECT run_id, evidence_basis AS value FROM extracted_study",
    "publication_status": "SELECT run_id, publication_status AS value FROM extracted_study",
    "age_group": "SELECT run_id, age_group AS value FROM extracted_study",
}
FILTER_NAMES = tuple(DIMENSIONS)
UNCLASSIFIED = "(not classified)"


@dataclass(frozen=True)
class Hit:
    study_id: int
    score: float
    title: str | None
    url: str | None
    identifiers: dict[str, str]
    labels: dict[str, str | None]  # evidence class labels; empty when never extracted
    locator: str
    snippet: str
    matched_by: tuple[str, ...]  # "text", "semantic"


@dataclass
class Matrix:
    rows: str
    cols: str
    # (row value, col value) -> evidence basis -> study IDs
    cells: dict[tuple[str, str], dict[str, list[int]]] = field(default_factory=dict)
    studies: int = 0


def filtered_studies(
    conn: psycopg.Connection, filters: dict[str, str], disease: str | None = None
) -> list[int] | None:
    """Study IDs collected for the disease whose current extraction matches every filter;
    None when neither is set."""
    active = {name: value for name, value in filters.items() if value}
    if not active:
        if disease is None:
            return None
        rows = conn.execute("SELECT study_id FROM study_disease WHERE disease = %s", (disease,))
        return [row[0] for row in rows]
    conditions = [
        sql.SQL("EXISTS (SELECT 1 FROM ({}) AS d WHERE d.run_id = run.id AND d.value = {})").format(
            sql.SQL(DIMENSIONS[name]), sql.Literal(value)
        )
        for name, value in active.items()
    ]
    if disease is not None:
        conditions.append(
            sql.SQL(
                "run.study_id IN (SELECT study_id FROM study_disease WHERE disease = {})"
            ).format(sql.Literal(disease))
        )
    query = sql.SQL("SELECT run.study_id FROM current_extraction AS run WHERE {}").format(
        sql.SQL(" AND ").join(conditions)
    )
    return [row[0] for row in conn.execute(query)]


def rrf(rankings: dict[str, list[int]]) -> list[tuple[int, float, tuple[str, ...]]]:
    """Fuse ranked study lists; each study counts once per ranking, at its best rank."""
    scores: dict[int, float] = defaultdict(float)
    sources: dict[int, list[str]] = defaultdict(list)
    for name, ranking in rankings.items():
        seen = []
        for study_id in ranking:
            if study_id not in seen:
                seen.append(study_id)
        for rank, study_id in enumerate(seen, start=1):
            scores[study_id] += 1 / (RRF_K + rank)
            sources[study_id].append(name)
    ordered = sorted(scores, key=lambda study_id: (-scores[study_id], study_id))
    return [(study_id, scores[study_id], tuple(sources[study_id])) for study_id in ordered]


def query(
    url: str,
    text: str | None = None,
    query_vector: list[float] | None = None,
    embedding_model: str | None = None,
    filters: dict[str, str] | None = None,
    limit: int = 20,
    disease: str | None = None,
) -> list[Hit]:
    with psycopg.connect(url, connect_timeout=5) as conn:
        allowed = filtered_studies(conn, filters or {}, disease)
        if allowed == []:
            return []
        rankings, best = {}, {}
        if text:
            rows = conn.execute(
                """
                SELECT snapshot.study_id, passage.locator, passage.passage
                FROM evidence_passage AS passage
                JOIN source_snapshot AS snapshot ON snapshot.id = passage.snapshot_id,
                     websearch_to_tsquery('english', %(text)s) AS terms
                WHERE passage.search_terms @@ terms
                  AND (%(all)s OR snapshot.study_id = ANY(%(allowed)s::bigint[]))
                ORDER BY ts_rank_cd(passage.search_terms, terms) DESC, passage.id
                LIMIT %(n)s
                """,
                {"text": text, "all": allowed is None, "allowed": allowed or [], "n": CANDIDATES},
            ).fetchall()
            rankings["text"] = [row[0] for row in rows]
            for study_id, locator, passage in rows:
                best.setdefault(study_id, (locator, passage))
        if query_vector is not None:
            # Approximate index scans return at most ef_search rows; widen it for filtering.
            conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(CANDIDATES),))
            conn.execute("SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true)")
            rows = conn.execute(
                """
                SELECT snapshot.study_id, passage.locator, passage.passage
                FROM passage_embedding AS embedding
                JOIN evidence_passage AS passage ON passage.id = embedding.passage_id
                JOIN source_snapshot AS snapshot ON snapshot.id = passage.snapshot_id
                WHERE embedding.model = %(model)s
                  AND (%(all)s OR snapshot.study_id = ANY(%(allowed)s::bigint[]))
                ORDER BY embedding.embedding::vector(1536) <=> %(vector)s::vector(1536)
                LIMIT %(n)s
                """,
                {
                    "model": embedding_model,
                    "vector": vector_literal(query_vector),
                    "all": allowed is None,
                    "allowed": allowed or [],
                    "n": CANDIDATES,
                },
            ).fetchall()
            rankings["semantic"] = [row[0] for row in rows]
            for study_id, locator, passage in rows:
                best.setdefault(study_id, (locator, passage))
        if not rankings:
            # Filters only: list the matching studies, newest first.
            fused = [(study_id, 0.0, ()) for study_id in sorted(allowed or [], reverse=True)]
        else:
            fused = rrf(rankings)
        fused = fused[:limit]
        details = study_details(conn, [study_id for study_id, _, _ in fused])
    hits = []
    for study_id, score, matched_by in fused:
        title, record_url, identifiers, labels = details[study_id]
        locator, passage = best.get(study_id, ("", ""))
        hits.append(
            Hit(
                study_id,
                score,
                title,
                record_url,
                identifiers,
                labels,
                locator,
                snippet(passage),
                matched_by,
            )
        )
    return hits


def study_details(conn: psycopg.Connection, study_ids: list[int]) -> dict:
    rows = conn.execute(
        """
        SELECT study.id, study.metadata, extracted.study_design, extracted.evidence_basis,
               extracted.publication_status, extracted.age_group, run.id IS NOT NULL
        FROM study
        LEFT JOIN current_extraction AS run ON run.study_id = study.id
        LEFT JOIN extracted_study AS extracted ON extracted.run_id = run.id
        WHERE study.id = ANY(%s)
        """,
        (study_ids,),
    ).fetchall()
    details = {}
    for study_id, metadata, design, basis, status, age, extracted in rows:
        identifiers = {
            key: metadata[key] for key in ("pmid", "doi", "trial_id") if metadata.get(key)
        }
        labels = (
            {
                "study_design": design,
                "evidence_basis": basis,
                "publication_status": status,
                "age_group": age,
            }
            if extracted
            else {}
        )
        details[study_id] = (metadata.get("title"), metadata.get("url"), identifiers, labels)
    return details


def snippet(text: str, length: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else text[: length - 3] + "..."


def compare(
    url: str,
    rows: str,
    cols: str,
    filters: dict[str, str] | None = None,
    disease: str | None = None,
) -> Matrix:
    if rows == cols or rows not in DIMENSIONS or cols not in DIMENSIONS:
        raise ValueError(f"Choose two different dimensions from: {', '.join(DIMENSIONS)}")
    with psycopg.connect(url, connect_timeout=5) as conn:
        allowed = filtered_studies(conn, filters or {}, disease)
        result = conn.execute(
            sql.SQL(
                """
                SELECT row_value.value, col_value.value, extracted.evidence_basis,
                       array_agg(DISTINCT run.study_id ORDER BY run.study_id)
                FROM current_extraction AS run
                JOIN extracted_study AS extracted ON extracted.run_id = run.id
                JOIN ({rows}) AS row_value ON row_value.run_id = run.id
                JOIN ({cols}) AS col_value ON col_value.run_id = run.id
                WHERE %(all)s OR run.study_id = ANY(%(allowed)s::bigint[])
                GROUP BY 1, 2, 3
                """
            ).format(rows=sql.SQL(DIMENSIONS[rows]), cols=sql.SQL(DIMENSIONS[cols])),
            {"all": allowed is None, "allowed": allowed or []},
        ).fetchall()
    matrix = Matrix(rows, cols)
    studies = set()
    for row_value, col_value, basis, study_ids in result:
        cell = matrix.cells.setdefault((row_value or UNCLASSIFIED, col_value or UNCLASSIFIED), {})
        cell.setdefault(basis or UNCLASSIFIED, []).extend(study_ids)
        studies.update(study_ids)
    matrix.studies = len(studies)
    return matrix


def axis_values(matrix: Matrix) -> tuple[list[str], list[str]]:
    """Row and column values in display order, "(not classified)" last."""
    return (
        sorted({row for row, _ in matrix.cells}, key=_order),
        sorted({col for _, col in matrix.cells}, key=_order),
    )


def render_markdown(matrix: Matrix) -> str:
    row_values = sorted({row for row, _ in matrix.cells}, key=_order)
    col_values = sorted({col for _, col in matrix.cells}, key=_order)
    lines = [
        f"| {matrix.rows} \\ {matrix.cols} | " + " | ".join(col_values) + " |",
        "| --- |" + " --- |" * len(col_values),
    ]
    for row in row_values:
        cells = []
        for col in col_values:
            by_basis = matrix.cells.get((row, col), {})
            cells.append(
                ", ".join(
                    f"{len(ids)} {basis}"
                    for basis, ids in sorted(by_basis.items(), key=_order_item)
                )
            )
        lines.append(f"| {row} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append(
        f"Studies with an accepted extraction: {matrix.studies}. Cells count studies by "
        "evidence basis; a study can appear in several cells. An empty cell means nothing was "
        "extracted there, not that no study exists."
    )
    return "\n".join(lines)


def render_csv(matrix: Matrix) -> str:
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([matrix.rows, matrix.cols, "evidence_basis", "studies", "study_ids"])
    for (row, col), by_basis in sorted(matrix.cells.items()):
        for basis, ids in sorted(by_basis.items()):
            writer.writerow([row, col, basis, len(ids), " ".join(map(str, sorted(ids)))])
    return output.getvalue()


def _order(value: str):
    return (value == UNCLASSIFIED, value)


def _order_item(item):
    return _order(item[0])


PASSAGE_LIMIT = 100  # passages returned on a study page; the total is reported


# Every count on the stats page joins or tests this set of study IDs.
SCOPE = """
WITH scope AS (
    SELECT id FROM study
    WHERE %(disease)s::text IS NULL
       OR id IN (SELECT study_id FROM study_disease WHERE disease = %(disease)s)
), extraction AS (
    SELECT * FROM current_extraction WHERE study_id IN (SELECT id FROM scope)
), snapshot AS (
    SELECT * FROM source_snapshot WHERE study_id IN (SELECT id FROM scope)
), passage AS (
    SELECT id FROM evidence_passage WHERE snapshot_id IN (SELECT id FROM snapshot)
)
"""


def stats(url: str, embedding_model: str, disease: str | None = None) -> dict:
    """What the knowledge base holds. Every count covers stored records only."""
    params = {"disease": disease, "model": embedding_model}
    with psycopg.connect(url, connect_timeout=5, row_factory=dict_row) as conn:
        totals = conn.execute(
            SCOPE
            + """
            SELECT (SELECT count(*) FROM scope) AS studies,
                   (SELECT count(*) FROM snapshot) AS snapshots,
                   (SELECT count(*) FROM extraction) AS extracted,
                   (SELECT count(DISTINCT snapshot.study_id) FROM extraction_run AS run
                    JOIN snapshot ON snapshot.id = run.snapshot_id
                    WHERE run.status = 'quarantined'
                      AND snapshot.study_id NOT IN (SELECT study_id FROM extraction))
                       AS quarantined_only,
                   (SELECT count(*) FROM passage) AS passages,
                   (SELECT count(*) FROM passage_embedding
                    WHERE model = %(model)s AND passage_id IN (SELECT id FROM passage))
                       AS embedded,
                   (SELECT max(observed_at) FROM snapshot) AS last_stored
            """,
            params,
        ).fetchone()
        by_disease = conn.execute(
            """
            SELECT disease, count(*) AS studies FROM study_disease
            GROUP BY disease ORDER BY disease
            """
        ).fetchall()
        by_source = conn.execute(
            SCOPE
            + """
            SELECT source, count(DISTINCT study_id) AS studies FROM snapshot
            GROUP BY source ORDER BY studies DESC, source
            """,
            params,
        ).fetchall()
        by_label = {}
        for name in ("publication_status", "evidence_basis", "study_design", "age_group"):
            rows = conn.execute(
                sql.SQL(
                    SCOPE
                    + """
                    SELECT extracted.{column} AS value, count(*) AS studies
                    FROM extraction AS run
                    JOIN extracted_study AS extracted ON extracted.run_id = run.id
                    GROUP BY 1 ORDER BY studies DESC
                    """
                ).format(column=sql.Identifier(name)),
                params,
            ).fetchall()
            by_label[name] = {row["value"] or UNCLASSIFIED: row["studies"] for row in rows}
    return totals | {
        "not_extracted": totals["studies"] - totals["extracted"] - totals["quarantined_only"],
        "disease": disease,
        "by_disease": by_disease,  # every disease; a study can count under several
        "by_source": by_source,
        "by_label": by_label,
        "embedding_model": embedding_model,
    }


def study_page(url: str, study_id: int, embedding_model: str) -> dict | None:
    """One study across its sources: identifiers, snapshots, extraction runs and passages."""
    with psycopg.connect(url, connect_timeout=5, row_factory=dict_row) as conn:
        study = conn.execute("SELECT id, metadata FROM study WHERE id = %s", (study_id,)).fetchone()
        if study is None:
            return None
        identifiers = conn.execute(
            """
            SELECT scheme, identifier FROM study_identifier WHERE study_id = %s
            ORDER BY scheme, identifier
            """,
            (study_id,),
        ).fetchall()
        collected = conn.execute(
            "SELECT disease FROM study_disease WHERE study_id = %s ORDER BY disease", (study_id,)
        ).fetchall()
        snapshots = conn.execute(
            """
            SELECT id, source, external_id, url, observed_at, payload->>'title' AS title,
                   payload->>'registry_type' AS registry_type
            FROM source_snapshot WHERE study_id = %s ORDER BY observed_at, id
            """,
            (study_id,),
        ).fetchall()
        runs = conn.execute(
            """
            SELECT run.id, run.snapshot_id, run.status, run.model, run.requested_model,
                   run.prompt_version, run.schema_version, run.finished_at, run.cost_usd,
                   quarantine.reason AS quarantine_reason,
                   run.id = (SELECT id FROM current_extraction WHERE study_id = %(id)s)
                       AS current
            FROM extraction_run AS run
            JOIN source_snapshot AS snapshot ON snapshot.id = run.snapshot_id
            LEFT JOIN extraction_quarantine AS quarantine ON quarantine.run_id = run.id
            WHERE snapshot.study_id = %(id)s ORDER BY run.finished_at DESC, run.id DESC
            """,
            {"id": study_id},
        ).fetchall()
        passage_total = conn.execute(
            """
            SELECT count(*) AS n FROM evidence_passage AS passage
            JOIN source_snapshot AS snapshot ON snapshot.id = passage.snapshot_id
            WHERE snapshot.study_id = %s
            """,
            (study_id,),
        ).fetchone()["n"]
        passages = conn.execute(
            """
            SELECT passage.id, passage.snapshot_id, passage.locator, passage.section,
                   passage.url, passage.passage AS text, passage.quantitative,
                   EXISTS (SELECT 1 FROM passage_embedding AS embedding
                           WHERE embedding.passage_id = passage.id AND embedding.model = %s)
                       AS embedded
            FROM evidence_passage AS passage
            JOIN source_snapshot AS snapshot ON snapshot.id = passage.snapshot_id
            WHERE snapshot.study_id = %s ORDER BY passage.snapshot_id, passage.id LIMIT %s
            """,
            (embedding_model, study_id, PASSAGE_LIMIT),
        ).fetchall()
    for run in runs:
        run["cost_usd"] = float(run["cost_usd"]) if run["cost_usd"] is not None else None
    metadata = study["metadata"]
    return {
        "study_id": study_id,
        "title": metadata.get("title"),
        "url": metadata.get("url"),
        "record": metadata,
        "diseases": [row["disease"] for row in collected],
        "identifiers": identifiers,
        "snapshots": snapshots,
        "extraction_runs": runs,
        "passages": passages,
        "passage_total": passage_total,
    }


def study_titles(url: str, study_ids: list[int]) -> dict[int, dict]:
    """Title, URL and identifiers of each study, for listing the studies of a matrix cell."""
    if not study_ids:
        return {}
    with psycopg.connect(url, connect_timeout=5) as conn:
        details = study_details(conn, study_ids)
    return {
        study_id: {"title": title, "url": record_url, "identifiers": identifiers, "labels": labels}
        for study_id, (title, record_url, identifiers, labels) in details.items()
    }
