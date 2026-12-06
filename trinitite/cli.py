from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from trinitite.agent import CrisisAgent
from trinitite.govpl import GovPlDownloader, SyncResult, load_sources
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.reports import ReportStore
from trinitite.settings import data_directory

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCES = ROOT / "config" / "govpl_sources.txt"


def _add_sync_parser(subparsers) -> None:
    parser = subparsers.add_parser("sync-gov", help="Download or refresh gov.pl sources")
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--watch", action="store_true", help="Retry while this process runs")
    parser.add_argument("--interval", type=int, default=300, help="Retry period in seconds")


def _print_sync_results(results: list[SyncResult], *, repeat: bool) -> bool:
    failed = False
    for result in results:
        detail = f" — {result.message}" if result.message else ""
        path = f" — {result.path}" if result.path else ""
        output = sys.stderr if result.status == "error" else sys.stdout
        print(f"{result.status}: {result.url}{path}{detail}", file=output)
        failed |= result.status == "error"
    if failed and not repeat:
        print("Nie wszystkie źródła udało się pobrać.", file=sys.stderr)
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="trinitite")
    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_sync_parser(subparsers)
    subparsers.add_parser("search", help="Search downloaded local text sources").add_argument(
        "query"
    )
    subparsers.add_parser("ask", help="Show grounded local search results").add_argument("query")
    subparsers.add_parser("report", help="Save a local operator report").add_argument("content")
    args = parser.parse_args(argv)

    if args.command == "sync-gov":
        if args.interval < 1:
            parser.error("--interval must be at least one second")
        sources = load_sources(args.sources)
        if not sources:
            parser.error(f"No sources configured in {args.sources}")
        downloader = GovPlDownloader(args.output or data_directory() / "govpl")
        while True:
            failed = _print_sync_results(downloader.sync_all(sources), repeat=args.watch)
            if not args.watch:
                return int(failed)
            time.sleep(args.interval)

    data_dir = data_directory()
    knowledge = LocalKnowledgeBase(data_dir / "govpl")
    if args.command == "search":
        results = knowledge.search(args.query)
        for result in results:
            print(f"{result.title or result.section} [{result.section}]\n{result.text}\n")
        if not results:
            print("No matching local text sources found.")
        return 0
    if args.command == "ask":
        print(CrisisAgent(knowledge).ask(args.query))
        return 0
    if args.command == "report":
        reports = ReportStore(data_dir / "reports.sqlite3")
        report_id = reports.save(args.content)
        print(f"Saved local report #{report_id}")
        return 0
    return 2
