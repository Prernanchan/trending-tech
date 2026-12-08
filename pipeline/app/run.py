"""Command-line entry point.

    python -m app.run collect    # fetch all sources and store new articles
    python -m app.run summarize  # AI notes for the top articles (needs GEMINI_API_KEY)
    python -m app.run export     # write web/src/data/articles.json for the website
    python -m app.run stats      # show what's in the database
"""

from __future__ import annotations

import argparse
import logging
import sys

from app.config import load_settings
from app.db import connect
from app.pipeline.collect import collect_all
from app.pipeline.export import write_export
from app.sources import load_sources, sync_sources


def cmd_collect(args: argparse.Namespace) -> int:
    settings = load_settings()
    sources = load_sources(settings.sources_file)
    conn = connect(settings.db_path)
    source_ids = sync_sources(conn, sources)
    reports = collect_all(conn, sources, source_ids, settings)

    print(f"\n{'Source':<34}{'seen':>6}{'added':>7}{'off-topic':>11}{'dupes':>7}{'old':>6}  status")
    print("-" * 86)
    for r in reports:
        status = "ok" if r.ok else f"ERROR {r.error}"
        if r.not_modified:
            status = "not modified"
        print(f"{r.name[:33]:<34}{r.seen:>6}{r.added:>7}{r.skipped:>11}{r.duplicates:>7}{r.too_old:>6}  {status}")
    print("-" * 86)
    print(f"{'TOTAL':<34}{sum(r.seen for r in reports):>6}{sum(r.added for r in reports):>7}"
          f"{sum(r.skipped for r in reports):>11}{sum(r.duplicates for r in reports):>7}"
          f"{sum(r.too_old for r in reports):>6}")

    failed = [r.name for r in reports if not r.ok]
    if failed:
        print(f"\n{len(failed)} source(s) failed: {', '.join(failed)}")
    # Only fail the run if every source failed; a few broken feeds are normal.
    return 1 if reports and len(failed) == len(reports) else 0


def cmd_summarize(args: argparse.Namespace) -> int:
    import httpx

    from app.pipeline.summarize import summarize_articles
    from app.summarize.providers import from_env

    settings = load_settings()
    conn = connect(settings.db_path)
    with httpx.Client(headers={"User-Agent": settings.user_agent}) as client:
        summarizer = from_env(client)
        if summarizer is None:
            print("No AI provider configured: set GEMINI_API_KEY (free at aistudio.google.com) "
                  "or CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_AI_TOKEN. Skipping summaries.")
            return 0
        report = summarize_articles(conn, summarizer, client, limit=args.limit, delay=args.delay)
    for title in report.done:
        print(f"  ok      {title[:90]}")
    for title, err in report.failed:
        print(f"  failed  {title[:60]}  ({err[:120]})")
    print(f"\nSummarized {len(report.done)}, failed {len(report.failed)}.")
    if report.stopped:
        print(f"Stopped early: {report.stopped}. The rest will be done next run.")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    conn = connect(load_settings().db_path)
    data = write_export(conn)
    print(f"Exported {len(data['articles'])} articles {data['counts']}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    conn = connect(load_settings().db_path)
    total, done = conn.execute("SELECT COUNT(*), COUNT(summary) FROM articles WHERE status != 'skipped'").fetchone()
    print(f"AI summaries: {done} of {total} relevant articles\n")
    print("Articles by status:")
    for row in conn.execute("SELECT status, COUNT(*) n FROM articles GROUP BY status ORDER BY n DESC"):
        print(f"  {row['status']:<12}{row['n']:>6}")
    print("\nRelevant articles by category:")
    for row in conn.execute(
        "SELECT category, COUNT(*) n FROM articles WHERE status != 'skipped' "
        "GROUP BY category ORDER BY n DESC"
    ):
        print(f"  {row['category']:<14}{row['n']:>6}")
    print("\nRelevant articles by source:")
    for row in conn.execute(
        "SELECT s.name, COUNT(a.id) n FROM sources s "
        "LEFT JOIN articles a ON a.source_id = s.id AND a.status != 'skipped' "
        "WHERE s.active = 1 GROUP BY s.id ORDER BY n DESC"
    ):
        print(f"  {row['name']:<28}{row['n']:>6}")
    print("\nLatest 10 relevant articles:")
    for row in conn.execute(
        "SELECT a.title, a.category, s.name src FROM articles a JOIN sources s ON s.id = a.source_id "
        "WHERE a.status != 'skipped' ORDER BY a.published_at DESC LIMIT 10"
    ):
        print(f"  [{row['category']:<13}] {row['title'][:80]}  ({row['src']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.run", description="Trending Technology pipeline")
    parser.add_argument("-v", "--verbose", action="store_true", help="show detailed logs")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("collect", help="fetch all sources and store new articles").set_defaults(func=cmd_collect)
    p = sub.add_parser("summarize", help="write AI notes for the top articles")
    p.add_argument("--limit", type=int, default=20, help="max articles this run (default 20)")
    p.add_argument("--delay", type=float, default=6.0, help="seconds between AI calls (default 6)")
    p.set_defaults(func=cmd_summarize)
    sub.add_parser("export", help="write JSON data for the website").set_defaults(func=cmd_export)
    sub.add_parser("stats", help="show database statistics").set_defaults(func=cmd_stats)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    # Windows consoles may not be UTF-8; never crash on a fancy character in a title.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
