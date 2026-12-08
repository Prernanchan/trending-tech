"""Collect step: fetch every active source, dedup, filter by topic, store."""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx

from app.collectors import fetch_source
from app.config import Settings
from app.models import RawArticle, Source
from app.pipeline.dedup import normalize_url, url_hash
from app.pipeline.topics import classify

log = logging.getLogger(__name__)


@dataclass
class SourceReport:
    name: str
    ok: bool = True
    seen: int = 0
    added: int = 0
    skipped: int = 0
    duplicates: int = 0
    too_old: int = 0
    not_modified: bool = False
    error: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def store_items(
    conn: sqlite3.Connection,
    source_id: int,
    source: Source,
    items: list[RawArticle],
    report: SourceReport,
    max_age_days: int | None = None,
) -> None:
    """Insert new articles. Off-topic ones are stored as 'skipped' so they're never re-checked."""
    cutoff = _now() - timedelta(days=max_age_days or source.age_limit_days)
    fetched_at = _now().isoformat()
    for item in items:
        report.seen += 1
        if item.published_at and item.published_at < cutoff:
            report.too_old += 1
            continue
        category, keywords = classify(item.title, item.snippet, source.category, source.filter)
        status = "new" if category else "skipped"
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO articles
                (source_id, url, url_hash, title, author, published_at, fetched_at,
                 snippet, category, matched_keywords, popularity, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                normalize_url(item.url),
                url_hash(item.url),
                item.title,
                item.author,
                item.published_at.isoformat() if item.published_at else None,
                fetched_at,
                item.snippet,
                category,
                json.dumps(keywords),
                item.popularity,
                status,
            ),
        )
        if cur.rowcount == 0:
            report.duplicates += 1
            # e.g. a Hacker News post linking to a TechCrunch story we already have:
            # keep the story, but remember how popular it is.
            if item.popularity:
                conn.execute(
                    "UPDATE articles SET popularity = MAX(COALESCE(popularity, 0), ?) WHERE url_hash = ?",
                    (item.popularity, url_hash(item.url)),
                )
        elif status == "new":
            report.added += 1
        else:
            report.skipped += 1


def collect_source(
    conn: sqlite3.Connection,
    client: httpx.Client,
    source: Source,
    source_id: int,
    settings: Settings,
) -> SourceReport:
    report = SourceReport(name=source.name)
    row = conn.execute(
        "SELECT etag, last_modified FROM sources WHERE id = ?", (source_id,)
    ).fetchone()
    try:
        result = fetch_source(client, source, row["etag"], row["last_modified"])
        report.not_modified = result.not_modified
        store_items(conn, source_id, source, result.items, report)
        conn.execute(
            "UPDATE sources SET etag = ?, last_modified = ?, last_fetched_at = ? WHERE id = ?",
            (result.etag, result.last_modified, _now().isoformat(), source_id),
        )
    except Exception as exc:  # one broken feed must never stop the whole run
        conn.rollback()
        report.ok = False
        report.error = f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}"[:300]
        log.warning("Source %s failed: %s", source.name, report.error)

    conn.execute(
        """
        INSERT INTO fetch_log (source_id, fetched_at, ok, seen, added, skipped, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (source_id, _now().isoformat(), int(report.ok), report.seen,
         report.added, report.skipped, report.error),
    )
    conn.commit()
    return report


def collect_all(
    conn: sqlite3.Connection,
    sources: list[Source],
    source_ids: dict[str, int],
    settings: Settings,
) -> list[SourceReport]:
    reports = []
    with httpx.Client(
        timeout=settings.request_timeout,
        follow_redirects=True,
        headers={"User-Agent": settings.user_agent},
    ) as client:
        for source in sources:
            if not source.active:
                continue
            log.info("Fetching %s", source.name)
            reports.append(collect_source(conn, client, source, source_ids[source.name], settings))
    return reports
