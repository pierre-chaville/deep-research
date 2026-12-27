"""Module B job: embed stored passages for semantic search.

Only `evidence_passage` text is embedded: public source text. Never route other data,
such as IRSF Natural History Study exports, through this job.
"""

import hashlib
from dataclasses import dataclass

from .database import passages_without_embedding, save_embeddings
from .llm import EMBEDDING_DIMENSIONS, OpenRouter, Usage

# Short registry fields ("RANDOMIZED", "18 Years") add noise, not meaning.
MIN_EMBED_CHARACTERS = 40
# Gemini embeddings accept about 2,048 tokens; longer passages are embedded from their start.
MAX_EMBED_CHARACTERS = 6_000


@dataclass(frozen=True)
class EmbedSummary:
    embedded: int
    requests: int
    usage: Usage


def embedding_input(text: str) -> str:
    return text[:MAX_EMBED_CHARACTERS]


def embed_pending(
    db_url: str,
    llm: OpenRouter,
    model: str,
    limit: int = 500,
    batch: int = 64,
    dimensions: int = EMBEDDING_DIMENSIONS,
) -> EmbedSummary:
    rows = passages_without_embedding(db_url, model, MIN_EMBED_CHARACTERS, limit)
    usage, requests = Usage(), 0
    for start in range(0, len(rows), batch):
        chunk = rows[start : start + batch]
        texts = [embedding_input(text) for _, text in chunk]
        vectors, call_usage = llm.embed(model, texts, dimensions)
        usage += call_usage
        requests += 1
        save_embeddings(
            db_url,
            model,
            dimensions,
            [
                (passage_id, hashlib.sha256(text.encode()).hexdigest(), vector)
                for (passage_id, _), text, vector in zip(chunk, texts, vectors, strict=True)
            ],
        )
    return EmbedSummary(len(rows), requests, usage)
