"""Export step: write the website's JSON data from the database."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from app.collectors.text import clean_text

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "web" / "src" / "data" / "articles.json"


def _domain(url: str) -> str:
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def build_export(conn: sqlite3.Connection, days: int = 7, limit: int = 300) -> dict:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """
        SELECT a.id, a.title, a.url, a.author, a.published_at, a.fetched_at, a.snippet,
               a.category, a.matched_keywords, s.name AS source
        FROM articles a JOIN sources s ON s.id = a.source_id
        WHERE a.status != 'skipped'
          AND COALESCE(a.published_at, a.fetched_at) >= ?
        ORDER BY COALESCE(a.published_at, a.fetched_at) DESC
        LIMIT ?
        """,
        (cutoff, limit),
    ).fetchall()

    articles = [
        {
            "id": r["id"],
            "title": r["title"],
            "url": r["url"],
            "domain": _domain(r["url"]),
            "source": r["source"],
            "author": r["author"],
            "published_at": r["published_at"] or r["fetched_at"],
            "snippet": clean_text(r["snippet"]),
            "category": r["category"],
            "keywords": json.loads(r["matched_keywords"] or "[]")[:5],
        }
        for r in rows
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": dict(Counter(a["category"] for a in articles)),
        "sources": sorted({a["source"] for a in articles}),
        "articles": articles,
    }


def write_export(conn: sqlite3.Connection, out: Path = DEFAULT_OUT) -> dict:
    data = build_export(conn)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data
