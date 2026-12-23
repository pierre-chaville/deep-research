"""Hard budgets for a research run, shared by the orchestrator, sub-agents and tools.

- Below 80 %: normal. From 80 %: tool results carry a warning.
- From 100 %: expansion tools and `task` refuse with BudgetExhausted; the orchestrator must
  synthesize.
- From 110 % (cost or wall clock): `BudgetMiddleware` ends the graph before the next model
  call, and the runner writes the deterministic fallback report.
"""

import threading
import time
from typing import Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage
from pydantic import Field

from ..llm import prices
from ..models import Record

WARN, EXHAUSTED, HARD_STOP = 0.8, 1.0, 1.1


class BudgetExhausted(Exception):
    """A hard budget is spent; no further expansion."""


class BudgetLimits(Record):
    max_minutes: float = Field(default=45, gt=0)
    max_cost_usd: float = Field(default=5.0, gt=0)
    max_api_calls: int = Field(default=600, gt=0)
    max_depth: int = Field(default=3, ge=1, le=5)
    max_spawns: int = Field(default=24, ge=1)


class BudgetGuard:
    def __init__(self, limits: BudgetLimits, spent: dict | None = None, clock=time.monotonic):
        self.limits = limits
        self.clock = clock
        self.lock = threading.Lock()
        spent = spent or {}
        # Elapsed time carries over on resume; the clock restarts now.
        self.prior_seconds = spent.get("seconds", 0.0)
        self.started = clock()
        self.cost_usd = spent.get("cost_usd", 0.0)
        self.cost_unknown_calls = spent.get("cost_unknown_calls", 0)
        self.input_tokens = spent.get("input_tokens", 0)
        self.output_tokens = spent.get("output_tokens", 0)
        self.prior_api_calls = spent.get("api_calls", 0)
        self.spawns = spent.get("spawns", 0)
        self.cost_by_model: dict[str, float] = dict(spent.get("cost_by_model", {}))
        self.api_calls_fn = lambda: 0

    def seconds(self) -> float:
        return self.prior_seconds + self.clock() - self.started

    def api_calls(self) -> int:
        return self.prior_api_calls + self.api_calls_fn()

    def fractions(self) -> dict[str, float]:
        return {
            "wall_clock": self.seconds() / 60 / self.limits.max_minutes,
            "cost": self.cost_usd / self.limits.max_cost_usd,
            "api_calls": self.api_calls() / self.limits.max_api_calls,
            "spawns": self.spawns / self.limits.max_spawns,
        }

    def level(self) -> float:
        return max(self.fractions().values())

    def hard_stop(self) -> str | None:
        fractions = self.fractions()
        for name in ("cost", "wall_clock"):
            if fractions[name] >= HARD_STOP:
                return f"hard budget stop: {name} at {fractions[name]:.0%}"
        return None

    def check(self, kinds: tuple[str, ...] = ("wall_clock", "cost", "api_calls")) -> str | None:
        """Raise BudgetExhausted if a relevant budget is spent; return a warning near it."""
        fractions = self.fractions()
        spent = [name for name in kinds if fractions[name] >= EXHAUSTED]
        if spent:
            raise BudgetExhausted(
                f"Budget exhausted ({', '.join(spent)}). Stop expanding: record what is "
                "verified, list unexplored frontier items, and write the report."
            )
        near = [f"{name} {fractions[name]:.0%}" for name in kinds if fractions[name] >= WARN]
        return f"Budget warning: {', '.join(near)} used." if near else None

    def spawn(self) -> None:
        with self.lock:
            self.check(("wall_clock", "cost", "api_calls", "spawns"))
            self.spawns += 1

    def record_model_call(self, model: str, message: AIMessage) -> None:
        usage = message.usage_metadata or {}
        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)
        cost = message.response_metadata.get("cost")
        if not isinstance(cost, (int, float)) or isinstance(cost, bool):
            price = prices().get(model)
            cost = (
                (input_tokens * price["input"] + output_tokens * price.get("output", 0)) / 1e6
                if price
                else None
            )
        with self.lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            if cost is None:
                self.cost_unknown_calls += 1
            else:
                self.cost_usd += cost
                self.cost_by_model[model] = self.cost_by_model.get(model, 0.0) + cost

    def snapshot(self) -> dict[str, Any]:
        return {
            "limits": self.limits.model_dump(),
            "seconds": round(self.seconds(), 1),
            "cost_usd": round(self.cost_usd, 6),
            "cost_unknown_calls": self.cost_unknown_calls,
            "cost_by_model": {k: round(v, 6) for k, v in self.cost_by_model.items()},
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "api_calls": self.api_calls(),
            "spawns": self.spawns,
            "fractions": {k: round(v, 3) for k, v in self.fractions().items()},
        }


class BudgetMiddleware(AgentMiddleware):
    """Counts every model call of the agent it is attached to and stops at 110 %."""

    def __init__(self, guard: BudgetGuard, model: str, label: str):
        super().__init__()
        self.guard = guard
        self.model = model
        self.label = label

    @property
    def name(self) -> str:  # one instance per agent; names must be unique per agent
        return f"BudgetMiddleware[{self.label}]"

    @hook_config(can_jump_to=["end"])
    def before_model(self, state, runtime) -> dict[str, Any] | None:
        if self.guard.hard_stop():
            return {"jump_to": "end"}
        return None

    def after_model(self, state, runtime) -> dict[str, Any] | None:
        messages = state.get("messages", [])
        if messages and isinstance(messages[-1], AIMessage):
            self.guard.record_model_call(self.model, messages[-1])
        return None
