"""Collectors turn a Source into a list of RawArticle."""

from __future__ import annotations

import httpx

from app.collectors.hackernews import fetch_hackernews
from app.collectors.hf_papers import fetch_hf_papers
from app.collectors.rss import fetch_rss
from app.models import FetchResult, Source


def fetch_source(
    client: httpx.Client,
    source: Source,
    etag: str | None = None,
    last_modified: str | None = None,
) -> FetchResult:
    if source.type == "rss":
        return fetch_rss(client, source, etag, last_modified)
    if source.type == "hackernews":
        return fetch_hackernews(client, source)
    if source.type == "hf_papers":
        return fetch_hf_papers(client, source)
    raise ValueError(f"No collector for source type {source.type!r}")
