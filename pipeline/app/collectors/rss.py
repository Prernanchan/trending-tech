"""RSS / Atom collector, with conditional requests so unchanged feeds cost nothing."""

from __future__ import annotations

from datetime import datetime, timezone

import feedparser
import httpx

from app.collectors.text import clean_text
from app.models import FetchResult, RawArticle, Source


def fetch_rss(
    client: httpx.Client,
    source: Source,
    etag: str | None = None,
    last_modified: str | None = None,
) -> FetchResult:
    headers = {}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    resp = client.get(source.url, headers=headers)
    if resp.status_code == 304:
        return FetchResult(not_modified=True, etag=etag, last_modified=last_modified)
    resp.raise_for_status()

    return FetchResult(
        items=parse_feed(resp.content, source.max_items),
        etag=resp.headers.get("ETag"),
        last_modified=resp.headers.get("Last-Modified"),
    )


def parse_feed(content: bytes, max_items: int = 30) -> list[RawArticle]:
    feed = feedparser.parse(content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"Could not parse feed: {feed.get('bozo_exception')}")

    # Some feeds (e.g. OpenAI's) aren't sorted newest-first; sort before limiting.
    entries = sorted(
        feed.entries,
        key=lambda e: _entry_datetime(e) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    items: list[RawArticle] = []
    for entry in entries[:max_items]:
        url = (entry.get("link") or "").strip()
        title = clean_text(entry.get("title"), max_len=300)
        if not url or not title:
            continue
        items.append(
            RawArticle(
                url=url,
                title=title,
                author=clean_text(entry.get("author"), max_len=200) or None,
                published_at=_entry_datetime(entry),
                snippet=clean_text(entry.get("summary") or entry.get("description")),
            )
        )
    return items


def _entry_datetime(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed = entry.get(key)
        if parsed:
            return datetime(*parsed[:6], tzinfo=timezone.utc)
    return None
