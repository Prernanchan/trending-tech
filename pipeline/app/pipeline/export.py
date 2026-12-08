"""Export step: write the website's JSON data from the database."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from app.collectors.text import clean_text
from app.models import SECTION_MAX_AGE_DAYS

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "web" / "src" / "data" / "articles.json"
PER_SECTION_LIMIT = 150


def _domain(url: str) -> str:
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _section_rows(conn: sqlite3.Connection, section: str, days: int, limit: int):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return conn.execute(
        """
        SELECT a.id, a.title, a.url, a.author, a.published_at, a.fetched_at, a.snippet,
               a.category, a.matched_keywords, s.name AS source, s.section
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


def build_export(conn: sqlite3.Connection, limit: int = PER_SECTION_LIMIT) -> dict:
    articles = []
    for section, days in SECTION_MAX_AGE_DAYS.items():
        for r in _section_rows(conn, section, days, limit):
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
                    "snippet": clean_text(r["snippet"]),
                    "category": r["category"],
                    "keywords": json.loads(r["matched_keywords"] or "[]")[:5],
                }
            )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "section": dict(Counter(a["section"] for a in articles)),
            "category": dict(Counter(a["category"] for a in articles)),
        },
        "sources": sorted({a["source"] for a in articles}),
        "articles": articles,
    }


def write_export(conn: sqlite3.Connection, out: Path = DEFAULT_OUT) -> dict:
    data = build_export(conn)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data
