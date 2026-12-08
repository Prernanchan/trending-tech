"""Hugging Face Daily Papers: the research papers the AI community is reading today.

Free public API, no key needed. Papers link to arXiv so they dedupe with arXiv feeds.
"""

from __future__ import annotations

from datetime import datetime

import httpx

from app.collectors.text import clean_text
from app.models import FetchResult, RawArticle, Source


def fetch_hf_papers(client: httpx.Client, source: Source) -> FetchResult:
    resp = client.get(source.url)
    resp.raise_for_status()
    entries = resp.json()
    # Most-upvoted first, so the limit keeps the papers people care about most.
    entries.sort(key=lambda e: (e.get("paper") or {}).get("upvotes") or 0, reverse=True)
    items = [a for a in (parse_entry(e) for e in entries) if a]
    return FetchResult(items=items[: source.max_items])


def parse_entry(entry: dict) -> RawArticle | None:
    paper = entry.get("paper") or {}
    paper_id = paper.get("id")
    title = clean_text(paper.get("title") or entry.get("title"), max_len=300)
    if not paper_id or not title:
        return None
    authors = [a.get("name") for a in paper.get("authors", []) if a.get("name")]
    author = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "") if authors else None
    return RawArticle(
        url=f"https://arxiv.org/abs/{paper_id}",
        title=title,
        author=author,
        published_at=_parse_time(entry.get("publishedAt") or paper.get("publishedAt")),
        snippet=clean_text(paper.get("ai_summary") or paper.get("summary") or entry.get("summary")),
        popularity=paper.get("upvotes"),
    )


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
