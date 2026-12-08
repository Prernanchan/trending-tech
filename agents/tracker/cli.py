"""Command line.

    python -m tracker.cli ingest                 # load the pipeline's papers into long-term memory
    python -m tracker.cli ask "question"         # agentic RAG answer with citations
    python -m tracker.cli digest                 # draft the digest, approve it here in the terminal
    python -m tracker.cli prefer "chiplets" 1.5  # tell the agents what you care about
    python -m tracker.cli runs                   # cost and latency of recent runs
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from tracker.service import RUNS_LOG, Tracker


def show_run(run: dict) -> None:
    print(f"\n-- run {run['run_id']}: {run['latency_s']}s, {run['llm_calls']} LLM calls, "
          f"{run['input_tokens']}+{run['output_tokens']} tokens, ${run['cost_usd']:.5f}"
          + (" (cache hit)" if run.get("cache_hit") else ""))
    print("   path: " + " > ".join(t.split(":", 1)[1] for t in run["trajectory"]))
    for e in run["errors"]:
        print(f"   ! {e}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tracker.cli")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest"); p.add_argument("--days", type=int, default=14)
    p = sub.add_parser("ask"); p.add_argument("question", nargs="+")
    p = sub.add_parser("digest"); p.add_argument("--topic", default="AI and semiconductors")
    p = sub.add_parser("prefer"); p.add_argument("topic"); p.add_argument("weight", type=float, nargs="?", default=1.0)
    sub.add_parser("runs")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    if args.cmd == "runs":
        if not RUNS_LOG.exists():
            print("No runs yet.")
            return 0
        for line in RUNS_LOG.read_text(encoding="utf-8").splitlines()[-15:]:
            r = json.loads(line)
            print(f"{r['kind']:<14}{r['latency_s']:>8.2f}s {r['llm_calls']:>4} calls ${r['cost_usd']:.5f}"
                  f"{'  cache' if r.get('cache_hit') else ''}  {r.get('question', r.get('topic', ''))[:60]}")
        return 0

    t = Tracker()
    print(f"[LLM: {t.settings.llm_provider} | papers in memory: {t.memory.count('papers')}]")

    if args.cmd == "ingest":
        print(f"Ingested {t.ingest_pipeline(days=args.days)} items; memory now has {t.memory.count('papers')} papers.")
    elif args.cmd == "prefer":
        t.memory.set_preference(args.topic, args.weight)
        print("Preferences:", ", ".join(f"{p['topic']} ({p['weight']})" for p in t.memory.preferences()))
    elif args.cmd == "ask":
        r = t.ask(" ".join(args.question))
        print("\n" + r["answer"])
        for c in r["citations"]:
            print(f"  [{c['n']}] {c['title']}  {c['url']}")
        if not r["grounded"]:
            print("  (warning: the groundedness check could not confirm every claim)")
        show_run(r["run"])
    elif args.cmd == "digest":
        d = t.start_digest(args.topic)
        while d["status"] == "awaiting_review":
            print("\n" + "=" * 70 + "\n" + d["draft"] + "\n" + "=" * 70)
            show_run(d["run"])
            choice = input("\nPublish? [y]es / [n]o / or type feedback for a revision: ").strip()
            if choice.lower() in ("y", "yes"):
                d = t.review_digest(d["thread_id"], approved=True)
            elif choice.lower() in ("n", "no", ""):
                d = t.review_digest(d["thread_id"], approved=False)
            else:
                d = t.review_digest(d["thread_id"], approved=False, feedback=choice)
        print(f"\nDigest {d['status']}.")
        for line in d["log"]:
            print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
