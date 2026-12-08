"""Semantic cache: a question that means the same as a recently answered one gets the saved answer.

"What did NVIDIA announce at GTC?" and "what were nvidia's gtc announcements" embed close
together, so the second costs no LLM calls. Entries expire after `cache_ttl_hours`, and
answers that failed the groundedness check are never cached.
"""

from __future__ import annotations

import time

from tracker.memory import Memory, point_id


class SemanticCache:
    def __init__(self, memory: Memory, threshold: float, ttl_hours: float):
        self.memory = memory
        self.threshold = threshold
        self.ttl_s = ttl_hours * 3600

    @staticmethod
    def _norm(q: str) -> str:
        return " ".join(q.lower().split()).rstrip("?!. ")

    def get(self, question: str) -> dict | None:
        hits = self.memory._search("cache", self._norm(question), 1, self.threshold)
        if not hits:
            return None
        p = hits[0].payload
        if time.time() - p.get("at", 0) > self.ttl_s:
            return None
        return p | {"similarity": round(hits[0].score, 4)}

    def put(self, question: str, answer: str, citations: list[dict]) -> None:
        q = self._norm(question)
        self.memory._upsert(
            "cache", [(point_id(f"cache:{q}"), q, {"question": question, "answer": answer, "citations": citations, "at": time.time()})]
        )

    def clear(self) -> None:
        from qdrant_client import models

        self.memory.client.delete("cache", points_selector=models.FilterSelector(filter=models.Filter()))
