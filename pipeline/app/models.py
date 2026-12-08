"""Plain data objects shared between pipeline steps."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Category = Literal["ai", "semiconductor", "both"]
Section = Literal["research", "industry", "news"]

# How far back to keep and show items, per section. Research labs and company
# blogs post less often than news sites, so they get a longer window.
SECTION_MAX_AGE_DAYS: dict[str, int] = {"research": 14, "industry": 14, "news": 7}


@dataclass(frozen=True)
class Source:
    name: str
    type: Literal["rss", "hackernews", "hf_papers"]
    url: str
    category: Category
    section: Section = "news"
    filter: bool = True          # require a topic keyword match to keep an item
    active: bool = True
    max_items: int = 30
    queries: tuple[str, ...] = ()  # used by the hackernews collector
    min_points: int = 0           # used by the hackernews collector
    max_age_days: int | None = None  # overrides the section default
    weight: float = 1.0           # ranking boost: official/important sources > 1, firehoses < 1

    @property
    def age_limit_days(self) -> int:
        return self.max_age_days or SECTION_MAX_AGE_DAYS[self.section]


@dataclass(frozen=True)
class RawArticle:
    url: str
    title: str
    author: str | None = None
    published_at: datetime | None = None
    snippet: str = ""
    popularity: int | None = None  # HF upvotes or HN points, when the source has them


@dataclass
class FetchResult:
    items: list[RawArticle] = field(default_factory=list)
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
