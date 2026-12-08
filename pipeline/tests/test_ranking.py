from datetime import datetime, timedelta, timezone

from app.db import connect
from app.models import RawArticle, Source
from app.pipeline.collect import SourceReport, store_items
from app.pipeline.export import build_export
from app.pipeline.ranking import Item, rank, same_story, title_tokens, top_picks
from app.sources import sync_sources

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)


def make(id, title, source, hours_ago=1, section="news", weight=1.0, popularity=None, source_type="rss"):
    return Item(id=id, title=title, source=source, source_type=source_type, section=section,
                published_at=NOW - timedelta(hours=hours_ago), weight=weight, popularity=popularity)


def test_same_story_matches_rewordings_but_not_loose_overlap():
    a = title_tokens("Nvidia unveils Rubin GPU platform at CES keynote")
    b = title_tokens("At CES, Nvidia shows off its Rubin GPU platform")
    c = title_tokens("Nvidia stock falls as GPU demand cools")
    assert same_story(a, b)
    assert not same_story(a, c)


def test_story_covered_by_many_sources_outranks_single_source_story():
    items = [
        make(1, "TSMC starts 2nm mass production in Taiwan", "TechCrunch"),
        make(2, "TSMC begins 2nm mass production in Taiwan fabs", "The Verge"),
        make(3, "TSMC kicks off mass production of 2nm chips in Taiwan", "EE Times"),
        make(4, "Startup releases a small open-source coding model", "TechCrunch"),
    ]
    rank(items, NOW)
    assert items[0].coverage == 3 and items[3].coverage == 1
    assert items[0].score > items[3].score
    picks = top_picks(items, 10)
    # one pick per story: the three TSMC articles collapse into one
    assert len(picks) == 2


def test_freshness_popularity_and_weight_all_matter():
    old = make(1, "Paper alpha", "A", hours_ago=96)
    fresh = make(2, "Paper beta", "B", hours_ago=1)
    popular = make(3, "Paper gamma", "C", hours_ago=1, popularity=200, source_type="hf_papers")
    official = make(4, "Paper delta", "D", hours_ago=1, weight=1.4)
    rank([old, fresh, popular, official], NOW)
    assert fresh.score > old.score
    assert popular.score > fresh.score
    assert official.score > fresh.score


def test_duplicate_from_hacker_news_carries_its_points_to_the_stored_story():
    conn = connect(":memory:")
    tc = Source(name="TC", type="rss", url="https://tc", category="ai", filter=False)
    hn = Source(name="HN", type="hackernews", url="https://hn", category="both", filter=False)
    ids = sync_sources(conn, [tc, hn])
    now = datetime.now(timezone.utc)
    store_items(conn, ids["TC"], tc, [RawArticle(url="https://tc.com/a", title="OpenAI ships agent", published_at=now)],
                SourceReport(name="TC"))
    store_items(conn, ids["HN"], hn, [RawArticle(url="https://tc.com/a?utm_source=hn", title="OpenAI ships agent",
                                                 published_at=now, popularity=420)], SourceReport(name="HN"))
    assert conn.execute("SELECT popularity FROM articles").fetchone()[0] == 420

    data = build_export(conn)
    assert data["articles"][0]["top_rank"] == 1
    assert data["home_top"] == [data["articles"][0]["id"]]


def test_top_picks_limits_items_per_source():
    items = [make(i, f"Unique headline number {i} about chips", "SemiEng") for i in range(5)]
    items.append(make(99, "Other outlet reports on memory prices", "EE Times", hours_ago=10))
    rank(items, NOW)
    picks = top_picks(items, 10)
    assert sum(p.source == "SemiEng" for p in picks) == 2
    assert any(p.source == "EE Times" for p in picks)
