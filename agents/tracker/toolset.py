"""How workers reach their tools: in-process (`LocalToolSet`) or through our MCP server (`MCPToolSet`).

Both give the same thing to the worker loop: LangChain tool specs to bind to the model,
and `run(name, args)` to execute a call.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
import time
from typing import Protocol

from langchain_core.tools import BaseTool

from tracker.config import AGENTS_DIR, Settings
from tracker.metrics import RunMetrics
from tracker.tools import Toolbox

log = logging.getLogger(__name__)


class ToolSet(Protocol):
    def specs(self, names: tuple[str, ...]) -> list[BaseTool]: ...

    def run(self, name: str, args: dict, metrics: RunMetrics | None = None) -> object: ...


class LocalToolSet:
    def __init__(self, toolbox: Toolbox):
        self.toolbox = toolbox
        self._specs = {t.name: t for t in toolbox.langchain_tools()}

    def specs(self, names: tuple[str, ...]) -> list[BaseTool]:
        return [self._specs[n] for n in names if n in self._specs]

    def run(self, name: str, args: dict, metrics: RunMetrics | None = None) -> object:
        previous, self.toolbox.metrics = self.toolbox.metrics, metrics
        try:
            return self.toolbox.call(name, args)
        finally:
            self.toolbox.metrics = previous


class MCPToolSet:
    """Keeps one MCP session to `python -m tracker.mcp_server` open on a background event loop."""

    def __init__(self, settings: Settings):
        from langchain_mcp_adapters.client import MultiServerMCPClient

        self.settings = settings
        self.client = MultiServerMCPClient(
            {"trending-tech": {"transport": "stdio", "command": sys.executable,
                               "args": ["-m", "tracker.mcp_server"], "cwd": str(AGENTS_DIR)}}
        )
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._tools: dict[str, BaseTool] = {}
        self._error: BaseException | None = None
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        asyncio.run_coroutine_threadsafe(self._hold_session(), self.loop)
        if not self._ready.wait(timeout=60):
            raise RuntimeError("MCP server did not start within 60s")
        if self._error:
            raise RuntimeError(f"MCP server failed: {self._error}")

    async def _hold_session(self) -> None:
        from langchain_mcp_adapters.tools import load_mcp_tools

        try:
            async with self.client.session("trending-tech") as session:
                self._tools = {t.name: t for t in await load_mcp_tools(session)}
                self._stop = asyncio.Event()
                self._ready.set()
                await self._stop.wait()
        except BaseException as e:  # surface startup errors to __init__
            self._error = e
            self._ready.set()

    def specs(self, names: tuple[str, ...]) -> list[BaseTool]:
        return [self._tools[n] for n in names if n in self._tools]

    def run(self, name: str, args: dict, metrics: RunMetrics | None = None) -> object:
        t = time.perf_counter()
        future = asyncio.run_coroutine_threadsafe(self._tools[name].ainvoke(args), self.loop)
        try:
            result = future.result(timeout=self.settings.tool_timeout_s + 5)
        except Exception as e:
            if metrics:
                metrics.tool(name, args, False, time.perf_counter() - t, str(e)[:200])
            raise
        ok = not (isinstance(result, str) and result.startswith("Error"))
        if metrics:
            metrics.tool(name, args, ok, time.perf_counter() - t, "" if ok else result[:200])
        if isinstance(result, str):
            try:
                return json.loads(result)
            except json.JSONDecodeError:
                return result
        return result

    def close(self) -> None:
        if self._stop:
            self.loop.call_soon_threadsafe(self._stop.set)


def make_toolset(settings: Settings, toolbox: Toolbox) -> ToolSet:
    if settings.tool_mode == "mcp":
        if not settings.qdrant_url:
            # Qdrant's local mode allows only one process per folder.
            log.warning("TOOL_MODE=mcp needs QDRANT_URL (a Qdrant server); using in-process tools instead")
            return LocalToolSet(toolbox)
        return MCPToolSet(settings)
    return LocalToolSet(toolbox)
