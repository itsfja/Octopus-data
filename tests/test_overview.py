from __future__ import annotations

from datetime import timedelta

import pytest

import helpers
from octopus_data.analysis import AnalysisError
from octopus_data.report.overview import compute_overview
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    yield database
    database.close()


def test_overview_kpis(db: Database) -> None:
    overview = compute_overview(db, days=10)

    assert overview["tariff_code"] == helpers.TARIFF_A
    assert overview["kwh"] == pytest.approx(224.0)
    assert overview["cost_gbp"] == pytest.approx(
        helpers.expected_unit_cost(helpers.PRODUCT_A)
    )
    assert overview["avg_price_p"] == pytest.approx(
        helpers.expected_unit_cost(helpers.PRODUCT_A) * 100 / 224.0
    )
    assert len(overview["daily"]) == helpers.DAYS
    assert overview["daily"]["kwh"].sum() == pytest.approx(224.0)


def test_overview_requires_data(tmp_path) -> None:
    with Database(tmp_path / "empty.duckdb") as db:
        with pytest.raises(AnalysisError):
            compute_overview(db)


def test_export_readings_do_not_pollute_import_overview(db: Database) -> None:
    db.upsert_meter_agreements(
        [
            {
                "mpan": "1650000138002",
                "serial_number": helpers.SERIAL,
                "product_code": "OUTGOING-VAR-24-10-26",
                "tariff_code": "E-1R-OUTGOING-VAR-24-10-26-G",
                "valid_from": helpers.START,
                "valid_to": None,
                "direction": "export",
            }
        ]
    )
    db.upsert_readings(
        [
            {
                "mpan": "1650000138002",
                "serial_number": helpers.SERIAL,
                "interval_start": helpers.START,
                "interval_end": helpers.START + timedelta(minutes=30),
                "consumption_kwh": 99.0,
                "direction": "export",
            }
        ]
    )

    overview = compute_overview(db, days=10)

    assert overview["tariff_code"] == helpers.TARIFF_A
    assert overview["kwh"] == pytest.approx(224.0)
