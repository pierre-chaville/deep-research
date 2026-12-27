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


# Closed vocabularies for Module B. A value is set only from a verified quote or a structured
# source field; otherwise it stays None.
StudyDesign = Literal[
    "trial",
    "observational",
    "case_report",
    "preclinical_in_vivo",
    "preclinical_in_vitro",
    "review",
    "systematic_review",
    "meta_analysis",
]
EvidenceBasis = Literal["human", "animal", "cell", "computational", "mixed"]
# Derived from the source, not from the text. Indexing in PubMed or Europe PMC does not
# prove peer review, so journal records are "journal_article", not "peer_reviewed".
PublicationStatus = Literal["journal_article", "preprint", "registry"]
AgeGroup = Literal["pediatric", "adult", "mixed"]
Modality = Literal[
    "small_molecule",
    "gene_therapy",
    "gene_editing",
    "gene_reactivation",
    "rna_editing",
    "aso",
    "enzyme_replacement",
    "cell_therapy",
    "behavioral",
    "assistive_device",
    "other",
]
EndpointDomain = Literal[
    "communication",
    "motor",
    "hand_function",
    "breathing",
    "seizures",
    "sleep",
    "gastrointestinal",
    "behavior",
    "cognition",
    "cardiac",
    "orthopedic",
    "growth",
    "vision",
    "hearing",
    "metabolic",
    "kidney",
    "liver",
    "global_clinical",
    "quality_of_life",
    "biomarker",
    "safety",
    "other",
]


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
    endpoint_domain: EndpointDomain | None = Field(
        default=None, description="Classified clinical domain of the endpoint."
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
        description="Structured participant fields reported by a registry (age, sex, enrollment).",
        examples=[{"age_range": "18 Years – 35 Years", "sample_size": 24}],
    )

    @model_validator(mode="after")
    def require_identifier(self):
        if not (self.pmid or self.doi or self.trial_id):
            raise ValueError("A source record requires a PMID, DOI, or trial ID")
        return self

    @classmethod
    def from_payload(cls, payload: dict) -> "SourceRecord":
        """Load a stored snapshot payload, including those saved before the model split.

        Older payloads carry the extraction fields with empty values. Any non-empty value
        there is unexpected, so it fails instead of being dropped silently.
        """
        legacy = {key: payload[key] for key in LEGACY_EXTRACTION_FIELDS if key in payload}
        if any(value not in (None, []) for value in legacy.values()):
            raise ValueError("The snapshot payload holds extracted fields; re-save the record.")
        return cls.model_validate({k: v for k, v in payload.items() if k not in legacy})


LEGACY_EXTRACTION_FIELDS = (
    "intervention",
    "regimen",
    "mechanism",
    "findings",
    "limitations",
    "adult_relevance",
)


class FieldEvidence(Evidence):
    """Where one extracted value comes from, and how it was checked."""

    basis: Literal["quoted", "classified", "structured"] = Field(
        description=(
            "quoted: the value is the verified quote. classified: a vocabulary label the model "
            "chose for the verified quote (an interpretation). structured: copied from a "
            "structured source field."
        )
    )
    verification: Literal["exact", "normalized"] | None = Field(
        description="How the quote matched the passage; None for structured fields."
    )
    char_start: int | None = Field(default=None, ge=0, description="Offset in the passage.")
    char_end: int | None = Field(default=None, ge=0)


class RejectedField(Record):
    """An extracted value dropped because it could not be grounded."""

    field: str = Field(description="Field path, e.g. findings.0.result.")
    reason: str


class Intervention(Record):
    name: str = Field(min_length=1, description="Intervention or exposure as quoted.")
    regimen: str | None = Field(
        default=None, description="Dose, frequency, schedule or duration as quoted."
    )
    modality: Modality | None = Field(default=None, description="Classified intervention type.")


class Mechanism(Record):
    description: str = Field(min_length=1, description="Target or mechanism as quoted.")


class StudyExtraction(Record):
    """What Module B extracted from one snapshot. Built by code from verified quotes."""

    study_design: StudyDesign | None = None
    evidence_basis: EvidenceBasis | None = None
    publication_status: PublicationStatus | None = None
    age_group: AgeGroup | None = None
    population: Population | None = None
    interventions: list[Intervention] = Field(default_factory=list)
    mechanisms: list[Mechanism] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    limitations: str | None = Field(
        default=None, description="Reported limitations affecting interpretation."
    )
    adult_relevance: str | None = Field(
        default=None,
        description="Quoted wording on adult participation, adult results or extrapolation limits.",
    )
    examined_sections: list[
        Literal[
            "abstract",
            "full_text",
            "full_text_tables",
            "registry_summary",
            "registry_protocol",
            "registry_results",
        ]
    ] = Field(
        min_length=1,
        description="Parts of the source that were read. A None field means 'not found in these'.",
    )
    field_evidence: dict[str, FieldEvidence] = Field(
        default_factory=dict, description="Evidence per field path, e.g. population.age_range."
    )
    rejected: list[RejectedField] = Field(
        default_factory=list, description="Values the model proposed that failed grounding."
    )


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
