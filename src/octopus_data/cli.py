"""Command line entry point for the octopus tool."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from octopus_data import __version__
from octopus_data.config import load_settings
from octopus_data.logging import setup_logging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="octopus",
        description="Consume, store, analyse and visualise Octopus Energy data.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("info", help="Show current configuration and data locations.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings()
    setup_logging(settings.log_level)

    if args.command == "info":
        print(f"version:     {__version__}")
        print(f"data dir:    {settings.data_dir.resolve()}")
        print(f"database:    {settings.db_path.resolve()}")
        print(f"log level:   {settings.log_level}")
        print(f"API key:     {'set' if settings.octopus_api_key else 'NOT set'}")
        return 0

    build_parser().print_help()
    return 0 if args.command is None else 2


if __name__ == "__main__":
    sys.exit(main())
