"""Readable text from untrusted HTML, using only the standard library.

The text is data for storage and excerpt verification, never instructions.
"""

from html.parser import HTMLParser

SKIPPED = frozenset(
    {"script", "style", "noscript", "template", "svg", "nav", "form", "button", "iframe"}
)
BLOCKS = frozenset(
    {
        "p", "div", "section", "article", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
        "blockquote", "figcaption", "table", "tr", "br", "header", "footer", "main",
    }
)  # fmt: skip


class _Extractor(HTMLParser):
    def __init__(self, container: str | None):
        super().__init__(convert_charrefs=True)
        self.container = container
        # None: whole document. Otherwise "before", "inside" or "after" the first container.
        self.state = "inside" if container is None else "before"
        self.nest = 0  # open container elements, to find the matching end tag
        self.skip: list[str] = []  # open skipped elements
        self.blocks: list[list[str]] = [[]]
        self.meta: dict[str, str] = {}
        self.h1: list[str] = []
        self.in_h1 = False

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            values = dict(attrs)
            key = values.get("property") or values.get("name")
            if key and values.get("content") is not None:
                self.meta.setdefault(key, values["content"])
            return
        if tag == "h1":
            self.in_h1 = True
        if tag == self.container and self.state != "after":
            self.state = "inside"
            self.nest += 1
        if self.state != "inside":
            return
        if tag in SKIPPED:
            self.skip.append(tag)
        if tag in BLOCKS:
            self.blocks.append([])

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_h1 = False
        if self.state != "inside":
            return
        if self.skip and tag == self.skip[-1]:
            self.skip.pop()
        if tag in BLOCKS:
            self.blocks.append([])
        if tag == self.container:
            self.nest -= 1
            if self.nest == 0:
                self.state = "after"  # ignore the rest of the page

    def handle_data(self, data):
        if self.in_h1:
            self.h1.append(data)
        if self.state == "inside" and not self.skip:
            self.blocks[-1].append(data)


def extract(html: str, container: str | None = None) -> tuple[str | None, dict[str, str], str]:
    """Return (text, meta tags, first h1 text).

    Text comes from the first `container` element, or the whole document when `container`
    is None. Paragraphs are separated by blank lines.
    """
    parser = _Extractor(container)
    parser.feed(html)
    parser.close()
    paragraphs = [" ".join("".join(block).split()) for block in parser.blocks]
    text = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
    return text or None, parser.meta, " ".join("".join(parser.h1).split())
