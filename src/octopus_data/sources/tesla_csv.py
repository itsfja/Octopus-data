"""Importer for Tesla Powerwall history downloads (powerwall-history format).

Expected folder contents (all optional except at least one CSV):
- ``battery_level_15min.csv``: ``timestamp,soe`` (percent)
- ``power_5min.csv``: ``timestamp,solar_power,battery_power,grid_power,
  home_power,generator_power,grid_services_power`` in **watts**; battery
  negative = charging, grid positive = import. Stored as kW.
- ``energy.csv``: ``timestamp`` plus per-interval energy components in **Wh**.
- ``outages.csv``: ``start,end,duration_minutes,duration_ms``
- ``site_info.json``: site metadata (installation date, reserve, mode, ...)

Timestamps may mix UTC offsets (``+01:00``) and ``Z``; all are normalised to
UTC. Imports are idempotent (primary-key upserts).

Files are searched **recursively**, because powerwall-history writes into a
site-named subfolder (``Powerwall data/<site name>/``).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from octopus_data.storage.database import (
    TESLA_ENERGY_COLUMNS,
    TESLA_OUTAGE_COLUMNS,
    TESLA_POWER_COLUMNS,
    Database,
)

logger = logging.getLogger(__name__)

POWER_COLUMN_MAP = {
    "solar_power": "solar_kw",
    "battery_power": "battery_kw",
    "grid_power": "grid_kw",
    "home_power": "home_kw",
    "generator_power": "generator_kw",
    "grid_services_power": "grid_services_kw",
}
ENERGY_COMPONENTS = TESLA_ENERGY_COLUMNS[1:]
SITE_KEYS = (
    "id",
    "site_name",
    "backup_reserve_percent",
    "default_real_mode",
    "installation_date",
)


@dataclass
class TeslaImportResult:
    battery_level: int = 0
    power: int = 0
    energy: int = 0
    outages: int = 0
    site_keys: int = 0


def _read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path)


def _find_files(folder: Path, filename: str) -> list[Path]:
    return sorted(path for path in folder.rglob(filename) if path.is_file())


def _timestamps(frame: pd.DataFrame, column: str = "timestamp") -> pd.Series:
    return pd.to_datetime(frame[column], utc=True, format="mixed")


def import_folder(db: Database, folder: str | Path) -> TeslaImportResult:
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Tesla download folder not found: {folder}")
    result = TeslaImportResult()

    for site_info in _find_files(folder, "site_info.json"):
        with site_info.open(encoding="utf-8") as handle:
            info = json.load(handle)
        rows = [
            {"key": key, "value": str(info[key])}
            for key in SITE_KEYS
            if key in info
        ]
        result.site_keys += db.upsert_tesla_site(rows)

    for battery_level in _find_files(folder, "battery_level_15min.csv"):
        frame = _read_csv(battery_level)
        frame = pd.DataFrame(
            {
                "ts": _timestamps(frame),
                "soe": pd.to_numeric(frame["soe"], errors="coerce"),
            }
        )
        result.battery_level += db.upsert_tesla_battery_level(frame)

    for power in _find_files(folder, "power_5min.csv"):
        frame = _read_csv(power)
        data: dict[str, object] = {"ts": _timestamps(frame)}
        for source, target in POWER_COLUMN_MAP.items():
            if source in frame.columns:
                data[target] = pd.to_numeric(frame[source], errors="coerce") / 1000.0
            else:
                data[target] = None
        result.power += db.upsert_tesla_power(pd.DataFrame(data))

    for energy in _find_files(folder, "energy.csv"):
        frame = _read_csv(energy)
        data: dict[str, object] = {"ts": _timestamps(frame)}
        for column in ENERGY_COMPONENTS:
            if column in frame.columns:
                data[column] = pd.to_numeric(frame[column], errors="coerce")
            else:
                data[column] = None
        result.energy += db.upsert_tesla_energy(pd.DataFrame(data))

    for outages in _find_files(folder, "outages.csv"):
        frame = _read_csv(outages)
        data = {
            "start_ts": pd.to_datetime(frame["start"], utc=True, format="mixed"),
            "end_ts": pd.to_datetime(frame["end"], utc=True, format="mixed"),
            "duration_minutes": pd.to_numeric(
                frame["duration_minutes"], errors="coerce"
            ),
        }
        result.outages += db.upsert_tesla_outages(pd.DataFrame(data))

    logger.info("Tesla import complete: %s", result)
    return result
