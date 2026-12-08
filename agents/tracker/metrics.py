"""Cost, latency, token and tool-call tracking for one run.

A `RunMetrics` is passed as a LangChain callback, so every model call made during the run
is counted, whichever node made it. Tool calls are recorded too: the evaluation suite
uses them for tool-call accuracy and trajectory checks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

# USD per 1M tokens (input, output) at paid-tier list prices, so the free tier's
# "would have cost" is visible. Update if prices change.
PRICES = {
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.0),
    "fake": (0.0, 0.0),
}


def price_for(model: str) -> tuple[float, float]:
    for name, p in sorted(PRICES.items(), key=lambda kv: -len(kv[0])):
        if model.startswith(name) or name in model:
            return p
    return (0.0, 0.0)


@dataclass
class ModelUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


@dataclass
class RunMetrics(BaseCallbackHandler):
    run_id: str = ""
    kind: str = ""
    started: float = field(default_factory=time.perf_counter)
    finished: float | None = None
    models: dict[str, ModelUsage] = field(default_factory=dict)
    node_seconds: dict[str, float] = field(default_factory=dict)
    # Ordered trajectory: ("node", name) and ("tool", name) events
    trajectory: list[tuple[str, str]] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cache_hit: bool = False
    _llm_start: dict[UUID, tuple[float, str]] = field(default_factory=dict)

    # LangChain callback hooks -------------------------------------------------
    def on_chat_model_start(self, serialized: dict, messages: Any, *, run_id: UUID, **kw: Any) -> None:
        model = (kw.get("metadata") or {}).get("ls_model_name") or (kw.get("invocation_params") or {}).get("model", "?")
        self._llm_start[run_id] = (time.perf_counter(), str(model))

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kw: Any) -> None:
        start, model = self._llm_start.pop(run_id, (time.perf_counter(), "?"))
        in_tok = out_tok = 0
        for gens in response.generations:
            for g in gens:
                usage = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                in_tok += usage.get("input_tokens", 0)
                out_tok += usage.get("output_tokens", 0)
                meta = getattr(getattr(g, "message", None), "response_metadata", None) or {}
                model = meta.get("model_name") or model
        self.add_llm(model, in_tok, out_tok, time.perf_counter() - start)

    # Direct API -----------------------------------------------------------------
    def add_llm(self, model: str, input_tokens: int, output_tokens: int, seconds: float) -> None:
        u = self.models.setdefault(model, ModelUsage())
        p_in, p_out = price_for(model)
        u.calls += 1
        u.input_tokens += input_tokens
        u.output_tokens += output_tokens
        u.cost_usd += (input_tokens * p_in + output_tokens * p_out) / 1_000_000
        u.seconds += seconds

    def node(self, name: str, seconds: float) -> None:
        self.trajectory.append(("node", name))
        self.node_seconds[name] = self.node_seconds.get(name, 0.0) + seconds

    def tool(self, name: str, args: dict, ok: bool, seconds: float, error: str = "") -> None:
        self.trajectory.append(("tool", name))
        self.tool_calls.append({"name": name, "args": args, "ok": ok, "seconds": round(seconds, 3), "error": error})

    def finish(self) -> "RunMetrics":
        self.finished = time.perf_counter()
        return self

    def summary(self) -> dict:
        end = self.finished or time.perf_counter()
        return {
            "run_id": self.run_id,
            "kind": self.kind,
            "latency_s": round(end - self.started, 3),
            "cache_hit": self.cache_hit,
            "llm_calls": sum(u.calls for u in self.models.values()),
            "input_tokens": sum(u.input_tokens for u in self.models.values()),
            "output_tokens": sum(u.output_tokens for u in self.models.values()),
            "cost_usd": round(sum(u.cost_usd for u in self.models.values()), 6),
            "by_model": {m: vars(u) | {"cost_usd": round(u.cost_usd, 6)} for m, u in self.models.items()},
            "node_seconds": {k: round(v, 3) for k, v in self.node_seconds.items()},
            "tool_calls": self.tool_calls,
            "trajectory": [f"{k}:{n}" for k, n in self.trajectory],
            "errors": self.errors,
        }


class timed:
    """`with timed(metrics, "reader"):` records how long a node took."""

    def __init__(self, metrics: RunMetrics | None, name: str):
        self.metrics, self.name = metrics, name

    def __enter__(self):
        self.t = time.perf_counter()
        return self

    def __exit__(self, *exc):
        if self.metrics:
            self.metrics.node(self.name, time.perf_counter() - self.t)
        return False
