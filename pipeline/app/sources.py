"""Load sources.yaml and keep the sources table in sync with it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import yaml

from app.models import Source

VALID_TYPES = {"rss", "hackernews"}
VALID_CATEGORIES = {"ai", "semiconductor", "both"}


def load_sources(path: Path) -> list[Source]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = data.get("defaults", {})
    sources: list[Source] = []
    for raw in data.get("sources", []):
        entry = {**defaults, **raw}
        if entry.get("type") not in VALID_TYPES:
            raise ValueError(f"{entry.get('name')}: unknown type {entry.get('type')!r}")
        if entry.get("category") not in VALID_CATEGORIES:
            raise ValueError(f"{entry.get('name')}: unknown category {entry.get('category')!r}")
        sources.append(
            Source(
                name=entry["name"],
                type=entry["type"],
                url=entry["url"],
                category=entry["category"],
                filter=bool(entry.get("filter", True)),
                active=bool(entry.get("active", True)),
                max_items=int(entry.get("max_items", 30)),
                queries=tuple(entry.get("queries", ())),
                min_points=int(entry.get("min_points", 0)),
            )
        )
    names = [s.name for s in sources]
    if len(names) != len(set(names)):
        raise ValueError("Source names in sources.yaml must be unique")
    return sources


def sync_sources(conn: sqlite3.Connection, sources: list[Source]) -> dict[str, int]:
    """Upsert sources by name, deactivate ones removed from the file. Returns name -> id."""
    conn.execute("UPDATE sources SET active = 0")
    for s in sources:
        conn.execute(
            """
            INSERT INTO sources (name, url, type, category, active)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                url = excluded.url, type = excluded.type,
                category = excluded.category, active = excluded.active
            """,
            (s.name, s.url, s.type, s.category, int(s.active)),
        )
    conn.commit()
    return {row["name"]: row["id"] for row in conn.execute("SELECT id, name FROM sources")}
