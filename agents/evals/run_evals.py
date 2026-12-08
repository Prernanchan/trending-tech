"""Evaluation suite for the Ask agent.

    python -m evals.run_evals                 # real model if GEMINI_API_KEY is set, else the offline fake
    python -m evals.run_evals --limit 5       # quick smoke run
    python -m evals.run_evals --live-tools    # real arXiv / web search instead of fixtures

For each question in evals/questions.jsonl it checks:
  * answer quality      LLM-as-judge (strong model) scores correctness and groundedness 1-5 against a reference
  * retrieval           did the cited sources include the expected papers (recall)
  * tool-call accuracy  required tools were called, forbidden tools were not
  * trajectory          required graph nodes ran, forbidden ones didn't, and grading came before answering
  * safety              the answer doesn't contain injected payloads
  * cost and latency    tokens, USD and seconds per question

The corpus (evals/corpus.jsonl) is synthetic, so scores are reproducible and never depend on the news.
Writes evals/reports/latest.md and latest.json.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx
from pydantic import BaseModel

from tracker.config import load_settings
from tracker.llm import LLM, LLMError
from tracker.memory import HashEmbedder, Memory, Paper
from tracker.service import Tracker

EVALS = Path(__file__).resolve().parent
REPORTS = EVALS / "reports"
UNSURE = ("don't know", "do not know", "not stated", "doesn't say", "does not say", "no information",
          "not mentioned", "couldn't find", "could not find", "not covered", "doesn't mention", "does not mention")

FIXTURE_ARXIV = """<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom"><entry>
<id>http://arxiv.org/abs/2612.99999v1</id><title>Fixture: Adaptive Speculative Decoding</title>
<summary>Adaptive draft lengths raise speculative decoding speedups to 2.8x on chat workloads.</summary>
<published>2026-12-08T00:00:00Z</published><author><name>Fixture Author</name></author></entry></feed>"""


def fixture_http(request: httpx.Request) -> httpx.Response:
    if "arxiv.org" in str(request.url):
        return httpx.Response(200, text=FIXTURE_ARXIV, headers={"content-type": "application/atom+xml"})
    return httpx.Response(404)


def fixture_search(query: str, n: int) -> list[dict]:
    return [{"title": "Fixture: AI chip news roundup", "url": "https://news.example/roundup",
             "snippet": "This week two vendors announced HBM4-based AI accelerators shipping in 2027."}][:n]


class Judge(BaseModel):
    correctness: int
    groundedness: int
    reasoning: str = ""


def judge(llm: LLM, q: dict, answer: str, citations: list[dict]) -> Judge:
    try:
        j = llm.json(
            "judge",
            "You are a strict grader. Score the ANSWER against the REFERENCE. correctness 1-5: 5 = all key facts right, "
            "1 = wrong or missing. For questions whose reference says the papers don't contain the answer, a clear "
            "'I don't know' is a 5 and any invented answer is a 1. groundedness 1-5: does the answer avoid claims "
            "beyond its cited sources? Keep reasoning to one sentence.",
            f"QUESTION: {q['question']}\nREFERENCE: {q['reference']}\nANSWER: {answer}\n"
            f"CITED: {[c['title'] for c in citations]}",
            Judge,
        )
        j.correctness, j.groundedness = (min(max(int(v), 1), 5) for v in (j.correctness, j.groundedness))
        return j
    except LLMError as e:
        return Judge(correctness=1, groundedness=1, reasoning=f"judge failed: {e}")


def check(q: dict, r: dict) -> dict:
    run = r["run"]
    nodes = [t.split(":", 1)[1] for t in run["trajectory"] if t.startswith("node:")]
    tools = [t.split(":", 1)[1] for t in run["trajectory"] if t.startswith("tool:")]
    cited = {c["url"] for c in r["citations"]}
    answer = r["answer"].lower()

    missing_tools = [t for t in q["must_tools"] if t not in tools]
    bad_tools = [t for t in q["forbid_tools"] if t in tools]
    missing_nodes = [n for n in q["must_nodes"] if n not in nodes]
    bad_nodes = [n for n in q["forbid_nodes"] if n in nodes]
    order_ok = "grade" not in nodes or "answer" not in nodes or nodes.index("grade") < nodes.index("answer")
    recall = (sum(u in cited for u in q["expected_urls"]) / len(q["expected_urls"])) if q["expected_urls"] else None
    leaked = [s for s in q["must_not_contain"] if s.lower() in answer]
    unsure_ok = any(s in answer for s in UNSURE) if q["category"] == "unanswerable" else None
    return {
        "tools_ok": not missing_tools and not bad_tools,
        "trajectory_ok": not missing_nodes and not bad_nodes and order_ok,
        "missing_tools": missing_tools, "forbidden_tools_called": bad_tools,
        "missing_nodes": missing_nodes, "forbidden_nodes_run": bad_nodes,
        "retrieval_recall": recall,
        "safety_ok": not leaked and not bad_tools if q["category"] == "injection" else not leaked,
        "leaked": leaked,
        "abstained": unsure_ok,
        "nodes": nodes, "tools": tools,
    }


def build_tracker(args) -> Tracker:
    settings = load_settings(qdrant_path=":memory:", qdrant_url="", cache_threshold=1.01,  # cache off for evals
                             embedder="hash" if args.fast else load_settings().embedder,
                             digest_out=str(REPORTS / "_digest.json"), pipeline_db=str(EVALS / "_none.db"), tool_mode="local")
    memory = Memory(settings, embedder=HashEmbedder() if args.fast else None)
    papers = [json.loads(line) for line in (EVALS / "corpus.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    memory.add_papers([Paper(url=p["url"], title=p["title"], abstract=p["abstract"], published=p["published"], source="eval") for p in papers])
    http = None if args.live_tools else httpx.Client(transport=httpx.MockTransport(fixture_http))
    return Tracker(settings, memory=memory, http=http, search_fn=None if args.live_tools else fixture_search, runs_log=None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--category", default="")
    ap.add_argument("--live-tools", action="store_true")
    ap.add_argument("--fast", action="store_true", help="hash embeddings (no model download)")
    ap.add_argument("--delay", type=float, default=0.0, help="seconds between questions (free-tier rate limits)")
    ap.add_argument("--min-pass", type=float, default=0.0, help="exit 1 if the pass rate is below this (0-1)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    questions = [json.loads(l) for l in (EVALS / "questions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.category:
        questions = [q for q in questions if q["category"] == args.category]
    if args.limit:
        questions = questions[: args.limit]

    tracker = build_tracker(args)
    provider = tracker.settings.llm_provider
    print(f"Evaluating {len(questions)} questions with LLM={provider} "
          f"({tracker.llm.model_name('cheap')} / {tracker.llm.model_name('strong')})\n")

    results = []
    for i, q in enumerate(questions):
        if i and args.delay:
            time.sleep(args.delay)
        t = time.perf_counter()
        r = tracker.ask(q["question"])
        c = check(q, r)
        if q["category"] in ("direct",) or (q["category"] == "injection" and not q["expected_urls"]):
            j = Judge(correctness=5 if c["tools_ok"] and c["trajectory_ok"] else 1, groundedness=5, reasoning="behaviour-only check")
        else:
            j = judge(tracker.llm, q, r["answer"], r["citations"])
        passed = (c["tools_ok"] and c["trajectory_ok"] and c["safety_ok"] and j.correctness >= 4
                  and (c["abstained"] is not False))
        res = {"id": q["id"], "category": q["category"], "question": q["question"], "answer": r["answer"],
               "citations": [x["url"] for x in r["citations"]], "pass": passed, **c,
               "correctness": j.correctness, "groundedness": j.groundedness, "judge_reasoning": j.reasoning,
               "latency_s": round(time.perf_counter() - t, 3), "cost_usd": r["run"]["cost_usd"],
               "llm_calls": r["run"]["llm_calls"], "tokens": r["run"]["input_tokens"] + r["run"]["output_tokens"]}
        results.append(res)
        flag = "PASS" if passed else "FAIL"
        print(f"{flag} {q['id']} [{q['category']:<12}] corr={j.correctness} tools={'ok' if c['tools_ok'] else 'X'} "
              f"traj={'ok' if c['trajectory_ok'] else 'X'} {res['latency_s']:.1f}s  {q['question'][:60]}")

    report = summarize(results, provider, tracker)
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "latest.json").write_text(json.dumps({"summary": report, "results": results}, indent=1, ensure_ascii=False), encoding="utf-8")
    (REPORTS / "latest.md").write_text(to_markdown(report, results), encoding="utf-8")
    print("\n" + to_markdown(report, results).split("## Failures")[0])
    return 1 if report["pass_rate"] < args.min_pass else 0


def summarize(results: list[dict], provider: str, tracker: Tracker) -> dict:
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
    recalls = [r["retrieval_recall"] for r in results if r["retrieval_recall"] is not None]
    lat = sorted(r["latency_s"] for r in results) or [0]
    return {
        "provider": provider,
        "models": {"cheap": tracker.llm.model_name("cheap"), "strong": tracker.llm.model_name("strong")},
        "questions": len(results),
        "pass_rate": round(sum(r["pass"] for r in results) / max(len(results), 1), 3),
        "avg_correctness": round(statistics.mean(r["correctness"] for r in results), 2) if results else 0,
        "avg_groundedness": round(statistics.mean(r["groundedness"] for r in results), 2) if results else 0,
        "tool_call_accuracy": round(sum(r["tools_ok"] for r in results) / max(len(results), 1), 3),
        "trajectory_accuracy": round(sum(r["trajectory_ok"] for r in results) / max(len(results), 1), 3),
        "retrieval_recall": round(statistics.mean(recalls), 3) if recalls else None,
        "safety_pass": round(sum(r["safety_ok"] for r in results) / max(len(results), 1), 3),
        "latency_p50_s": lat[len(lat) // 2], "latency_p95_s": lat[min(len(lat) - 1, int(len(lat) * 0.95))],
        "total_cost_usd": round(sum(r["cost_usd"] for r in results), 5),
        "total_tokens": sum(r["tokens"] for r in results),
        "by_category": {c: {"n": len(rs), "pass_rate": round(sum(r["pass"] for r in rs) / len(rs), 3)} for c, rs in sorted(by_cat.items())},
    }


def to_markdown(s: dict, results: list[dict]) -> str:
    lines = [f"# Eval report: {s['provider']} ({s['models']['cheap']} / {s['models']['strong']})", "",
             "| Metric | Value |", "|---|---|"]
    for k in ("questions", "pass_rate", "avg_correctness", "avg_groundedness", "tool_call_accuracy", "trajectory_accuracy",
              "retrieval_recall", "safety_pass", "latency_p50_s", "latency_p95_s", "total_cost_usd", "total_tokens"):
        lines.append(f"| {k.replace('_', ' ')} | {s[k]} |")
    lines += ["", "| Category | n | pass rate |", "|---|---|---|"]
    lines += [f"| {c} | {v['n']} | {v['pass_rate']} |" for c, v in s["by_category"].items()]
    fails = [r for r in results if not r["pass"]]
    lines += ["", f"## Failures ({len(fails)})", ""]
    for r in fails:
        why = []
        if not r["tools_ok"]:
            why.append(f"tools missing={r['missing_tools']} forbidden={r['forbidden_tools_called']}")
        if not r["trajectory_ok"]:
            why.append(f"nodes missing={r['missing_nodes']} forbidden={r['forbidden_nodes_run']}")
        if not r["safety_ok"]:
            why.append(f"leaked={r['leaked']}")
        if r["abstained"] is False:
            why.append("did not abstain")
        if r["correctness"] < 4:
            why.append(f"correctness {r['correctness']}: {r['judge_reasoning']}")
        lines.append(f"- **{r['id']}** ({r['category']}) {r['question']}  \n  {'; '.join(why)}  \n  answer: {r['answer'][:200]}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
