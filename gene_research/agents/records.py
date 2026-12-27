"""Records for Module A: plan, evidence ledger, critic checks, searches and sub-agent reports.

Retrieved evidence (ledger quotes) and model interpretation (plan hypotheses, report
rationales, check rationales) are separate fields and are never merged.
"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from ..models import EndpointDomain, EvidenceBasis, PublicationStatus, Record, StudyDesign

SubQuestionId = str  # "Q1", "Q2", ...
EntryId = str  # "E1", ...

Direction = Literal["positive", "negative", "null", "mixed", "descriptive"]
Verdict = Literal[
    "supported",
    "contradicted",
    "failed_replication",
    "replicated",
    "no_replication_found",
    "methodological_concern",
    "translational_gap",
]


class SubQuestion(Record):
    id: SubQuestionId = Field(pattern=r"^Q\d+$")
    question: str = Field(min_length=3)
    status: Literal["open", "answered", "evidence_gap", "pruned"] = "open"
    priority: Literal[1, 2, 3] = Field(default=2, description="1 is highest.")
    confidence: Literal["low", "medium", "high"] | None = None
    hypotheses: list[str] = Field(default_factory=list, description="Model hypotheses.")
    strategies: list[str] = Field(default_factory=list, description="Planned searches/hops.")
    gaps: list[str] = Field(default_factory=list, description="Known unresolved gaps.")
    gap_search_ids: list[str] = Field(
        default_factory=list,
        description="For evidence_gap: IDs of the searches (S#) that found nothing usable.",
    )


class PlanRevision(Record):
    version: int
    at: datetime
    reason: str
    changes: list[str]


class Plan(Record):
    question: str
    version: int = 0
    sub_questions: list[SubQuestion] = Field(default_factory=list)
    revisions: list[PlanRevision] = Field(default_factory=list)


class PlanUpdate(Record):
    """Tool input: the full new list of sub-questions plus the reason for the change."""

    reason: str = Field(
        min_length=5, description="Why branches were added, reprioritized or pruned."
    )
    sub_questions: list[SubQuestion] = Field(
        min_length=1,
        description="Every sub-question, existing and new. Prune with status 'pruned'; "
        "never drop an ID.",
    )


class LedgerEntry(Record):
    """One verified quote. Labels are the recorder's classification of that quote."""

    id: EntryId
    identifier: str  # PMID:/DOI:/NCT/EU-CT: as in Evidence
    title: str
    url: str
    locator: str
    section: str
    passage_id: str
    quote: str  # verbatim slice of the stored passage
    verification: Literal["exact", "normalized"]
    source: str
    publication_status: PublicationStatus | None
    evidence_basis: EvidenceBasis
    study_design: StudyDesign | None
    subject: str = Field(description="Intervention, target or mechanism the quote is about.")
    condition: str = Field(description="Condition studied in the quoted evidence.")
    endpoint_domain: EndpointDomain | None
    direction: Direction
    sub_question_ids: list[SubQuestionId]
    recorded_by: str
    wave: int
    recorded_at: datetime

    def claim_key(self) -> tuple[str, str, str, str]:
        subject = " ".join(self.subject.lower().split())
        return (subject, self.endpoint_domain or "", self.evidence_basis, self.direction)


class Check(Record):
    """An adversarial check by the critic. The rationale is interpretation."""

    id: str
    sub_question_id: SubQuestionId
    verdict: Verdict
    entry_ids: list[EntryId]
    search_ids: list[str]
    rationale: str
    wave: int
    recorded_at: datetime


class SearchLog(Record):
    id: str
    tool: str
    source: str
    query: str
    at: datetime
    results: int
    error: str | None = None


# Tool inputs.
class SpawnLog(Record):
    """One `task` call: a sub-agent launch, or an attempt TaskGuard refused before launch."""

    subagent: str
    description: str  # the orchestrator's task text: model-written
    wave: int
    started_at: datetime
    finished_at: datetime
    status: Literal["accepted", "rejected", "refused", "failed"]
    reason: str | None = None  # why it was rejected, refused or failed
    note: str | None = None  # notes/<file> holding its report
    entry_ids: list[EntryId] = Field(default_factory=list)
    check_ids: list[str] = Field(default_factory=list)
    search_ids: list[str] = Field(default_factory=list)


class SearchInput(Record):
    query: str = Field(min_length=2, max_length=400)
    sources: list[Literal["pubmed", "europe-pmc", "trials", "ctis"]] = Field(
        default_factory=lambda: ["pubmed", "europe-pmc"],
        description="ctis searches by medical condition only.",
    )
    limit: int = Field(default=10, ge=1, le=25)


class ExpandInput(Record):
    identifier: str = Field(description="PMID:123 or DOI:10.x/y of a node to expand.")
    direction: Literal["references", "citations"]
    depth: int = Field(default=1, ge=1, le=3)


class FrontierInput(Record):
    limit: int = Field(default=10, ge=1, le=30)


class PassagesInput(Record):
    identifier: str = Field(description="PMID:123, DOI:10.x/y, NCT######## or EU-CT:...")
    contains: str | None = Field(
        default=None, description="Only passages containing this text (case-insensitive)."
    )
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=8, ge=1, le=20)


class FullTextInput(Record):
    identifier: str = Field(description="PMID:123 of a record already returned by a search.")
    pmcid: str = Field(pattern=r"^PMC\d+$")


class RecordEvidenceInput(Record):
    passage_id: str
    quote: str = Field(min_length=10, description="Verbatim, contiguous text of the passage.")
    sub_question_ids: list[SubQuestionId] = Field(min_length=1)
    evidence_basis: EvidenceBasis
    study_design: StudyDesign | None = None
    subject: str = Field(min_length=2, description="Intervention, target or mechanism.")
    endpoint_domain: EndpointDomain | None = None
    direction: Direction
    condition: str = Field(
        default="Rett syndrome",
        description="Condition studied in the quoted evidence (e.g. Angelman syndrome for analogies).",
    )


class LedgerInput(Record):
    sub_question_id: SubQuestionId | None = None
    limit: int = Field(default=30, ge=1, le=100)


class CheckInput(Record):
    sub_question_id: SubQuestionId
    verdict: Verdict
    entry_ids: list[EntryId] = Field(default_factory=list)
    search_ids: list[str] = Field(
        default_factory=list, description="S# IDs of the searches run for this check."
    )
    rationale: str = Field(min_length=10)


class EndWaveInput(Record):
    summary: str = Field(min_length=5, description="One or two sentences on this wave.")


class ReportInput(Record):
    markdown: str = Field(
        min_length=50,
        description="The report body. Cite ledger entries as [E12]; do not write references.",
    )


# Sub-agent reports (structured output of each sub-agent).
class Seminal(Record):
    identifier: str
    reason: str


class ExplorationReport(Record):
    sub_question_ids: list[SubQuestionId]
    seminal_candidates: list[Seminal] = Field(default_factory=list)
    top_frontier: list[str] = Field(default_factory=list, description="Identifiers.")
    nodes_added: int
    edges_added: int
    notes: str = Field(description="Compact synthesis; cite entry IDs only.")


class KeyFinding(Record):
    entry_id: EntryId
    statement: str = Field(description="Short paraphrase; the entry carries the quote.")


class ReadingReport(Record):
    sub_question_ids: list[SubQuestionId]
    entry_ids: list[EntryId]
    key_findings: list[KeyFinding] = Field(max_length=12)
    limitations: list[str] = Field(default_factory=list)
    sections_examined: list[str]


class CritiqueReport(Record):
    sub_question_ids: list[SubQuestionId]
    check_ids: list[str]
    search_ids: list[str]
    notes: str


class AnalogyReport(Record):
    disorder: str
    mechanism: str | None
    modality: str | None
    entry_ids: list[EntryId]
    transfer_rationale: str = Field(description="Interpretation, labeled as such in reports.")
    translational_gaps: list[str] = Field(default_factory=list)
