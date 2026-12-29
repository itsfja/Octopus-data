from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from octopus_data.sources.vaillant import VAILLANT_ROLE_SUFFIXES, VaillantEntityError
from octopus_data.storage.database import Database
from octopus_data.sync_vaillant import (
    discover_statistic_targets,
    sync_vaillant_statistics,
)

NOW = datetime(2026, 1, 8, tzinfo=timezone.utc)
ROLES = ("heating_electricity", "heating_output")
FRIENDLY_NAMES = {
    "heating_electricity": "Number38 Device 0 aroTHERM plus Consumed Electrical Energy Heating",
    "heating_output": "Number38 Device 0 aroTHERM plus Heat Generated Heating",
    "dhw_electricity": "Number38 Device 0 aroTHERM plus Consumed Electrical Energy Domestic Hot Water",
    "dhw_output": "Number38 Device 0 aroTHERM plus Heat Generated Domestic Hot Water",
    "heating_environment": "Number38 Device 0 aroTHERM plus Earned Environment Energy Heating",
    "dhw_environment": "Number38 Device 0 aroTHERM plus Earned Environment Energy Domestic Hot Water",
}


def make_states() -> list[dict]:
    return [
        {
            "entity_id": f"sensor.number38{VAILLANT_ROLE_SUFFIXES[role]}",
            "attributes": {"friendly_name": FRIENDLY_NAMES[role]},
        }
        for role in FRIENDLY_NAMES
    ]


def make_metadata(roles=ROLES) -> list[dict]:
    metadata = [
        {
            "statistic_id": f"mypyllant:test_{role}",
            "source": "mypyllant",
            "has_sum": True,
            "name": f"{FRIENDLY_NAMES[role]} (hourly)",
            "statistics_unit_of_measurement": "Wh",
            "display_unit_of_measurement": "kWh",
        }
        for role in roles
    ]
    metadata.append(
        {
            "statistic_id": "sensor.number38_device_0_arotherm_plus_consumed_electrical_energy_heating",
            "source": "recorder",
            "has_sum": True,
            "name": FRIENDLY_NAMES["heating_electricity"],
            "statistics_unit_of_measurement": "Wh",
        }
    )
    return metadata


def milliseconds(value: datetime) -> int:
    return int(value.timestamp() * 1000)


class StubStatisticsClient:
    def __init__(self, metadata: list[dict], failing: set[str] | None = None) -> None:
        self.metadata = metadata
        self.failing = failing or set()
        self.calls: list[tuple[str, dict]] = []

    def command(self, command_type: str, **params):
        self.calls.append((command_type, params))
        if command_type == "recorder/get_statistics_metadata":
            return self.metadata
        statistic_id = params["statistic_ids"][0]
        if statistic_id in self.failing:
            raise RuntimeError("statistics unavailable")
        first = NOW - timedelta(hours=2)
        second = NOW - timedelta(hours=1)
        return {
            statistic_id: [
                {
                    "start": milliseconds(first),
                    "end": milliseconds(first + timedelta(hours=1)),
                    "sum": 1000.0,
                    "state": 500.0,
                    "last_reset": milliseconds(first.replace(hour=0, minute=0)),
                },
                {
                    "start": milliseconds(second),
                    "end": milliseconds(second + timedelta(hours=1)),
                    "sum": 2500.0,
                    "state": 1500.0,
                    "last_reset": milliseconds(second.replace(hour=0, minute=0)),
                },
            ]
        }


def test_discovers_hourly_statistics_by_friendly_name() -> None:
    targets = discover_statistic_targets(make_states(), make_metadata())

    assert set(targets) == set(ROLES)
    target = targets["heating_electricity"]
    assert target.statistic_id == "mypyllant:test_heating_electricity"
    assert target.entity_id.endswith("consumed_electrical_energy_heating")
    assert target.unit == "Wh"


def test_duplicate_hourly_statistics_are_rejected() -> None:
    metadata = make_metadata()
    duplicate = dict(metadata[0])
    duplicate["statistic_id"] = "mypyllant:stale_duplicate"
    metadata.append(duplicate)

    with pytest.raises(VaillantEntityError, match="Multiple"):
        discover_statistic_targets(make_states(), metadata)


def test_missing_core_hourly_statistics_is_actionable() -> None:
    with pytest.raises(VaillantEntityError, match="hourly statistics"):
        discover_statistic_targets(make_states(), make_metadata(roles=()))


def test_sync_converts_units_and_uses_baseline_lookback(tmp_path) -> None:
    db = Database(tmp_path / "statistics.duckdb")
    client = StubStatisticsClient(make_metadata())

    result = sync_vaillant_statistics(
        client, db, make_states(), days=2, now=NOW
    )

    assert result.rows == 4
    assert result.statistic_ids == 2
    assert result.errors == 0
    rows = db.query(
        "SELECT role, sum_kwh, state_kwh FROM vaillant_statistics "
        "ORDER BY role, ts"
    )
    assert rows == [
        ("heating_electricity", 1.0, 0.5),
        ("heating_electricity", 2.5, 1.5),
        ("heating_output", 1.0, 0.5),
        ("heating_output", 2.5, 1.5),
    ]
    statistics_call = next(
        params
        for command, params in client.calls
        if command == "recorder/statistics_during_period"
    )
    assert datetime.fromisoformat(statistics_call["start_time"]) == NOW - timedelta(days=9)
    assert statistics_call["period"] == "hour"
    assert statistics_call["types"] == ["sum", "state", "last_reset"]
    assert db.get_high_water("ha-statistic:mypyllant:test_heating_electricity") == NOW - timedelta(hours=1)
    db.close()


def test_sync_contains_individual_statistic_failures(tmp_path) -> None:
    db = Database(tmp_path / "failure.duckdb")
    client = StubStatisticsClient(
        make_metadata(), failing={"mypyllant:test_heating_output"}
    )

    result = sync_vaillant_statistics(
        client, db, make_states(), days=2, now=NOW
    )

    assert result.errors == 1
    assert result.statistic_ids == 1
    assert db.query("SELECT DISTINCT role FROM vaillant_statistics") == [
        ("heating_electricity",)
    ]
    db.close()
