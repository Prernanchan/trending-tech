"""Plain data objects shared between pipeline steps."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Category = Literal["ai", "semiconductor", "both"]


@dataclass(frozen=True)
class Source:
    name: str
    type: Literal["rss", "hackernews"]
    url: str
    category: Category
    filter: bool = True          # require a topic keyword match to keep an item
    active: bool = True
    max_items: int = 30
    queries: tuple[str, ...] = ()  # used by the hackernews collector
    min_points: int = 0           # used by the hackernews collector


@dataclass(frozen=True)
class RawArticle:
    url: str
    title: str
    author: str | None = None
    published_at: datetime | None = None
    snippet: str = ""


@dataclass
class FetchResult:
    items: list[RawArticle] = field(default_factory=list)
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
