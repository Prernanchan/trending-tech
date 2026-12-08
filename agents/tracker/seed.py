"""Export the pipeline's recent articles to agents/data/seed_papers.jsonl (stdlib only).

The deployed backend has no pipeline database, so CI ships this file with the Space and
the API loads it into long-term memory at startup.

    python agents/tracker/seed.py [pipeline_db] [out_file]
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = AGENTS_DIR.parent / "pipeline" / "data" / "dev.db"
DEFAULT_OUT = AGENTS_DIR / "data" / "seed_papers.jsonl"


def export(db: Path = DEFAULT_DB, out: Path = DEFAULT_OUT, days: int = 14, limit: int = 400) -> int:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """SELECT a.title, a.url, a.author, a.published_at, a.snippet, a.summary, s.name src
           FROM articles a JOIN sources s ON s.id = a.source_id
           WHERE a.status != 'skipped' AND s.active = 1 AND COALESCE(a.published_at, a.fetched_at) >= ?
           ORDER BY a.published_at DESC LIMIT ?""",
        (cutoff, limit),
    ).fetchall()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            summary = ""
            if r["summary"]:
                try:
                    summary = json.loads(r["summary"]).get("text", "")
                except (json.JSONDecodeError, AttributeError):
                    pass
            f.write(json.dumps({"url": r["url"], "title": r["title"], "authors": r["author"] or "",
                                "published": r["published_at"] or "", "abstract": (r["snippet"] or "")[:1500],
                                "summary": summary, "source": r["src"]}, ensure_ascii=False) + "\n")
    conn.close()
    return len(rows)


if __name__ == "__main__":
    db = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT
    print(f"Exported {export(db, out)} articles to {out}")
