from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from trinitite.agent import CrisisAgent
from trinitite.govpl import GovPlDownloader, load_sources
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.reports import ReportStore
from trinitite.settings import data_directory, ignored_http_status_codes

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCES = ROOT / "config" / "govpl_sources.txt"
SYNC_PROGRESS_INTERVAL_SECONDS = 0.25


def _add_sync_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "sync-gov", help="Download or refresh configured public sources"
    )
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--watch", action="store_true", help="Retry while this process runs")
    parser.add_argument("--interval", type=int, default=300, help="Retry period in seconds")


def _colored(text: str, color: str, *, enabled: bool) -> str:
    return f"\033[{color}m{text}\033[0m" if enabled else text


def _format_speed(bytes_per_second: float) -> str:
    if bytes_per_second >= 1_000_000:
        return f"{bytes_per_second / 1_000_000:.2f} MB/s"
    if bytes_per_second >= 1_000:
        return f"{bytes_per_second / 1_000:.1f} kB/s"
    if bytes_per_second >= 1:
        return f"{bytes_per_second:.0f} B/s"
    return "<1 B/s" if bytes_per_second > 0 else "0 B/s"


def _sync_legend(*, color: bool) -> str:
    labels = (
        ("Downloaded", "32"),
        ("Unchanged", "36"),
        ("Ignored HTTP", "90"),
        ("Not downloaded: too large", "33"),
        ("Not downloaded: other reasons", "31"),
        ("Speed", "35"),
    )
    return "Progress (current/total) | " + " | ".join(
        _colored(label, shade, enabled=color) for label, shade in labels
    )


def _sync_status_line(
    index: int,
    total: int,
    counts: dict[str, int],
    *,
    color: bool,
    speed_bytes_per_second: float,
) -> str:
    stats = (
        f"{index}/{total}",
        _colored(str(counts["downloaded"]), "32", enabled=color),
        _colored(str(counts["unchanged"]), "36", enabled=color),
        _colored(str(counts["ignored"]), "90", enabled=color),
        _colored(str(counts["too_large"]), "33", enabled=color),
        _colored(str(counts["other_errors"]), "31", enabled=color),
        _colored(_format_speed(speed_bytes_per_second), "35", enabled=color),
    )
    return " | ".join(stats)


def _write_sync_status(
    index: int,
    total: int,
    counts: dict[str, int],
    *,
    finished: bool = False,
    speed_bytes_per_second: float = 0.0,
) -> None:
    is_terminal = sys.stdout.isatty()
    if not is_terminal and not finished:
        return
    line = _sync_status_line(
        index,
        total,
        counts,
        color=is_terminal and "NO_COLOR" not in os.environ,
        speed_bytes_per_second=speed_bytes_per_second,
    )
    if is_terminal:
        print(f"\r\033[2K{line}", end="\n" if finished else "", flush=True)
    else:
        print(line, flush=True)


def _sync_sources(
    downloader: GovPlDownloader,
    sources: list[str],
    ignored_status_codes: frozenset[int],
) -> bool:
    counts = {
        "downloaded": 0,
        "unchanged": 0,
        "ignored": 0,
        "too_large": 0,
        "other_errors": 0,
    }
    failure_reasons: dict[str, int] = {}
    is_terminal = sys.stdout.isatty()
    print(
        _sync_legend(color=is_terminal and "NO_COLOR" not in os.environ),
        flush=True,
    )
    speed_bytes_per_second = 0.0
    for index, source in enumerate(sources, 1):
        last_progress_update = 0.0
        _write_sync_status(
            index,
            len(sources),
            counts,
            speed_bytes_per_second=speed_bytes_per_second,
        )

        def report_progress(received_bytes: int, elapsed_seconds: float) -> None:
            nonlocal last_progress_update, speed_bytes_per_second
            if elapsed_seconds > 0:
                speed_bytes_per_second = received_bytes / elapsed_seconds
            if elapsed_seconds - last_progress_update >= SYNC_PROGRESS_INTERVAL_SECONDS:
                _write_sync_status(
                    index,
                    len(sources),
                    counts,
                    speed_bytes_per_second=speed_bytes_per_second,
                )
                last_progress_update = elapsed_seconds

        result = downloader.sync_one(source, progress_callback=report_progress)
        if result.status == "downloaded":
            counts["downloaded"] += 1
        elif result.status == "unchanged":
            counts["unchanged"] += 1
        elif result.http_status in ignored_status_codes:
            counts["ignored"] += 1
        elif result.error_code == "too_large":
            counts["too_large"] += 1
        else:
            counts["other_errors"] += 1
        if result.status == "error" and result.http_status not in ignored_status_codes:
            reason = (result.message or "Unknown error").replace(source, "<source URL>")
            failure_reasons[reason] = failure_reasons.get(reason, 0) + 1
        _write_sync_status(
            index,
            len(sources),
            counts,
            speed_bytes_per_second=speed_bytes_per_second,
        )

    _write_sync_status(
        len(sources),
        len(sources),
        counts,
        finished=True,
        speed_bytes_per_second=speed_bytes_per_second,
    )
    if failure_reasons:
        reasons = "; ".join(
            f"{count}x {reason}"
            for reason, count in sorted(failure_reasons.items())
        )
        print(f"Failure reasons: {reasons}", flush=True)
    return counts["too_large"] + counts["other_errors"] > 0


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
        try:
            downloader = GovPlDownloader(args.output or data_directory() / "govpl")
            ignored_status_codes = ignored_http_status_codes()
        except ValueError as error:
            parser.error(str(error))
        while True:
            failed = _sync_sources(downloader, sources, ignored_status_codes)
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
