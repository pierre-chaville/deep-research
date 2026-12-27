from dataclasses import dataclass
from xml.etree import ElementTree

from .models import SourceRecord


@dataclass(frozen=True)
class Passage:
    locator: str
    text: str
    url: str
    quantitative: bool = False
    # Part of the source this passage belongs to (StudyExtraction.examined_sections).
    section: str = "abstract"


def abstract_passages(study: SourceRecord) -> list[Passage]:
    if not study.abstract:
        return []
    if study.trial_id:
        return [
            Passage("Brief summary", study.abstract, str(study.url), section="registry_summary")
        ]
    return [Passage("Abstract", study.abstract, str(study.url))]


def full_text_passages(xml: str, study: SourceRecord, pmcid: str) -> list[Passage]:
    root = ElementTree.fromstring(xml)
    article_ids = {
        (node.get("pub-id-type"), (node.text or "").strip().lower())
        for node in root.findall("./front/article-meta/article-id")
    }
    if not (
        (study.pmid and ("pmid", study.pmid) in article_ids)
        or (study.doi and ("doi", study.doi.lower()) in article_ids)
    ):
        raise ValueError("The full text does not match the snapshot PMID or DOI.")
    url = f"https://europepmc.org/articles/{pmcid}"
    passages = []
    for index, paragraph in enumerate(root.findall("./body//p"), start=1):
        if text := "".join(paragraph.itertext()).strip():
            passages.append(Passage(f"Full text paragraph {index}", text, url, section="full_text"))
    for table_index, table in enumerate(root.findall("./body//table-wrap"), start=1):
        caption = " ".join(
            "".join(node.itertext()).strip() for node in table if node.tag in {"label", "caption"}
        )
        headers = [
            " | ".join("".join(cell.itertext()).strip() for cell in row)
            for row in table.findall("./table/thead/tr")
        ]
        rows = table.findall("./table/tbody/tr") or table.findall("./table/tr")
        for row_index, row in enumerate(rows, start=1):
            values = " | ".join("".join(cell.itertext()).strip() for cell in row)
            text = "\n".join(filter(None, [caption, *headers, values]))
            if values:
                passages.append(
                    Passage(
                        f"Table {table_index}, row {row_index}",
                        text,
                        url,
                        True,
                        "full_text_tables",
                    )
                )
    return passages


def trial_passages(payload: dict, study: SourceRecord) -> list[Passage]:
    protocol = payload["protocolSection"]
    if protocol["identificationModule"]["nctId"] != study.trial_id:
        raise ValueError("The registry response does not match the snapshot trial ID.")
    # Exclude contacts, locations, and other administrative data from the model input.
    modules = (
        "descriptionModule",
        "eligibilityModule",
        "designModule",
        "armsInterventionsModule",
        "outcomesModule",
    )
    passages = []
    url = str(study.url)
    for module in modules:
        if module in protocol:
            passages.extend(_registry_fields(protocol[module], f"protocolSection/{module}", url))
    if "resultsSection" in payload:
        for module in ("outcomeMeasuresModule", "baselineCharacteristicsModule"):
            if module in payload["resultsSection"]:
                passages.extend(
                    _registry_fields(
                        payload["resultsSection"][module], f"resultsSection/{module}", url
                    )
                )
    return passages


def _registry_fields(value, path: str, url: str) -> list[Passage]:
    if isinstance(value, dict):
        return [
            passage
            for key, child in value.items()
            for passage in _registry_fields(child, f"{path}/{key}", url)
        ]
    if isinstance(value, list):
        return [
            passage
            for index, child in enumerate(value)
            for passage in _registry_fields(child, f"{path}/{index}", url)
        ]
    if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip():
        results = path.startswith("resultsSection/")
        section = "registry_results" if results else "registry_protocol"
        return [Passage(path, str(value), url, results, section)]
    return []
