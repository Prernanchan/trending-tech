"""Shared pieces of the AI summarizer: the result type, the prompt and response checking."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Protocol


class SummarizerError(Exception):
    """The model call failed or returned something unusable (this article only)."""


class ProviderUnavailable(SummarizerError):
    """The provider is overloaded or down right now (not the article's fault): don't count it as a failed attempt."""


class QuotaExceeded(SummarizerError):
    """The free-tier quota is used up; stop for this run and try again next run."""


@dataclass
class Summary:
    text: str
    key_points: list[str]
    why_it_matters: str
    importance: int  # 1 (minor) .. 5 (major)
    model: str = ""
    # "article" when the full page was read, "excerpt" when only the feed text was available
    basis: str = "article"
    extra: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {
                "text": self.text,
                "key_points": self.key_points,
                "why_it_matters": self.why_it_matters,
                "basis": self.basis,
            },
            ensure_ascii=False,
        )


class Summarizer(Protocol):
    name: str

    def summarize(self, title: str, source: str, text: str) -> Summary: ...


SYSTEM_PROMPT = """You write short, friendly study notes about technology articles for readers who follow \
AI and semiconductors. Use plain language a smart student would understand. Use ONLY facts in the \
provided text; never invent numbers, names or claims. If the text is thin, write less rather than guess."""

INSTRUCTIONS = """Write notes about this article as JSON with these fields:
- "summary": 2-3 sentences on what happened or what was found.
- "key_points": 2-4 short bullet points (under 20 words each) with the concrete details.
- "why_it_matters": one sentence on why this matters for the AI or chip industry.
- "importance": an integer 1-5 for how significant this is for the industry:
  5 = major (big launch, breakthrough, large deal or policy shift), 4 = notable,
  3 = useful/incremental, 2 = niche, 1 = minor, promotional or off-topic."""

# Shared JSON schema (Gemini and Cloudflare both accept this shape).
RESPONSE_FIELDS = {
    "summary": {"type": "string"},
    "key_points": {"type": "array", "items": {"type": "string"}},
    "why_it_matters": {"type": "string"},
    "importance": {"type": "integer"},
}
REQUIRED = ["summary", "key_points", "why_it_matters", "importance"]

MAX_INPUT_CHARS = 8000


def build_prompt(title: str, source: str, text: str) -> str:
    return f"{INSTRUCTIONS}\n\nTitle: {title}\nSource: {source}\n\nArticle text:\n{text[:MAX_INPUT_CHARS]}"


def _clean(s: object, limit: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    s = re.sub(r"^[-*•]\s*", "", s)
    return s[:limit]


def parse_response(raw: str | dict, model: str) -> Summary:
    """Validate the model's JSON; raise SummarizerError if it is unusable."""
    if isinstance(raw, str):
        raw = raw.strip()
        fenced = re.search(r"\{.*\}", raw, re.S)  # tolerate ```json fences or chatter
        try:
            data = json.loads(fenced.group(0) if fenced else raw)
        except (json.JSONDecodeError, AttributeError) as e:
            raise SummarizerError(f"model returned invalid JSON: {raw[:120]!r}") from e
    else:
        data = raw
    if not isinstance(data, dict):
        raise SummarizerError("model returned JSON that is not an object")

    text = _clean(data.get("summary"), 900)
    if len(text) < 20:
        raise SummarizerError("model returned an empty summary")
    points = data.get("key_points") or []
    if isinstance(points, str):
        points = [p for p in points.split("\n")]
    points = [_clean(p, 220) for p in points if _clean(p, 220)][:4]
    try:
        importance = int(data.get("importance", 3))
    except (TypeError, ValueError):
        importance = 3
    return Summary(
        text=text,
        key_points=points,
        why_it_matters=_clean(data.get("why_it_matters"), 400),
        importance=min(max(importance, 1), 5),
        model=model,
    )
