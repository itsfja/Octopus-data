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


def test_already_shifted_usage_is_recognised(db: Database) -> None:
    db._conn.execute(
        "UPDATE readings SET consumption_kwh = 0.05 "
        "WHERE (hour(interval_start) * 2 + minute(interval_start) // 30) >= 16"
    )

    result = registry.run("load_shift", db, {})

    assert "already shifted" in result.summary
    assert any(
        "already shifted" in point.title for point in result.points_of_interest
    )
    assert any(
        "upper bound" in point.detail for point in result.points_of_interest
    )


def test_peak_heavy_usage_is_flagged(db: Database) -> None:
    db._conn.execute(
        "UPDATE readings SET consumption_kwh = 2.0 "
        "WHERE (hour(interval_start) * 2 + minute(interval_start) // 30) >= 16"
    )

    result = registry.run("load_shift", db, {})

    assert "clear shifting potential" in result.summary
    assert any(
        "Peak-heavy" in point.title for point in result.points_of_interest
    )


def test_battery_coverage_estimate(db: Database) -> None:
    result = registry.run(
        "load_shift", db, {"has_battery": True, "battery_capacity_kwh": 5}
    )

    battery_points = [
        point
        for point in result.points_of_interest
        if point.title.startswith("Battery")
    ]
    assert len(battery_points) == 1
    assert "28%" in battery_points[0].title
    assert "winter" in battery_points[0].detail.lower()
    assert "battery" in result.summary


def test_no_battery_point_by_default(db: Database) -> None:
    result = registry.run("load_shift", db, {})

    assert not any(
        point.title.startswith("Battery") for point in result.points_of_interest
    )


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
