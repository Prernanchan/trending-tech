"""The agents' tools, as plain Python functions.

The same functions are exposed two ways:
  * through our own MCP server (mcp_server.py), which is how the agents use them in production
  * as in-process LangChain tools (Toolbox.langchain_tools), for tests and offline runs

Every result that comes from the outside world passes the injection guardrail first.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import feedparser
import httpx
from langchain_core.tools import BaseTool, StructuredTool

from tracker.config import Settings
from tracker.guardrails import guard_html, guard_text
from tracker.memory import Memory, Paper
from tracker.metrics import RunMetrics

log = logging.getLogger(__name__)

ARXIV_API = "https://export.arxiv.org/api/query?search_query={q}&sortBy=submittedDate&sortOrder=descending&max_results={n}"
SearchFn = Callable[[str, int], list[dict]]


def ddg_search(query: str, max_results: int) -> list[dict]:
    from ddgs import DDGS

    return [
        {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
        for r in DDGS().text(query, max_results=max_results)
    ]


class Toolbox:
    def __init__(
        self,
        settings: Settings,
        memory: Memory,
        client: httpx.Client | None = None,
        search_fn: SearchFn | None = None,
        metrics: RunMetrics | None = None,
    ):
        self.settings = settings
        self.memory = memory
        self.client = client or httpx.Client(
            headers={"User-Agent": settings.user_agent}, follow_redirects=True, timeout=settings.tool_timeout_s
        )
        self.search_fn = search_fn or ddg_search
        self.metrics = metrics

    # ------------------------------------------------------------ the tools
    def search_arxiv(self, query: str, max_results: int = 5) -> list[dict]:
        """Search arXiv for the newest papers matching `query`. Returns title, url, authors, published, abstract."""
        max_results = max(1, min(int(max_results), 10))
        terms = " AND ".join(f"all:{quote_plus(w)}" for w in query.split()[:6]) or "all:ai"
        r = self.client.get(ARXIV_API.format(q=terms, n=max_results))
        r.raise_for_status()
        feed = feedparser.parse(r.text)
        out = []
        for e in feed.entries:
            g = guard_text(" ".join(e.get("summary", "").split()))
            out.append(
                {
                    "title": " ".join(e.get("title", "").split()),
                    "url": e.get("id", "").replace("http://", "https://"),
                    "authors": ", ".join(a.get("name", "") for a in e.get("authors", [])[:4]),
                    "published": e.get("published", ""),
                    "abstract": g.for_model("arxiv.org") if g.blocked else g.text[:1500],
                }
            )
        return out

    def web_search(self, query: str, max_results: int = 5) -> list[dict]:
        """Search the web for recent news. Returns title, url and a short snippet for each result."""
        out = []
        for r in self.search_fn(query, max(1, min(int(max_results), 8))):
            g = guard_text(r.get("snippet", ""))
            out.append({"title": r.get("title", ""), "url": r.get("url", ""),
                        "snippet": "[blocked by guardrail]" if g.blocked else g.text[:400]})
        return out

    def fetch_page(self, url: str) -> dict:
        """Read a web page. Returns its title and visible text, checked by the prompt-injection guardrail."""
        if not url.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        r = self.client.get(url)
        r.raise_for_status()
        title, g = guard_html(r.text)
        return {"url": url, "title": title, "blocked": g.blocked, "suspicious": g.suspicious, "findings": g.findings[:5],
                "hidden_chars_removed": g.hidden_chars_removed, "text": g.for_model(url)}

    def search_library(self, query: str, k: int = 5) -> list[dict]:
        """Search the papers and articles already saved in long-term memory."""
        return [
            {"score": round(h.score, 3), "title": h.title, "url": h.url, "published": h.payload.get("published", ""),
             "summary": h.payload.get("summary", ""), "abstract": h.payload.get("abstract", "")[:1200]}
            for h in self.memory.search_papers(query, max(1, min(int(k), 10)))
        ]

    def save_paper(self, url: str, title: str, summary: str, abstract: str = "", authors: str = "",
                   published: str = "", tags: str = "") -> str:
        """Save a paper or article and its summary to long-term memory."""
        self.memory.add_papers([Paper(url=url, title=title, summary=summary, abstract=abstract, authors=authors,
                                      published=published, source="agent", tags=[t.strip() for t in tags.split(",") if t.strip()])])
        return f"saved: {title}"

    def save_note(self, text: str, about_url: str = "") -> str:
        """Save a short note (an insight, a follow-up idea) to long-term memory."""
        if len(text) > 2000:
            raise ValueError("note too long (max 2000 characters)")
        return f"note saved ({self.memory.add_note(text, about_url)})"

    def search_notes(self, query: str, k: int = 5) -> list[dict]:
        """Search saved notes."""
        return [{"score": round(h.score, 3), **h.payload} for h in self.memory.search_notes(query, k)]

    def save_preference(self, topic: str, weight: float = 1.0) -> str:
        """Remember a topic the reader cares about (weight 0..2; 0 = not interested)."""
        self.memory.set_preference(topic, max(0.0, min(float(weight), 2.0)))
        return f"preference saved: {topic} ({weight})"

    def get_preferences(self) -> list[dict]:
        """List the reader's saved interests."""
        return self.memory.preferences()

    def recent_from_pipeline(self, days: int = 2, limit: int = 15) -> list[dict]:
        """Newest relevant research papers and articles collected by the Trending Tech pipeline."""
        try:
            conn = sqlite3.connect(f"file:{self.settings.pipeline_db}?mode=ro", uri=True)
        except sqlite3.OperationalError:
            return []
        conn.row_factory = sqlite3.Row
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        try:
            rows = conn.execute(
                """SELECT a.title, a.url, a.author, a.published_at, a.snippet, a.summary, a.popularity, s.name src, s.section
                   FROM articles a JOIN sources s ON s.id = a.source_id
                   WHERE a.status != 'skipped' AND s.active = 1 AND COALESCE(a.published_at, a.fetched_at) >= ?
                   ORDER BY (s.section = 'research') DESC, COALESCE(a.popularity, 0) DESC, a.published_at DESC LIMIT ?""",
                (cutoff, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            pass
        out = []
        for r in rows:
            summary = ""
            if r["summary"]:
                try:
                    summary = json.loads(r["summary"]).get("text", "")
                except (json.JSONDecodeError, AttributeError):
                    pass
            out.append({"title": r["title"], "url": r["url"], "authors": r["author"] or "", "published": r["published_at"] or "",
                        "abstract": guard_text(r["snippet"] or "").text[:1200], "summary": summary,
                        "source": r["src"], "section": r["section"]})
        conn.close()
        return out

    # ------------------------------------------------------------ wiring
    TOOL_NAMES = ("search_arxiv", "web_search", "fetch_page", "search_library", "save_paper", "save_note",
                  "search_notes", "save_preference", "get_preferences", "recent_from_pipeline")

    def call(self, name: str, args: dict) -> object:
        """Run a tool with a timeout, recording it in the run metrics."""
        if name not in self.TOOL_NAMES:
            raise KeyError(f"unknown tool {name!r}")
        fn = getattr(self, name)
        t = time.perf_counter()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(fn, **args)
            try:
                result = future.result(timeout=self.settings.tool_timeout_s)
            except FutureTimeout:
                err = f"{name} timed out after {self.settings.tool_timeout_s}s"
                if self.metrics:
                    self.metrics.tool(name, args, False, time.perf_counter() - t, err)
                raise TimeoutError(err) from None
            except Exception as e:
                if self.metrics:
                    self.metrics.tool(name, args, False, time.perf_counter() - t, str(e)[:200])
                raise
        if self.metrics:
            self.metrics.tool(name, args, True, time.perf_counter() - t)
        return result

    def langchain_tools(self, names: tuple[str, ...] | None = None) -> list[BaseTool]:
        tools = []
        for name in names or self.TOOL_NAMES:
            fn = getattr(self, name)
            tools.append(StructuredTool.from_function(func=fn, name=name, description=fn.__doc__ or name))
        return tools
