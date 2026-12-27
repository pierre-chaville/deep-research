from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, get_args
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import Field, HttpUrl, ValidationError

from . import evaluation, jobs, kb
from .agents import browse
from .agents.budget import BudgetLimits
from .agents.workspace import Workspace
from .archive import configured_archive
from .database import (
    database_url,
    latest_extraction,
    reject_renamed_settings,
    save_raw_responses,
    save_studies,
    setting,
    study_identifiers,
    urls_with_extractions,
)
from .diseases import DEFAULT_DISEASE, list_diseases, load_disease
from .http import HttpGateway
from .llm import DEFAULT_EMBEDDING_MODEL, LLMError, OpenRouter, research_models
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
from .watch import runner as watch_runner
from .watch import store as watch_store


@asynccontextmanager
async def lifespan(_: FastAPI):
    reject_renamed_settings()  # refuse to start with ignored settings
    yield


app = FastAPI(title="Genetic Disease Research Assistant", lifespan=lifespan)
RunId = Annotated[str, Path(pattern=r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")]
Week = Annotated[str, Path(pattern=r"^\d{4}-W\d{2}$")]
EventStatus = Literal[
    "pending", "escalated", "escalation_failed", "skipped_budget", "skipped_disabled"
]


def known_disease(
    disease: Annotated[str | None, Query(description="Disease profile ID.")] = None,
) -> str | None:
    if disease is not None and disease not in list_diseases():
        available = ", ".join(list_diseases())
        raise HTTPException(422, f"No disease profile {disease!r}. Available: {available}.")
    return disease


Disease = Annotated[str | None, Depends(known_disease)]


class DiseaseInfo(Record):
    id: str
    name: str
    genes: list[str]
    related_disorders: list[str]


class DiseaseList(Record):
    default: str = Field(description="Used by the API when a request names no disease.")
    diseases: list[DiseaseInfo]


@app.get("/api/diseases", response_model=DiseaseList)
def get_diseases() -> DiseaseList:
    try:
        profiles = [load_disease(disease_id) for disease_id in list_diseases()]
    except ValueError as error:  # names the invalid file
        raise HTTPException(500, str(error)) from None
    return DiseaseList(
        default=DEFAULT_DISEASE,
        diseases=[
            DiseaseInfo(
                id=profile.id,
                name=profile.name,
                genes=profile.genes,
                related_disorders=profile.related_disorders,
            )
            for profile in profiles
        ],
    )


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
    disease: Disease,  # what the saved records are collected for; the search text is as given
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
            save_studies(url, discovered, disease or DEFAULT_DISEASE)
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
    diseases: list[str] = Field(description="Diseases the study was collected for.")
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
        return HTTPException(
            503, "Knowledge-base tables are missing. Run python -m gene_research migrate."
        )
    return HTTPException(503, "Could not query the knowledge base. Check the database.")


def _embedding_model() -> str:
    return setting("GENE_RESEARCH_MODEL_EMBEDDING") or DEFAULT_EMBEDDING_MODEL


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
    disease: Disease,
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
        hits = kb.query(url, q, vector, _embedding_model(), filters, limit, disease)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    return KbSearchResponse(
        hits=[
            KbHit.model_validate(asdict(hit) | {"matched_by": list(hit.matched_by)}) for hit in hits
        ],
        searched=({"text": q} if q else {}) | filters | ({"disease": disease} if disease else {}),
        semantic=mode,
        semantic_note=note,
    )


def _matrix(rows: str, cols: str, filters: dict[str, str], disease: str | None) -> kb.Matrix:
    try:
        return kb.compare(_kb_url(), rows, cols, filters, disease)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except psycopg.Error as error:
        raise _kb_error(error) from None


@app.get("/api/kb/compare", response_model=KbMatrixResponse)
def kb_compare(
    rows: Dimension, cols: Dimension, filters: KbFilters, disease: Disease
) -> KbMatrixResponse:
    matrix = _matrix(rows, cols, filters, disease)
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
def kb_compare_csv(
    rows: Dimension, cols: Dimension, filters: KbFilters, disease: Disease
) -> PlainTextResponse:
    matrix = _matrix(rows, cols, filters, disease)
    return PlainTextResponse(
        kb.render_csv(matrix),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="kb-{rows}-by-{cols}.csv"'},
    )


@app.get("/api/kb/stats", response_model=dict[str, Any])
def kb_stats(disease: Disease) -> dict[str, Any]:
    try:
        return kb.stats(_kb_url(), _embedding_model(), disease)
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
        # Watch history is per disease: show the default one's when the study belongs to it.
        diseases = page["diseases"]
        disease = DEFAULT_DISEASE if DEFAULT_DISEASE in diseases else next(iter(diseases), "")
        trial = watch_store.trial_history(url, disease, ncts[0]) if ncts else None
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


def watched_disease(disease: Disease) -> str:
    return disease or DEFAULT_DISEASE


WatchDisease = Annotated[str, Depends(watched_disease)]


class WatchOverview(Record):
    weeks: list[watch_browse.WeekSummary]
    watermarks: dict[str, datetime] = Field(
        description="Per source, the end of the last window it was polled through successfully."
    )


@app.get("/api/watch/weeks", response_model=WatchOverview)
def watch_weeks(disease: WatchDisease) -> WatchOverview:
    url = _kb_url()
    try:
        return WatchOverview(
            weeks=watch_browse.list_weeks(url, disease),
            watermarks=watch_store.watermarks(url, disease),
        )
    except psycopg.Error as error:
        raise _kb_error(error) from None


@app.get("/api/watch/weeks/{week}", response_model=watch_browse.WeekDetail)
def watch_week(week: Week, disease: WatchDisease) -> watch_browse.WeekDetail:
    url = _kb_url()
    try:
        detail = watch_browse.week_detail(url, disease, week)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    except OSError:
        raise HTTPException(500, f"Could not read the digest of {week}.") from None
    if detail is None:
        raise HTTPException(404, f"No recorded watch run for {week}.")
    return detail


@app.get("/api/watch/events", response_model=list[dict[str, Any]])
def watch_events(disease: WatchDisease, status: EventStatus | None = None) -> list[dict[str, Any]]:
    try:
        return watch_browse.list_events(_kb_url(), disease, status)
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


# Phase 5: starting jobs from the browser. Local and single-user; see gene_research/jobs.py.
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
# What a research run or watch week sends the question or queries to.
EXTERNAL_SERVICES = [
    "OpenRouter (the models: the question, plan, sources' text)",
    "PubMed and Europe PMC",
    "ClinicalTrials.gov and CTIS",
    "bioRxiv and medRxiv",
    "OpenAlex (citations)",
]


def local_request(
    request: Request, x_gene_research_request: Annotated[str | None, Header()] = None
) -> None:
    """Writes come only from this computer and from the web app: the custom header makes a
    browser send a CORS preflight, which this API does not answer, so another site cannot
    post here on the user's behalf."""
    if request.client is None or request.client.host not in LOCAL_HOSTS:
        raise HTTPException(403, "Starting jobs is only allowed from this computer.")
    if x_gene_research_request != "1":
        raise HTTPException(403, "Missing the X-Gene-Research-Request header: use the web app.")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname not in LOCAL_HOSTS:
        raise HTTPException(403, f"Requests from {origin} are not accepted.")


def _launch_settings() -> jobs.LaunchSettings:
    try:
        return jobs.launch_settings()
    except ValueError as error:
        raise HTTPException(500, str(error)) from None


def launch_enabled(_: Annotated[None, Depends(local_request)]) -> jobs.LaunchSettings:
    settings = _launch_settings()
    if not settings.enabled:
        raise HTTPException(
            403,
            "Starting jobs from the browser is off. Set GENE_RESEARCH_WEB_LAUNCH=1 in .env and "
            "restart the API.",
        )
    return settings


Launch = Annotated[jobs.LaunchSettings, Depends(launch_enabled)]


def _spent_today() -> float:
    """Cost of research runs started today (UTC), escalations included, plus watch extraction."""
    today = jobs.start_of_day()

    def started_today(started_at: str) -> bool:
        moment = datetime.fromisoformat(started_at)
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)) >= today

    spent = sum(
        run.cost_usd or 0.0
        for run in browse.list_runs()
        if run.started_at and started_today(run.started_at)
    )
    if url := database_url():
        spent += watch_store.extraction_cost_since(url, today)
    return spent


def _checked_spent_today() -> float:
    try:
        return _spent_today()
    except (*browse.READ_ERRORS, psycopg.Error):
        raise HTTPException(
            503,
            "Could not total today's spend from the run files and the database, so no job "
            "is started.",
        ) from None


def _watch_config(disease: str) -> watch_runner.WatchConfig:
    return watch_runner.load_config(load_disease(disease))


def _watch_worst_case(disease: str) -> float:
    config = _watch_config(disease)
    return config.extraction_max_cost_usd + config.escalation_max_cost_usd * jobs.OVERRUN


def _launch(kind: str, key: str, disease: str, args: list[str], log, worst_case: float) -> jobs.Job:
    try:
        return jobs.JOBS.start(kind, key, disease, args, log, worst_case)
    except jobs.LaunchError as error:
        raise HTTPException(error.status, str(error)) from None
    except OSError:
        raise HTTPException(500, "Could not start the background process.") from None


def _refuse_if_busy() -> None:
    if job := jobs.JOBS.active():
        raise HTTPException(409, f"The {job.kind} job {job.key} is still running.")
    try:
        active = [run.run_id for run in browse.list_runs() if run.status == "active"]
    except browse.READ_ERRORS:
        raise HTTPException(503, "Could not read the research runs to check none is active.")
    if active:
        raise HTTPException(
            409, f"Research run {active[0]} is in progress (it wrote within the last 10 minutes)."
        )


class LaunchStatus(Record):
    enabled: bool
    max_run_cost_usd: float
    daily_cost_usd: float
    overrun: float = Field(description="Hard stop as a multiple of a run's cost budget.")
    spent_today_usd: float | None
    spent_today_error: str | None
    job: dict[str, Any] | None = Field(description="The job this API started last.")
    defaults: dict[str, Any] = Field(description="Default research budgets (BudgetLimits).")
    models: dict[str, str]
    finished_run_costs: list[float] = Field(description="Actual cost of finished runs.")
    openrouter_key_set: bool
    database_set: bool
    disease: str = Field(description="The disease the watch fields below are about.")
    current_week: str
    watch_worst_case_usd: float | None
    watch_limits: dict[str, Any] | None = Field(description="Extraction and escalation caps.")
    watch_week_finished: bool | None
    external_services: list[str]


@app.get("/api/launch", response_model=LaunchStatus)
def launch_status(disease: WatchDisease) -> LaunchStatus:
    settings = _launch_settings()
    spent, spent_error = None, None
    try:
        spent = _spent_today()
    except (*browse.READ_ERRORS, psycopg.Error):
        spent_error = "Could not total today's spend; starting a job is refused until it can."
    try:
        runs = browse.list_runs()
    except browse.READ_ERRORS:
        runs = []
    week = watch_runner.iso_week(datetime.now(UTC))
    try:
        config = _watch_config(disease)
        worst = config.extraction_max_cost_usd + config.escalation_max_cost_usd * jobs.OVERRUN
        watch_limits = {
            "extraction_max_records": config.extraction_max_records,
            "extraction_max_cost_usd": config.extraction_max_cost_usd,
            "escalation_max_runs": config.escalation_max_runs,
            "escalation_max_cost_usd": config.escalation_max_cost_usd,
        }
    except (OSError, ValueError, KeyError):
        worst, watch_limits = None, None
    finished = None
    if url := database_url():
        try:
            rows = watch_store.week_runs(url, disease, week)
            finished = bool(rows and rows[0]["finished_at"])
        except psycopg.Error:
            finished = None
    job = jobs.JOBS.last
    return LaunchStatus(
        enabled=settings.enabled,
        max_run_cost_usd=settings.max_run_cost_usd,
        daily_cost_usd=settings.daily_cost_usd,
        overrun=jobs.OVERRUN,
        spent_today_usd=spent,
        spent_today_error=spent_error,
        job=job.describe() if job else None,
        defaults=BudgetLimits().model_dump(),
        models=research_models(),
        finished_run_costs=[
            run.cost_usd for run in runs if run.status == "finished" and run.cost_usd is not None
        ],
        openrouter_key_set=bool(setting("OPENROUTER_API_KEY")),
        database_set=bool(database_url()),
        disease=disease,
        current_week=week,
        watch_worst_case_usd=worst,
        watch_limits=watch_limits,
        watch_week_finished=finished,
        external_services=EXTERNAL_SERVICES,
    )


class ResearchLaunch(Record):
    disease: str = DEFAULT_DISEASE
    question: str = Field(min_length=10, max_length=2000)
    limits: BudgetLimits
    analogist: bool = True


class Launched(Record):
    kind: str
    key: str = Field(description="Run ID or ISO week.")
    max_cost_usd: float


@app.post("/api/launch/research", response_model=Launched)
def launch_research(body: ResearchLaunch, settings: Launch) -> Launched:
    from .agents import orchestrator  # loads LangChain; only needed here

    known_disease(body.disease)
    if body.limits.max_cost_usd > settings.max_run_cost_usd:
        raise HTTPException(
            422,
            f"The cost budget may not exceed ${settings.max_run_cost_usd:.2f} "
            "(GENE_RESEARCH_WEB_MAX_COST_USD).",
        )
    if not setting("OPENROUTER_API_KEY"):
        raise HTTPException(503, "Set OPENROUTER_API_KEY in .env to run the research agent.")
    try:
        disease = load_disease(body.disease)
    except ValueError as error:
        raise HTTPException(500, str(error)) from None
    _refuse_if_busy()
    worst = body.limits.max_cost_usd * jobs.OVERRUN
    try:
        jobs.check_daily(settings, _checked_spent_today(), worst)
    except jobs.LaunchError as error:
        raise HTTPException(error.status, str(error)) from None
    ws = orchestrator.start(
        " ".join(body.question.split()),
        body.limits,
        research_models(),
        body.analogist,
        disease,
        runs=browse.RUNS,
    )
    run_id = ws.root.name
    args = ["research", "launch", run_id]
    _launch("research", run_id, disease.id, args, ws.path("process.log"), worst)
    return Launched(kind="research", key=run_id, max_cost_usd=worst)


@app.post("/api/launch/research/{run_id}/resume", response_model=Launched)
def resume_research(run_id: RunId, settings: Launch) -> Launched:
    summary = _read_run(browse.run_detail, run_id).summary
    if summary.status != "unfinished":
        raise HTTPException(409, f"Run {run_id} is {summary.status}; only unfinished runs resume.")
    if not setting("OPENROUTER_API_KEY"):
        raise HTTPException(503, "Set OPENROUTER_API_KEY in .env to run the research agent.")
    _refuse_if_busy()
    ws = Workspace.open(run_id, browse.RUNS)
    try:
        limits = BudgetLimits.model_validate(ws.read_json("run.json")["limits"])
    except (KeyError, ValidationError):
        raise HTTPException(500, f"Run {run_id} has no valid budget in run.json.") from None
    worst = max(limits.max_cost_usd * jobs.OVERRUN - (summary.cost_usd or 0.0), 0.0)
    try:
        jobs.check_daily(settings, _checked_spent_today(), worst)
    except jobs.LaunchError as error:
        raise HTTPException(error.status, str(error)) from None
    args = ["research", "resume", run_id]
    _launch("resume", run_id, summary.disease, args, ws.path("process.log"), worst)
    return Launched(kind="resume", key=run_id, max_cost_usd=worst)


class WatchLaunch(Record):
    disease: str = DEFAULT_DISEASE
    week: str | None = Field(default=None, pattern=r"^\d{4}-W\d{2}$")


@app.post("/api/launch/watch", response_model=Launched)
def launch_watch(body: WatchLaunch, settings: Launch) -> Launched:
    url = _kb_url()
    known_disease(body.disease)
    week = body.week or watch_runner.iso_week(datetime.now(UTC))
    try:
        start, _ = watch_runner.week_bounds(week)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    if start > datetime.now(UTC):
        raise HTTPException(422, f"Week {week} has not started yet.")
    try:
        rows = watch_store.week_runs(url, body.disease, week)
    except psycopg.Error as error:
        raise _kb_error(error) from None
    if rows and rows[0]["finished_at"]:
        raise HTTPException(409, f"Week {week} is already finished.")
    _refuse_if_busy()
    try:
        worst = _watch_worst_case(body.disease)
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(500, f"Invalid watch configuration: {error}") from None
    try:
        jobs.check_daily(settings, _checked_spent_today(), worst)
    except jobs.LaunchError as error:
        raise HTTPException(error.status, str(error)) from None
    log = watch_runner.run_folder(body.disease, week) / "process.log"
    args = ["watch", "run", "--disease", body.disease, "--week", week]
    _launch("watch", week, body.disease, args, log, worst)
    return Launched(kind="watch", key=week, max_cost_usd=worst)


@app.post("/api/launch/stop", response_model=dict[str, Any])
def stop_job(_: Annotated[None, Depends(local_request)]) -> dict[str, Any]:
    try:
        return jobs.JOBS.stop().describe()
    except jobs.LaunchError as error:
        raise HTTPException(error.status, str(error)) from None


class LogResponse(Record):
    lines: list[str] | None = Field(description="Last lines; None for a job not started here.")


@app.get("/api/runs/{run_id}/log", response_model=LogResponse)
def run_log(run_id: RunId) -> LogResponse:
    return LogResponse(lines=jobs.tail(browse.RUNS / run_id / "process.log"))


@app.get("/api/watch/weeks/{week}/log", response_model=LogResponse)
def watch_log(week: Week, disease: WatchDisease) -> LogResponse:
    return LogResponse(lines=jobs.tail(watch_runner.run_folder(disease, week) / "process.log"))


class ScoreRequest(Record):
    run_id: str = Field(pattern=r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
    scenario: str = Field(pattern=r"^[a-z0-9-]+$")


@app.post("/api/eval/score", response_model=EvalResult)
def score(body: ScoreRequest, _: Annotated[None, Depends(local_request)]) -> EvalResult:
    """Score a finished run: local and deterministic, no model call, so not behind the flag."""
    summary = _read_run(browse.run_detail, body.run_id).summary
    if summary.status != "finished":
        raise HTTPException(409, f"Run {body.run_id} is {summary.status}; score it once finished.")
    try:
        scenario = evaluation.load_scenario(body.scenario)
    except FileNotFoundError as error:
        raise HTTPException(404, str(error)) from None
    ws = Workspace.open(body.run_id, browse.RUNS)
    try:
        evaluation.save_score(ws, evaluation.score_run(ws, scenario), evaluation.RESULTS)
        result = evaluation.read_result(body.run_id, scenario["name"])
    except (*browse.READ_ERRORS, OSError):
        raise HTTPException(500, f"Could not score run {body.run_id}; its files may be malformed.")
    return EvalResult.model_validate(result | {"question": summary.question})
