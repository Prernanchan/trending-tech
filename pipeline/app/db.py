"""Database access. Local SQLite file now; Turso (libSQL, same SQL) in Phase 4."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    url             TEXT NOT NULL,
    type            TEXT NOT NULL,
    category        TEXT NOT NULL,
    section         TEXT NOT NULL DEFAULT 'news',
    weight          REAL NOT NULL DEFAULT 1.0,
    active          INTEGER NOT NULL DEFAULT 1,
    etag            TEXT,
    last_modified   TEXT,
    last_fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS articles (
    id               INTEGER PRIMARY KEY,
    source_id        INTEGER NOT NULL REFERENCES sources(id),
    url              TEXT NOT NULL,
    url_hash         TEXT NOT NULL UNIQUE,
    title            TEXT NOT NULL,
    author           TEXT,
    published_at     TEXT,
    fetched_at       TEXT NOT NULL,
    snippet          TEXT,
    category         TEXT,
    matched_keywords TEXT,
    popularity       INTEGER,
    -- new | summarized | failed | skipped (off-topic)
    status           TEXT NOT NULL DEFAULT 'new'
);
CREATE INDEX IF NOT EXISTS idx_articles_status    ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_published ON articles(published_at);

CREATE TABLE IF NOT EXISTS fetch_log (
    id          INTEGER PRIMARY KEY,
    source_id   INTEGER NOT NULL REFERENCES sources(id),
    fetched_at  TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    seen        INTEGER NOT NULL DEFAULT 0,
    added       INTEGER NOT NULL DEFAULT 0,
    skipped     INTEGER NOT NULL DEFAULT 0,
    error       TEXT
);
"""


# Columns added after the first release: (table, column, definition).
MIGRATIONS = [
    ("sources", "section", "TEXT NOT NULL DEFAULT 'news'"),
    ("sources", "weight", "REAL NOT NULL DEFAULT 1.0"),
    ("articles", "popularity", "INTEGER"),
    # AI summary (Phase 3): JSON {text, key_points, why_it_matters, basis}
    ("articles", "summary", "TEXT"),
    ("articles", "importance", "INTEGER"),
    ("articles", "summary_model", "TEXT"),
    ("articles", "summarized_at", "TEXT"),
    ("articles", "summary_attempts", "INTEGER NOT NULL DEFAULT 0"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, definition in MIGRATIONS:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.commit()


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn
