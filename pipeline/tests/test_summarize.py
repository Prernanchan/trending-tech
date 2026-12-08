import json
from datetime import datetime, timezone

import httpx
import pytest

from app.db import connect
from app.pipeline.export import build_export
from app.pipeline.summarize import summarize_articles
from app.summarize.article_text import extract_text
from app.summarize.base import QuotaExceeded, SummarizerError, Summary, parse_response
from app.summarize.providers import ChainSummarizer, GeminiSummarizer

PARA = "Researchers announced a new accelerator chip that runs large language models far more efficiently. "


def _db():
    conn = connect(":memory:")
    conn.execute(
        "INSERT INTO sources (id, name, url, type, category, section) VALUES (1, 'Blog', 'x', 'rss', 'ai', 'news')"
    )
    now = datetime.now(timezone.utc).isoformat()
    for i in range(1, 4):
        conn.execute(
            "INSERT INTO articles (id, source_id, url, url_hash, title, published_at, fetched_at, snippet, category) "
            "VALUES (?, 1, ?, ?, ?, ?, ?, ?, 'ai')",
            (i, f"https://example.com/{i}", f"h{i}", f"Story number {i} about chips", now, now, PARA),
        )
    conn.commit()
    return conn


class FakeSummarizer:
    name = "fake"

    def __init__(self, fail_on=(), quota_after=None):
        self.calls = []
        self.fail_on = set(fail_on)
        self.quota_after = quota_after

    def summarize(self, title, source, text):
        if self.quota_after is not None and len(self.calls) >= self.quota_after:
            raise QuotaExceeded("quota")
        self.calls.append((title, text))
        if title in self.fail_on:
            raise SummarizerError("bad json")
        return Summary(f"Summary of {title}, explained simply.", ["point one"], "It matters.", 4, "fake/1")


def _page_client(html: str = "") -> httpx.Client:
    def handler(request):
        if not html:
            return httpx.Response(403)
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_response_cleans_and_clamps():
    raw = '```json\n{"summary": "  A chip   was launched today by a company. ", "key_points": ["- one", "", "* two"],' \
          ' "why_it_matters": "Faster AI.", "importance": 9}\n```'
    s = parse_response(raw, "m")
    assert s.text == "A chip was launched today by a company."
    assert s.key_points == ["one", "two"]
    assert s.importance == 5


def test_parse_response_rejects_garbage():
    with pytest.raises(SummarizerError):
        parse_response("sorry, I can't", "m")
    with pytest.raises(SummarizerError):
        parse_response({"summary": ""}, "m")


def test_extract_text_keeps_paragraphs_drops_nav_and_scripts():
    html = f"""<html><head><meta name="description" content="desc"><script>var x = "{PARA}";</script></head>
    <body><nav><p>{PARA} nav copy</p></nav><article><p>{PARA}</p><p>short</p>
    <p>Subscribe to our newsletter for more stories like this one every week.</p></article></body></html>"""
    text = extract_text(html)
    assert text.startswith("desc")  # thin page: meta description is prepended
    assert PARA.strip() in text
    assert "nav copy" not in text and "var x" not in text and "Subscribe" not in text


def test_summarize_stores_notes_and_export_shows_them():
    conn = _db()
    fake = FakeSummarizer()
    report = summarize_articles(conn, fake, _page_client(f"<p>{PARA * 5}</p>"), limit=2, delay=0)
    assert len(report.done) == 2 and len(fake.calls) == 2

    arts = {a["id"]: a for a in build_export(conn)["articles"]}
    summarized = [a for a in arts.values() if a["summary"]]
    assert len(summarized) == 2
    s = summarized[0]["summary"]
    assert s["key_points"] == ["point one"] and s["basis"] == "article" and s["model"] == "fake/1"
    assert summarized[0]["importance"] == 4

    # Next run only does the remaining one.
    fake2 = FakeSummarizer()
    summarize_articles(conn, fake2, _page_client(), limit=10, delay=0)
    assert len(fake2.calls) == 1
    # Page blocked (403): the feed excerpt is used and marked as such.
    assert PARA.strip() in fake2.calls[0][1]
    assert all(a["summary"]["basis"] in ("article", "excerpt") for a in build_export(conn)["articles"])


def test_failures_are_retried_at_most_three_times_and_quota_stops_the_run():
    conn = _db()
    bad = "Story number 1 about chips"
    for _ in range(4):
        summarize_articles(conn, FakeSummarizer(fail_on={bad}), _page_client(), limit=10, delay=0)
    attempts = conn.execute("SELECT summary_attempts, summary FROM articles WHERE id = 1").fetchone()
    assert attempts[0] == 3 and attempts[1] is None

    conn2 = _db()
    report = summarize_articles(conn2, FakeSummarizer(quota_after=1), _page_client(), limit=10, delay=0)
    assert len(report.done) == 1 and report.stopped
    assert conn2.execute("SELECT SUM(summary_attempts) FROM articles").fetchone()[0] == 1


def test_gemini_request_and_model_fallback():
    seen = []
    answer = {"summary": "Nvidia shipped a new chip for AI training.", "key_points": ["a"],
              "why_it_matters": "More compute.", "importance": 4}

    def handler(request):
        seen.append(request.url.path)
        if "old-model" in request.url.path:
            return httpx.Response(404, json={})
        body = json.loads(request.content)
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        assert request.headers["x-goog-api-key"] == "k"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]})

    g = GeminiSummarizer("k", httpx.Client(transport=httpx.MockTransport(handler)), models=("old-model", "new-model"))
    s = g.summarize("t", "src", "text")
    assert s.importance == 4 and s.model == "gemini/new-model"
    assert len(seen) == 2


def test_chain_falls_back_to_next_provider():
    class Broken:
        name = "broken"

        def summarize(self, *a):
            raise QuotaExceeded("out")

    chain = ChainSummarizer([Broken(), FakeSummarizer()])
    assert chain.summarize("t", "s", "x").model == "fake/1"
    assert [p.name for p in chain.providers] == ["fake"]


def test_gemini_retries_overload_then_falls_back_to_next_model(monkeypatch):
    import app.summarize.providers as prov

    monkeypatch.setattr(prov, "RETRY_BACKOFF_S", 0)
    seen = []
    answer = {"summary": "A new chip doubles inference speed for AI models.", "key_points": ["a"],
              "why_it_matters": "x", "importance": 3}

    def handler(request):
        seen.append(request.url.path)
        if "busy-model" in request.url.path:
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]})

    g = GeminiSummarizer("k", httpx.Client(transport=httpx.MockTransport(handler)), models=("busy-model", "ok-model"))
    assert g.summarize("t", "s", "x").model == "gemini/ok-model"
    assert sum("busy-model" in p for p in seen) == 3  # first try + 2 retries


def test_all_models_overloaded_stops_run_without_burning_attempts(monkeypatch):
    import app.summarize.providers as prov
    from app.summarize.base import ProviderUnavailable

    monkeypatch.setattr(prov, "RETRY_BACKOFF_S", 0)

    class Down:
        name = "down"

        def summarize(self, *a):
            raise ProviderUnavailable("overloaded")

    conn = _db()
    report = summarize_articles(conn, ChainSummarizer([Down()]), _page_client(), limit=10, delay=0)
    assert report.stopped and not report.failed
    assert conn.execute("SELECT SUM(summary_attempts) FROM articles").fetchone()[0] == 0
