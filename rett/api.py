from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any, Literal, get_args
from xml.etree import ElementTree

import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query
from fastapi.responses import PlainTextResponse
from pydantic import Field, HttpUrl, ValidationError

from . import evaluation, kb
from .agents import browse
from .archive import configured_archive
from .database import (
    database_url,
    latest_extraction,
    save_raw_responses,
    save_studies,
    setting,
    study_identifiers,
    urls_with_extractions,
)
from .http import HttpGateway
from .llm import DEFAULT_EMBEDDING_MODEL, LLMError, OpenRouter
from .models import (
    AgeGroup,
    EndpointDomain,
    EvidenceBasis,
    Modality,
    PublicationStatus,
    Record,
    SourceRecord,
    StudyDesign,
    StudyExtraction,
)
from .sources import Sources
from .watch import browse as watch_browse
from .watch import store as watch_store

app = FastAPI(title="Rett Research Assistant")
RunId = Annotated[str, Path(pattern=r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")]
Week = Annotated[str, Path(pattern=r"^\d{4}-W\d{2}$")]
EventStatus = Literal[
    "pending", "escalated", "escalation_failed", "skipped_budget", "skipped_disabled"
]


class SearchResponse(Record):
    studies: list[SourceRecord]
    unavailable_sources: list[str]
    extraction_urls: list[str] = Field(default_factory=list)
    extraction_availability_error: str | None = None


class ExtractionResponse(Record):
    id: int
    snapshot_id: int
    model: str
    prompt_version: str
    schema_version: int
    extracted_at: datetime
    record: SourceRecord = Field(description="The snapshot as retrieved from its source.")
    extraction: StudyExtraction = Field(description="What Module B extracted from it.")


@app.get("/api/literature/extraction", response_model=ExtractionResponse | None)
def get_extraction(study_url: Annotated[HttpUrl, Query()]) -> ExtractionResponse | None:
    if not (url := database_url()):
        return None
    try:
        row = latest_extraction(url, str(study_url))
        if row is None:
            return None
        return ExtractionResponse.model_validate(
            row | {"record": SourceRecord.from_payload(row["record"])}
        )
    except (psycopg.Error, KeyError, ValueError):  # ValidationError is a ValueError
        raise HTTPException(
            503, "Could not load the saved extraction. Check database setup."
        ) from None


@app.get("/api/literature", response_model=SearchResponse)
def search(
    q: str = Query(min_length=2, max_length=400),
    source: str = Query(pattern=r"^(all|pubmed|europe-pmc|trials)$", default="all"),
):
    try:
        archive = configured_archive()
    except ValueError as error:
        raise HTTPException(500, str(error)) from None
    with httpx.Client(timeout=12) as client:
        sources = Sources(client, archive, ncbi_api_key=setting("NCBI_API_KEY"))
        connectors = {
            "pubmed": ("PubMed", sources.pubmed),
            "europe-pmc": ("Europe PMC", sources.europe_pmc),
            "trials": ("ClinicalTrials.gov", sources.trials),
        }
        studies, unavailable = [], []
        discovered = []
        seen = set()
        for key, (name, connector) in connectors.items():
            if source not in {"all", key}:
                continue
            try:
                records = connector(q)
            except (httpx.HTTPError, ElementTree.ParseError, ValidationError, KeyError, ValueError):
                unavailable.append(name)
                continue
            discovered.extend(records)
            for record in records:
                identifiers = study_identifiers(record)
                duplicate = bool(seen & identifiers)
                seen.update(identifiers)
                if not duplicate:
                    studies.append(record)
        if len(unavailable) == (len(connectors) if source == "all" else 1):
            raise HTTPException(502, f"Could not search {', '.join(unavailable)}. Try again.")
    result = SearchResponse(studies=studies, unavailable_sources=unavailable)
    if discovered and (url := database_url()):
        try:
            save_studies(url, discovered)
            save_raw_responses(url, sources.gateway.archived)
        except psycopg.Error:
            raise HTTPException(
                503, "Could not save search results. Check the database setup."
            ) from None
        try:
            result.extraction_urls = urls_with_extractions(
                url, [str(study.url) for study in studies]
            )
        except psycopg.errors.UndefinedTable:
            result.extraction_availability_error = (
                "Saved extractions are unavailable. Run the database migrations."
            )
        except psycopg.Error:
            result.extraction_availability_error = (
                "Could not check for saved extractions. Try the search again."
            )
    return result


class ReportResponse(Record):
    markdown: str | None = Field(description="None until the run has written its report.")


class GraphResponse(Record):
    nodes: list[dict]
    edges: list[list[str]] = Field(description="[citing, cited, provider] triples.")


def _read_run(read, run_id: str):
    try:
        return read(run_id)
    except FileNotFoundError:
        raise HTTPException(404, f"No research run {run_id}.") from None
    except browse.READ_ERRORS:
        raise HTTPException(
            500, f"Could not read the files of run {run_id}. They may be malformed."
        ) from None


@app.get("/api/runs", response_model=list[browse.RunSummary])
def list_runs() -> list[browse.RunSummary]:
    try:
        return browse.list_runs()
    except browse.READ_ERRORS:
        raise HTTPException(500, "Could not read the research runs directory.") from None


@app.get("/api/runs/{run_id}", response_model=browse.RunDetail)
def get_run(run_id: RunId) -> browse.RunDetail:
    return _read_run(browse.run_detail, run_id)


@app.get("/api/runs/{run_id}/report", response_model=ReportResponse)
def get_run_report(run_id: RunId) -> ReportResponse:
    return ReportResponse(markdown=_read_run(browse.run_report, run_id))


@app.get("/api/runs/{run_id}/graph", response_model=GraphResponse)
def get_run_graph(run_id: RunId) -> GraphResponse:
    return GraphResponse.model_validate(_read_run(browse.run_graph, run_id))


# Knowledge base (Module B read side). Counts and results cover stored records only.
KB_VOCABULARIES = {
    "modality": Modality,
    "endpoint_domain": EndpointDomain,
    "study_design": StudyDesign,
    "evidence_basis": EvidenceBasis,
    "publication_status": PublicationStatus,
    "age_group": AgeGroup,
}
Dimension = Literal[
    "modality",
    "endpoint_domain",
    "study_design",
    "evidence_basis",
    "publication_status",
    "age_group",
]


class KbHit(Record):
    study_id: int
    score: float
    title: str | None
    url: str | None
    identifiers: dict[str, str]
    labels: dict[str, str | None] = Field(description="Empty when the study was never extracted.")
    locator: str
    snippet: str = Field(description="Excerpt of the best-matching stored passage.")
    matched_by: list[str] = Field(description='"text" and/or "semantic".')


class KbSearchResponse(Record):
    hits: list[KbHit]
    searched: dict[str, str] = Field(description="The text and filters that were applied.")
    semantic: Literal["used", "off", "unavailable"]
    semantic_note: str | None = None


class MatrixCell(Record):
    row: str
    col: str
    by_basis: dict[str, list[int]] = Field(description="Evidence basis -> study IDs.")


class KbMatrixResponse(Record):
    rows: str
    cols: str
    row_values: list[str]
    col_values: list[str]
    cells: list[MatrixCell]
    studies: int = Field(description="Studies with an accepted extraction in the matrix.")
    titles: dict[str, dict[str, Any]] = Field(description="Study ID -> title, URL, identifiers.")


class KbStudyResponse(Record):
    study_id: int
    title: str | None
    url: str | None
    record: dict[str, Any] = Field(description="Merged metadata from every source snapshot.")
    identifiers: list[dict[str, Any]]
    snapshots: list[dict[str, Any]]
    extraction_runs: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    passage_total: int
    trial: dict[str, Any] | None = Field(description="Watch versions and typed changes.")
    research_runs: list[dict[str, Any]] = Field(description="Runs whose ledger quotes the study.")
    watch_weeks: list[dict[str, Any]] = Field(description="Weeks that listed it as new or updated.")
    research_runs_error: str | None = Field(
        default=None, description="Set when the research run files could not be read."
    )


def kb_filters(
    modality: Modality | None = None,
    endpoint_domain: EndpointDomain | None = None,
    study_design: StudyDesign | None = None,
    evidence_basis: EvidenceBasis | None = None,
    publication_status: PublicationStatus | None = None,
    age_group: AgeGroup | None = None,
) -> dict[str, str]:
    """Filters on the current extraction, shared by search, compare and the CSV export."""
    values = {
        "modality": modality,
        "endpoint_domain": endpoint_domain,
        "study_design": study_design,
        "evidence_basis": evidence_basis,
        "publication_status": publication_status,
        "age_group": age_group,
    }
    return {name: value for name, value in values.items() if value}


KbFilters = Annotated[dict[str, str], Depends(kb_filters)]


def _kb_url() -> str:
    if not (url := database_url()):
        raise HTTPException(503, "The knowledge base needs DATABASE_URL. Set it in .env.")
    return url


def _kb_error(error: psycopg.Error) -> HTTPException:
    if isinstance(error, psycopg.errors.UndefinedTable):
        return HTTPException(503, "Knowledge-base tables are missing. Run python -m rett migrate.")
    return HTTPException(503, "Could not query the knowledge base. Check the database.")


def _embedding_model() -> str:
    return setting("RETT_MODEL_EMBEDDING") or DEFAULT_EMBEDDING_MODEL


def _embed_query(text: str) -> tuple[list[float] | None, str | None]:
    """The query's embedding, or None and the reason semantic matching is unavailable."""
    if not (key := setting("OPENROUTER_API_KEY")):
        return None, "OPENROUTER_API_KEY is not set: text matching only."
    try:
        with httpx.Client(timeout=30) as client:
            llm = OpenRouter(HttpGateway(client, configured_archive()), key)
            [vector], _ = llm.embed(_embedding_model(), [text])
    except (httpx.HTTPError, LLMError, ValueError):
        return None, "The embedding request failed: text matching only. Try again."
    return vector, None


@app.get("/api/kb/vocabularies", response_model=dict[str, list[str]])
def kb_vocabularies() -> dict[str, list[str]]:
    return {name: list(get_args(vocabulary)) for name, vocabulary in KB_VOCABULARIES.items()}


@app.get("/api/kb/search", response_model=KbSearchResponse)
def kb_search(
    filters: KbFilters,
    q: str | None = Query(default=None, min_length=2, max_length=400),
    semantic: bool = True,
    limit: int = Query(default=20, ge=1, le=100),
) -> KbSearchResponse:
    if not q and not filters:
        raise HTTPException(422, "Give search text, at least one filter, or both.")
    url = _kb_url()
    vector, note, mode = None, None, "off"
    if q and semantic:
        vector, note = _embed_query(q)
        mode = "used" if vector is not None else "unavailable"
    try:
        hits = kb.query(url, q, vector, _embedding_model(), filters, limit)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    return KbSearchResponse(
        hits=[
            KbHit.model_validate(asdict(hit) | {"matched_by": list(hit.matched_by)}) for hit in hits
        ],
        searched=({"text": q} if q else {}) | filters,
        semantic=mode,
        semantic_note=note,
    )


def _matrix(rows: str, cols: str, filters: dict[str, str]) -> kb.Matrix:
    try:
        return kb.compare(_kb_url(), rows, cols, filters)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except psycopg.Error as error:
        raise _kb_error(error) from None


@app.get("/api/kb/compare", response_model=KbMatrixResponse)
def kb_compare(rows: Dimension, cols: Dimension, filters: KbFilters) -> KbMatrixResponse:
    matrix = _matrix(rows, cols, filters)
    ids = sorted(
        {i for by_basis in matrix.cells.values() for ids in by_basis.values() for i in ids}
    )
    try:
        titles = kb.study_titles(_kb_url(), ids)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    row_values, col_values = kb.axis_values(matrix)
    return KbMatrixResponse(
        rows=rows,
        cols=cols,
        row_values=row_values,
        col_values=col_values,
        cells=[
            MatrixCell(row=row, col=col, by_basis=by_basis)
            for (row, col), by_basis in sorted(matrix.cells.items())
        ],
        studies=matrix.studies,
        titles={str(study_id): value for study_id, value in titles.items()},
    )


@app.get("/api/kb/compare.csv", response_class=PlainTextResponse)
def kb_compare_csv(rows: Dimension, cols: Dimension, filters: KbFilters) -> PlainTextResponse:
    matrix = _matrix(rows, cols, filters)
    return PlainTextResponse(
        kb.render_csv(matrix),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="kb-{rows}-by-{cols}.csv"'},
    )


@app.get("/api/kb/stats", response_model=dict[str, Any])
def kb_stats() -> dict[str, Any]:
    try:
        return kb.stats(_kb_url(), _embedding_model())
    except psycopg.Error as error:
        raise _kb_error(error) from None


@app.get("/api/kb/studies/{study_id}", response_model=KbStudyResponse)
def kb_study(study_id: Annotated[int, Path(ge=1)]) -> KbStudyResponse:
    url = _kb_url()
    try:
        page = kb.study_page(url, study_id, _embedding_model())
        if page is None:
            raise HTTPException(404, f"No stored study {study_id}.")
        ncts = [i["identifier"].upper() for i in page["identifiers"] if i["scheme"] == "nct"]
        trial = watch_store.trial_history(url, ncts[0]) if ncts else None
        weeks = watch_store.weeks_listing_study(url, study_id)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    prefixes = {"pmid": "PMID:", "doi": "DOI:", "nct": "", "euct": "EU-CT:"}
    cited = [
        prefixes.get(item["scheme"], f"{item['scheme']}:") + item["identifier"]
        for item in page["identifiers"]
    ]
    research_runs, runs_error = [], None
    try:
        research_runs = browse.runs_citing(cited)
    except browse.READ_ERRORS:
        runs_error = "Could not read the research run files; runs citing this study are not listed."
    return KbStudyResponse.model_validate(
        page
        | {
            "trial": trial if trial and trial["versions"] else None,
            "research_runs": research_runs,
            "watch_weeks": weeks,
            "research_runs_error": runs_error,
        }
    )


class WatchOverview(Record):
    weeks: list[watch_browse.WeekSummary]
    watermarks: dict[str, datetime] = Field(
        description="Per source, the end of the last window it was polled through successfully."
    )


@app.get("/api/watch/weeks", response_model=WatchOverview)
def watch_weeks() -> WatchOverview:
    url = _kb_url()
    try:
        return WatchOverview(
            weeks=watch_browse.list_weeks(url), watermarks=watch_store.watermarks(url)
        )
    except psycopg.Error as error:
        raise _kb_error(error) from None


@app.get("/api/watch/weeks/{week}", response_model=watch_browse.WeekDetail)
def watch_week(week: Week) -> watch_browse.WeekDetail:
    url = _kb_url()
    try:
        detail = watch_browse.week_detail(url, week)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    except OSError:
        raise HTTPException(500, f"Could not read the digest of {week}.") from None
    if detail is None:
        raise HTTPException(404, f"No recorded watch run for {week}.")
    return detail


@app.get("/api/watch/events", response_model=list[dict[str, Any]])
def watch_events(status: EventStatus | None = None) -> list[dict[str, Any]]:
    try:
        return watch_browse.list_events(_kb_url(), status)
    except psycopg.Error as error:
        raise _kb_error(error) from None


ScenarioName = Annotated[str, Path(pattern=r"^[a-z0-9-]+$")]


class EvalResult(Record):
    run_id: str
    scenario: str
    question: str | None = Field(description="The run's question; None if the run is missing.")
    scored_at: float = Field(description="Unix time the score file was written.")
    passed: bool
    metrics: dict[str, Any]
    checks: dict[str, bool]
    expected: dict[str, Any] | None = Field(
        description="Thresholds scored against; None for scores saved before they were recorded."
    )
    details: dict[str, Any] | None = Field(
        description="Failed quotes and unresolved markers; None for older scores."
    )


class EvalOverview(Record):
    scenarios: list[dict[str, Any]]
    results: list[EvalResult]
    runs_error: str | None = None


def _run_questions() -> tuple[dict[str, str], str | None]:
    try:
        return {run.run_id: run.question for run in browse.list_runs()}, None
    except browse.READ_ERRORS:
        return {}, "Could not read the research run files; questions are not shown."


@app.get("/api/eval", response_model=EvalOverview)
def eval_overview() -> EvalOverview:
    try:
        scenarios, results = evaluation.list_scenarios(), evaluation.list_results()
    except (OSError, ValueError):
        raise HTTPException(
            500, "Could not read eval/scenarios or eval/results. A file may be malformed."
        ) from None
    questions, runs_error = _run_questions()
    return EvalOverview(
        scenarios=scenarios,
        results=[
            EvalResult.model_validate(score | {"question": questions.get(score["run_id"])})
            for score in results
        ],
        runs_error=runs_error,
    )


@app.get("/api/eval/results/{run_id}/{scenario}", response_model=EvalResult)
def eval_result(run_id: RunId, scenario: ScenarioName) -> EvalResult:
    try:
        score = evaluation.read_result(run_id, scenario)
    except FileNotFoundError:
        raise HTTPException(404, f"No score of run {run_id} for scenario {scenario}.") from None
    except (OSError, ValueError):
        raise HTTPException(500, f"Could not read the score of run {run_id}.") from None
    questions, _ = _run_questions()
    return EvalResult.model_validate(score | {"question": questions.get(run_id)})
