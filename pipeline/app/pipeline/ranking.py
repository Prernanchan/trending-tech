"""Rank articles so readers see what matters first.

score = source weight × freshness × (1 + coverage bonus) × (1 + popularity bonus)

- coverage:   how many *different* sources ran the same story (grouped by title overlap;
              Phase 5 will replace this with embeddings)
- popularity: Hugging Face upvotes / Hacker News points, log-scaled
- freshness:  exponential decay with a per-section half-life
- weight:     per-source, from sources.yaml
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime

# Hours after which an item's freshness halves. News ages fast, research slowly.
HALF_LIFE_HOURS = {"news": 30, "industry": 96, "research": 72}
# Popularity at which the bonus reaches 1.0 (HF upvotes are smaller numbers than HN points).
POPULARITY_REF = {"hf_papers": 50, "default": 300}
# How the AI's 1-5 importance rating scales the score (unrated = 1.0).
IMPORTANCE_FACTOR = {1: 0.5, 2: 0.75, 3: 1.0, 4: 1.25, 5: 1.5}
TOP_N = 10
MAX_PER_SOURCE = 2  # keep the top list varied

_WORD_RE = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")
STOPWORDS = set(
    """
    the and for with from into onto over under about after before this that these those its
    are was were has have had will can could would should may might new news how why what
    when where who which your our their his her you they them than then just more most
    also not but all any one two get gets got make makes made use uses using used via
    says said report reports now here out off way inside amid first week year today
    """.split()
)


@dataclass
class Item:
    id: int
    title: str
    source: str
    source_type: str
    section: str
    published_at: datetime
    weight: float = 1.0
    popularity: int | None = None
    # AI importance rating 1-5 (None until summarized); 3 is neutral
    importance: int | None = None
    tokens: frozenset[str] = field(default_factory=frozenset)
    cluster: int = -1
    coverage: int = 1
    score: float = 0.0


def title_tokens(title: str) -> frozenset[str]:
    words = _WORD_RE.findall(title.lower())
    return frozenset(w for w in words if w not in STOPWORDS and (len(w) >= 3 or any(c.isdigit() for c in w)))


def same_story(a: frozenset[str], b: frozenset[str]) -> bool:
    if not a or not b:
        return False
    shared = len(a & b)
    return shared >= 3 and shared / min(len(a), len(b)) >= 0.5


def cluster_items(items: list[Item], window_hours: float = 72) -> None:
    """Group items about the same story (union-find). Sets .cluster and .coverage."""
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(items):
        if not a.tokens:
            a.tokens = title_tokens(a.title)
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            if a.source == b.source:
                continue
            if abs((a.published_at - b.published_at).total_seconds()) > window_hours * 3600:
                continue
            if same_story(a.tokens, b.tokens):
                parent[find(i)] = find(j)

    sources_per_cluster: dict[int, set[str]] = {}
    for i, item in enumerate(items):
        item.cluster = find(i)
        sources_per_cluster.setdefault(item.cluster, set()).add(item.source)
    for item in items:
        item.coverage = len(sources_per_cluster[item.cluster])


def score_item(item: Item, now: datetime) -> float:
    age_h = max((now - item.published_at).total_seconds() / 3600, 0)
    freshness = 0.5 ** (age_h / HALF_LIFE_HOURS.get(item.section, 48))
    coverage_bonus = 1.0 * min(item.coverage - 1, 4)
    ref = POPULARITY_REF.get(item.source_type, POPULARITY_REF["default"])
    pop_bonus = min(math.log1p(item.popularity) / math.log1p(ref), 1.5) if item.popularity else 0.0
    importance = IMPORTANCE_FACTOR.get(item.importance, 1.0)
    return item.weight * freshness * (1 + coverage_bonus) * (1 + pop_bonus) * importance


def rank(items: list[Item], now: datetime) -> None:
    cluster_items(items)
    for item in items:
        item.score = score_item(item, now)


def top_picks(items: list[Item], n: int = TOP_N, max_per_source: int = MAX_PER_SOURCE) -> list[Item]:
    """Highest-scoring items: one per story, at most `max_per_source` from any one source."""
    picks: list[Item] = []
    seen: set[int] = set()
    per_source: dict[str, int] = {}
    for item in sorted(items, key=lambda x: x.score, reverse=True):
        if item.cluster in seen or per_source.get(item.source, 0) >= max_per_source:
            continue
        seen.add(item.cluster)
        per_source[item.source] = per_source.get(item.source, 0) + 1
        picks.append(item)
        if len(picks) == n:
            break
    return picks
