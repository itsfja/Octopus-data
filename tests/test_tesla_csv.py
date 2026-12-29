from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from octopus_data.sources.tesla_csv import import_folder
from octopus_data.storage.database import Database


def write_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "tesla"
    folder.mkdir()
    (folder / "battery_level_15min.csv").write_text(
        "timestamp,soe\n"
        "2025-10-17T10:00:00+01:00,19\n"
        "2025-10-17T10:15:00+01:00,18\n"
    )
    (folder / "power_5min.csv").write_text(
        "timestamp,solar_power,battery_power,grid_power,home_power,"
        "generator_power,grid_services_power\n"
        "2025-10-17T01:00:00+01:00,0,-5000,726,726,0,0\n"
        "2025-10-17T01:05:00Z,1000,2000,-500,1500,0,0\n"
    )
    (folder / "energy.csv").write_text(
        "timestamp,solar_energy_exported,grid_energy_imported,"
        "battery_energy_exported,battery_energy_imported_from_grid,"
        "consumer_energy_imported_from_grid\n"
        "2025-10-17T01:00:00+01:00,5000,64,2700,1000,64\n"
    )
    (folder / "outages.csv").write_text(
        "start,end,duration_minutes,duration_ms\n"
        "2025-10-18T22:05:55+01:00,2025-10-18T22:06:57+01:00,1.05,62768\n"
    )
    (folder / "site_info.json").write_text(
        json.dumps(
            {
                "id": "site-1",
                "site_name": "Powerwall",
                "backup_reserve_percent": 15,
                "default_real_mode": "autonomous",
                "installation_date": "2025-10-17T01:00:00+01:00",
            }
        )
    )
    return folder


def test_import_folder(tmp_path) -> None:
    folder = write_folder(tmp_path)
    with Database(tmp_path / "t.duckdb") as db:
        result = import_folder(db, folder)

        assert result.battery_level == 2
        assert result.power == 2
        assert result.energy == 1
        assert result.outages == 1
        assert result.site_keys == 5

        rows = db.query("SELECT ts, soe FROM tesla_battery_level ORDER BY ts")
        assert rows[0][0] == datetime(2025, 10, 17, 9, 0, tzinfo=timezone.utc)
        assert rows[0][1] == 19

        power = db.query(
            "SELECT battery_kw, grid_kw, solar_kw FROM tesla_power ORDER BY ts"
        )
        assert power[0] == (-5.0, 0.726, 0.0)
        assert power[1] == (2.0, -0.5, 1.0)

        assert db.query("SELECT battery_energy_exported FROM tesla_energy") == [
            (2700.0,)
        ]
        assert db.query(
            "SELECT battery_energy_imported_from_solar FROM tesla_energy"
        ) == [(None,)]
        assert db.query("SELECT duration_minutes FROM tesla_outages") == [(1.05,)]
        assert db.query(
            "SELECT value FROM tesla_site WHERE key = 'installation_date'"
        ) == [("2025-10-17T01:00:00+01:00",)]


def test_import_is_idempotent(tmp_path) -> None:
    folder = write_folder(tmp_path)
    with Database(tmp_path / "t.duckdb") as db:
        import_folder(db, folder)
        result = import_folder(db, folder)

        assert result.power == 2
        assert db.query("SELECT COUNT(*) FROM tesla_power") == [(2,)]
        assert db.query("SELECT COUNT(*) FROM tesla_battery_level") == [(2,)]


def test_missing_folder_raises(tmp_path) -> None:
    with Database(tmp_path / "t.duckdb") as db:
        with pytest.raises(FileNotFoundError):
            import_folder(db, tmp_path / "nope")


def test_nested_site_folder_is_discovered(tmp_path) -> None:
    top = write_folder(tmp_path)
    nested = tmp_path / "Powerwall data" / "Powerwall"
    nested.mkdir(parents=True)
    for file in top.iterdir():
        file.rename(nested / file.name)
    top.rmdir()

    with Database(tmp_path / "t.duckdb") as db:
        result = import_folder(db, tmp_path / "Powerwall data")

        assert result.battery_level == 2
        assert result.power == 2
        assert result.energy == 1
        assert result.outages == 1
        assert result.site_keys == 5


def test_partial_folder(tmp_path) -> None:
    folder = tmp_path / "partial"
    folder.mkdir()
    (folder / "battery_level_15min.csv").write_text(
        "timestamp,soe\n2025-10-17T10:00:00Z,50\n"
    )

    with Database(tmp_path / "t.duckdb") as db:
        result = import_folder(db, folder)

        assert result.battery_level == 1
        assert result.power == 0
        assert result.energy == 0
        assert result.outages == 0
        assert result.site_keys == 0
