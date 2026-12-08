"""Export step: write the website's JSON data from the database."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from app.collectors.text import clean_text
from app.models import SECTION_MAX_AGE_DAYS
from app.pipeline.ranking import Item, rank, top_picks

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "web" / "src" / "data" / "articles.json"
PER_SECTION_LIMIT = 150
HOME_TOP_N = 5


def _domain(url: str) -> str:
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _summary(r: sqlite3.Row) -> dict | None:
    """The AI notes {text, key_points, why_it_matters, basis, model}, or None if not written yet."""
    if not r["summary"]:
        return None
    try:
        s = json.loads(r["summary"])
    except json.JSONDecodeError:
        return None
    return {
        "text": s.get("text", ""),
        "key_points": s.get("key_points", []),
        "why_it_matters": s.get("why_it_matters", ""),
        "basis": s.get("basis", "article"),
        "model": r["summary_model"] or "",
    }


def _section_rows(conn: sqlite3.Connection, section: str, days: int, limit: int):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return conn.execute(
        """
        SELECT a.id, a.title, a.url, a.author, a.published_at, a.fetched_at, a.snippet,
               a.category, a.matched_keywords, a.popularity,
               a.summary, a.importance, a.summary_model,
               s.name AS source, s.section, s.type AS source_type, s.weight
        FROM articles a JOIN sources s ON s.id = a.source_id
        WHERE a.status != 'skipped'
          AND s.section = ?
          AND s.active = 1
          AND COALESCE(a.published_at, a.fetched_at) >= ?
        ORDER BY COALESCE(a.published_at, a.fetched_at) DESC
        LIMIT ?
        """,
        (section, cutoff, limit),
    ).fetchall()


def build_export(conn: sqlite3.Connection, limit: int = PER_SECTION_LIMIT, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    rows = [r for section, days in SECTION_MAX_AGE_DAYS.items() for r in _section_rows(conn, section, days, limit)]

    items = [
        Item(
            id=r["id"],
            title=r["title"],
            source=r["source"],
            source_type=r["source_type"],
            section=r["section"],
            published_at=datetime.fromisoformat(r["published_at"] or r["fetched_at"]),
            weight=r["weight"],
            popularity=r["popularity"],
            importance=r["importance"],
        )
        for r in rows
    ]
    rank(items, now)
    by_id = {i.id: i for i in items}

    # Other outlets that ran the same story, shown as "also covered by".
    members: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        members.setdefault(by_id[r["id"]].cluster, []).append(r)

    top_rank: dict[int, int] = {}
    for section in SECTION_MAX_AGE_DAYS:
        for pos, item in enumerate(top_picks([i for i in items if i.section == section]), start=1):
            top_rank[item.id] = pos
    home_top = [i.id for i in top_picks(items, HOME_TOP_N)]

    def useful(text: str) -> bool:
        return len(text) > 40 and not text.startswith(("http://", "https://"))

    articles = []
    for r in rows:
        item = by_id[r["id"]]
        snippet = clean_text(r["snippet"])
        if not useful(snippet):
            # e.g. a Hacker News post with no text: borrow another outlet's excerpt of the same story
            others = [clean_text(m["snippet"]) for m in members[item.cluster] if m["id"] != r["id"]]
            snippet = next((o for o in others if useful(o)), "")
        also: list[dict] = []
        for m in members[item.cluster]:
            if m["source"] != r["source"] and all(x["source"] != m["source"] for x in also):
                also.append({"source": m["source"], "url": m["url"]})
        articles.append(
            {
                "id": r["id"],
                "title": r["title"],
                "url": r["url"],
                "domain": _domain(r["url"]),
                "source": r["source"],
                "section": r["section"],
                "author": r["author"],
                "published_at": r["published_at"] or r["fetched_at"],
                "snippet": snippet,
                "category": r["category"],
                "keywords": json.loads(r["matched_keywords"] or "[]")[:5],
                "score": round(item.score, 4),
                "top_rank": top_rank.get(r["id"]),
                "coverage": item.coverage,
                "popularity": r["popularity"],
                "also_covered_by": also[:6],
                "importance": r["importance"],
                "summary": _summary(r),
            }
        )

    sections: dict[str, int] = {}
    for a in articles:
        sections[a["section"]] = sections.get(a["section"], 0) + 1
    return {
        "generated_at": now.isoformat(),
        "counts": {"section": sections, "summarized": sum(1 for a in articles if a["summary"])},
        "home_top": home_top,
        "sources": sorted({a["source"] for a in articles}),
        "articles": articles,
    }


def write_export(conn: sqlite3.Connection, out: Path = DEFAULT_OUT) -> dict:
    data = build_export(conn)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data
