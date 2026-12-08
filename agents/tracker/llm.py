"""Model routing: a cheap model for easy steps and a strong one for hard steps.

    llm.invoke("cheap", messages)              # grading, routing, query rewriting
    llm.invoke("strong", messages, tools=...)  # reading papers, writing, answering
    llm.json("cheap", system, user, Schema)    # validated JSON, repaired once if invalid

Every call goes through `_call`, which adds a timeout and retries and reports
tokens, cost and latency to the run's callbacks (RunMetrics, Langfuse).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any, Literal, TypeVar

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from pydantic import BaseModel, ValidationError

from tracker.config import Settings

log = logging.getLogger(__name__)
Tier = Literal["cheap", "strong"]
T = TypeVar("T", bound=BaseModel)

# Which tier each step uses. Kept in one place so the routing is easy to see and change.
ROUTING: dict[str, Tier] = {
    "supervisor": "cheap",
    "searcher": "cheap",
    "guard": "cheap",
    "route_question": "cheap",
    "grade": "cheap",
    "rewrite": "cheap",
    "grounded": "cheap",
    "judge": "strong",
    "reader": "strong",
    "writer": "strong",
    "answer": "strong",
}


class LLMError(Exception):
    pass


# ---------------------------------------------------------------- fake model for offline use
Responder = Callable[[list[BaseMessage], dict], AIMessage | str]


class RuleBasedChatModel(BaseChatModel):
    """A chat model whose replies come from a Python function: used by tests and offline demos."""

    responder: Any
    model_name: str = "fake"

    @property
    def _llm_type(self) -> str:
        return "rule-based-fake"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any):
        return self.bind(tools=list(tools), **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        out = self.responder(messages, kwargs)
        msg = out if isinstance(out, AIMessage) else AIMessage(content=out)
        text_in = sum(len(str(m.content)) for m in messages)
        msg.usage_metadata = {
            "input_tokens": text_in // 4,
            "output_tokens": len(str(msg.content)) // 4 + 1,
            "total_tokens": text_in // 4 + len(str(msg.content)) // 4 + 1,
        }
        msg.response_metadata = {"model_name": self.model_name}
        return ChatResult(generations=[ChatGeneration(message=msg)])


# ---------------------------------------------------------------- router
class LLM:
    def __init__(
        self,
        settings: Settings,
        callbacks: list[BaseCallbackHandler] | None = None,
        responder: Responder | None = None,
    ):
        self.settings = settings
        self.callbacks = list(callbacks or [])
        self._models: dict[Tier, BaseChatModel] = {}
        self._responder = responder

    def with_callbacks(self, callbacks: list[BaseCallbackHandler]) -> "LLM":
        clone = LLM(self.settings, self.callbacks + callbacks, self._responder)
        clone._models = self._models
        return clone

    def model_name(self, tier: Tier) -> str:
        if self.settings.llm_provider == "fake":
            return f"fake-{tier}"
        return self.settings.cheap_model if tier == "cheap" else self.settings.strong_model

    def chat_model(self, tier: Tier) -> BaseChatModel:
        if tier not in self._models:
            if self.settings.llm_provider == "fake":
                from tracker.fake_brain import default_responder

                self._models[tier] = RuleBasedChatModel(
                    responder=self._responder or default_responder, model_name=self.model_name(tier)
                )
            elif self.settings.llm_provider == "gemini":
                from langchain_google_genai import ChatGoogleGenerativeAI

                if not self.settings.gemini_api_key:
                    raise LLMError("GEMINI_API_KEY is not set")
                self._models[tier] = ChatGoogleGenerativeAI(
                    model=self.model_name(tier),
                    google_api_key=self.settings.gemini_api_key,
                    temperature=0.2,
                    timeout=self.settings.llm_timeout_s,
                    max_retries=0,  # retries are handled in _call
                )
            else:
                raise LLMError(f"unknown LLM_PROVIDER {self.settings.llm_provider!r}")
        return self._models[tier]

    def _call(self, tier: Tier, messages: list[BaseMessage], tools: Sequence[BaseTool] | None, step: str) -> AIMessage:
        model = self.chat_model(tier)
        runnable = model.bind_tools(list(tools)) if tools else model
        config = {"callbacks": self.callbacks, "run_name": step, "metadata": {"step": step, "tier": tier}}
        last: Exception | None = None
        for attempt in range(3):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(runnable.invoke, messages, config)
                try:
                    return future.result(timeout=self.settings.llm_timeout_s)
                except FutureTimeout:
                    last = LLMError(f"{step}: model call timed out after {self.settings.llm_timeout_s}s")
                except Exception as e:  # network / quota / server errors
                    last = e
                    if "PERMISSION_DENIED" in str(e) or "API key not valid" in str(e):
                        break
            wait = 2 ** attempt * (10 if "429" in str(last) or "RESOURCE_EXHAUSTED" in str(last) else 1)
            log.warning("%s attempt %d failed (%s); retrying in %ss", step, attempt + 1, last, wait)
            time.sleep(wait)
        raise LLMError(f"{step} failed after retries: {last}")

    def invoke(self, step: str, messages: list[BaseMessage], tools: Sequence[BaseTool] | None = None) -> AIMessage:
        return self._call(ROUTING.get(step, "cheap"), messages, tools, step)

    def text(self, step: str, system: str, user: str) -> str:
        msg = self.invoke(step, [SystemMessage(f"[task:{step}] {system}"), HumanMessage(user)])
        return content_text(msg)

    def json(self, step: str, system: str, user: str, schema: type[T]) -> T:
        """Ask for JSON matching `schema`; on invalid output, show the error and ask once more."""
        fields = json.dumps(schema.model_json_schema().get("properties", {}))
        messages: list[BaseMessage] = [
            SystemMessage(f"[task:{step}] {system}\nReply with one JSON object only, with these fields: {fields}"),
            HumanMessage(user),
        ]
        for attempt in range(2):
            reply = self.invoke(step, messages)
            raw = content_text(reply)
            try:
                return schema.model_validate(parse_json(raw))
            except (ValueError, ValidationError) as e:
                if attempt == 1:
                    raise LLMError(f"{step}: invalid JSON from model after repair: {e}") from e
                messages += [reply, HumanMessage(f"That was not valid JSON for the schema ({e}). Reply again with JSON only.")]
        raise AssertionError("unreachable")


def content_text(msg: BaseMessage) -> str:
    c = msg.content
    if isinstance(c, list):  # Gemini can return a list of content parts
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in c)
    return str(c)


def parse_json(raw: str) -> Any:
    raw = raw.strip()
    m = re.search(r"\{.*\}|\[.*\]", raw, re.S)
    if not m:
        raise ValueError(f"no JSON found in {raw[:80]!r}")
    return json.loads(m.group(0))
