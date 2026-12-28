from __future__ import annotations

from datetime import datetime, timezone

import pytest

import helpers
from octopus_data.analysis import registry
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    yield database
    database.close()


def test_profile_and_bands(db: Database) -> None:
    result = registry.run("load_shift", db, {})
    profile = result.tables["profile"]
    bands = result.tables["bands"]

    assert len(profile) == 48
    assert bands["kwh"].sum() == pytest.approx(224.0)
    assert bands["cost_gbp"].sum() == pytest.approx(
        helpers.expected_unit_cost(helpers.PRODUCT_A)
    )
    assert bands["spend_share"].sum() == pytest.approx(1.0)
    assert len(result.points_of_interest) == 3
    assert "£" in result.summary


def test_saving_scales_with_flexible_fraction(db: Database) -> None:
    full = registry.run("load_shift", db, {"flexible_fraction": 0.2})
    none = registry.run("load_shift", db, {"flexible_fraction": 0})

    assert "save ~£0/yr" in none.summary
    assert "save ~£0/yr" not in full.summary


def test_flat_pricing_has_no_shifting_opportunity(db: Database) -> None:
    db.upsert_meter_agreements(
        [
            {
                "mpan": helpers.MPAN,
                "serial_number": helpers.SERIAL,
                "product_code": helpers.PRODUCT_B,
                "tariff_code": helpers.TARIFF_B,
                "valid_from": datetime(2026, 6, 1, tzinfo=timezone.utc),
                "valid_to": None,
                "direction": "import",
            }
        ]
    )

    result = registry.run("load_shift", db, {})

    assert len(result.tables["bands"]) == 1
    assert "save ~£0/yr" in result.summary
