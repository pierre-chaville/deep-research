"""Rett Syndrome Research Trust (reverserett.org): news, press releases and the cures roadmap.

The sitemap lists every page with its last modification date, so it is the change feed.
Changed pages are fetched as HTML and reduced to readable text.
"""

from datetime import date, datetime
from xml.etree import ElementTree

import httpx

from ..http import HttpGateway
from ..models import OrgUpdate
from .html_text import extract

RSRT = "https://reverserett.org"
SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
# (path prefix, kind, include the section's own index page)
SECTIONS = (
    ("/news/articles/", "news", False),
    ("/news/press-releases/", "press_release", False),
    ("/cures/", "research_program", True),
)


def pages(gateway: HttpGateway) -> list[tuple[str, date | None, str]]:
    """(url, lastmod, kind) for every page in a tracked section of the sitemap."""
    root = ElementTree.fromstring(gateway.get(f"{RSRT}/sitemap.xml").content)
    found = []
    for node in root.findall("sm:url", SITEMAP_NS):
        url = (node.findtext("sm:loc", namespaces=SITEMAP_NS) or "").strip()
        lastmod = (node.findtext("sm:lastmod", namespaces=SITEMAP_NS) or "").strip()
        path = httpx.URL(url).path
        for prefix, kind, include_index in SECTIONS:
            if path.startswith(prefix) and (include_index or path != prefix):
                found.append((url, date.fromisoformat(lastmod[:10]) if lastmod else None, kind))
                break
    return found


def updates(
    gateway: HttpGateway, since: date | None = None, max_pages: int = 50
) -> list[OrgUpdate]:
    """Pages modified on or after `since` (all tracked pages when None).

    Pages without a sitemap date are always included, since their age is unknown.
    """
    changed = [
        page for page in pages(gateway) if since is None or page[1] is None or page[1] >= since
    ]
    if len(changed) > max_pages:
        raise ValueError(
            f"{len(changed)} RSRT pages changed since {since}; raise max_pages or use a later date."
        )
    return [parse_page(gateway.get(url).text, url, kind) for url, _, kind in changed]


def parse_page(html: str, url: str, kind: str) -> OrgUpdate:
    text, meta, h1 = extract(html, "article")
    if text is None:
        text, meta, h1 = extract(html, "main")
    title = meta.get("og:title") or h1
    if not title:
        raise ValueError(f"No title found on {url}")
    updated = meta.get("og:updated_time")
    return OrgUpdate(
        source="RSRT",
        external_id=httpx.URL(url).path.strip("/"),
        kind=kind,
        url=url,
        title=title,
        modified=datetime.fromisoformat(updated) if updated else None,
        text=text,
    )
