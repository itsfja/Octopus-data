from __future__ import annotations

from datetime import datetime, timedelta, timezone

from octopus_data.analysis.common import current_agreement
from octopus_data.storage.database import Database

NOW = datetime.now(timezone.utc)


def make_agreement(
    mpan: str, serial: str, valid_from: datetime, valid_to: datetime | None
) -> dict:
    return {
        "mpan": mpan,
        "serial_number": serial,
        "product_code": "VAR-22-11-01",
        "tariff_code": "E-1R-VAR-22-11-01-G",
        "valid_from": valid_from,
        "valid_to": valid_to,
        "direction": "import",
    }


def test_current_agreement_prefers_meter_with_readings(tmp_path) -> None:
    with Database(tmp_path / "t.duckdb") as db:
        db.upsert_meter_agreements(
            [
                make_agreement("M1", "S1", NOW - timedelta(days=365), None),
                make_agreement(
                    "M2", "S2", NOW - timedelta(days=30), NOW + timedelta(days=365)
                ),
            ]
        )
        db.upsert_readings(
            [
                {
                    "mpan": "M2",
                    "serial_number": "S2",
                    "interval_start": NOW - timedelta(days=1),
                    "interval_end": NOW,
                    "consumption_kwh": 1.0,
                    "direction": "import",
                }
            ]
        )

        agreement = current_agreement(db)

    assert agreement["mpan"] == "M2"


def test_current_agreement_treats_future_valid_to_as_current(tmp_path) -> None:
    with Database(tmp_path / "t.duckdb") as db:
        db.upsert_meter_agreements(
            [
                make_agreement(
                    "M1", "S1", NOW - timedelta(days=400), NOW - timedelta(days=35)
                ),
                make_agreement(
                    "M2", "S2", NOW - timedelta(days=30), NOW + timedelta(days=365)
                ),
            ]
        )

        agreement = current_agreement(db)

    assert agreement["mpan"] == "M2"
    assert agreement["valid_to"] > NOW
