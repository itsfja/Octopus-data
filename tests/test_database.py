from __future__ import annotations

from datetime import datetime, timezone

import pytest

from octopus_data.storage.database import Database

DT1 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
DT2 = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.duckdb")
    yield database
    database.close()


def make_reading(kwh: float, start: datetime = DT1) -> dict:
    return {
        "mpan": "1234567890123",
        "serial_number": "21A1234567",
        "interval_start": start,
        "interval_end": DT2,
        "consumption_kwh": kwh,
        "direction": "import",
    }


def make_rate(rate_type: str, value: float, valid_from: datetime = DT1) -> dict:
    return {
        "product_code": "AGILE-24-04-03",
        "tariff_code": "E-1R-AGILE-24-04-03-L",
        "rate_type": rate_type,
        "valid_from": valid_from,
        "valid_to": DT2,
        "value_exc_vat": value,
        "value_inc_vat": value * 1.05,
    }


def test_schema_creation_is_idempotent(tmp_path) -> None:
    path = tmp_path / "test.duckdb"
    Database(path).close()
    Database(path).close()


def test_readings_upsert_is_idempotent(db: Database) -> None:
    assert db.upsert_readings([make_reading(0.5)]) == 1
    assert db.upsert_readings([make_reading(0.7)]) == 1

    rows = db.query("SELECT consumption_kwh FROM readings")
    assert rows == [(0.7,)]


def test_readings_empty_upsert_is_noop(db: Database) -> None:
    assert db.upsert_readings([]) == 0
    assert db.query("SELECT COUNT(*) FROM readings") == [(0,)]


def test_rates_keyed_by_rate_type(db: Database) -> None:
    db.upsert_rates([make_rate("unit", 10.0), make_rate("standing", 20.0)])

    rows = db.query(
        "SELECT rate_type, value_exc_vat FROM rates ORDER BY rate_type"
    )
    assert rows == [("standing", 20.0), ("unit", 10.0)]


def test_meter_agreements_upsert(db: Database) -> None:
    row = {
        "mpan": "1234567890123",
        "serial_number": "21A1234567",
        "product_code": "AGILE-24-04-03",
        "tariff_code": "E-1R-AGILE-24-04-03-L",
        "valid_from": DT1,
        "valid_to": None,
        "direction": "import",
    }
    assert db.upsert_meter_agreements([row]) == 1
    assert db.upsert_meter_agreements([row]) == 1
    assert db.query("SELECT COUNT(*) FROM meter_agreements") == [(1,)]


def test_upsert_preserves_nulls(db: Database) -> None:
    reading = make_reading(0.5)
    reading["consumption_kwh"] = None
    db.upsert_readings([reading])

    assert db.query("SELECT consumption_kwh FROM readings") == [(None,)]


def test_existing_database_is_migrated(tmp_path) -> None:
    import duckdb

    path = tmp_path / "old.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(
        "CREATE TABLE readings (mpan VARCHAR NOT NULL, serial_number VARCHAR NOT NULL, "
        "interval_start TIMESTAMPTZ NOT NULL, interval_end TIMESTAMPTZ, "
        "consumption_kwh DOUBLE, "
        "PRIMARY KEY (mpan, serial_number, interval_start))"
    )
    conn.execute(
        "INSERT INTO readings VALUES ('m', 's', ?, ?, 1.5)", (DT1, DT2)
    )
    conn.close()

    with Database(path) as db:
        assert db.query("SELECT consumption_kwh, direction FROM readings") == [
            (1.5, "import")
        ]


def test_high_water_roundtrip(db: Database) -> None:
    assert db.get_high_water("consumption:mpan:serial") is None

    db.set_high_water("consumption:mpan:serial", DT1)

    assert db.get_high_water("consumption:mpan:serial") == DT1


def test_record_run(db: Database) -> None:
    db.record_run(DT1, DT2, "ok", "details")

    rows = db.query("SELECT status, details FROM sync_runs")
    assert rows == [("ok", "details")]
