import sqlite3
from datetime import datetime, timezone

from app.collectors.hf_papers import parse_entry
from app.db import connect
from app.models import RawArticle, Source
from app.pipeline.collect import SourceReport, store_items
from app.pipeline.export import build_export
from app.sources import load_sources, sync_sources


def test_hf_entry_links_to_arxiv_and_abbreviates_authors():
    entry = {
        "publishedAt": "2026-12-07T10:00:00.000Z",
        "paper": {
            "id": "2612.00001",
            "title": "A Better Chip Placer",
            "summary": "We place chips.",
            "upvotes": 42,
            "authors": [{"name": n} for n in ["A", "B", "C", "D"]],
        },
    }
    item = parse_entry(entry)
    assert item.url == "https://arxiv.org/abs/2612.00001"
    assert item.author == "A, B, C et al."
    assert item.published_at == datetime(2026, 12, 7, 10, tzinfo=timezone.utc)
    assert parse_entry({"paper": {}}) is None


def test_section_defaults_to_news_and_is_validated(tmp_path):
    f = tmp_path / "s.yaml"
    f.write_text("sources:\n  - {name: X, type: rss, url: 'https://x', category: ai}\n")
    assert load_sources(f)[0].section == "news"
    f.write_text("sources:\n  - {name: X, type: rss, url: 'https://x', category: ai, section: blog}\n")
    try:
        load_sources(f)
    except ValueError as e:
        assert "section" in str(e)
    else:
        raise AssertionError("bad section accepted")


def test_old_database_gets_section_column(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE sources (id INTEGER PRIMARY KEY, name TEXT UNIQUE, url TEXT, "
                "type TEXT, category TEXT, active INTEGER DEFAULT 1)")
    old.commit()
    old.close()
    conn = connect(path)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(sources)")}
    assert "section" in cols


def test_export_groups_by_section_and_uses_section_age_limits():
    conn = connect(":memory:")
    research = Source(name="R", type="rss", url="https://r", category="ai", section="research", filter=False)
    news = Source(name="N", type="rss", url="https://n", category="ai", section="news", filter=False)
    ids = sync_sources(conn, [research, news])
    now = datetime.now(timezone.utc)
    ten_days_ago = now.replace(microsecond=0) - __import__("datetime").timedelta(days=10)
    for src in (research, news):
        store_items(conn, ids[src.name], src, [
            RawArticle(url=f"https://{src.name}/new", title="Fresh LLM result", published_at=now),
            RawArticle(url=f"https://{src.name}/old", title="Older LLM result", published_at=ten_days_ago),
        ], SourceReport(name=src.name))

    data = build_export(conn)
    got = sorted((a["section"], a["url"]) for a in data["articles"])
    # research keeps 14 days, news only 7: the 10-day-old news item is dropped at collect time
    assert got == [
        ("news", "https://n/new"),
        ("research", "https://r/new"),
        ("research", "https://r/old"),
    ]
    assert data["counts"]["section"] == {"research": 2, "news": 1}
