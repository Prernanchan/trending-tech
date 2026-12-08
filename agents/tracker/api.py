"""FastAPI backend.

    uvicorn tracker.api:app --reload            (local)
    Docker on Hugging Face Spaces               (production, see Dockerfile)

Public:   GET /health, POST /ask, GET /digests, GET /runs/summary
Admin:    POST /digests, GET /digests/{id}, POST /digests/{id}/review, preferences, GET /runs
          (header `X-Admin-Token: $ADMIN_TOKEN`). Only the admin can approve a digest.
"""

from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from tracker.config import load_settings
from tracker.service import Tracker

ASK_PER_MINUTE = int(os.getenv("ASK_PER_MINUTE", "6"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.tracker = Tracker(load_settings())
    if app.state.tracker.memory.count("papers") == 0:
        await run_in_threadpool(app.state.tracker.ingest_pipeline)
    yield


app = FastAPI(title="Trending Tech Agents", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=load_settings().cors_origins, allow_methods=["GET", "POST"], allow_headers=["*"]
)


def tracker(request: Request) -> Tracker:
    return request.app.state.tracker


def admin(x_admin_token: str = Header(default="")) -> None:
    expected = os.getenv("ADMIN_TOKEN", "")
    if not expected or not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(401, "admin token required")


_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(request: Request) -> None:
    """Small in-memory limiter so a public demo can't burn the free LLM quota."""
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0]
    q, now = _hits[ip], time.time()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= ASK_PER_MINUTE:
        raise HTTPException(429, f"limit is {ASK_PER_MINUTE} questions per minute")
    q.append(now)


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class DigestIn(BaseModel):
    topic: str = Field(default="AI and semiconductors", max_length=200)


class ReviewIn(BaseModel):
    approved: bool
    feedback: str = Field(default="", max_length=2000)
    edited_draft: str = Field(default="", max_length=50_000)


class PreferenceIn(BaseModel):
    topic: str = Field(min_length=2, max_length=100)
    weight: float = Field(default=1.0, ge=0, le=2)


@app.get("/health")
def health(t: Tracker = Depends(tracker)) -> dict:
    return {"ok": True, "llm": t.settings.llm_provider, "papers": t.memory.count("papers"),
            "tool_mode": t.settings.tool_mode}


@app.post("/ask", dependencies=[Depends(rate_limit)])
async def ask(body: AskIn, t: Tracker = Depends(tracker)) -> dict:
    return await run_in_threadpool(t.ask, body.question)


@app.get("/digests")
def digests(t: Tracker = Depends(tracker)) -> list[dict]:
    return t.published_digests()


@app.post("/digests", dependencies=[Depends(admin)])
async def start_digest(body: DigestIn, t: Tracker = Depends(tracker)) -> dict:
    return await run_in_threadpool(t.start_digest, body.topic)


@app.get("/digests/{thread_id}", dependencies=[Depends(admin)])
def get_digest(thread_id: str, t: Tracker = Depends(tracker)) -> dict:
    return t.get_digest(thread_id)


@app.post("/digests/{thread_id}/review", dependencies=[Depends(admin)])
async def review_digest(thread_id: str, body: ReviewIn, t: Tracker = Depends(tracker)) -> dict:
    try:
        return await run_in_threadpool(t.review_digest, thread_id, body.approved, body.feedback, body.edited_draft)
    except KeyError as e:
        raise HTTPException(404, str(e)) from None


@app.get("/preferences", dependencies=[Depends(admin)])
def get_preferences(t: Tracker = Depends(tracker)) -> list[dict]:
    return t.memory.preferences()


@app.post("/preferences", dependencies=[Depends(admin)])
def set_preference(body: PreferenceIn, t: Tracker = Depends(tracker)) -> dict:
    t.memory.set_preference(body.topic, body.weight)
    return {"ok": True}


@app.get("/runs", dependencies=[Depends(admin)])
def runs(limit: int = 50, t: Tracker = Depends(tracker)) -> list[dict]:
    return list(t.runs.values())[-limit:][::-1]


@app.get("/runs/summary")
def runs_summary(t: Tracker = Depends(tracker)) -> dict:
    """Cost and latency across recent runs (no questions or answers exposed)."""
    rs = list(t.runs.values())
    if not rs:
        return {"runs": 0}
    lat = sorted(r["latency_s"] for r in rs)
    return {
        "runs": len(rs),
        "cache_hit_rate": round(sum(r["cache_hit"] for r in rs) / len(rs), 3),
        "latency_p50_s": lat[len(lat) // 2],
        "latency_p95_s": lat[min(len(lat) - 1, int(len(lat) * 0.95))],
        "total_cost_usd": round(sum(r["cost_usd"] for r in rs), 6),
        "avg_llm_calls": round(sum(r["llm_calls"] for r in rs) / len(rs), 2),
    }
