"""Daily digest: a supervisor agent directing Searcher, Reader and Writer workers.

    supervisor ─┬─> searcher ─┐     (find candidate papers/news with tools)
                ├─> reader ───┤     (summarize each candidate, save to long-term memory)
                ├─> writer ───┤     (draft the digest from the notes)
                ├─> review ───┘     (human-in-the-loop: interrupt() until approved/revised)
                └─> finish

Short-term memory is the graph state, saved by the checkpointer per thread (one thread per
digest run), which is what lets the run pause for a human and resume later.
"""

from __future__ import annotations

import json
import operator
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy, interrupt
from pydantic import BaseModel, Field

from tracker.config import Settings
from tracker.graphs.worker import SPOTLIGHT, run_worker
from tracker.guardrails import guard_text
from tracker.llm import LLM, LLMError, parse_json
from tracker.memory import Memory, Paper
from tracker.metrics import RunMetrics, timed
from tracker.toolset import ToolSet

Next = Literal["searcher", "reader", "writer", "review", "finish"]
READ_TARGET = 6          # items per digest
MAX_REVISIONS = 2
SEARCHER_TOOLS = ("recent_from_pipeline", "search_arxiv", "web_search", "search_library", "get_preferences")
READER_TOOLS = ("fetch_page", "search_library")


class DigestState(TypedDict, total=False):
    topic: str
    candidates: list[dict]
    read: list[dict]
    draft: str
    feedback: str
    revisions: int
    steps: int
    next: str
    status: str            # running | awaiting_review | published | rejected | failed
    published_at: str
    log: Annotated[list[str], operator.add]


@dataclass
class Deps:
    settings: Settings
    llm: LLM
    memory: Memory
    toolset: ToolSet


def _ctx(deps: Deps, config: RunnableConfig) -> tuple[LLM, RunMetrics | None]:
    conf = (config or {}).get("configurable", {})
    metrics = conf.get("metrics")
    llm = conf.get("llm") or deps.llm
    return llm, metrics


# ------------------------------------------------------------------ supervisor
class Route(BaseModel):
    next: Next
    reason: str = ""


def rule_based_next(state: DigestState) -> Next:
    """The sensible next step given the state; used as the hint and as the safety net."""
    cands, read = state.get("candidates") or [], state.get("read") or []
    unread = [c for c in cands if c["url"] not in {r["url"] for r in read}]
    if not cands:
        return "searcher"
    if unread and len(read) < READ_TARGET:
        return "reader"
    if not read:
        return "finish"
    if not state.get("draft") or state.get("feedback"):
        return "writer"
    return "review"


def allowed_next(state: DigestState) -> set[str]:
    ok = {"searcher", "finish"}
    if state.get("candidates"):
        ok.add("reader")
    if state.get("read"):
        ok.add("writer")
    if state.get("draft") and not state.get("feedback"):
        ok.add("review")
    return ok


def make_supervisor(deps: Deps):
    def supervisor(state: DigestState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        steps = state.get("steps", 0) + 1
        hint = rule_based_next(state)
        with timed(metrics, "supervisor"):
            if steps > deps.settings.max_supervisor_steps:
                choice, reason = ("review" if state.get("draft") else "finish"), "step limit reached"
                if metrics:
                    metrics.errors.append("supervisor step limit reached")
            else:
                summary = {
                    "topic": state.get("topic"),
                    "candidates_found": len(state.get("candidates") or []),
                    "papers_read": len(state.get("read") or []),
                    "read_target": READ_TARGET,
                    "has_draft": bool(state.get("draft")),
                    "human_feedback": state.get("feedback") or None,
                    "step": steps,
                }
                try:
                    r = llm.json(
                        "supervisor",
                        "You are the supervisor of a research-digest team: searcher (finds candidates), "
                        "reader (summarizes candidates), writer (drafts the digest), review (send the draft to the human), "
                        "finish (stop). Pick the single best next worker.",
                        f"STATE_JSON: {json.dumps(summary)}\nRule-based hint: {hint}",
                        Route,
                    )
                    choice, reason = r.next, r.reason
                except LLMError as e:
                    choice, reason = hint, f"fallback ({e})"
                if choice not in allowed_next(state):
                    if metrics:
                        metrics.errors.append(f"supervisor chose invalid step {choice!r}; used {hint!r}")
                    choice, reason = hint, f"overrode invalid choice {choice!r}"
        return {"steps": steps, "next": choice, "log": [f"supervisor -> {choice}: {reason}"]}

    return supervisor


# ------------------------------------------------------------------ workers
class Candidate(BaseModel):
    title: str
    url: str
    why: str = ""


def make_searcher(deps: Deps):
    def searcher(state: DigestState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        topic = state.get("topic") or "AI and semiconductors"
        with timed(metrics, "searcher"):
            res = run_worker(
                llm, "searcher",
                "You are the Searcher. Find the most important NEW papers and news for today's digest. "
                "Start with recent_from_pipeline, then search_arxiv and web_search for anything big that is missing. "
                "Use get_preferences to favour the reader's interests. Finish with a JSON list of 6-10 items: "
                '[{"title": ..., "url": ..., "why": ...}]. Only use URLs that a tool returned.',
                f"Topic: {topic}", deps.toolset, SEARCHER_TOOLS, deps.settings.max_worker_steps, metrics,
            )
            # Only URLs a tool actually returned are allowed (no invented links).
            pool: dict[str, dict] = {}
            for name, _, out in res.tool_results:
                if isinstance(out, list):
                    for item in out:
                        if isinstance(item, dict) and item.get("url"):
                            pool.setdefault(item["url"], item)
            picked: list[dict] = []
            try:
                raw = parse_json(res.text)
                for c in raw if isinstance(raw, list) else raw.get("items", []):
                    c = Candidate.model_validate(c)
                    if c.url in pool and all(p["url"] != c.url for p in picked):
                        picked.append(pool[c.url] | {"why": c.why})
            except (ValueError, Exception):
                pass
            if len(picked) < 3:  # model output unusable: fall back to the tool results themselves
                picked += [v for k, v in pool.items() if all(p["url"] != k for p in picked)]
            fresh = [p for p in picked if not deps.memory.has_paper(p["url"])] or picked
            fresh.sort(key=lambda p: -deps.memory.preference_score(f"{p.get('title','')} {p.get('abstract','')[:300]}"))
        return {"candidates": fresh[:10], "log": [f"searcher: {len(fresh[:10])} candidates ({len(pool)} seen)"]}

    return searcher


class Notes(BaseModel):
    summary: str
    key_points: list[str] = Field(default_factory=list)
    why_it_matters: str = ""
    importance: int = 3


def make_reader(deps: Deps):
    def reader(state: DigestState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        done = {r["url"] for r in state.get("read") or []}
        todo = [c for c in state.get("candidates") or [] if c["url"] not in done][: max(READ_TARGET - len(done), 0)]
        new: list[dict] = []
        with timed(metrics, "reader"):
            for c in todo:
                text = c.get("abstract") or c.get("summary") or c.get("snippet") or ""
                g = guard_text(text)
                res = run_worker(
                    llm, "reader",
                    "You are the Reader. Summarize this paper/article for an AI and chips newsletter. "
                    "If the text below is too thin, call fetch_page on its URL once. Use only facts from the text. "
                    'Reply with JSON: {"summary": 2-3 sentences, "key_points": [2-4 short points], '
                    '"why_it_matters": one sentence, "importance": 1-5}.',
                    f"Title: {c.get('title')}\nURL: {c['url']}\n{g.for_model(c.get('source') or c['url'])}",
                    deps.toolset, READER_TOOLS, 3, metrics,
                )
                try:
                    n = Notes.model_validate(parse_json(res.text))
                except Exception:
                    if metrics:
                        metrics.errors.append(f"reader: unusable notes for {c['url']}")
                    continue
                item = {"url": c["url"], "title": c.get("title", ""), "source": c.get("source", ""),
                        "published": c.get("published", ""), **n.model_dump()}
                item["importance"] = min(max(int(item["importance"]), 1), 5)
                new.append(item)
                deps.memory.add_papers([Paper(url=c["url"], title=item["title"], summary=n.summary,
                                              abstract=g.text[:1500], authors=c.get("authors", ""),
                                              published=c.get("published", ""), source=c.get("source", ""))])
        return {"read": (state.get("read") or []) + new, "log": [f"reader: summarized {len(new)}/{len(todo)}"]}

    return reader


def check_citations(draft: str, items: list[dict]) -> tuple[str, list[str]]:
    """Remove links to URLs that are not among the papers read (hallucinated links)."""
    known = {i["url"] for i in items}
    bad: list[str] = []

    def fix(m: re.Match) -> str:
        if m.group(2) in known:
            return m.group(0)
        bad.append(m.group(2))
        return m.group(1)

    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", fix, draft), bad


def make_writer(deps: Deps):
    def writer(state: DigestState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        items = sorted(state.get("read") or [], key=lambda i: -i["importance"])
        prefs = [p["topic"] for p in deps.memory.preferences()[:8]]
        feedback = state.get("feedback") or ""
        with timed(metrics, "writer"):
            draft = llm.text(
                "writer",
                "You are the Writer of a daily AI and semiconductors digest. Write Markdown: a one-line intro, "
                "then '## Top stories' with the most important items (### linked title, 2 sentences, *Why it matters*), "
                "then '## Also worth a look' as short bullets. Link every item as [title](url) using ONLY the URLs given. "
                "Friendly, plain language, no hype. " + SPOTLIGHT,
                f"ITEMS_JSON: {json.dumps(items, ensure_ascii=False)}\nREADER_INTERESTS: {prefs}\n"
                + (f"HUMAN_FEEDBACK (apply it): {feedback}\nPREVIOUS_DRAFT:\n{state.get('draft','')}" if feedback else ""),
            )
            draft, bad = check_citations(draft, items)
            if bad and metrics:
                metrics.errors.append(f"writer: removed {len(bad)} unknown links")
        return {"draft": draft, "feedback": "", "revisions": state.get("revisions", 0) + (1 if feedback else 0),
                "log": [f"writer: draft {len(draft)} chars" + (" (revised)" if feedback else "")]}

    return writer


# ------------------------------------------------------------------ human in the loop
def make_review(deps: Deps):
    def review(state: DigestState) -> Command:
        decision: Any = interrupt(
            {"draft": state.get("draft", ""), "items": state.get("read") or [],
             "revisions": state.get("revisions", 0),
             "instructions": "Approve to publish, or reject with feedback for a revision."}
        )
        decision = decision if isinstance(decision, dict) else {"approved": bool(decision)}
        if decision.get("approved"):
            update = {"status": "approved", "log": ["human: approved"]}
            if decision.get("edited_draft"):
                update["draft"] = decision["edited_draft"]
            return Command(goto="publish", update=update)
        fb = (decision.get("feedback") or "").strip()
        if fb and state.get("revisions", 0) < MAX_REVISIONS:
            return Command(goto="supervisor", update={"feedback": fb, "log": [f"human: revise ({fb[:80]})"]})
        return Command(goto=END, update={"status": "rejected", "log": ["human: rejected"]})

    return review


def make_publish(deps: Deps):
    def publish(state: DigestState) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        out = Path(deps.settings.digest_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        existing = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"digests": []}
        entry = {"published_at": now, "topic": state.get("topic"), "markdown": state.get("draft", ""),
                 "items": [{k: i[k] for k in ("title", "url", "importance", "source")} for i in state.get("read") or []]}
        existing["digests"] = [entry] + existing.get("digests", [])[:29]
        out.write_text(json.dumps(existing, ensure_ascii=False, indent=1), encoding="utf-8")
        deps.memory.add_note(f"Digest {now[:10]}: " + "; ".join(i["title"] for i in state.get("read") or []), author="writer")
        return {"status": "published", "published_at": now, "log": [f"published to {out.name}"]}

    return publish


# ------------------------------------------------------------------ graph
def build_digest_graph(deps: Deps, checkpointer=None):
    retry = RetryPolicy(max_attempts=2, initial_interval=1.0, retry_on=(LLMError, TimeoutError, ConnectionError))
    g = StateGraph(DigestState)
    g.add_node("supervisor", make_supervisor(deps))
    g.add_node("searcher", make_searcher(deps), retry_policy=retry)
    g.add_node("reader", make_reader(deps), retry_policy=retry)
    g.add_node("writer", make_writer(deps), retry_policy=retry)
    g.add_node("review", make_review(deps), destinations=("publish", "supervisor", END))
    g.add_node("publish", make_publish(deps))
    g.add_node("finish", lambda s: {"status": s.get("status") if s.get("status") in ("published", "rejected") else "failed",
                                    "log": ["finished without a digest"]})
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"],
                            {"searcher": "searcher", "reader": "reader", "writer": "writer", "review": "review", "finish": "finish"})
    for w in ("searcher", "reader", "writer"):
        g.add_edge(w, "supervisor")
    g.add_edge("publish", END)
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())


def run_config(thread_id: str, llm: LLM, metrics: RunMetrics, extra_callbacks: list | None = None) -> dict:
    return {
        "configurable": {"thread_id": thread_id, "metrics": metrics, "llm": llm.with_callbacks([metrics] + (extra_callbacks or []))},
        "recursion_limit": 40,  # hard cap on graph steps, on top of the supervisor's own limit
        "callbacks": extra_callbacks or [],
    }
