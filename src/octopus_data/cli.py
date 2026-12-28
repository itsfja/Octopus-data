"""Command line entry point for the octopus tool."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import datetime, timezone

from octopus_data import __version__
from octopus_data.config import load_settings
from octopus_data.logging import setup_logging
from octopus_data.sync import (
    DEFAULT_CONSUMPTION_DAYS,
    DEFAULT_OVERLAP_DAYS,
    SyncError,
    run_sync,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="octopus",
        description="Consume, store, analyse and visualise Octopus Energy data.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("info", help="Show current configuration and data locations.")

    sync_parser = subparsers.add_parser(
        "sync", help="Synchronise Octopus account, consumption and tariff data into DuckDB."
    )
    sync_parser.add_argument(
        "--account",
        help="Octopus account number (default: OCTOPUS_ACCOUNT_NUMBER from .env).",
    )
    sync_parser.add_argument(
        "--from",
        dest="backfill_from",
        help="ISO date/datetime to backfill from (default: incremental from last sync).",
    )
    sync_parser.add_argument(
        "--consumption-days",
        type=int,
        default=DEFAULT_CONSUMPTION_DAYS,
        help=f"Days of consumption to fetch on first sync (default: {DEFAULT_CONSUMPTION_DAYS}).",
    )
    sync_parser.add_argument(
        "--overlap-days",
        type=int,
        default=DEFAULT_OVERLAP_DAYS,
        help=f"Re-fetch window before the high-water mark (default: {DEFAULT_OVERLAP_DAYS}).",
    )

    return parser


def _parse_cli_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = load_settings()
    setup_logging(settings.log_level)

    if args.command == "info":
        print(f"version:     {__version__}")
        print(f"data dir:    {settings.data_dir.resolve()}")
        print(f"database:    {settings.db_path.resolve()}")
        print(f"log level:   {settings.log_level}")
        print(f"API key:     {'set' if settings.octopus_api_key else 'NOT set'}")
        print(f"account:     {settings.octopus_account_number or 'NOT set'}")
        return 0

    if args.command == "sync":
        backfill_from = (
            _parse_cli_datetime(args.backfill_from) if args.backfill_from else None
        )
        try:
            result = run_sync(
                settings,
                account_number=args.account,
                backfill_from=backfill_from,
                consumption_days=args.consumption_days,
                overlap_days=args.overlap_days,
            )
        except SyncError as exc:
            print(f"sync failed: {exc}", file=sys.stderr)
            return 2
        print(
            f"sync complete: {result.meter_agreements} meter agreements, "
            f"{result.readings} readings, {result.rates} rates"
        )
        return 0

    parser.print_help()
    return 0 if args.command is None else 2


if __name__ == "__main__":
    sys.exit(main())
