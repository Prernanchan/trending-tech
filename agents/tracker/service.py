"""The tracker as one object: used by the FastAPI app, the CLI and the evaluation suite."""

from __future__ import annotations

import json
import logging
import uuid
from collections import OrderedDict
from pathlib import Path

import httpx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tracker import tracing
from tracker.cache import SemanticCache
from tracker.config import AGENTS_DIR, Settings, load_settings
from tracker.graphs.ask import AskDeps, build_ask_graph
from tracker.graphs.digest import Deps, build_digest_graph, run_config
from tracker.llm import LLM
from tracker.memory import Memory, Paper
from tracker.metrics import RunMetrics
from tracker.tools import SearchFn, Toolbox
from tracker.toolset import ToolSet, make_toolset

log = logging.getLogger(__name__)
RUNS_LOG = AGENTS_DIR / "data" / "runs.jsonl"


class Tracker:
    def __init__(
        self,
        settings: Settings | None = None,
        memory: Memory | None = None,
        llm: LLM | None = None,
        toolset: ToolSet | None = None,
        http: httpx.Client | None = None,
        search_fn: SearchFn | None = None,
        runs_log: Path | None = RUNS_LOG,
    ):
        self.settings = settings or load_settings()
        self.memory = memory or Memory(self.settings)
        self.llm = llm or LLM(self.settings)
        self.toolbox = Toolbox(self.settings, self.memory, client=http, search_fn=search_fn)
        self.toolset = toolset or make_toolset(self.settings, self.toolbox)
        self.cache = SemanticCache(self.memory, self.settings.cache_threshold, self.settings.cache_ttl_hours)
        self.checkpointer = InMemorySaver()
        self.digest_graph = build_digest_graph(Deps(self.settings, self.llm, self.memory, self.toolset), self.checkpointer)
        self.ask_graph = build_ask_graph(AskDeps(self.settings, self.llm, self.memory, self.toolset, self.cache))
        self.runs: OrderedDict[str, dict] = OrderedDict()
        self.runs_log = runs_log

    # ------------------------------------------------------------ runs
    def _new_run(self, kind: str) -> RunMetrics:
        return RunMetrics(run_id=uuid.uuid4().hex[:12], kind=kind)

    def _record(self, metrics: RunMetrics, extra: dict | None = None) -> dict:
        summary = metrics.finish().summary() | (extra or {})
        self.runs[metrics.run_id] = summary
        while len(self.runs) > 500:
            self.runs.popitem(last=False)
        if self.runs_log:
            self.runs_log.parent.mkdir(parents=True, exist_ok=True)
            with self.runs_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(summary, default=str) + "\n")
        tracing.flush()
        return summary

    # ------------------------------------------------------------ ask
    def ask(self, question: str) -> dict:
        metrics = self._new_run("ask")
        cbs = tracing.callbacks()
        config = {
            "configurable": {"metrics": metrics, "llm": self.llm.with_callbacks([metrics] + cbs)},
            "recursion_limit": 30,
            "callbacks": cbs,
            "run_name": "ask",
        }
        try:
            state = self.ask_graph.invoke({"question": question.strip()[:1000]}, config)
        except Exception as e:
            metrics.errors.append(f"ask failed: {e}")
            run = self._record(metrics, {"question": question})
            return {"answer": "Sorry, something went wrong answering that. Please try again.", "citations": [],
                    "grounded": False, "error": str(e)[:200], "run": run}
        run = self._record(metrics, {"question": question, "attempts": state.get("attempts", 0),
                                     "queries": state.get("tried_queries", [])})
        return {
            "answer": state.get("answer", ""),
            "citations": state.get("citations", []),
            "grounded": state.get("grounded", True),
            "cached": state.get("cached", False),
            "blocked": state.get("blocked", False),
            "action": state.get("action"),
            "run": run,
        }

    # ------------------------------------------------------------ digest (human in the loop)
    def _digest_view(self, thread_id: str, run: dict) -> dict:
        snap = self.digest_graph.get_state({"configurable": {"thread_id": thread_id}})
        values = snap.values or {}
        pending = [i.value for t in snap.tasks for i in (t.interrupts or [])]
        status = "awaiting_review" if pending else values.get("status", "failed")
        return {"thread_id": thread_id, "status": status, "draft": values.get("draft", ""),
                "items": values.get("read", []), "revisions": values.get("revisions", 0),
                "log": values.get("log", []), "run": run}

    def start_digest(self, topic: str = "AI and semiconductors") -> dict:
        thread_id = f"digest-{uuid.uuid4().hex[:10]}"
        metrics = self._new_run("digest")
        cbs = tracing.callbacks()
        config = run_config(thread_id, self.llm, metrics, cbs)
        try:
            self.digest_graph.invoke({"topic": topic, "status": "running", "steps": 0, "revisions": 0}, config)
        except Exception as e:
            metrics.errors.append(f"digest failed: {e}")
        return self._digest_view(thread_id, self._record(metrics, {"thread_id": thread_id, "topic": topic}))

    def review_digest(self, thread_id: str, approved: bool, feedback: str = "", edited_draft: str = "") -> dict:
        metrics = self._new_run("digest-review")
        cbs = tracing.callbacks()
        config = run_config(thread_id, self.llm, metrics, cbs)
        snap = self.digest_graph.get_state({"configurable": {"thread_id": thread_id}})
        if not any(t.interrupts for t in snap.tasks):
            raise KeyError(f"no digest awaiting review with id {thread_id}")
        try:
            self.digest_graph.invoke(
                Command(resume={"approved": approved, "feedback": feedback, "edited_draft": edited_draft}), config
            )
        except Exception as e:
            metrics.errors.append(f"digest review failed: {e}")
        return self._digest_view(thread_id, self._record(metrics, {"thread_id": thread_id, "approved": approved}))

    def get_digest(self, thread_id: str) -> dict:
        return self._digest_view(thread_id, self.runs.get(thread_id, {}))

    def published_digests(self) -> list[dict]:
        p = Path(self.settings.digest_out)
        return json.loads(p.read_text(encoding="utf-8")).get("digests", []) if p.exists() else []

    # ------------------------------------------------------------ memory
    def ingest_pipeline(self, days: int = 14, limit: int = 300) -> int:
        """Load the pipeline's recent papers/articles into long-term memory (vector DB)."""
        items = self.toolbox.recent_from_pipeline(days=days, limit=limit)
        seed = AGENTS_DIR / "data" / "seed_papers.jsonl"
        if not items and seed.exists():  # deployed backend: no pipeline DB, CI ships a seed file
            from tracker.guardrails import guard_text

            items = [json.loads(line) for line in seed.read_text(encoding="utf-8").splitlines() if line.strip()]
            for i in items:
                i["abstract"] = guard_text(i.get("abstract", "")).text[:1200]
        papers = [Paper(url=i["url"], title=i["title"], abstract=i.get("abstract", ""), summary=i.get("summary", ""),
                        authors=i.get("authors", ""), published=i.get("published", ""), source=i.get("source", ""))
                  for i in items]
        return self.memory.add_papers(papers)
