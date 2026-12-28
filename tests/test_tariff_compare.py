from __future__ import annotations

import pytest

import helpers
from octopus_data.analysis import AnalysisError, registry
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    yield database
    database.close()


def test_comparison_matches_independent_calculation(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]

    assert len(comparison) == 3
    for product, tariff in helpers.TARIFFS:
        row = comparison[
            (comparison["product_code"] == product)
            & (comparison["tariff_code"] == tariff)
        ].iloc[0]
        assert row["total_cost_gbp"] == pytest.approx(
            helpers.expected_total_cost(product)
        )
        assert row["coverage"] == pytest.approx(1.0)


def test_actual_tariff_has_zero_delta(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]
    actual = comparison[comparison["tariff_code"] == helpers.TARIFF_A].iloc[0]

    assert actual["vs_actual_pct"] == pytest.approx(0.0)


def test_cheapest_tariff_and_points(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]

    expected_cheapest = min(
        (product for product, _ in helpers.TARIFFS),
        key=helpers.expected_total_cost,
    )
    assert comparison.iloc[0]["product_code"] == expected_cheapest
    assert list(comparison["total_cost_gbp"]) == sorted(comparison["total_cost_gbp"])
    assert result.points_of_interest
    assert "£" in result.summary


def test_daily_actual_table(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    daily = result.tables["daily_actual"]

    assert len(daily) == helpers.DAYS
    assert daily["unit_cost_gbp"].sum() == pytest.approx(
        helpers.expected_unit_cost(helpers.PRODUCT_A)
    )


def test_no_data_raises_analysis_error(tmp_path) -> None:
    with Database(tmp_path / "empty.duckdb") as db:
        with pytest.raises(AnalysisError):
            registry.run("tariff_compare", db, {})
