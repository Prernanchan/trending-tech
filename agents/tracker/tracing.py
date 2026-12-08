"""Langfuse tracing (free cloud Hobby plan). Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set.

Each run becomes one Langfuse trace with every graph node, model call (tokens, cost,
latency) and tool call nested inside it.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)


def enabled() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def callbacks() -> list:
    """LangChain callback handlers to add to a run (empty when tracing is off)."""
    if not enabled():
        return []
    try:
        from langfuse.langchain import CallbackHandler

        return [CallbackHandler()]
    except Exception as e:  # never let tracing break a run
        log.warning("Langfuse tracing disabled: %s", e)
        return []


def flush() -> None:
    if not enabled():
        return
    try:
        from langfuse import get_client

        get_client().flush()
    except Exception:
        pass
