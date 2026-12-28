from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import helpers
from octopus_data.analysis import AnalysisError, registry
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    yield database
    database.close()


def add_tariff(
    db: Database,
    product: str,
    tariff: str,
    *,
    price: float,
    standing: float = 15.0,
    days: int = helpers.DAYS,
) -> None:
    rates = []
    for day in range(days):
        for slot in range(48):
            start = helpers.START + timedelta(days=day, minutes=30 * slot)
            rates.append(
                {
                    "product_code": product,
                    "tariff_code": tariff,
                    "rate_type": "unit",
                    "valid_from": start,
                    "valid_to": start + timedelta(minutes=30),
                    "value_exc_vat": price,
                    "value_inc_vat": price,
                }
            )
    rates.append(
        {
            "product_code": product,
            "tariff_code": tariff,
            "rate_type": "standing",
            "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "valid_to": None,
            "value_exc_vat": standing,
            "value_inc_vat": standing,
        }
    )
    db.upsert_rates(rates)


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


def test_categories(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]
    categories = dict(zip(comparison["tariff_code"], comparison["category"]))

    assert categories == {
        helpers.TARIFF_A: "current",
        helpers.TARIFF_B: "alternative",
        helpers.TARIFF_C: "alternative",
    }


def test_actual_tariff_has_zero_delta(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]
    actual = comparison[comparison["tariff_code"] == helpers.TARIFF_A].iloc[0]

    assert actual["vs_actual_pct"] == pytest.approx(0.0)


def test_cheapest_alternative_is_recommended(db: Database) -> None:
    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]

    assert comparison.iloc[0]["product_code"] == helpers.PRODUCT_B
    assert list(comparison["total_cost_gbp"]) == sorted(comparison["total_cost_gbp"])
    assert f"Cheapest tracked alternative: {helpers.TARIFF_B}" in result.summary
    assert any(
        point.title.startswith(f"Switching to {helpers.TARIFF_B}")
        for point in result.points_of_interest
    )


def test_partial_coverage_tariff_is_excluded_from_ranking(db: Database) -> None:
    add_tariff(db, "PROD-D", "TARIFF-D", price=1.0, days=1)

    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]

    assert row["coverage"] == pytest.approx(0.1)
    assert not row["ranked"]
    assert "TARIFF-D" not in result.summary
    assert f"Cheapest tracked alternative: {helpers.TARIFF_B}" in result.summary
    assert any(
        "excluded from ranking" in point.title
        for point in result.points_of_interest
    )


def test_historical_tariff_is_not_recommended(db: Database) -> None:
    add_tariff(db, "PROD-D", "TARIFF-D", price=1.0)
    db.upsert_meter_agreements(
        [
            {
                "mpan": helpers.MPAN,
                "serial_number": helpers.SERIAL,
                "product_code": "PROD-D",
                "tariff_code": "TARIFF-D",
                "valid_from": datetime(2020, 1, 1, tzinfo=timezone.utc),
                "valid_to": datetime(2021, 1, 1, tzinfo=timezone.utc),
                "direction": "import",
            }
        ]
    )

    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]

    assert row["category"] == "historical"
    assert not row["ranked"]
    assert f"Cheapest tracked alternative: {helpers.TARIFF_B}" in result.summary
    assert not any(
        point.title.startswith("Switching to TARIFF-D")
        for point in result.points_of_interest
    )
    assert any(
        "not available to switch to" in point.detail
        for point in result.points_of_interest
    )


def test_export_tariffs_are_excluded(db: Database) -> None:
    add_tariff(db, "OUTGOING-X", "E-1R-OUTGOING-X-G", price=1.0)

    result = registry.run("tariff_compare", db, {})
    comparison = result.tables["comparison"]

    assert "E-1R-OUTGOING-X-G" not in set(comparison["tariff_code"])


def test_no_alternatives_tracked(db: Database) -> None:
    db._conn.execute(
        "DELETE FROM rates WHERE product_code IN ('PROD-B', 'PROD-C')"
    )

    result = registry.run("tariff_compare", db, {})

    assert "No tracked alternatives with full rate coverage" in result.summary
    assert any(
        "No switchable alternatives tracked yet" in point.title
        for point in result.points_of_interest
    )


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
