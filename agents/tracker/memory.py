"""Long-term memory in a vector database (Qdrant).

Collections:
  papers       every paper/article the agents have read (title, abstract, summary)
  notes        notes the agents or the user saved (`save_note` tool)
  preferences  the reader's interests, used to rank and personalize the digest
  cache        semantic cache of answered questions (see cache.py)

Dev and tests use Qdrant's local mode (a folder, or in memory); production points
QDRANT_URL at a free Qdrant Cloud cluster. Same code either way.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Protocol

from qdrant_client import QdrantClient, models

from tracker.config import Settings

COLLECTIONS = ("papers", "notes", "preferences", "cache")


# ---------------------------------------------------------------- embeddings
class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Instant, dependency-free embeddings (hashed words + word pairs). Lexical only: for tests."""

    dim = 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            words = re.findall(r"[a-z0-9]+", text.lower())
            feats = words + [f"{a}_{b}" for a, b in zip(words, words[1:])]
            v = [0.0] * self.dim
            for f in feats:
                h = int(hashlib.md5(f.encode()).hexdigest(), 16)
                v[h % self.dim] += 1.0 if (h >> 9) & 1 else -1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


class FastEmbedder:
    """BAAI/bge-small-en-v1.5 on CPU via fastembed (downloads ~130 MB once)."""

    dim = 384

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5"):
        import os

        from fastembed import TextEmbedding

        self.model = TextEmbedding(model, cache_dir=os.getenv("FASTEMBED_CACHE_PATH") or None)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self.model.embed(texts)]


def make_embedder(settings: Settings) -> Embedder:
    return HashEmbedder() if settings.embedder == "hash" else FastEmbedder()


# ---------------------------------------------------------------- records
@dataclass
class Paper:
    url: str
    title: str
    abstract: str = ""
    summary: str = ""
    authors: str = ""
    published: str = ""
    source: str = ""
    tags: list[str] = field(default_factory=list)
    added_at: float = field(default_factory=time.time)

    @property
    def id(self) -> str:
        return point_id(self.url)

    def text(self) -> str:
        return f"{self.title}\n{self.summary or ''}\n{self.abstract}".strip()


@dataclass
class Hit:
    score: float
    payload: dict

    @property
    def title(self) -> str:
        return self.payload.get("title", "")

    @property
    def url(self) -> str:
        return self.payload.get("url", "")


def point_id(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


# ---------------------------------------------------------------- store
class Memory:
    def __init__(self, settings: Settings, embedder: Embedder | None = None, client: QdrantClient | None = None):
        self.settings = settings
        self.embedder = embedder or make_embedder(settings)
        if client is not None:
            self.client = client
        elif settings.qdrant_url:
            self.client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None)
        elif settings.qdrant_path == ":memory:":
            self.client = QdrantClient(location=":memory:")
        else:
            self.client = QdrantClient(path=settings.qdrant_path)
        for name in COLLECTIONS:
            if not self.client.collection_exists(name):
                self.client.create_collection(
                    name, vectors_config=models.VectorParams(size=self.embedder.dim, distance=models.Distance.COSINE)
                )

    # generic -----------------------------------------------------------------
    def _upsert(self, collection: str, items: list[tuple[str, str, dict]]) -> None:
        """items: (id, text to embed, payload)"""
        if not items:
            return
        vectors = self.embedder.embed([t for _, t, _ in items])
        self.client.upsert(
            collection,
            points=[models.PointStruct(id=i, vector=v, payload=p) for (i, _, p), v in zip(items, vectors)],
        )

    def _search(self, collection: str, query: str, k: int, min_score: float = 0.0) -> list[Hit]:
        vector = self.embedder.embed([query])[0]
        res = self.client.query_points(collection, query=vector, limit=k, with_payload=True)
        return [Hit(p.score, p.payload or {}) for p in res.points if p.score >= min_score]

    def count(self, collection: str) -> int:
        return self.client.count(collection).count

    # papers ------------------------------------------------------------------
    def add_papers(self, papers: list[Paper]) -> int:
        self._upsert("papers", [(p.id, p.text(), asdict(p)) for p in papers])
        return len(papers)

    def has_paper(self, url: str) -> bool:
        return bool(self.client.retrieve("papers", ids=[point_id(url)]))

    def get_paper(self, url: str) -> dict | None:
        found = self.client.retrieve("papers", ids=[point_id(url)], with_payload=True)
        return found[0].payload if found else None

    def search_papers(self, query: str, k: int = 5, min_score: float = 0.0) -> list[Hit]:
        return self._search("papers", query, k, min_score)

    # notes -------------------------------------------------------------------
    def add_note(self, text: str, about_url: str = "", author: str = "agent") -> str:
        nid = point_id(f"note:{about_url}:{text}")
        self._upsert("notes", [(nid, text, {"text": text, "url": about_url, "author": author, "at": time.time()})])
        return nid

    def search_notes(self, query: str, k: int = 5) -> list[Hit]:
        return self._search("notes", query, k)

    # preferences -------------------------------------------------------------
    def set_preference(self, topic: str, weight: float = 1.0) -> None:
        topic = topic.strip().lower()
        self._upsert("preferences", [(point_id(f"pref:{topic}"), topic, {"topic": topic, "weight": weight})])

    def preferences(self) -> list[dict]:
        points, _ = self.client.scroll("preferences", limit=100, with_payload=True)
        return sorted((p.payload for p in points), key=lambda p: -p["weight"])

    def preference_score(self, text: str) -> float:
        """How well `text` matches the reader's interests (0..1); 0.5 when no preferences are set."""
        if not self.count("preferences"):
            return 0.5
        hits = self._search("preferences", text, 3)
        return max((h.score * h.payload.get("weight", 1.0) for h in hits), default=0.0)
