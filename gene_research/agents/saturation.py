"""Deterministic convergence: saturation per wave and coverage per sub-question."""

from .records import Check, LedgerEntry, Plan, SearchLog

THRESHOLD = 0.10
CONSECUTIVE = 2


def touch(state: dict, identifiers) -> None:
    """Record identifiers seen in the current wave (searches, expansions, readings)."""
    wave = str(state["wave"])
    touched = state.setdefault("touched", {}).setdefault(wave, [])
    for identifier in identifiers:
        key = identifier.lower()
        state["first_seen"].setdefault(key, state["wave"])
        if key not in touched:
            touched.append(key)


def coverage(plan: Plan, ledger: list[LedgerEntry], checks: list[Check], searches: list[SearchLog]):
    """Per active sub-question: covered, or what is missing."""
    search_ids = {search.id for search in searches}
    result = {}
    for item in plan.sub_questions:
        if item.status == "pruned":
            continue
        if item.status == "evidence_gap":
            valid = bool(item.gap_search_ids) and set(item.gap_search_ids) <= search_ids
            result[item.id] = "evidence_gap" if valid else "evidence_gap without valid search IDs"
            continue
        missing = []
        if not any(item.id in entry.sub_question_ids for entry in ledger):
            missing.append("no supporting entry")
        if not any(check.sub_question_id == item.id for check in checks):
            missing.append("no adversarial check")
        result[item.id] = "covered" if not missing else "; ".join(missing)
    return result


def end_wave(state: dict, plan: Plan, ledger, checks, searches, summary: str) -> dict:
    wave = state["wave"]
    touched = state.get("touched", {}).get(str(wave), [])
    novel_papers = [key for key in touched if state["first_seen"].get(key) == wave]
    entries = [entry for entry in ledger if entry.wave == wave]
    known = {tuple(key) for key in state["claim_keys"]}
    new_keys = {entry.claim_key() for entry in entries} - known
    state["claim_keys"] = sorted(known | new_keys)
    paper_ratio = len(novel_papers) / len(touched) if touched else 0.0
    claim_ratio = len(new_keys) / len(entries) if entries else 0.0
    saturated_wave = paper_ratio < THRESHOLD and claim_ratio < THRESHOLD
    history = state["waves"] + [{"saturated": saturated_wave}]
    saturated = len(history) >= CONSECUTIVE and all(
        item["saturated"] for item in history[-CONSECUTIVE:]
    )
    covered = coverage(plan, ledger, checks, searches)
    metrics = {
        "wave": wave,
        "summary": summary,
        "papers_touched": len(touched),
        "novel_papers": len(novel_papers),
        "novel_paper_ratio": round(paper_ratio, 3),
        "entries_added": len(entries),
        "new_claim_keys": len(new_keys),
        "novel_claim_ratio": round(claim_ratio, 3),
        "saturated": saturated_wave,
        "saturated_consecutive": saturated,
        "coverage": covered,
        "all_covered": bool(covered)
        and all(value in ("covered", "evidence_gap") for value in covered.values()),
    }
    state["waves"].append(metrics)
    state["wave"] = wave + 1
    state["plan_revised_since_wave_end"] = False
    return metrics
