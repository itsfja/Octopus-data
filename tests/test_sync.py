from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from octopus_data.config import Settings
from octopus_data.sources.octopus_api import OctopusApiError
from octopus_data.storage.database import Database
from octopus_data.sync import SyncError, run_sync, sync_all

ACCOUNT = {
    "number": "A-12345678",
    "properties": [
        {
            "electricity_meter_points": [
                {
                    "mpan": "1234567890123",
                    "meters": [{"serial_number": "21A1234567"}],
                    "agreements": [
                        {
                            "tariff_code": "E-1R-AGILE-24-04-03-L",
                            "valid_from": "2025-01-01T00:00:00Z",
                            "valid_to": None,
                        }
                    ],
                }
            ]
        }
    ],
}

CONSUMPTION = [
    {
        "consumption": 0.5,
        "interval_start": "2026-01-01T00:00:00Z",
        "interval_end": "2026-01-01T00:30:00Z",
    },
    {
        "consumption": 0.7,
        "interval_start": "2026-01-01T00:30:00Z",
        "interval_end": "2026-01-01T01:00:00Z",
    },
]

UNIT_RATES = [
    {
        "value_exc_vat": 10.0,
        "value_inc_vat": 12.0,
        "valid_from": "2026-01-01T00:00:00Z",
        "valid_to": "2026-01-01T00:30:00Z",
    },
    {
        "value_exc_vat": 11.0,
        "value_inc_vat": 13.0,
        "valid_from": "2026-01-01T00:30:00Z",
        "valid_to": "2026-01-01T01:00:00Z",
    },
]

STANDING_CHARGES = [
    {
        "value_exc_vat": 20.0,
        "value_inc_vat": 24.0,
        "valid_from": "2025-12-01T00:00:00Z",
        "valid_to": None,
    }
]

NOW = datetime(2026, 1, 8, tzinfo=timezone.utc)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class StubClient:
    def __init__(self) -> None:
        self.consumption_calls: list[dict] = []
        self.rate_calls: list[tuple] = []

    def get_account(self, account_number: str) -> dict:
        assert account_number == "A-12345678"
        return ACCOUNT

    def iter_consumption(
        self, mpan, serial_number, *, period_from=None, period_to=None, page_size=1500
    ):
        self.consumption_calls.append(
            {
                "mpan": mpan,
                "serial_number": serial_number,
                "period_from": period_from,
                "period_to": period_to,
            }
        )
        return iter(CONSUMPTION)

    def iter_unit_rates(self, product_code, tariff_code, *, period_from=None, page_size=1500):
        self.rate_calls.append(("unit", product_code, tariff_code, period_from))
        return iter(UNIT_RATES)

    def iter_standing_charges(self, product_code, tariff_code, *, period_from=None, page_size=1500):
        self.rate_calls.append(("standing", product_code, tariff_code, period_from))
        return iter(STANDING_CHARGES)


class FailingClient(StubClient):
    def get_account(self, account_number: str) -> dict:
        raise RuntimeError("api unavailable")


class TwoMeterClient(StubClient):
    def get_account(self, account_number: str) -> dict:
        payload = copy.deepcopy(ACCOUNT)
        meters = payload["properties"][0]["electricity_meter_points"][0]["meters"]
        meters.append({"serial_number": "BADSERIAL"})
        return payload

    def iter_consumption(self, mpan, serial_number, **kwargs):
        if serial_number == "BADSERIAL":
            raise OctopusApiError("404 not found")
        return super().iter_consumption(mpan, serial_number, **kwargs)


class FailingRatesClient(StubClient):
    def iter_unit_rates(self, product_code, tariff_code, **kwargs):
        if product_code == "PROD-X":
            raise OctopusApiError("404 not found")
        return super().iter_unit_rates(product_code, tariff_code, **kwargs)


class NullRateClient(StubClient):
    def iter_unit_rates(self, product_code, tariff_code, **kwargs):
        rows = copy.deepcopy(UNIT_RATES)
        rows.append(
            {
                "value_exc_vat": 1.0,
                "value_inc_vat": 1.0,
                "valid_from": None,
                "valid_to": None,
            }
        )
        return iter(rows)


class NullReadingClient(StubClient):
    def iter_consumption(self, mpan, serial_number, **kwargs):
        rows = copy.deepcopy(CONSUMPTION)
        rows.append(
            {"consumption": 1.0, "interval_start": None, "interval_end": None}
        )
        return iter(rows)


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.duckdb")
    yield database
    database.close()


def test_first_sync_imports_all_data(db: Database) -> None:
    client = StubClient()

    result = sync_all(client, db, "A-12345678", now=NOW)

    assert result.meter_agreements == 1
    assert result.readings == 2
    assert result.rates == 3
    assert db.query("SELECT COUNT(*) FROM readings") == [(2,)]
    assert db.query("SELECT COUNT(*) FROM rates") == [(3,)]
    assert db.query("SELECT COUNT(*) FROM meter_agreements") == [(1,)]

    consumption_call = client.consumption_calls[0]
    assert consumption_call["period_from"] == NOW - timedelta(days=7)
    assert consumption_call["period_to"] == NOW
    assert {call[0] for call in client.rate_calls} == {"unit", "standing"}
    assert all(call[3] == EPOCH for call in client.rate_calls)


def test_sync_sets_high_water_marks(db: Database) -> None:
    sync_all(StubClient(), db, "A-12345678", now=NOW)

    assert db.get_high_water(
        "consumption:import:1234567890123:21A1234567"
    ) == datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
    assert db.get_high_water(
        "rates:unit:AGILE-24-04-03:E-1R-AGILE-24-04-03-L"
    ) == datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)


def test_second_sync_refetches_overlap_window(db: Database) -> None:
    client = StubClient()
    sync_all(client, db, "A-12345678", now=NOW)

    later = NOW + timedelta(days=1)
    sync_all(client, db, "A-12345678", now=later, overlap_days=2)

    second_consumption = client.consumption_calls[1]
    assert second_consumption["period_from"] == datetime(
        2025, 12, 30, 1, 0, tzinfo=timezone.utc
    )
    second_unit = [c for c in client.rate_calls if c[0] == "unit"][1]
    assert second_unit[3] == datetime(2025, 12, 30, 0, 30, tzinfo=timezone.utc)
    assert db.query("SELECT COUNT(*) FROM readings") == [(2,)]


def test_backfill_from_overrides_high_water(db: Database) -> None:
    client = StubClient()
    sync_all(client, db, "A-12345678", now=NOW)
    backfill = datetime(2025, 6, 1, tzinfo=timezone.utc)

    sync_all(client, db, "A-12345678", now=NOW, backfill_from=backfill)

    assert client.consumption_calls[1]["period_from"] == backfill
    assert all(call[3] == backfill for call in client.rate_calls[2:])


def test_sync_records_successful_run(db: Database) -> None:
    sync_all(StubClient(), db, "A-12345678", now=NOW)

    assert db.query("SELECT status FROM sync_runs") == [("ok",)]


def test_sync_records_failed_run(db: Database) -> None:
    with pytest.raises(RuntimeError, match="api unavailable"):
        sync_all(FailingClient(), db, "A-12345678", now=NOW)

    assert db.query("SELECT status FROM sync_runs") == [("error",)]


def make_settings(**overrides) -> Settings:
    values = {
        "octopus_api_key": "key",
        "octopus_account_number": "A-12345678",
        "data_dir": Path("data"),
        "db_path": Path(":memory:"),
        "log_level": "INFO",
        "ha_url": None,
        "ha_token": None,
        "ha_entities": (),
    }
    values.update(overrides)
    return Settings(**values)


def test_run_sync_requires_account_number() -> None:
    with pytest.raises(SyncError, match="account number"):
        run_sync(make_settings(octopus_account_number=None))


def test_run_sync_requires_api_key() -> None:
    with pytest.raises(SyncError, match="API key"):
        run_sync(make_settings(octopus_api_key=None))


def test_extra_tariffs_are_synced(db: Database) -> None:
    client = StubClient()

    result = sync_all(
        client, db, "A-12345678", now=NOW, extra_tariffs=[("PROD-X", "TARIFF-X")]
    )

    assert result.rates == 6
    products = {row[0] for row in db.query("SELECT DISTINCT product_code FROM rates")}
    assert products == {"AGILE-24-04-03", "PROD-X"}


def test_readings_are_tagged_with_direction(db: Database) -> None:
    sync_all(StubClient(), db, "A-12345678", now=NOW)

    assert db.query("SELECT DISTINCT direction FROM readings") == [("import",)]
    assert db.query("SELECT DISTINCT direction FROM meter_agreements") == [
        ("import",)
    ]


def test_meter_failure_does_not_abort_sync(db: Database) -> None:
    result = sync_all(TwoMeterClient(), db, "A-12345678", now=NOW)

    assert result.errors == 1
    assert result.meter_agreements == 2
    assert result.readings == 2
    assert db.query("SELECT COUNT(*) FROM readings") == [(2,)]


def test_rate_failure_does_not_abort_sync(db: Database) -> None:
    result = sync_all(
        FailingRatesClient(),
        db,
        "A-12345678",
        now=NOW,
        extra_tariffs=[("PROD-X", "TARIFF-X")],
    )

    assert result.errors == 1
    assert db.query(
        "SELECT COUNT(*) FROM rates WHERE product_code = 'AGILE-24-04-03'"
    ) == [(3,)]
    assert db.query(
        "SELECT COUNT(*) FROM rates WHERE product_code = 'PROD-X'"
    ) == [(1,)]


def test_rates_without_valid_from_are_skipped(db: Database) -> None:
    result = sync_all(NullRateClient(), db, "A-12345678", now=NOW)

    assert result.errors == 0
    assert result.rates == 3
    assert db.query("SELECT COUNT(*) FROM rates") == [(3,)]


def test_readings_without_interval_start_are_skipped(db: Database) -> None:
    result = sync_all(NullReadingClient(), db, "A-12345678", now=NOW)

    assert result.errors == 0
    assert result.readings == 2
    assert db.query("SELECT COUNT(*) FROM readings") == [(2,)]


def test_rate_sync_prefers_direct_debit_rows(db: Database) -> None:
    client = StubClient()

    def iter_unit_rates(product_code, tariff_code, **kwargs):
        rows = copy.deepcopy(UNIT_RATES)
        for row in rows:
            row["payment_method"] = "DIRECT_DEBIT"
        non_direct = copy.deepcopy(rows)
        for row in non_direct:
            row["payment_method"] = "NON_DIRECT_DEBIT"
            row["value_inc_vat"] = 99.0
            row["valid_from"] = (
                datetime.fromisoformat(row["valid_from"].replace("Z", "+00:00"))
                + timedelta(days=1)
            ).isoformat()
        return iter(rows + non_direct)

    client.iter_unit_rates = iter_unit_rates

    sync_all(client, db, "A-12345678", now=NOW)

    values = db.query(
        "SELECT value_inc_vat FROM rates WHERE rate_type = 'unit' ORDER BY valid_from"
    )
    assert values == [(12.0,), (13.0,)]
    assert db.get_high_water(
        "rates:unit:AGILE-24-04-03:E-1R-AGILE-24-04-03-L"
    ) == datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
