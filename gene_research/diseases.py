"""Disease profiles: what the prompts, relevance filters and weekly watch need per disease.

One reviewed TOML file per disease in `config/diseases/`; the file name is the disease ID.
"""

import re
import tomllib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from .database import ROOT
from .models import Record

DISEASES = ROOT / "config" / "diseases"
# Used when no disease is chosen, and for runs recorded before run.json named one: every
# such run was a Rett syndrome run.
DEFAULT_DISEASE = "rett"
DISEASE_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")

Text = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


class WatchQueries(Record):
    pubmed_query: Text
    europe_pmc_query: Text
    condition: Text = Field(description="Condition for ClinicalTrials.gov and CTIS.")
    organization_sources: list[Literal["rsrt", "irsf"]] = Field(default_factory=list)


class DiseaseProfile(Record):
    id: str = Field(description="The profile's file name.")
    name: Text
    short_name: Text
    genes: list[Text] = Field(min_length=1)
    animal_genes: list[Text] = Field(min_length=1)
    relevance_terms: list[Text] = Field(min_length=1)
    related_field: Text
    related_disorders: list[Text] = Field(min_length=1)
    watch: WatchQueries

    def is_relevant(self, text: str) -> bool:
        """Whether the text contains a relevance term as a whole word or phrase."""
        terms = "|".join(map(re.escape, self.relevance_terms))
        return re.search(rf"(?<!\w)(?:{terms})(?!\w)", text, re.IGNORECASE) is not None


def list_diseases(root: Path | None = None) -> list[str]:
    return sorted(path.stem for path in (root or DISEASES).glob("*.toml"))


def load_disease(disease_id: str, root: Path | None = None) -> DiseaseProfile:
    """Raises ValueError for an unknown ID or an invalid profile."""
    path = (root or DISEASES) / f"{disease_id}.toml"
    if not DISEASE_ID.fullmatch(disease_id) or not path.is_file():
        available = ", ".join(list_diseases(root)) or "none"
        raise ValueError(f"No disease profile {disease_id!r}. Available: {available}.")
    try:
        with path.open("rb") as file:
            return DiseaseProfile.model_validate(tomllib.load(file) | {"id": disease_id})
    except ValueError as error:  # invalid TOML or fields
        raise ValueError(f"Invalid disease profile {path}: {error}") from error


def run_disease(run: dict) -> DiseaseProfile:
    """The profile of a research run, from its run.json."""
    return load_disease(run.get("disease", DEFAULT_DISEASE))
