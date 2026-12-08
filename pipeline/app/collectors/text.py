"""Small text helpers for cleaning feed content."""

from __future__ import annotations

import html
import re

_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
# WordPress feeds append "The post <title> appeared first on <site>."
# arXiv feeds start with "arXiv:2612.08011v1 Announce Type: new Abstract:"
_ARXIV_PREFIX_RE = re.compile(r"^arXiv:\S+\s+Announce Type:\s*[\w-]+\s+Abstract:\s*", re.IGNORECASE)
_WP_FOOTER_RE = re.compile(r"\s*The post .{0,300}? appeared first on .{0,100}?\.?\s*$")


def clean_text(value: str | None, max_len: int = 500) -> str:
    """Strip HTML tags and entities, collapse whitespace, truncate at a word boundary."""
    if not value:
        return ""
    text = _TAG_RE.sub(" ", value)
    text = html.unescape(text)
    text = _SPACE_RE.sub(" ", text).strip()
    text = _WP_FOOTER_RE.sub("", text)
    text = _ARXIV_PREFIX_RE.sub("", text)
    if len(text) > max_len:
        cut = text[:max_len].rsplit(" ", 1)[0]
        text = cut.rstrip(" ,.;:") + "…"
    return text
