from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Evidence(Record):
    identifier: str = Field(pattern=r"^(PMID:\d+|DOI:10\.\S+|NCT\d{8}|EU-CT:\S+)$")
    url: HttpUrl
    locator: str = Field(min_length=1)
    quote: str = Field(min_length=1)

    def verify(self, source_text: str) -> None:
        if self.quote not in source_text:
            raise ValueError("Excerpt does not occur in the cited source passage")


class Population(Record):
    age_range: str | None = None
    sex: str | None = None
    mutation: str | None = None
    sample_size: int | None = Field(default=None, ge=0)
    model_strain: str | None = None


class Finding(Record):
    endpoint: str
    result: str | None = None
    effect_size: str | None = None
    significance: str | None = None
    uncertainty: str | None = None
    table_locator: str | None = None
    evidence: list[Evidence] = Field(min_length=1)


class Study(Record):
    title: str = Field(min_length=1)
    source: Literal["PubMed", "Europe PMC", "ClinicalTrials.gov"]
    url: HttpUrl
    pmid: str | None = None
    doi: str | None = None
    trial_id: str | None = None
    abstract: str | None = None
    study_type: str | None = None
    phase: str | None = None
    population: Population | None = None
    intervention: str | None = None
    regimen: str | None = None
    mechanism: str | None = None
    findings: list[Finding] = Field(default_factory=list)
    limitations: str | None = None
    adult_relevance: str | None = None

    @model_validator(mode="after")
    def require_identifier(self):
        if not (self.pmid or self.doi or self.trial_id):
            raise ValueError("Study requires a PMID, DOI, or trial ID")
        return self

