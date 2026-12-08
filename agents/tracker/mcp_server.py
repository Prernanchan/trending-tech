"""Trending Tech's own MCP server: the agents' tools, usable by any MCP client.

    python -m tracker.mcp_server             # stdio (how the agents start it)
    python -m tracker.mcp_server --http      # streamable HTTP on :8765, e.g. for Claude Desktop/Code

Add it to an MCP client, for example in Claude Code:
    claude mcp add trending-tech -- <path>/agents/.venv/Scripts/python -m tracker.mcp_server
"""

from __future__ import annotations

import sys

from mcp.server.fastmcp import FastMCP

from tracker.config import load_settings
from tracker.memory import Memory
from tracker.tools import Toolbox

mcp = FastMCP("trending-tech")
_box: Toolbox | None = None


def box() -> Toolbox:
    global _box
    if _box is None:
        settings = load_settings()
        _box = Toolbox(settings, Memory(settings))
    return _box


@mcp.tool()
def search_arxiv(query: str, max_results: int = 5) -> list[dict]:
    """Search arXiv for the newest papers matching a query. Returns title, url, authors, published, abstract."""
    return box().call("search_arxiv", {"query": query, "max_results": max_results})


@mcp.tool()
def web_search(query: str, max_results: int = 5) -> list[dict]:
    """Search the web for recent news. Returns title, url and snippet (checked for prompt injection)."""
    return box().call("web_search", {"query": query, "max_results": max_results})


@mcp.tool()
def fetch_page(url: str) -> dict:
    """Read a web page's visible text. Hidden text is removed and prompt injections are blocked."""
    return box().call("fetch_page", {"url": url})


@mcp.tool()
def search_library(query: str, k: int = 5) -> list[dict]:
    """Semantic search over papers and articles saved in long-term memory."""
    return box().call("search_library", {"query": query, "k": k})


@mcp.tool()
def save_paper(url: str, title: str, summary: str, abstract: str = "", authors: str = "",
               published: str = "", tags: str = "") -> str:
    """Save a paper/article and its summary to long-term memory."""
    return box().call("save_paper", dict(url=url, title=title, summary=summary, abstract=abstract,
                                         authors=authors, published=published, tags=tags))


@mcp.tool()
def save_note(text: str, about_url: str = "") -> str:
    """Save a short note to long-term memory."""
    return box().call("save_note", {"text": text, "about_url": about_url})


@mcp.tool()
def search_notes(query: str, k: int = 5) -> list[dict]:
    """Search saved notes."""
    return box().call("search_notes", {"query": query, "k": k})


@mcp.tool()
def save_preference(topic: str, weight: float = 1.0) -> str:
    """Remember a topic the reader cares about (weight 0..2)."""
    return box().call("save_preference", {"topic": topic, "weight": weight})


@mcp.tool()
def get_preferences() -> list[dict]:
    """List the reader's saved interests."""
    return box().call("get_preferences", {})


@mcp.tool()
def recent_from_pipeline(days: int = 2, limit: int = 15) -> list[dict]:
    """Newest papers and articles collected by the Trending Tech pipeline."""
    return box().call("recent_from_pipeline", {"days": days, "limit": limit})


def main() -> None:
    if "--http" in sys.argv:
        mcp.settings.port = 8765
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
