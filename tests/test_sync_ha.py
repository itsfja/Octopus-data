from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from octopus_data.config import Settings
from octopus_data.sources.home_assistant import HAApiError
from octopus_data.storage.database import Database
from octopus_data.sync import SyncError
from octopus_data.sync_ha import run_sync_ha, sync_ha

NOW = datetime(2026, 1, 8, tzinfo=timezone.utc)


def entry(entity_id: str, state: str, ts: datetime, unit: str | None = "%") -> dict:
    return {
        "entity_id": entity_id,
        "state": state,
        "last_updated": ts.isoformat(),
        "attributes": {"unit_of_measurement": unit},
    }


class StubHAClient:
    def __init__(self, history=None, failing=()) -> None:
        self.history = history or {}
        self.failing = failing
        self.calls: list[tuple] = []

    def get_history(self, entity_id, start, end):
        self.calls.append((entity_id, start, end))
        if entity_id in self.failing:
            raise HAApiError("401 unauthorized")
        return self.history.get(entity_id, [])


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.duckdb")
    yield database
    database.close()


def test_first_sync_imports_states(db: Database) -> None:
    ts1 = NOW - timedelta(days=1)
    ts2 = NOW - timedelta(hours=1)
    client = StubHAClient(
        {"sensor.a": [entry("sensor.a", "50.5", ts1), entry("sensor.a", "51.5", ts2)]}
    )

    result = sync_ha(client, db, ["sensor.a"], now=NOW, days=1)

    assert result.states == 2
    assert result.entities == 1
    assert result.errors == 0
    assert db.query(
        "SELECT state, numeric_state, unit FROM ha_states ORDER BY last_updated"
    ) == [("50.5", 50.5, "%"), ("51.5", 51.5, "%")]
    assert db.get_high_water("ha:sensor.a") == ts2


def test_non_numeric_state_kept_without_numeric(db: Database) -> None:
    client = StubHAClient(
        {"sensor.b": [entry("sensor.b", "on", NOW - timedelta(hours=2), unit=None)]}
    )

    sync_ha(client, db, ["sensor.b"], now=NOW, days=1)

    assert db.query("SELECT state, numeric_state, unit FROM ha_states") == [
        ("on", None, None)
    ]


def test_second_sync_uses_overlap_and_is_idempotent(db: Database) -> None:
    ts = NOW - timedelta(hours=2)
    client = StubHAClient({"sensor.a": [entry("sensor.a", "50", ts)]})
    sync_ha(client, db, ["sensor.a"], now=NOW, days=1, overlap_minutes=60)

    sync_ha(
        client, db, ["sensor.a"], now=NOW + timedelta(days=1), overlap_minutes=60
    )

    assert client.calls[1][1] == ts - timedelta(minutes=60)
    assert db.query("SELECT COUNT(*) FROM ha_states") == [(1,)]


def test_history_is_chunked_by_day(db: Database) -> None:
    client = StubHAClient({"sensor.a": []})

    sync_ha(client, db, ["sensor.a"], now=NOW, days=3)

    assert len(client.calls) == 3
    starts = [call[1] for call in client.calls]
    assert starts[0] == NOW - timedelta(days=3)
    assert starts[1] == starts[0] + timedelta(days=1)
    assert client.calls[-1][2] == NOW


def test_entity_failure_is_contained(db: Database) -> None:
    client = StubHAClient(
        {"sensor.a": [entry("sensor.a", "1", NOW - timedelta(hours=1))]},
        failing=("sensor.bad",),
    )

    result = sync_ha(client, db, ["sensor.bad", "sensor.a"], now=NOW, days=1)

    assert result.errors == 1
    assert result.entities == 1
    assert result.states == 1


def test_backfill_from_overrides_high_water(db: Database) -> None:
    client = StubHAClient({"sensor.a": []})
    backfill = NOW - timedelta(days=30)

    sync_ha(client, db, ["sensor.a"], now=NOW, backfill_from=backfill)

    assert client.calls[0][1] == backfill


def test_run_sync_ha_requires_config() -> None:
    settings = Settings(
        octopus_api_key=None,
        octopus_account_number=None,
        data_dir=Path("data"),
        db_path=Path(":memory:"),
        log_level="INFO",
        ha_url=None,
        ha_token=None,
        ha_entities=(),
    )

    with pytest.raises(SyncError, match="HA_URL"):
        run_sync_ha(settings)
