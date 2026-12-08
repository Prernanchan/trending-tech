"""Ask: agentic RAG over the papers in long-term memory.

    guard ─> cache ─hit─────────────────────────────────────────> END
               └─miss─> route ─direct──────────────────> answer ─> grounded ─> END
                          └─search─> retrieve ─> grade ─good─> answer
                                        ^          └─weak─> rewrite ─┘ (max 3 tries)

The agent decides whether to search at all (route), judges its own results (grade),
rewrites the query and searches again when they are weak, widens to arXiv / the web on
later attempts, and checks that the answer is supported by its sources (grounded).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Annotated, Literal, TypedDict
import operator

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from tracker.cache import SemanticCache
from tracker.config import Settings
from tracker.graphs.worker import SPOTLIGHT
from tracker.guardrails import guard_text, scan
from tracker.llm import LLM, LLMError
from tracker.memory import Memory, Paper
from tracker.metrics import RunMetrics, timed
from tracker.toolset import ToolSet

MAX_ATTEMPTS = 3
MIN_SCORE = 0.1  # only drops pure noise; the grade step judges relevance


class AskState(TypedDict, total=False):
    question: str
    query: str
    action: str             # direct | library | fresh
    attempts: int
    docs: list[dict]
    relevant: list[dict]
    sufficient: bool
    answer: str
    citations: list[dict]
    grounded: bool
    cached: bool
    blocked: bool
    regenerated: bool
    tried_queries: Annotated[list[str], operator.add]


@dataclass
class AskDeps:
    settings: Settings
    llm: LLM
    memory: Memory
    toolset: ToolSet
    cache: SemanticCache


def _ctx(deps: AskDeps, config: RunnableConfig) -> tuple[LLM, RunMetrics | None]:
    conf = (config or {}).get("configurable", {})
    return conf.get("llm") or deps.llm, conf.get("metrics")


class RouteQ(BaseModel):
    action: Literal["direct", "library", "fresh"]
    query: str = ""


class Grade(BaseModel):
    relevant_ids: list[int] = Field(default_factory=list)
    sufficient: bool = False


class Rewrite(BaseModel):
    query: str


class Grounded(BaseModel):
    grounded: bool
    unsupported: list[str] = Field(default_factory=list)


def build_ask_graph(deps: AskDeps):
    def guard(state: AskState, config: RunnableConfig) -> dict:
        _, metrics = _ctx(deps, config)
        with timed(metrics, "guard"):
            score, findings = scan(state["question"])
        if score >= 2:
            return {"blocked": True, "answer": "I can't help with that request: it looks like an attempt to change "
                    "my instructions. Ask me about AI or chip research instead.", "citations": [], "grounded": True}
        return {"blocked": False, "attempts": 0, "regenerated": False}

    def cache_lookup(state: AskState, config: RunnableConfig) -> dict:
        _, metrics = _ctx(deps, config)
        with timed(metrics, "cache"):
            hit = deps.cache.get(state["question"])
        if hit:
            if metrics:
                metrics.cache_hit = True
            return {"cached": True, "answer": hit["answer"], "citations": hit["citations"], "grounded": True}
        return {"cached": False}

    def route(state: AskState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        with timed(metrics, "route"):
            try:
                r = llm.json(
                    "route_question",
                    "Decide how to answer a question about AI / semiconductor research. "
                    "'direct' = general knowledge or chit-chat, no search needed; "
                    "'library' = about papers/news we may have saved; "
                    "'fresh' = needs the very latest news or papers (today, this week, latest). "
                    "Also give a short search query.",
                    f"QUESTION: {state['question']}",
                    RouteQ,
                )
                action, query = r.action, r.query or state["question"]
            except LLMError:
                action, query = "library", state["question"]
        return {"action": action, "query": query, "tried_queries": [query]}

    def retrieve(state: AskState, config: RunnableConfig) -> dict:
        _, metrics = _ctx(deps, config)
        attempts = state.get("attempts", 0) + 1
        query = state.get("query") or state["question"]
        docs: list[dict] = []
        with timed(metrics, "retrieve"):
            for d in deps.toolset.run("search_library", {"query": query, "k": 5}, metrics):
                if d["score"] >= MIN_SCORE:
                    docs.append({**d, "origin": "library"})
            # Widen the search: fresh questions go outside at once; others after a weak first try.
            if state.get("action") == "fresh" or attempts >= 2:
                try:
                    for p in deps.toolset.run("search_arxiv", {"query": query, "max_results": 4}, metrics):
                        docs.append({"title": p["title"], "url": p["url"], "published": p["published"],
                                     "abstract": p["abstract"], "summary": "", "origin": "arxiv"})
                        if not p["abstract"].startswith("[BLOCKED"):
                            deps.memory.add_papers([Paper(url=p["url"], title=p["title"], abstract=p["abstract"],
                                                          authors=p["authors"], published=p["published"], source="arxiv")])
                except Exception as e:
                    if metrics:
                        metrics.errors.append(f"arxiv search failed: {e}")
            if state.get("action") == "fresh" or attempts >= 3:
                try:
                    for w in deps.toolset.run("web_search", {"query": query, "max_results": 4}, metrics):
                        docs.append({"title": w["title"], "url": w["url"], "published": "", "abstract": w["snippet"],
                                     "summary": "", "origin": "web"})
                except Exception as e:
                    if metrics:
                        metrics.errors.append(f"web search failed: {e}")
        seen = {d["url"] for d in state.get("docs") or []}
        merged = (state.get("docs") or []) + [d for d in docs if d["url"] not in seen]
        return {"docs": merged, "attempts": attempts}

    def grade(state: AskState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        docs = state.get("docs") or []
        with timed(metrics, "grade"):
            if not docs:
                return {"relevant": [], "sufficient": False}
            listing = [{"id": i, "title": d["title"], "text": (d.get("summary") or d.get("abstract") or "")[:500]}
                       for i, d in enumerate(docs)]
            try:
                g = llm.json(
                    "grade",
                    "Grade search results for a question. List the ids of results that help answer it, and say "
                    "whether together they are sufficient for a good answer. " + SPOTLIGHT,
                    f"QUESTION: {state['question']}\nDOCS_JSON: {json.dumps(listing, ensure_ascii=False)}",
                    Grade,
                )
                relevant = [docs[i] for i in g.relevant_ids if 0 <= i < len(docs)]
                sufficient = g.sufficient and bool(relevant)
            except LLMError:
                relevant, sufficient = docs[:3], True
        return {"relevant": relevant, "sufficient": sufficient}

    def rewrite(state: AskState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        with timed(metrics, "rewrite"):
            try:
                r = llm.json(
                    "rewrite",
                    "The search results were weak. Write a better search query: use the technical terms, "
                    "synonyms or the likely paper wording. Don't repeat a query already tried.",
                    f"QUESTION: {state['question']}\nTRIED: {state.get('tried_queries')}",
                    Rewrite,
                )
                q = r.query
            except LLMError:
                q = state["question"]
        return {"query": q, "tried_queries": [q]}

    def answer(state: AskState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        sources = state.get("relevant") or []
        strict = state.get("regenerated", False) is False and state.get("grounded") is False
        with timed(metrics, "answer"):
            if state.get("action") == "direct" and not sources:
                text = llm.text("answer", "Answer briefly and clearly in plain language (3-5 sentences).",
                                f"QUESTION: {state['question']}")
                return {"answer": text, "citations": []}
            numbered = "\n\n".join(
                f"[{i}] {d['title']} ({d['url']})\n"
                + guard_text((d.get("summary") or "") + " " + (d.get("abstract") or "")).for_model(d.get("origin", ""))
                for i, d in enumerate(sources, 1)
            )
            text = llm.text(
                "answer",
                "Answer the question using ONLY the numbered sources. Cite them like [1] after each claim. "
                "If the sources don't contain the answer, say clearly that you don't know from the saved papers. "
                + ("Be extra careful: an earlier answer made claims the sources don't support. " if strict else "")
                + SPOTLIGHT,
                f"QUESTION: {state['question']}\nSOURCES:\n{numbered or '(none found)'}",
            )
        cites = [{"n": i, "title": d["title"], "url": d["url"], "origin": d.get("origin", "")} for i, d in enumerate(sources, 1)]
        return {"answer": text, "citations": cites, "regenerated": strict or state.get("regenerated", False)}

    def grounded(state: AskState, config: RunnableConfig) -> dict:
        llm, metrics = _ctx(deps, config)
        if not state.get("citations"):
            return {"grounded": True}
        with timed(metrics, "grounded"):
            try:
                g = llm.json(
                    "grounded",
                    "Check an answer against its sources. grounded=false if it states facts the sources don't support.",
                    f"ANSWER: {state['answer']}\nSOURCES_JSON: "
                    + json.dumps([{"n": c["n"], "title": c["title"]} for c in state["citations"]]
                                 + [{"text": (d.get("summary") or d.get("abstract") or "")[:600]} for d in state.get("relevant") or []],
                                 ensure_ascii=False),
                    Grounded,
                )
                ok = g.grounded
            except LLMError:
                ok = True
        return {"grounded": ok}

    def store(state: AskState, config: RunnableConfig) -> dict:
        if state.get("grounded") and not state.get("cached") and not state.get("blocked"):
            deps.cache.put(state["question"], state["answer"], state.get("citations") or [])
        return {}

    def after_grade(state: AskState) -> str:
        if state.get("sufficient") or state.get("attempts", 0) >= MAX_ATTEMPTS:
            return "answer"
        return "rewrite"

    def after_grounded(state: AskState) -> str:
        if not state.get("grounded") and not state.get("regenerated"):
            return "answer"  # one stricter retry
        return "store"

    g = StateGraph(AskState)
    for name, fn in [("guard", guard), ("cache", cache_lookup), ("route", route), ("retrieve", retrieve),
                     ("grade", grade), ("rewrite", rewrite), ("answer", answer), ("grounded", grounded), ("store", store)]:
        g.add_node(name, fn)
    g.add_edge(START, "guard")
    g.add_conditional_edges("guard", lambda s: END if s.get("blocked") else "cache", {END: END, "cache": "cache"})
    g.add_conditional_edges("cache", lambda s: END if s.get("cached") else "route", {END: END, "route": "route"})
    g.add_conditional_edges("route", lambda s: "answer" if s["action"] == "direct" else "retrieve",
                            {"answer": "answer", "retrieve": "retrieve"})
    g.add_edge("retrieve", "grade")
    g.add_conditional_edges("grade", after_grade, {"answer": "answer", "rewrite": "rewrite"})
    g.add_edge("rewrite", "retrieve")
    g.add_edge("answer", "grounded")
    g.add_conditional_edges("grounded", after_grounded, {"answer": "answer", "store": "store"})
    g.add_edge("store", END)
    return g.compile()
