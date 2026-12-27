from datetime import date
from xml.etree import ElementTree

from ..http import HttpGateway
from ..models import SourceRecord

PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def search(
    gateway: HttpGateway, query: str, limit: int = 12, api_key: str | None = None
) -> list[SourceRecord]:
    auth = {"api_key": api_key} if api_key else {}
    ids = gateway.get(
        f"{PUBMED}/esearch.fcgi",
        {
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": limit,
            **auth,
        },
    ).json()["esearchresult"]["idlist"]
    if not ids:
        return []
    return parse_efetch(
        gateway.get(
            f"{PUBMED}/efetch.fcgi",
            {
                "db": "pubmed",
                "id": ",".join(ids),
                "retmode": "xml",
                **auth,
            },
        ).content
    )


EFETCH_BATCH = 200


def recent(
    gateway: HttpGateway,
    query: str,
    start: date,
    end: date,
    api_key: str | None = None,
    max_results: int = 1000,
) -> list[SourceRecord]:
    """Records first entered in PubMed (Entrez date) between `start` and `end`, inclusive.

    Raises instead of truncating when the window holds more than `max_results` records.
    """
    if start > end:
        raise ValueError("The window start must not be after its end")
    auth = {"api_key": api_key} if api_key else {}
    result = gateway.get(
        f"{PUBMED}/esearch.fcgi",
        {
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": max_results,
            "datetype": "edat",
            "mindate": start.strftime("%Y/%m/%d"),
            "maxdate": end.strftime("%Y/%m/%d"),
            **auth,
        },
    ).json()["esearchresult"]
    if int(result["count"]) > max_results:
        raise ValueError(
            f"PubMed has {result['count']} records for {start}..{end}; narrow the window."
        )
    ids, studies = result["idlist"], []
    for offset in range(0, len(ids), EFETCH_BATCH):
        batch = ids[offset : offset + EFETCH_BATCH]
        studies.extend(
            parse_efetch(
                gateway.get(
                    f"{PUBMED}/efetch.fcgi",
                    {"db": "pubmed", "id": ",".join(batch), "retmode": "xml", **auth},
                ).content
            )
        )
    return studies


def parse_efetch(xml: bytes) -> list[SourceRecord]:
    root = ElementTree.fromstring(xml)
    studies = []
    for record in root.findall("PubmedArticle"):
        citation = record.find("MedlineCitation")
        pmid = citation.findtext("PMID")
        title = citation.find("Article/ArticleTitle")
        abstract = citation.findall("Article/Abstract/AbstractText")
        studies.append(
            SourceRecord(
                title="".join(title.itertext()),
                source="PubMed",
                pmid=pmid,
                doi=record.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']"),
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                abstract="\n".join("".join(section.itertext()) for section in abstract) or None,
            )
        )
    return studies
