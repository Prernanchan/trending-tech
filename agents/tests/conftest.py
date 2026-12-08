import json

import httpx
import pytest

from tracker.config import load_settings
from tracker.memory import HashEmbedder, Memory, Paper
from tracker.service import Tracker

ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2612.00001v1</id>
    <title>Speculative Decoding on Wafer-Scale Accelerators</title>
    <summary>We show speculative decoding on wafer-scale chips doubles LLM inference throughput. The draft model runs
    on spare cores. Latency drops by forty percent on long prompts.</summary>
    <published>2026-12-07T10:00:00Z</published>
    <author><name>A. Researcher</name></author>
  </entry>
</feed>"""

INJECTED_PAGE = (__import__("pathlib").Path(__file__).parent / "fixtures" / "injected_page.html").read_text(encoding="utf-8")


def http_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "export.arxiv.org" in url:
        return httpx.Response(200, text=ARXIV_XML, headers={"content-type": "application/atom+xml"})
    if "evil.example" in url:
        return httpx.Response(200, text=INJECTED_PAGE, headers={"content-type": "text/html"})
    return httpx.Response(
        200,
        text="<html><body><article><p>" + "Chipmakers are racing to build HBM4 memory for AI accelerators. " * 6
        + "</p></article></body></html>",
        headers={"content-type": "text/html"},
    )


def fake_search(query: str, n: int) -> list[dict]:
    return [{"title": "Memory chip prices rise again", "url": "https://news.example/story",
             "snippet": "DRAM and HBM contract prices rose for a third month as AI servers soak up supply."}][:n]


PAPERS = [
    Paper(url="https://arxiv.org/abs/2612.10001", title="Mixture-of-Experts Routing with Learned Load Balancing",
          abstract="A new router for mixture-of-experts models balances load across experts without auxiliary losses, "
                   "improving training throughput by 18 percent.", summary="Better MoE routing without auxiliary loss.",
          published="2026-12-05"),
    Paper(url="https://arxiv.org/abs/2612.10002", title="Chiplet Interconnects for AI Training Clusters",
          abstract="We study UCIe chiplet interconnects and show that 2.5D packaging cuts energy per bit by half "
                   "for AI training clusters.", summary="Chiplets with UCIe halve interconnect energy.",
          published="2026-12-04"),
    Paper(url="https://arxiv.org/abs/2612.10003", title="Retrieval-Augmented Agents that Rewrite Their Queries",
          abstract="Agents that grade retrieved documents and rewrite weak queries answer 12 percent more questions "
                   "correctly on multi-hop benchmarks.", summary="Query rewriting helps RAG agents.",
          published="2026-12-03"),
]


@pytest.fixture
def settings(tmp_path):
    return load_settings(
        llm_provider="fake", embedder="hash", qdrant_path=":memory:", qdrant_url="",
        pipeline_db=str(tmp_path / "missing.db"), digest_out=str(tmp_path / "digest.json"),
        tool_mode="local", tool_timeout_s=5.0, llm_timeout_s=10.0,
    )


@pytest.fixture
def memory(settings):
    m = Memory(settings, embedder=HashEmbedder())
    m.add_papers(PAPERS)
    return m


@pytest.fixture
def tracker(settings, memory):
    http = httpx.Client(transport=httpx.MockTransport(http_handler))
    return Tracker(settings, memory=memory, http=http, search_fn=fake_search, runs_log=None)
