"""Render the weekly digest (Markdown) from the watch's step results. Pure, no I/O.

Retrieved records, deterministic comparisons and model-written escalation reports are kept
in separate, labelled sections. Every week, empty or not, ends with what was searched.
"""

import re
from datetime import datetime

CLASSES = [
    (
        "journal_article",
        "Journal records (PubMed, Europe PMC)",
        "Indexed journal records. Indexing does not by itself establish peer review.",
    ),
    ("preprint", "Preprints (bioRxiv, medRxiv, Europe PMC preprints)", "Not peer reviewed."),
    (
        "registry",
        "Registry records (ClinicalTrials.gov, CTIS)",
        "Trial registrations, not results.",
    ),
]
RELATIONS = [
    ("challenges", "Challenges (contradiction candidates)"),
    ("reinforces", "Reinforces"),
    ("extends", "Extends (no stored finding with the same key)"),
    ("related", "Related (significance not stated on one side, so not comparable)"),
]


def _cell(value) -> str:
    text = "not stated" if value in (None, "", []) else str(value)
    return " ".join(text.replace("|", "\\|").split())


def _when(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC")


def _item(item: dict) -> str:
    return f"- **{item['identifier']}** {_cell(item['title'])} ({item['source']}): {item['url']}"


def _shift_headings(markdown: str, levels: int = 2) -> str:
    return re.sub(
        r"^(#{1,4}) ",
        lambda m: "#" * (len(m.group(1)) + levels) + " ",
        markdown,
        flags=re.MULTILINE,
    )


def listing(results: dict) -> dict:
    """What the week lists, shared by the digest and the web app (`browse.py`).

    new_records: new publications, preprints and registry records (not on a registry's first
    poll); first_registry: registry label -> records stored by its first poll; org_items:
    new or changed organization pages; failed_sources: labels of the sources that failed.
    """
    from .runner import SOURCE_LABELS  # local import: runner imports this module

    polls = results["poll"]["polls"]
    trials = results["trials"]
    windows = results["windows"]["windows"]
    # CTIS and ClinicalTrials.gov are not date-windowed: on their first poll every record is
    # stored for the first time, which is not the same as new this week.
    first_registry = {
        label: count
        for name, label, count in (
            ("ctis", "CTIS", len(polls.get("ctis", {}).get("new", []))),
            ("clinicaltrials", "ClinicalTrials.gov", len(trials.get("new", []))),
        )
        if name in windows and windows[name]["first_poll"]
    }
    new_records = [
        item
        for poll in polls.values()
        if poll["status"] == "ok"
        for item in poll.get("new", [])
        if "identifier" in item and item["source"] not in first_registry
    ] + ([] if "ClinicalTrials.gov" in first_registry else trials.get("new", []))
    org_items = [
        item
        for poll in polls.values()
        if poll["status"] == "ok"
        for item in poll.get("new", []) + poll.get("updated", [])
        if "kind" in item
    ]
    failed_sources = [
        SOURCE_LABELS[name] for name, poll in polls.items() if poll["status"] != "ok"
    ] + (["ClinicalTrials.gov"] if trials["status"] == "failed" else [])
    return {
        "new_records": new_records,
        "first_registry": first_registry,
        "org_items": org_items,
        "failed_sources": failed_sources,
    }


def render(week, results, config, now, dry_run, reports) -> str:
    trials = results["trials"]
    extract = results["extract"]
    relations = results["compare"]["relations"]
    events = results["escalate"]["events"]
    lines = [f"# {config.disease.name} weekly watch: {week}", ""]
    if dry_run:
        lines += [
            (
                "> **Dry run.** No model calls were made, no step was recorded and no watermark "
                "moved. Retrieved records were saved to the knowledge base."
            ),
            "",
        ]
    lines += [
        (
            f"Generated {now:%Y-%m-%d %H:%M UTC}. This digest lists what the watch retrieved and "
            "what it detected from structured fields. It is research monitoring, not clinical "
            "advice. Sections written by a model are labelled as such."
        ),
        "",
    ]

    listed = listing(results)
    new_records, first_registry = listed["new_records"], listed["first_registry"]
    org_items, failed_sources = listed["org_items"], listed["failed_sources"]
    lines += [
        "## Summary",
        "",
        f"- New records: {len(new_records)}; organization page updates: {len(org_items)}.",
        f"- Trials with registry changes: {trials.get('trials_changed', 0)}"
        + (
            " (baseline week: first observation of each trial, nothing to compare)."
            if trials.get("baseline")
            else "."
        ),
        (
            f"- Extractions accepted: {len(extract['accepted'])}; quarantined: "
            f"{len(extract['quarantined'])}; failed: {len(extract['failed'])}; not extracted: "
            f"{len(extract['overflow'])}."
        ),
        (
            f"- Materiality events: {len(events)}; escalated: "
            f"{sum(e['status'] in {'escalated', 'escalation_failed'} for e in events)}."
        ),
        "- Sources that failed this week: " + (", ".join(failed_sources) or "none") + ".",
        "",
        "## New evidence by class",
        "",
    ]
    for status, title, note in CLASSES:
        items = [item for item in new_records if item["publication_status"] == status]
        lines += [f"### {title}", "", f"*{note}*", ""]
        if status == "registry" and first_registry:
            lines += [
                f"First poll of {label}: {count} records stored, not listed as new."
                for label, count in first_registry.items()
            ] + [""]
        empty = (
            "No other registry record is new."
            if status == "registry" and first_registry
            else "None found in the searched windows (see Coverage)."
        )
        lines += [_item(item) for item in items] or [empty]
        lines.append("")
    unclassified = [item for item in new_records if item["publication_status"] is None]
    if unclassified:
        lines += ["### Unclassified records", ""] + [_item(item) for item in unclassified] + [""]
    lines += [
        "### Organization updates (RSRT, IRSF)",
        "",
        "*Organization communications, not evidence.*",
        "",
    ]
    lines += [
        f"- {item['source']} {item['kind'].replace('_', ' ')} ({item['status']}): "
        f"{_cell(item['title'])}: {item['url']}"
        for item in org_items
    ] or ["None new or changed in the searched windows."]
    lines.append("")
    lines += _render_trials(results)
    lines += _render_extraction(extract)
    lines += _render_relations(relations)
    lines += _render_events(events)
    for event in events:
        if event.get("run_id") in reports:
            lines += [
                f"## Escalation: {event['rule_id']}, {event['subject']}",
                "",
                (
                    f"*Model-written research report from Module A run `{event['run_id']}` "
                    f"(stop reason: {event['stop_reason']}; cost ${event['cost_usd'] or 0:.4f}). "
                    "Its claims cite that run's evidence ledger; it was not reviewed by a person.*"
                ),
                "",
                f"**Question:** {event['question']}",
                "",
                _shift_headings(reports[event["run_id"]]).strip(),
                "",
            ]
    lines += _render_coverage(results, config)
    return "\n".join(lines).rstrip() + "\n"


def _render_trials(results: dict) -> list[str]:
    trials = results["trials"]
    changes = results.get("trial_changes", [])
    lines = ["## Trial changes (ClinicalTrials.gov)", ""]
    if trials["status"] != "ok":
        reason = trials.get("error") or "not polled"
        return lines + [f"The registry could not be refreshed this week ({reason}).", ""]
    lines += [
        (
            "Typed differences between the previous and the new stored version of each record. "
            "The locator is the registry field; version numbers are `trial_version` IDs."
        ),
        "",
    ]
    if trials.get("baseline"):
        lines += [
            (
                f"Baseline week: {trials['results']} trial records were stored for the first "
                "time, so there is nothing to compare yet."
            ),
            "",
        ]
    if changes:
        lines += ["| Trial | Change | Locator | Versions |", "| --- | --- | --- | --- |"]
        lines += [
            f"| {item['trial_id']} | {_cell(item['summary'])} | `{item['change']['locator']}` "
            f"| {item['from_version']} -> {item['to_version']} |"
            for item in changes
        ]
    elif not trials.get("baseline"):
        lines.append(f"No tracked field changed in the {trials['results']} records refreshed.")
    lines.append("")
    if trials.get("failed"):
        lines += (
            ["Records that could not be refreshed:", ""]
            + [f"- {item['trial_id']}: {item['error']}" for item in trials["failed"]]
            + [""]
        )
    if trials.get("not_refreshed"):
        lines += [
            f"Not refreshed (over the per-week cap): {', '.join(trials['not_refreshed'])}.",
            "",
        ]
    return lines


def _render_extraction(extract: dict) -> list[str]:
    lines = ["## Extraction (Module B)", ""]
    groups = [
        ("Accepted", extract["accepted"], None),
        (
            "Quarantined (output did not validate; see `python -m gene_research extract --quarantined`)",
            extract["quarantined"],
            "reason",
        ),
        ("Failed", extract["failed"], "error"),
        ("Not extracted", extract["overflow"], "reason"),
    ]
    any_items = False
    for title, items, key in groups:
        if not items:
            continue
        any_items = True
        lines += [f"**{title}:**", ""]
        lines += [
            f"- {item['identifier']} {_cell(item['title'])}"
            + (f" (run {item['run_id']})" if item.get("run_id") else "")
            + (f": {item[key]}" if key and item.get(key) else "")
            for item in items
        ]
        lines.append("")
    if not any_items:
        lines += ["No new publication or preprint to extract.", ""]
    lines += [
        (
            f"Extraction cost this week: ${extract['cost_usd']:.4f}. Empty extraction fields mean "
            '"not found in the examined sections", not "not reported by the study".'
        ),
        "",
    ]
    return lines


def _render_relations(relations: list[dict]) -> list[str]:
    lines = [
        "## How new findings relate to stored findings",
        "",
        (
            "*Deterministic comparison of structured fields: same intervention, endpoint domain "
            'and evidence basis, then the reported significance. "Challenges" is a contradiction '
            "candidate, not a confirmed conflict.*"
        ),
        "",
    ]
    if not relations:
        return lines + [
            (
                "No new accepted finding with an intervention, endpoint domain and "
                "evidence basis to compare."
            ),
            "",
        ]
    for relation, title in RELATIONS:
        items = [item for item in relations if item["relation"] == relation]
        if not items:
            continue
        lines += [f"### {title}", ""]
        for item in items:
            new = item["new"]
            others = "; ".join(
                f"{other['identifier']} ({_cell(other['significance'])})"
                for other in item["existing"]
            )
            lines.append(
                f"- {new['identifier']}: {item['intervention']} / {item['endpoint_domain']} / "
                f'{item["evidence_basis"]}, endpoint "{_cell(new["endpoint"])}", reported '
                f"significance: {_cell(new['significance'])}"
                + (f". Stored: {others}" if others else "")
            )
        lines.append("")
    return lines


def _render_events(events: list[dict]) -> list[str]:
    lines = ["## Materiality events", ""]
    if not events:
        return lines + ["No materiality rule matched this week.", ""]
    lines += [
        "| Rule | Subject | Status | Escalation run | Cost |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {event['rule_id']} | {_cell(event['subject'])} | "
        f"{event['status']}{': ' + event['reason'] if event.get('reason') else ''} | "
        f"{event.get('run_id') or ''} | "
        + (f"${event['cost_usd']:.4f}" if event.get("cost_usd") is not None else "")
        + " |"
        for event in events
    ]
    return lines + [""]


def _render_coverage(results: dict, config) -> list[str]:
    from .runner import SOURCE_LABELS

    windows = results["windows"]["windows"]
    lines = [
        "## Coverage",
        "",
        (
            "Absence of results means these searches found nothing in their window, not that "
            "nothing was published."
        ),
        "",
        "| Source | Window | Status | Results | New | Note |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for source in config.sources:
        window = windows[source]
        poll = results["trials"] if source == "clinicaltrials" else results["poll"]["polls"][source]
        span = f"{_when(window['start'])} to {_when(window['end'])}"
        if source == "ctis":
            span = "all records for the condition"
        if source == "clinicaltrials":
            span = "all records for the condition, plus tracked trials"
        note = poll.get("error") or ("first poll" if window["first_poll"] else "")
        lines.append(
            f"| {SOURCE_LABELS[source]} | {span} | {poll['status']} | {poll.get('results', 0)} "
            f"| {len(poll.get('new', []))} | {_cell(note) if note else ''} |"
        )
    lines += [
        "",
        (
            f"Query: `{config.disease.watch.pubmed_query}`; condition: `{config.disease.watch.condition}`. Windows overlap the "
            f"previous poll by {config.overlap_days} days to catch late indexing. Watermarks "
            "advance only for sources that succeeded, so a failed source is polled again from "
            "its last successful window."
        ),
        "",
    ]
    return lines
