"""Summarize step: write AI notes for the articles readers are most likely to open.

Order: each section's Top 10 first, then the rest by ranking score. Articles that already
have a summary are skipped, and one that failed 3 times is left alone.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.collectors.text import clean_text
from app.pipeline.export import build_export
from app.summarize.article_text import fetch_article_text
from app.summarize.base import ProviderUnavailable, QuotaExceeded, Summarizer, SummarizerError

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
MIN_ARTICLE_TEXT = 300  # below this the page text is too thin; use the feed excerpt too


@dataclass
class SummarizeReport:
    done: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    stopped: str | None = None


def pending_articles(conn: sqlite3.Connection, limit: int) -> list[dict]:
    data = build_export(conn)
    ids = [a["id"] for a in data["articles"]]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    pending = {
        r["id"]
        for r in conn.execute(
            f"SELECT id FROM articles WHERE id IN ({marks}) AND summary IS NULL AND summary_attempts < ?",
            (*ids, MAX_ATTEMPTS),
        )
    }
    order = sorted(
        (a for a in data["articles"] if a["id"] in pending),
        key=lambda a: (a["top_rank"] is None, a["top_rank"] or 0, -a["score"]),
    )
    return order[:limit]


def summarize_articles(
    conn: sqlite3.Connection,
    summarizer: Summarizer,
    client: httpx.Client,
    limit: int = 20,
    delay: float = 6.0,
) -> SummarizeReport:
    report = SummarizeReport()
    for n, a in enumerate(pending_articles(conn, limit)):
        if n and delay:
            time.sleep(delay)  # stay under the free tier's requests-per-minute limit
        page = fetch_article_text(client, a["url"])
        excerpt = clean_text(conn.execute("SELECT snippet FROM articles WHERE id = ?", (a["id"],)).fetchone()[0])
        basis = "article" if len(page) >= MIN_ARTICLE_TEXT else "excerpt"
        text = page if basis == "article" else "\n".join(t for t in (excerpt or a["snippet"], page) if t)
        if len(text) < 40:
            text = a["title"]
        try:
            s = summarizer.summarize(a["title"], a["source"], text)
        except (QuotaExceeded, ProviderUnavailable) as e:
            # Out of quota, or every model overloaded: stop and retry next run, without
            # counting it against the article.
            report.stopped = str(e)
            break
        except (SummarizerError, httpx.HTTPError) as e:
            conn.execute("UPDATE articles SET summary_attempts = summary_attempts + 1 WHERE id = ?", (a["id"],))
            conn.commit()
            report.failed.append((a["title"], str(e)[:200]))
            continue
        s.basis = basis
        conn.execute(
            "UPDATE articles SET summary = ?, importance = ?, summary_model = ?, summarized_at = ?, "
            "status = 'summarized', summary_attempts = summary_attempts + 1 WHERE id = ?",
            (s.to_json(), s.importance, s.model, datetime.now(timezone.utc).isoformat(), a["id"]),
        )
        conn.commit()
        report.done.append(a["title"])
        log.info("summarized [%s] %s", s.importance, a["title"])
    return report
