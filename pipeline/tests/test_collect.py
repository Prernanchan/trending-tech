from datetime import datetime, timedelta, timezone

from app.collectors.hackernews import parse_hit
from app.collectors.rss import parse_feed
from app.db import connect
from app.models import RawArticle, Source
from app.pipeline.collect import SourceReport, store_items
from app.sources import sync_sources

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Test</title>
  <item>
    <title>TSMC unveils &lt;b&gt;2nm&lt;/b&gt; roadmap</title>
    <link>https://example.com/tsmc?utm_source=rss</link>
    <description>&lt;p&gt;The chipmaker said &amp;amp; more.&lt;/p&gt;</description>
    <pubDate>Mon, 07 Dec 2026 10:00:00 GMT</pubDate>
    <author>Jane Doe</author>
  </item>
  <item><title>No link here</title></item>
</channel></rss>"""


def test_parse_feed_cleans_html_and_skips_items_without_link():
    items = parse_feed(RSS)
    assert len(items) == 1
    item = items[0]
    assert item.title == "TSMC unveils 2nm roadmap"
    assert item.snippet == "The chipmaker said & more."
    assert item.published_at == datetime(2026, 12, 7, 10, tzinfo=timezone.utc)


def test_parse_hn_hit_skips_ask_hn():
    assert parse_hit({"title": "Ask HN: anything?", "url": None}) is None
    hit = parse_hit({"title": "Nvidia earnings", "url": "https://x.com/n", "created_at_i": 0})
    assert hit is not None and hit.url == "https://x.com/n"


def test_store_items_dedups_filters_and_drops_old():
    conn = connect(":memory:")
    source = Source(name="S", type="rss", url="https://s", category="semiconductor", filter=True)
    ids = sync_sources(conn, [source])
    now = datetime.now(timezone.utc)
    items = [
        RawArticle(url="https://a.com/x?utm_source=1", title="Intel ships new CPU", published_at=now),
        RawArticle(url="https://www.a.com/x/", title="Intel ships new CPU (dup)", published_at=now),
        RawArticle(url="https://a.com/y", title="Best garden chairs", published_at=now),
        RawArticle(url="https://a.com/z", title="Old GPU news", published_at=now - timedelta(days=30)),
    ]
    report = SourceReport(name="S")
    store_items(conn, ids["S"], source, items, report, max_age_days=7)

    assert (report.seen, report.added, report.duplicates, report.skipped, report.too_old) == (4, 1, 1, 1, 1)
    rows = conn.execute("SELECT title, status FROM articles ORDER BY id").fetchall()
    assert [(r["title"], r["status"]) for r in rows] == [
        ("Intel ships new CPU", "new"),
        ("Best garden chairs", "skipped"),
    ]


def test_clean_text_removes_wordpress_footer():
    from app.collectors.text import clean_text
    assert clean_text("<p>Big news.</p> The post Big news appeared first on Site.") == "Big news."


def test_clean_text_removes_arxiv_prefix():
    from app.collectors.text import clean_text
    raw = "arXiv:2612.08011v1 Announce Type: new Abstract: An agent can return a plausible answer."
    assert clean_text(raw) == "An agent can return a plausible answer."
