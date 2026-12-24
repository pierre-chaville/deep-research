"""Report check and rendering: provenance is enforced by code, not by the model.

The model writes the body and cites ledger entries as [E12]. Code checks every marker,
requires citations in evidence sections, refuses identifiers typed by the model, and
renders the reference list, the search log and the unexplored frontier from run files.
"""

import re
from collections import defaultdict

from .records import Check, LedgerEntry, Plan, SearchLog

MARKER = re.compile(r"\[(E\d+(?:\s*,\s*E\d+)*)\]")
# Identifiers must come from the ledger through markers, never typed by the model.
RAW_IDENTIFIER = re.compile(
    r"\bPMID:?\s*\d{4,}|\b10\.\d{4,9}/\S+|\bNCT\d{8}\b|\b\d{4}-\d{6}-\d{2}-\d{2}\b"
)
SECTIONS = (
    "Evidence",
    "Contradictions and replication",
    "Interpretation and hypotheses",
    "Adult relevance and extrapolation limits",
    "Gaps and unexplored frontier",
)
CITED_SECTIONS = {
    "Evidence",
    "Contradictions and replication",
    "Adult relevance and extrapolation limits",
}
CODE_SECTIONS = ("What was searched", "References")
INTERPRETATION_NOTE = (
    "*This section is model interpretation and hypothesis, not retrieved evidence. "
    "Cited entries show what it builds on.*"
)


def units(markdown: str) -> list[tuple[str | None, str]]:
    """(section, text) per paragraph or list item; headings are not units."""
    section, result, block = None, [], []

    def flush():
        if block:
            result.append((section, "\n".join(block)))
            block.clear()

    for line in markdown.splitlines():
        stripped = line.strip()
        if heading := re.match(r"^#{1,3}\s+(.*)$", stripped):
            flush()
            result.append((None, line))
            title = heading.group(1).strip()
            section = next(
                (
                    name
                    for name in (*SECTIONS, *CODE_SECTIONS)
                    if title.lower().startswith(name.lower())
                ),
                section,
            )
            continue
        if not stripped:
            flush()
            continue
        if re.match(r"^([-*]|\d+\.)\s+", stripped):
            flush()
            block.append(line)
            flush()
            continue
        block.append(line)
    flush()
    return result


def cited_ids(text: str) -> list[str]:
    return [item.strip() for group in MARKER.findall(text) for item in group.split(",")]


def check_report(markdown: str, ledger: list[LedgerEntry]) -> tuple[list[str], list[str]]:
    """Return (errors, offending units). Empty errors means the report passes."""
    known = {entry.id for entry in ledger}
    errors, offending = [], []
    present = {
        name
        for name in SECTIONS
        if re.search(rf"^#{{1,3}}\s+{re.escape(name)}", markdown, re.MULTILINE | re.IGNORECASE)
    }
    for name in SECTIONS:
        if name not in present:
            errors.append(f"Missing section '## {name}'.")
    for name in CODE_SECTIONS:
        if re.search(rf"^#{{1,3}}\s+{re.escape(name)}", markdown, re.MULTILINE | re.IGNORECASE):
            errors.append(f"Do not write '## {name}': code renders it from run files.")
    for section, text in units(markdown):
        if section is None and text.lstrip().startswith("#"):
            continue
        problems = []
        unknown = [item for item in cited_ids(text) if item not in known]
        if unknown:
            problems.append(f"unknown entries {', '.join(unknown)}")
        if section in CITED_SECTIONS and not cited_ids(text):
            problems.append(f"no citation in section '{section}'")
        if RAW_IDENTIFIER.search(text):
            problems.append("identifier typed in the text; cite the ledger entry instead")
        if problems:
            snippet = " ".join(text.split())[:120]
            errors.append(f'{"; ".join(problems)}: "{snippet}"')
            offending.append(text)
    return errors, offending


def clean_report(markdown: str, offending: list[str]) -> str:
    """Drop offending units and add the missing sections as explicit placeholders."""
    kept = []
    for section, text in units(markdown):
        if text in offending:
            continue
        kept.append(text)
    body = "\n\n".join(kept)
    for name in SECTIONS:
        if not re.search(rf"^#{{1,3}}\s+{re.escape(name)}", body, re.MULTILINE | re.IGNORECASE):
            body += f"\n\n## {name}\n\nNot provided by this run."
    return body


def add_interpretation_note(markdown: str) -> str:
    return re.sub(
        r"^(#{1,3}\s+Interpretation and hypotheses.*)$",
        lambda match: f"{match.group(1)}\n\n{INTERPRETATION_NOTE}",
        markdown,
        count=1,
        flags=re.MULTILINE | re.IGNORECASE,
    )


def render_references(ledger: list[LedgerEntry], cited: set[str] | None = None) -> str:
    lines = [
        "## References",
        "",
        "Rendered from the evidence ledger. Every quote was verified against the stored source text.",
        "",
    ]
    for entry in ledger:
        if cited is not None and entry.id not in cited:
            continue
        labels = ", ".join(
            filter(
                None,
                [
                    entry.evidence_basis,
                    entry.study_design,
                    entry.publication_status or "publication status unknown",
                ],
            )
        )
        lines.append(
            f"- **[{entry.id}]** {entry.identifier}: {entry.title} ({labels}). <{entry.url}>, "
            f'{entry.locator}: "{entry.quote}" ({entry.verification} match)'
        )
    return "\n".join(lines)


def render_searches(searches: list[SearchLog]) -> str:
    lines = [
        "## What was searched",
        "",
        "Absence of a result here means these searches found nothing usable, not that no evidence exists.",
        "",
        "| ID | When (UTC) | Tool | Source | Query | Results |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for search in searches:
        outcome = f"failed: {search.error}" if search.error else str(search.results)
        query = search.query.replace("|", "\\|")
        lines.append(
            f"| {search.id} | {search.at:%Y-%m-%d %H:%M} | {search.tool} | {search.source} | {query} | {outcome} |"
        )
    return "\n".join(lines)


def render_frontier(frontier: list[dict]) -> str:
    if not frontier:
        return "## Unexplored frontier\n\nNo unexplored citation leads remained."
    lines = [
        "## Unexplored frontier",
        "",
        "Citation leads not expanded or read in this run, by deterministic relevance score:",
        "",
    ]
    lines += [
        f"- {item['key']} (score {item['score']}): {item.get('title') or 'title not available'}"
        for item in frontier
    ]
    return "\n".join(lines)


def render_footer(run: dict, budget: dict, stop_reason: str) -> str:
    return (
        "## Run\n\n"
        f"- Question: {run['question']}\n- Run: {run['run_id']} · models: {run['models']}\n"
        f"- Stop reason: {stop_reason}\n- Cost: ${budget['cost_usd']:.4f} · API calls: {budget['api_calls']} · "
        f"sub-agents: {budget['spawns']} · minutes: {budget['seconds'] / 60:.1f}\n"
        "- Research assistance, not clinical advice."
    )


def fallback_report(plan: Plan, ledger: list[LedgerEntry], checks: list[Check]) -> str:
    """Deterministic report from the ledger, used when the agent could not finish one."""
    lines = [
        f"# {plan.question}",
        "",
        (
            "*Deterministic fallback report: the agent did not complete a checked synthesis, so this "
            "lists verified evidence only, without interpretation.*"
        ),
        "",
        "## Evidence",
        "",
    ]
    for item in plan.sub_questions:
        if item.status == "pruned":
            continue
        lines += [f"### {item.id}. {item.question} ({item.status})", ""]
        grouped = defaultdict(list)
        for entry in ledger:
            if item.id in entry.sub_question_ids:
                grouped[
                    (entry.evidence_basis, entry.publication_status or "unknown status")
                ].append(entry)
        if not grouped:
            lines += ["No verified evidence was recorded for this sub-question.", ""]
        for (basis, status), entries in sorted(grouped.items()):
            lines.append(f"**{basis} evidence, {status}:**")
            lines += [f'- "{entry.quote}" [{entry.id}]' for entry in entries]
            lines.append("")
    lines += ["## Contradictions and replication", ""]
    lines += [
        f"- {check.sub_question_id}: {check.verdict} ({', '.join(f'[{e}]' for e in check.entry_ids) or 'no entries'}). "
        f"Critic rationale (interpretation): {check.rationale}"
        for check in checks
    ] or ["No adversarial checks were recorded."]
    lines += ["", "## Gaps and unexplored frontier", ""]
    gaps = [f"- {item.id}: {gap}" for item in plan.sub_questions for gap in item.gaps]
    lines += gaps or ["No gaps were recorded in the plan."]
    return "\n".join(lines)
