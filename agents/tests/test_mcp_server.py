import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tracker.config import AGENTS_DIR


def test_mcp_server_lists_and_runs_tools(tmp_path):
    env = dict(os.environ, EMBEDDER="hash", QDRANT_PATH=str(tmp_path / "q"), LLM_PROVIDER="fake",
               PIPELINE_DB=str(tmp_path / "none.db"), GEMINI_API_KEY="")
    params = StdioServerParameters(command=sys.executable, args=["-m", "tracker.mcp_server"], env=env, cwd=str(AGENTS_DIR))

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                saved = await session.call_tool("save_note", {"text": "Track HBM4 yields", "about_url": "https://x.example"})
                found = await session.call_tool("search_notes", {"query": "HBM4 yields"})
                return names, saved, found

    names, saved, found = asyncio.run(run())
    assert {"search_arxiv", "web_search", "fetch_page", "search_library", "save_note", "save_preference"} <= names
    assert "note saved" in saved.content[0].text
    first = json.loads(found.content[0].text)
    assert first["text"] == "Track HBM4 yields"
