from xml.etree import ElementTree

from ..http import HttpGateway
from ..models import Study

PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def search(gateway: HttpGateway, query: str, limit: int = 12) -> list[Study]:
    ids = gateway.get(
        f"{PUBMED}/esearch.fcgi",
        {
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": limit,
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
            },
        ).content
    )


def parse_efetch(xml: bytes) -> list[Study]:
    root = ElementTree.fromstring(xml)
    studies = []
    for record in root.findall("PubmedArticle"):
        citation = record.find("MedlineCitation")
        pmid = citation.findtext("PMID")
        title = citation.find("Article/ArticleTitle")
        abstract = citation.findall("Article/Abstract/AbstractText")
        studies.append(
            Study(
                title="".join(title.itertext()),
                source="PubMed",
                pmid=pmid,
                doi=record.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']"),
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                abstract="\n".join("".join(section.itertext()) for section in abstract) or None,
            )
        )
    return studies
