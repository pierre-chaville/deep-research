"""OpenRouter access for Module B: structured chat completions and embeddings.

Calls go through `HttpGateway`, so they are archived (and replayable) like source requests.
The API key travels only in a header, which never reaches archive keys or traces.
"""

import math
import tomllib
from dataclasses import dataclass
from functools import cache

from .database import ROOT, setting
from .http import HttpGateway

OPENROUTER = "https://openrouter.ai/api/v1"
DEFAULT_EXTRACTION_MODEL = "openai/gpt-6-luna"
DEFAULT_EMBEDDING_MODEL = "google/gemini-embedding-001"
DEFAULT_ORCHESTRATOR_MODEL = "openai/gpt-6.2-sol"
DEFAULT_SUBAGENT_MODEL = "openai/gpt-6-luna"


def research_models() -> dict[str, str]:
    """Research agent models: orchestrator and critic, then the other sub-agents."""
    return {
        "orchestrator": setting("GENE_RESEARCH_MODEL_ORCHESTRATOR") or DEFAULT_ORCHESTRATOR_MODEL,
        "subagent": setting("GENE_RESEARCH_MODEL_SUBAGENT") or DEFAULT_SUBAGENT_MODEL,
    }
# OpenRouter forwards `dimensions` for gemini-embedding-001 (checked 2026-12-23), so vectors
# fit a pgvector HNSW index on vector(1536).
EMBEDDING_DIMENSIONS = 1536


class LLMError(ValueError):
    """The provider's response is unusable."""


class LLMIncomplete(LLMError):
    """The model stopped early or refused. Keeps what came back for the quarantine record."""

    def __init__(self, message: str, content: str | None, usage: "Usage"):
        super().__init__(message)
        self.content = content
        self.usage = usage


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0  # None once any call's cost is unknown

    def __add__(self, other: "Usage") -> "Usage":
        cost = None if None in (self.cost_usd, other.cost_usd) else self.cost_usd + other.cost_usd
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens, cost
        )


@dataclass(frozen=True)
class Completion:
    content: str
    model: str  # model ID reported by the provider
    usage: Usage


@cache
def prices() -> dict[str, dict[str, float]]:
    """USD per million tokens from config/models.toml, used when no cost is reported."""
    with (ROOT / "config" / "models.toml").open("rb") as file:
        return tomllib.load(file)


def usage_from(body: dict, model: str) -> Usage:
    usage = body.get("usage") or {}
    input_tokens = usage.get("prompt_tokens") or 0
    output_tokens = usage.get("completion_tokens") or 0
    cost = usage.get("cost")
    if not isinstance(cost, (int, float)) or isinstance(cost, bool):
        price = prices().get(model)
        cost = (
            (input_tokens * price["input"] + output_tokens * price.get("output", 0)) / 1e6
            if price
            else None
        )
    return Usage(input_tokens, output_tokens, cost)


class OpenRouter:
    def __init__(self, gateway: HttpGateway, api_key: str):
        self.gateway = gateway
        self.headers = {"Authorization": f"Bearer {api_key}"}

    def chat(
        self,
        model: str,
        messages: list[dict],
        schema_name: str,
        schema: dict,
        max_completion_tokens: int = 4000,
    ) -> Completion:
        body = self.gateway.post(
            f"{OPENROUTER}/chat/completions",
            {
                "model": model,
                "messages": messages,
                "provider": {"require_parameters": True},
                "max_completion_tokens": max_completion_tokens,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
            },
            headers=self.headers,
        ).json()
        try:
            choice = body["choices"][0]
            message = choice["message"]
            usage = usage_from(body, model)
            content = message.get("content")
            if choice["finish_reason"] != "stop" or message.get("refusal"):
                raise LLMIncomplete(
                    f"The model did not complete (finish_reason {choice['finish_reason']!r}).",
                    content,
                    usage,
                )
            actual = body["model"]
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("OpenRouter returned an invalid chat completion.") from None
        if not isinstance(content, str) or not isinstance(actual, str) or not actual:
            raise LLMError("OpenRouter returned no content or did not identify the model.")
        return Completion(content, actual, usage)

    def embed(
        self, model: str, texts: list[str], dimensions: int = EMBEDDING_DIMENSIONS
    ) -> tuple[list[list[float]], Usage]:
        """Unit-length embeddings, in input order."""
        body = self.gateway.post(
            f"{OPENROUTER}/embeddings",
            {"model": model, "input": texts, "dimensions": dimensions},
            headers=self.headers,
        ).json()
        try:
            rows = sorted(body["data"], key=lambda row: row["index"])
            vectors = [row["embedding"] for row in rows]
        except (KeyError, TypeError):
            raise LLMError("OpenRouter returned an invalid embedding response.") from None
        if len(vectors) != len(texts) or any(len(vector) != dimensions for vector in vectors):
            raise LLMError("OpenRouter returned embeddings of the wrong count or size.")
        return [unit(vector) for vector in vectors], usage_from(body, model)


def unit(vector: list[float]) -> list[float]:
    # Truncated Gemini embeddings are not normalized; normalize for cosine distance.
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        raise LLMError("OpenRouter returned an all-zero embedding.")
    return [value / norm for value in vector]
