"""Materiality rules and deterministic comparison of new findings with stored ones.

Pure functions, no I/O. Rules are declarative (`config/materiality.toml`) and match facts the
watch derived without a model: typed trial changes, newly tracked trials, new accepted
extractions and contradiction candidates. Nothing here judges whether evidence is right.
"""

import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field

from ..database import ROOT
from ..diseases import DiseaseProfile
from ..models import Modality, Record

RULES_FILE = ROOT / "config" / "materiality.toml"

Significance = Literal["significant", "not_significant"]
Relation = Literal["reinforces", "challenges", "extends", "related"]


class EscalationLimits(Record):
    max_minutes: float = 10
    max_cost_usd: float = 0.5
    max_api_calls: int = 150
    max_depth: int = 1
    max_spawns: int = 4


class Rule(Record):
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    description: str
    kind: Literal["trial_change", "new_trial", "extraction", "contradiction"]
    change_types: list[str] = Field(default_factory=list)
    phases: list[str] = Field(default_factory=list)
    require_new_intervention: bool = False
    modalities: list[Modality] = Field(default_factory=list)
    require_result: bool = False
    question: str
    sub_questions: list[str] = Field(default_factory=list)
    budget: EscalationLimits | None = None


class Event(Record):
    rule_id: str
    subject: str = Field(description="Trial ID, record identifier or contradiction key.")
    question: str
    sub_questions: list[str]
    facts: list[dict]
    budget: EscalationLimits | None = None


def load_rules(disease: DiseaseProfile, path: Path = RULES_FILE) -> list[Rule]:
    """The rules with {disease} and {genes} filled in; fact fields stay for `evaluate`."""

    def fill(template: str) -> str:
        filled = template.replace("{disease}", disease.name)
        return filled.replace("{genes}", "/".join(disease.genes))

    with path.open("rb") as file:
        rules = [Rule.model_validate(item) for item in tomllib.load(file).get("rule", [])]
    if len({rule.id for rule in rules}) != len(rules):
        raise ValueError(f"Duplicate rule IDs in {path}")
    return [
        rule.model_copy(
            update={
                "question": fill(rule.question),
                "sub_questions": [fill(item) for item in rule.sub_questions],
            }
        )
        for rule in rules
    ]


class _Facts(dict):
    """Template values; a missing value reads "not stated" rather than a guess."""

    def __missing__(self, key):
        return "not stated"


def _render(template: str, fact: dict) -> str:
    values = _Facts(
        {
            key: ", ".join(map(str, value)) if isinstance(value, list) else value
            for key, value in fact.items()
            if value is not None and not isinstance(value, dict)
        }
    )
    return template.format_map(values)


def _matches(rule: Rule, fact: dict) -> bool:
    if fact["kind"] != rule.kind:
        return False
    if rule.change_types and fact.get("change_type") not in rule.change_types:
        return False
    if rule.phases and not set(rule.phases) & set(fact.get("phases") or []):
        return False
    if rule.require_new_intervention and not fact.get("new_interventions"):
        return False
    if rule.modalities and not set(rule.modalities) & set(fact.get("modalities") or []):
        return False
    return not (rule.require_result and not fact.get("results"))


def evaluate(rules: list[Rule], facts: list[dict]) -> list[Event]:
    """One event per (rule, subject); facts for the same subject are grouped."""
    events: dict[tuple[str, str], Event] = {}
    for rule in rules:
        for fact in facts:
            if not _matches(rule, fact):
                continue
            key = (rule.id, fact["subject"])
            if key in events:
                events[key].facts.append(fact)
                continue
            events[key] = Event(
                rule_id=rule.id,
                subject=fact["subject"],
                question=_render(rule.question, fact),
                sub_questions=[_render(item, fact) for item in rule.sub_questions],
                facts=[fact],
                budget=rule.budget,
            )
    return list(events.values())


# Significance is read from the reported text (a verified quote), never inferred.
NOT_SIGNIFICANT = re.compile(
    r"\bnot\s+(?:statistically\s+)?significant|\bnon-?significant|\bno\s+(?:statistically\s+)?"
    r"significant|\bn\.\s?s\.|\(ns\)",
    re.IGNORECASE,
)
P_VALUE = re.compile(r"\bp\s*(<=|>=|≤|≥|<|>|=)\s*(0?\.\d+|1(?:\.0+)?)", re.IGNORECASE)
ALPHA = 0.05


def significance_class(text: str | None) -> Significance | None:
    """ "significant", "not_significant" or None when the text does not say."""
    if not text:
        return None
    if NOT_SIGNIFICANT.search(text):
        return "not_significant"
    if match := P_VALUE.search(text):
        operator, value = match.group(1), float(match.group(2))
        if operator in {"<", "<=", "≤"} and value <= ALPHA:
            return "significant"
        if operator == "=":
            return "significant" if value < ALPHA else "not_significant"
        if operator in {">", ">=", "≥"} and value >= ALPHA:
            return "not_significant"
        return None
    if re.search(r"\bsignificant", text, re.IGNORECASE):
        return "significant"
    return None


def finding_keys(finding: dict) -> list[tuple[str, str, str]]:
    """(intervention, endpoint domain, evidence basis) keys; empty when a part is missing."""
    if not finding.get("endpoint_domain") or not finding.get("evidence_basis"):
        return []
    return [
        (" ".join(name.casefold().split()), finding["endpoint_domain"], finding["evidence_basis"])
        for name in finding.get("interventions") or []
        if name
    ]


def relate(new: list[dict], existing: list[dict]) -> list[dict]:
    """How each new finding relates to stored findings with the same key.

    `challenges` (direction differs) is a contradiction candidate, not a confirmed conflict:
    the comparison sees only structured fields and the reported significance.
    """
    by_key: dict[tuple, list[dict]] = {}
    for finding in existing:
        for key in finding_keys(finding):
            by_key.setdefault(key, []).append(finding)
    relations = []
    for finding in new:
        for key in finding_keys(finding):
            # A study is not compared with itself (its own run, or a re-extraction of it).
            matches = [
                item for item in by_key.get(key, []) if item["identifier"] != finding["identifier"]
            ]
            mine = significance_class(finding.get("significance"))
            if not matches:
                relations.append(
                    {"relation": "extends", "key": key, "new": finding, "existing": []}
                )
                continue
            groups: dict[Relation, list[dict]] = {}
            for item in matches:
                theirs = significance_class(item.get("significance"))
                if mine is None or theirs is None:
                    groups.setdefault("related", []).append(item)
                elif mine == theirs:
                    groups.setdefault("reinforces", []).append(item)
                else:
                    groups.setdefault("challenges", []).append(item)
            relations.extend(
                {"relation": relation, "key": key, "new": finding, "existing": items}
                for relation, items in groups.items()
            )
    return relations
