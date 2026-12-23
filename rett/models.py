from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from .verify import QuoteMatch, verify_quote


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# Schema examples use placeholder records and contain no real study findings.
class Evidence(Record):
    identifier: str = Field(
        pattern=r"^(PMID:\d+|DOI:10\.\S+|NCT\d{8}|EU-CT:\S+)$",
        description="PMID, DOI, NCT number, or EU CT number identifying the cited record.",
        examples=["PMID:00000000", "DOI:10.0000/example", "NCT00000000"],
    )
    url: HttpUrl = Field(
        description="URL of the source containing the quoted text.",
        examples=["https://example.org/studies/sample"],
    )
    locator: str = Field(
        min_length=1,
        description="Section, table, or registry field where the quote appears.",
        examples=["Methods, Outcome measures"],
    )
    quote: str = Field(
        min_length=1,
        description="Verbatim source excerpt that can be checked against the stored text.",
        examples=["Communication was assessed at each visit."],
    )

    def verify(self, source_text: str) -> QuoteMatch:
        """Locate the quote in the source text; raise `verify.QuoteNotFound` if it is absent."""
        return verify_quote(self.quote, source_text)


class Population(Record):
    age_range: str | None = Field(
        default=None,
        description="Reported participant or animal age range, including units.",
        examples=["18–35 years", "8–12 weeks"],
    )
    sex: str | None = Field(
        default=None, description="Sex or eligibility by sex as reported.", examples=["FEMALE"]
    )
    mutation: str | None = Field(
        default=None,
        description="Reported gene variant or mutation profile for the population.",
        examples=["MECP2 variants confirmed by genetic testing"],
    )
    sample_size: int | None = Field(
        default=None,
        ge=0,
        description="Reported number of participants or subjects.",
        examples=[24],
    )
    model_strain: str | None = Field(
        default=None,
        description="Reported strain or genetic background of an animal model.",
        examples=["C57BL/6J"],
    )


class Finding(Record):
    endpoint: str = Field(
        description="Outcome measure assessed for this finding.",
        examples=["Change in communication score at week 8"],
    )
    result: str | None = Field(
        default=None,
        description="Reported result, including the comparison and time point where available.",
        examples=["The mean score increased by 2 points from baseline at week 8."],
    )
    effect_size: str | None = Field(
        default=None,
        description="Reported effect estimate with its metric and units where applicable.",
        examples=["Mean change from baseline of +2 points"],
    )
    significance: str | None = Field(
        default=None,
        description="Reported statistical significance or p-value.",
        examples=["p = 0.04"],
    )
    uncertainty: str | None = Field(
        default=None,
        description="Reported uncertainty, such as a confidence interval.",
        examples=["95% CI 0.1 to 3.9 points"],
    )
    table_locator: str | None = Field(
        default=None,
        description="Location of the quantitative result within a source table.",
        examples=["Table 2, communication score row, week 8 column"],
    )
    evidence: list[Evidence] = Field(
        min_length=1,
        description="One or more source excerpts supporting the finding.",
        examples=[
            [
                {
                    "identifier": "PMID:00000000",
                    "url": "https://example.org/studies/sample",
                    "locator": "Results, Table 2",
                    "quote": "The mean score increased by 2 points from baseline at week 8.",
                }
            ]
        ],
    )


class SourceRecord(Record):
    title: str = Field(
        min_length=1,
        description="Title of the publication or registry record.",
        examples=["Example observational study of communication in Rett syndrome"],
    )
    source: Literal["PubMed", "Europe PMC", "ClinicalTrials.gov", "bioRxiv", "medRxiv", "CTIS"] = (
        Field(description="Source from which the record was retrieved.", examples=["PubMed"])
    )
    url: HttpUrl = Field(
        description="URL of the original publication or registry record.",
        examples=["https://example.org/studies/sample"],
    )
    pmid: str | None = Field(
        default=None,
        description="PubMed identifier without the PMID prefix.",
        examples=["00000000"],
    )
    doi: str | None = Field(
        default=None,
        description="Publication DOI without the resolver URL.",
        examples=["10.0000/example"],
    )
    trial_id: str | None = Field(
        default=None,
        description="Identifier assigned by a clinical trial registry.",
        examples=["NCT00000000"],
    )
    abstract: str | None = Field(
        default=None,
        description="Abstract or brief trial summary supplied by the source.",
        examples=["This example study assessed communication using an eye-gaze device."],
    )
    study_type: str | None = Field(
        default=None,
        description="Study design or publication type as reported.",
        examples=["OBSERVATIONAL"],
    )
    phase: str | None = Field(
        default=None,
        description="Reported clinical trial phase or combined phases.",
        examples=["PHASE2", "PHASE1, PHASE2"],
    )
    population: Population | None = Field(
        default=None,
        description="Reported participant, cohort, or animal model characteristics.",
        examples=[{"age_range": "18–35 years", "sample_size": 24}],
    )
    intervention: str | None = Field(
        default=None,
        description="Intervention or exposure evaluated in the study.",
        examples=["Eye-gaze communication device"],
    )
    regimen: str | None = Field(
        default=None,
        description="Reported dose, frequency, schedule, or intervention duration.",
        examples=["Two 20-minute sessions per week for 8 weeks"],
    )
    mechanism: str | None = Field(
        default=None,
        description="Biological target or mechanism discussed by the source.",
        examples=["GABAergic signaling"],
    )
    findings: list[Finding] = Field(
        default_factory=list,
        description="Extracted outcomes and their supporting evidence. Empty when none are recorded.",
        examples=[[]],
    )
    limitations: str | None = Field(
        default=None,
        description="Reported limitations affecting interpretation or generalizability.",
        examples=["Small sample from a single site."],
    )
    adult_relevance: str | None = Field(
        default=None,
        description="Applicability to adults with Rett syndrome and any limits on extrapolation.",
        examples=["The cohort included adults, with outcomes reported for all ages combined."],
    )

    @model_validator(mode="after")
    def require_identifier(self):
        if not (self.pmid or self.doi or self.trial_id):
            raise ValueError("A source record requires a PMID, DOI, or trial ID")
        return self


class WorkRef(Record):
    """Identifiers of a work seen in a citation graph, which may not be a saved study yet."""

    title: str | None = Field(default=None, description="Title as reported by the graph source.")
    pmid: str | None = Field(default=None, description="PubMed identifier without prefix.")
    pmcid: str | None = Field(default=None, description="PubMed Central ID with the PMC prefix.")
    doi: str | None = Field(default=None, description="DOI without the resolver URL.")
    openalex: str | None = Field(default=None, description="OpenAlex work ID such as W123.")
    europepmc: str | None = Field(
        default=None,
        description="Europe PMC source and ID for records without a PMID or PMCID, e.g. PPR:PPR1.",
    )

    @model_validator(mode="after")
    def require_identifier(self):
        if not (self.pmid or self.pmcid or self.doi or self.openalex or self.europepmc):
            raise ValueError("WorkRef requires a PMID, PMCID, DOI, OpenAlex or Europe PMC ID")
        return self

    def key(self) -> tuple[str, str]:
        """Canonical (scheme, identifier) used to store graph edges, lowercased."""
        for scheme in ("pmid", "doi", "pmcid", "openalex", "europepmc"):
            if value := getattr(self, scheme):
                return scheme, value.lower()
        raise ValueError("WorkRef has no identifier")


class CitationEdge(Record):
    citing: WorkRef
    cited: WorkRef
    source: Literal["OpenAlex", "Europe PMC"] = Field(
        description="Citation graph source that reported the edge."
    )


class CitationResult(Record):
    work: WorkRef
    edges: list[CitationEdge]
    total: int = Field(description="Edges the source reports for this work and direction.")
    truncated: bool = Field(description="True when fewer edges were returned than reported.")
    unresolved: int = Field(
        default=0, description="Reported edges skipped because the work had no usable identifier."
    )


class OrgUpdate(Record):
    """A page from a research organization's site: news, programs or project listings.

    These are organization communications, not peer-reviewed evidence.
    """

    source: Literal["RSRT", "IRSF"]
    external_id: str = Field(min_length=1, description="Page path or WordPress type and ID.")
    kind: Literal[
        "news", "press_release", "research_program", "post", "research_project", "trial_listing"
    ]
    url: HttpUrl
    title: str = Field(min_length=1)
    published: datetime | None = Field(default=None, description="Publication time if stated.")
    modified: datetime | None = Field(default=None, description="Last modification if stated.")
    categories: list[str] = Field(default_factory=list, description="Site categories as named.")
    text: str | None = Field(default=None, description="Readable page text; None when empty.")
