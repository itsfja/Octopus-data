"""Command line entry point for the octopus tool."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from itertools import islice
from typing import Any

from octopus_data import __version__
from octopus_data.analysis import AnalysisError, AnalysisResult
from octopus_data.analysis import registry as analysis_registry
from octopus_data.config import load_settings
from octopus_data.logging import setup_logging
from octopus_data.sources.octopus_api import (
    OctopusApiError,
    OctopusClient,
    extract_meter_agreements,
)
from octopus_data.sources.tesla_csv import import_folder
from octopus_data.storage.database import Database
from octopus_data.sync import (
    DEFAULT_CONSUMPTION_DAYS,
    DEFAULT_OVERLAP_DAYS,
    SyncError,
    run_sync,
)
from octopus_data.sync_ha import (
    DEFAULT_HA_DAYS,
    DEFAULT_HA_OVERLAP_MINUTES,
    SyncHAResult,
    run_sync_ha,
)
from octopus_data.tariff_refresh import TariffRefreshError, run_tariff_refresh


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
    sync_parser.add_argument(
        "--extra-tariff",
        dest="extra_tariffs",
        action="append",
        default=[],
        metavar="PRODUCT:TARIFF",
        help="Also sync rates for an additional tariff to compare against (repeatable).",
    )

    products_parser = subparsers.add_parser(
        "products", help="Search Octopus products to find tariffs for comparison."
    )
    products_parser.add_argument("--search", help="Search term, e.g. 'agile' or 'go'.")
    products_parser.add_argument(
        "--max-results", type=int, default=50, help="Maximum products to list."
    )

    refresh_parser = subparsers.add_parser(
        "refresh-tariffs",
        help="Refresh public Octopus rate cards and save an annualised tariff snapshot.",
    )
    refresh_parser.add_argument(
        "--days",
        type=int,
        default=365,
        help="Days of actual usage to annualise (default: 365).",
    )
    refresh_parser.add_argument(
        "--output",
        help="CSV destination (default: <data dir>/tariff-refreshes/timestamped file).",
    )

    analyse_parser = subparsers.add_parser(
        "analyse", help="Run analysis modules against the DuckDB database."
    )
    analyse_parser.add_argument("module", nargs="?", help="Module name (see --list).")
    analyse_parser.add_argument(
        "--list", action="store_true", help="List available analysis modules."
    )
    analyse_parser.add_argument(
        "--days", type=int, default=None, help="Analysis window in days."
    )
    analyse_parser.add_argument(
        "--set",
        dest="params",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Module-specific parameter, e.g. --set system_size_kwp=6 (repeatable).",
    )

    import_parser = subparsers.add_parser(
        "import-tesla",
        help="Import a Tesla Powerwall history download folder into DuckDB.",
    )
    import_parser.add_argument(
        "folder",
        help="Folder with battery_level_15min.csv, power_5min.csv, energy.csv, outages.csv, site_info.json",
    )

    sync_ha_parser = subparsers.add_parser(
        "sync-ha",
        help="Synchronise Home Assistant sensor history and myPyllant hourly statistics into DuckDB.",
    )
    sync_ha_parser.add_argument(
        "--from",
        dest="backfill_from",
        help="ISO date/datetime to backfill from (default: incremental from last sync).",
    )
    sync_ha_parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_HA_DAYS,
        help=f"Days of HA history to fetch on first sync (default: {DEFAULT_HA_DAYS}).",
    )
    sync_ha_parser.add_argument(
        "--overlap-minutes",
        type=int,
        default=DEFAULT_HA_OVERLAP_MINUTES,
        help=f"Re-fetch window before the high-water mark (default: {DEFAULT_HA_OVERLAP_MINUTES}).",
    )
    sync_ha_parser.add_argument(
        "--entities",
        help=(
            "Comma-separated entity IDs or groups: powerwall, vaillant[:PREFIX], "
            "all[:PREFIX] (default: Powerwall sensors, or HA_ENTITIES)."
        ),
    )

    diagnose_parser = subparsers.add_parser(
        "diagnose",
        help="List discovered meters and probe each consumption endpoint.",
    )
    diagnose_parser.add_argument(
        "--account",
        help="Octopus account number (default: OCTOPUS_ACCOUNT_NUMBER from .env).",
    )

    report_parser = subparsers.add_parser(
        "report", help="Launch the Streamlit dashboard in your browser."
    )
    report_parser.add_argument(
        "--port", type=int, default=8501, help="Port for the dashboard (default: 8501)."
    )

    return parser


def _parse_cli_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _parse_param_value(value: str) -> Any:
    for converter in (int, float):
        try:
            return converter(value)
        except ValueError:
            continue
    if value.lower() in ("true", "false"):
        return value.lower() == "true"
    return value


def _parse_params(pairs: list[str]) -> dict[str, Any]:
    params = {}
    for pair in pairs:
        if "=" not in pair:
            raise SyncError(f"Invalid --set value '{pair}'; expected KEY=VALUE.")
        key, value = pair.split("=", 1)
        params[key] = _parse_param_value(value)
    return params


def _parse_extra_tariffs(values: list[str]) -> list[tuple[str, str]]:
    tariffs = []
    for value in values:
        if ":" not in value:
            raise SyncError(
                f"Invalid --extra-tariff '{value}'; expected PRODUCT:TARIFF."
            )
        product, tariff = value.split(":", 1)
        tariffs.append((product, tariff))
    return tariffs


def _print_analysis(result: AnalysisResult) -> None:
    print(f"\n{result.title}\n{'=' * len(result.title)}")
    print(result.summary)
    for point in result.points_of_interest:
        print(f"\n[{point.severity}] {point.title}\n  {point.detail}")
    for name, table in result.tables.items():
        print(f"\n-- {name} --")
        if result.module == "tariffs" and name == "comparison":
            table = table[
                [
                    "tariff_code",
                    "product_name",
                    "category",
                    "total_cost_gbp",
                    "vs_current_pct",
                    "status",
                    "rate_basis",
                    "ranked",
                ]
            ]
        na_rep = "" if result.module == "heat_pump" else "NaN"
        print(table.to_string(index=False, na_rep=na_rep))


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
                extra_tariffs=_parse_extra_tariffs(args.extra_tariffs),
            )
        except SyncError as exc:
            print(f"sync failed: {exc}", file=sys.stderr)
            return 2
        message = (
            f"sync complete: {result.meter_agreements} meter agreements, "
            f"{result.readings} readings, {result.rates} rates"
        )
        if result.errors:
            message += f" ({result.errors} errors — see log)"
        print(message)
        return 0

    if args.command == "products":
        if not settings.octopus_api_key:
            print("products failed: set OCTOPUS_API_KEY in .env.", file=sys.stderr)
            return 2
        client = OctopusClient(settings.octopus_api_key)
        try:
            products = client.list_products(search=args.search)
            for product in islice(products, args.max_results):
                name = product.get("full_name") or product.get("display_name") or ""
                print(f"{product.get('code')}: {name}")
        except OctopusApiError as exc:
            print(f"products failed: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "refresh-tariffs":
        try:
            result = run_tariff_refresh(
                settings, days=args.days, output=args.output
            )
        except TariffRefreshError as exc:
            print(f"refresh-tariffs failed: {exc}", file=sys.stderr)
            return 2
        message = (
            f"tariff refresh complete: {result.products} products, "
            f"{result.tariffs} tariffs, {result.rates} rates"
        )
        if result.errors:
            message += f" ({result.errors} errors — see log)"
        print(message)
        print(f"snapshot: {result.output_path}")
        if result.analysis:
            _print_analysis(result.analysis)
        return 0

    if args.command == "analyse":
        if args.list:
            for module in analysis_registry.all_modules():
                print(f"{module.name}: {module.title} — {module.description}")
            return 0
        if not args.module:
            print("analyse failed: name a module, or use --list.", file=sys.stderr)
            return 2
        try:
            params = _parse_params(args.params)
        except SyncError as exc:
            print(f"analyse failed: {exc}", file=sys.stderr)
            return 2
        if args.days is not None:
            params["days"] = args.days
        try:
            with Database(settings.db_path) as db:
                result = analysis_registry.run(args.module, db, params)
        except AnalysisError as exc:
            print(f"analyse failed: {exc}", file=sys.stderr)
            return 2
        _print_analysis(result)
        return 0

    if args.command == "import-tesla":
        try:
            with Database(settings.db_path) as db:
                result = import_folder(db, args.folder)
        except FileNotFoundError as exc:
            print(f"import-tesla failed: {exc}", file=sys.stderr)
            return 2
        print(
            f"import complete: {result.battery_level} SoC readings, "
            f"{result.power} power rows, {result.energy} energy rows, "
            f"{result.outages} outages, {result.site_keys} site keys"
        )
        if not any(
            (
                result.battery_level,
                result.power,
                result.energy,
                result.outages,
                result.site_keys,
            )
        ):
            print(
                f"warning: no recognised Tesla files found under {args.folder} "
                "(searched recursively). Expected battery_level_15min.csv, "
                "power_5min.csv, energy.csv, outages.csv or site_info.json — "
                "check the folder contains the site subfolder from the download.",
                file=sys.stderr,
            )
            return 2
        return 0

    if args.command == "sync-ha":
        backfill_from = (
            _parse_cli_datetime(args.backfill_from) if args.backfill_from else None
        )
        entities = (
            [e.strip() for e in args.entities.split(",") if e.strip()]
            if args.entities
            else None
        )
        try:
            result = run_sync_ha(
                settings,
                entities=entities,
                backfill_from=backfill_from,
                days=args.days,
                overlap_minutes=args.overlap_minutes,
            )
        except SyncError as exc:
            print(f"sync-ha failed: {exc}", file=sys.stderr)
            return 2
        message = (
            f"ha sync complete: {result.states} states across "
            f"{result.entities} entities"
        )
        if result.statistic_ids:
            message += (
                f", {result.statistic_rows} hourly rows across "
                f"{result.statistic_ids} Vaillant statistics"
            )
        if result.errors:
            message += f" ({result.errors} errors — see log)"
        print(message)
        return 0

    if args.command == "diagnose":
        account = args.account or settings.octopus_account_number
        if not settings.octopus_api_key or not account:
            print(
                "diagnose failed: set OCTOPUS_API_KEY and OCTOPUS_ACCOUNT_NUMBER "
                "in .env first.",
                file=sys.stderr,
            )
            return 2
        client = OctopusClient(settings.octopus_api_key)
        try:
            payload = client.get_account(account)
        except OctopusApiError as exc:
            print(f"diagnose failed: {exc}", file=sys.stderr)
            return 2
        agreements = extract_meter_agreements(payload)
        pairs = sorted(
            {
                (a.mpan, a.serial_number)
                for a in agreements
                if a.mpan and a.serial_number
            }
        )
        print(f"account: {account}")
        print(f"meter agreements: {len(agreements)}")
        print(f"meter/MPAN combinations: {len(pairs)}")
        now = datetime.now(timezone.utc)
        for mpan, serial_number in pairs:
            pair_agreements = [
                a
                for a in agreements
                if a.mpan == mpan and a.serial_number == serial_number
            ]
            current = sorted(
                {
                    a.tariff_code
                    for a in pair_agreements
                    if a.valid_to is None or a.valid_to > now
                }
            )
            directions = sorted({a.direction for a in pair_agreements})
            print(f"\n{mpan} / {serial_number} [{', '.join(directions)}]")
            print(f"  current tariffs: {', '.join(current) or 'none'}")
            print(f"  historical agreements: {len(pair_agreements)}")
            try:
                sample = list(
                    islice(
                        client.iter_consumption(
                            mpan,
                            serial_number,
                            period_from=now - timedelta(days=1),
                            period_to=now,
                            page_size=1,
                        ),
                        1,
                    )
                )
                print(f"  consumption endpoint: OK ({len(sample)} sample row)")
            except OctopusApiError as exc:
                print(f"  consumption endpoint: FAILED: {exc}")
        return 0

    if args.command == "report":
        from pathlib import Path

        app_path = Path(__file__).parent / "report" / "app.py"
        command = [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(app_path),
            "--server.address",
            "localhost",
            "--server.port",
            str(args.port),
        ]
        print(f"Starting dashboard on http://localhost:{args.port} (Ctrl+C to stop)")
        return subprocess.call(command)

    parser.print_help()
    return 0 if args.command is None else 2


if __name__ == "__main__":
    sys.exit(main())
