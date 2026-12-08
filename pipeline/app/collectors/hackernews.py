"""Hacker News collector using the free Algolia search API (no key needed)."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from app.collectors.text import clean_text
from app.models import FetchResult, RawArticle, Source


def fetch_hackernews(client: httpx.Client, source: Source) -> FetchResult:
    seen: set[str] = set()
    items: list[RawArticle] = []
    for query in source.queries or ("",):
        params = {
            "query": query,
            "tags": "story",
            "hitsPerPage": source.max_items,
        }
        if source.min_points:
            params["numericFilters"] = f"points>={source.min_points}"
        resp = client.get(source.url, params=params)
        resp.raise_for_status()
        for hit in resp.json().get("hits", []):
            article = parse_hit(hit)
            if article and article.url not in seen:
                seen.add(article.url)
                items.append(article)
    return FetchResult(items=items)


def parse_hit(hit: dict) -> RawArticle | None:
    url = hit.get("url")
    title = clean_text(hit.get("title"), max_len=300)
    if not url or not title:  # "Ask HN" posts have no external link
        return None
    created = hit.get("created_at_i")
    return RawArticle(
        url=url,
        title=title,
        author=hit.get("author"),
        published_at=datetime.fromtimestamp(created, tz=timezone.utc) if created else None,
        snippet=clean_text(hit.get("story_text")),
        popularity=hit.get("points"),
    )
