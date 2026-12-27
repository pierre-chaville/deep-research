"""Quote verification: is an excerpt really in the source text, and where?

An exact substring match is tried first. If it fails, quote and text are both normalized
(NFKC, typographic quotes and dashes unified, soft hyphens dropped, whitespace collapsed) and
matched again, once with words hyphenated across a line break rejoined and once with the
hyphen kept. Offsets always refer to the original, unnormalized text.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

QUOTES = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "′": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‟": '"',
        "″": '"',
        "«": '"',
        "»": '"',
        # Hyphens, figure dash, en and em dashes, minus signs.
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "―": "-",
        "−": "-",
        "﹘": "-",
        "﹣": "-",
        "－": "-",
    }
)
SOFT_HYPHEN = "­"
LINE_BREAK_HYPHEN = re.compile(r"(?<=\w)-[ \t]*\r?\n\s*(?=\w)")


class QuoteNotFound(ValueError):
    """The excerpt does not occur in the source text, even after normalization."""


@dataclass(frozen=True)
class QuoteMatch:
    verification: Literal["exact", "normalized"]
    start: int  # offsets into the original source text
    end: int


def verify_quote(quote: str, text: str) -> QuoteMatch:
    if not quote.strip():
        raise QuoteNotFound("The excerpt is empty.")
    if (start := text.find(quote)) >= 0:
        return QuoteMatch("exact", start, start + len(quote))
    for join_hyphens in (True, False):
        needle, _, _ = normalize(quote, join_hyphens)
        haystack, starts, ends = normalize(text, join_hyphens)
        if needle and (found := haystack.find(needle)) >= 0:
            return QuoteMatch("normalized", starts[found], ends[found + len(needle) - 1])
    raise QuoteNotFound("The excerpt does not occur in the cited source passage.")


def normalize(text: str, join_hyphens: bool = True) -> tuple[str, list[int], list[int]]:
    """Return the normalized text and, per output character, its original start and end."""
    removed = set()
    for match in LINE_BREAK_HYPHEN.finditer(text):
        # Drop the whole break when rejoining a word, otherwise keep only the hyphen.
        first = match.start() if join_hyphens else match.start() + 1
        removed.update(range(first, match.end()))
    chars, starts, ends = [], [], []
    position = 0
    while position < len(text):
        # Keep a base character with its combining marks so NFKC can compose them.
        end = position + 1
        while end < len(text) and unicodedata.combining(text[end]):
            end += 1
        cluster = "".join(
            char for index, char in enumerate(text[position:end], position) if index not in removed
        )
        for char in unicodedata.normalize("NFKC", cluster.replace(SOFT_HYPHEN, "")):
            char = char.translate(QUOTES)
            if char.isspace():
                if not chars or chars[-1] == " ":
                    continue
                char = " "
            chars.append(char)
            starts.append(position)
            ends.append(end)
        position = end
    if chars and chars[-1] == " ":
        chars.pop(), starts.pop(), ends.pop()
    return "".join(chars), starts, ends
