from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import helpers
from octopus_data.analysis import AnalysisError, registry
from octopus_data.storage.database import Database

AS_OF = datetime(2026, 1, 8, 12, 0, tzinfo=timezone.utc)
CATALOGUE_REFRESHED_AT = datetime(2026, 1, 8, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    helpers.add_tariff_products(database)
    yield database
    database.close()


def add_product(
    db: Database,
    product: str = "PROD-D",
    tariff: str = "TARIFF-D",
    *,
    structure: str = "single_register",
    description: str = "Test tariff",
    available_to: datetime | None = None,
    is_tracker: bool = False,
    refreshed_at: datetime = CATALOGUE_REFRESHED_AT,
) -> None:
    db.upsert_tariff_products(
        [
            {
                "product_code": product,
                "tariff_code": tariff,
                "region": "G",
                "product_name": "Product D",
                "description": description,
                "payment_method": "direct_debit_monthly",
                "structure": structure,
                "is_variable": False,
                "is_tracker": is_tracker,
                "is_restricted": False,
                "term_months": 12,
                "available_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "available_to": available_to,
                "refreshed_at": refreshed_at,
            }
        ]
    )


def add_open_rates(
    db: Database,
    *,
    product: str = "PROD-D",
    tariff: str = "TARIFF-D",
    day: float = 40.0,
    night: float = 10.0,
    standing: float = 15.0,
    dual: bool = True,
) -> None:
    rows = []
    rate_types = (("day_unit", day), ("night_unit", night)) if dual else (("unit", day),)
    for rate_type, value in rate_types:
        rows.append(
            {
                "product_code": product,
                "tariff_code": tariff,
                "rate_type": rate_type,
                "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "valid_to": None,
                "value_exc_vat": value,
                "value_inc_vat": value,
            }
        )
    rows.append(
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
    db.upsert_rates(rows)


def run_tariffs(db: Database):
    return registry.run("tariffs", db, {"as_of": AS_OF.isoformat()})


def test_annualised_cost_matches_independent_calculation(db: Database) -> None:
    result = run_tariffs(db)
    comparison = result.tables["comparison"]
    row = comparison[comparison["tariff_code"] == helpers.TARIFF_B].iloc[0]

    expected_energy = helpers.expected_unit_cost(helpers.PRODUCT_B) * 365 / helpers.DAYS
    expected_standing = helpers.STANDING_P[helpers.PRODUCT_B] * 365 / 100
    expected_kwh = sum(
        helpers.consumption_for(slot)
        for _ in range(helpers.DAYS)
        for slot in range(48)
    ) * 365 / helpers.DAYS

    assert row["energy_cost_gbp"] == pytest.approx(expected_energy)
    assert row["standing_cost_gbp"] == pytest.approx(expected_standing)
    assert row["total_cost_gbp"] == pytest.approx(expected_energy + expected_standing)
    assert row["annual_kwh"] == pytest.approx(expected_kwh)
    assert row["coverage"] == pytest.approx(1.0)
    assert row["ranked"]
    assert "annualised" in result.summary


def test_current_tariff_is_baseline(db: Database) -> None:
    comparison = run_tariffs(db).tables["comparison"]
    current = comparison[comparison["tariff_code"] == helpers.TARIFF_A].iloc[0]

    assert current["category"] == "current"
    assert current["vs_current_pct"] == pytest.approx(0.0)
    assert not current["ranked"]
    assert not current["night_window_assumed"]


def test_unavailable_product_is_not_ranked(db: Database) -> None:
    add_product(
        db,
        helpers.PRODUCT_C,
        helpers.TARIFF_C,
        available_to=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == helpers.TARIFF_C].iloc[0]

    assert row["category"] == "unavailable"
    assert not row["available"]
    assert not row["ranked"]


def test_incomplete_alternative_has_no_misleading_total(db: Database) -> None:
    add_product(db)
    db.upsert_rates(
        [
            {
                "product_code": "PROD-D",
                "tariff_code": "TARIFF-D",
                "rate_type": "unit",
                "valid_from": AS_OF.replace(hour=0),
                "valid_to": AS_OF.replace(hour=0) + timedelta(minutes=30),
                "value_exc_vat": 1.0,
                "value_inc_vat": 1.0,
            },
            {
                "product_code": "PROD-D",
                "tariff_code": "TARIFF-D",
                "rate_type": "standing",
                "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "valid_to": None,
                "value_exc_vat": 15.0,
                "value_inc_vat": 15.0,
            },
        ]
    )

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]

    assert row["status"] == "incomplete_rates"
    assert pd.isna(row["total_cost_gbp"])
    assert not row["ranked"]


def test_zero_placeholder_bundle_rates_are_not_ranked(db: Database) -> None:
    add_product(db)
    rows = []
    day = AS_OF.replace(hour=0, minute=0)
    for slot in range(48):
        start = day + timedelta(minutes=30 * slot)
        rows.append(
            {
                "product_code": "PROD-D",
                "tariff_code": "TARIFF-D",
                "rate_type": "unit",
                "valid_from": start,
                "valid_to": start + timedelta(minutes=30),
                "value_exc_vat": 0.0,
                "value_inc_vat": 0.0,
            }
        )
    rows.append(
        {
            "product_code": "PROD-D",
            "tariff_code": "TARIFF-D",
            "rate_type": "standing",
            "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "valid_to": None,
            "value_exc_vat": 0.0,
            "value_inc_vat": 0.0,
        }
    )
    db.upsert_rates(rows)

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]

    assert row["status"] == "special_pricing"
    assert pd.isna(row["total_cost_gbp"])
    assert not row["ranked"]


def test_dual_register_uses_assumed_economy_7_window(db: Database) -> None:
    add_product(db, structure="dual_register", description="Economy 7 tariff")
    add_open_rates(db)

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]
    expected_period = sum(
        helpers.consumption_for(slot) * (10.0 if slot < 14 else 40.0) / 100
        for _ in range(helpers.DAYS)
        for slot in range(48)
    )

    assert row["total_cost_gbp"] == pytest.approx(
        expected_period * 365 / helpers.DAYS + 15.0 * 365 / 100
    )
    assert row["night_window_assumed"]


def test_ev_night_window_is_read_from_product_description(db: Database) -> None:
    add_product(
        db,
        structure="four_rate_ev",
        description="Cheap electricity between 23:30 - 05:30 every night",
    )
    add_open_rates(db)

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]
    night_slots = {47, *range(11)}
    expected_period = sum(
        helpers.consumption_for(slot)
        * (10.0 if slot in night_slots else 40.0)
        / 100
        for _ in range(helpers.DAYS)
        for slot in range(48)
    )

    assert row["total_cost_gbp"] == pytest.approx(
        expected_period * 365 / helpers.DAYS + 15.0 * 365 / 100
    )
    assert not row["night_window_assumed"]


def test_agile_uses_recent_average_not_current_day_spike(db: Database) -> None:
    add_product(db, "AGILE-X", "E-1R-AGILE-X-G")
    add_open_rates(
        db,
        product="AGILE-X",
        tariff="E-1R-AGILE-X-G",
        day=10.0,
        standing=15.0,
        dual=False,
    )
    spike_rows = []
    for slot in range(48):
        start = datetime(2026, 1, 8, tzinfo=timezone.utc) + timedelta(
            minutes=30 * slot
        )
        spike_rows.append(
            {
                "product_code": "AGILE-X",
                "tariff_code": "E-1R-AGILE-X-G",
                "rate_type": "unit",
                "valid_from": start,
                "valid_to": start + timedelta(minutes=30),
                "value_exc_vat": 1000.0,
                "value_inc_vat": 1000.0,
            }
        )
    db.upsert_rates(spike_rows)

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "E-1R-AGILE-X-G"].iloc[0]
    expected_kwh = sum(
        helpers.consumption_for(slot)
        for _ in range(helpers.DAYS)
        for slot in range(48)
    )

    assert row["rate_basis"] == "recent_28_day_average"
    assert row["template_days"] == 28
    assert row["total_cost_gbp"] == pytest.approx(
        expected_kwh * 10.0 / 100 * 365 / helpers.DAYS + 15.0 * 365 / 100
    )
    assert not row["ranked"]
    assert pd.isna(row["vs_current_pct"])


def test_tracker_requires_at_least_seven_days_of_rates(db: Database) -> None:
    add_product(db, "TRACKER-X", "E-1R-TRACKER-X-G", is_tracker=True)
    db.upsert_rates(
        [
            {
                "product_code": "TRACKER-X",
                "tariff_code": "E-1R-TRACKER-X-G",
                "rate_type": "unit",
                "valid_from": datetime(2026, 1, 7, tzinfo=timezone.utc),
                "valid_to": None,
                "value_exc_vat": 20.0,
                "value_inc_vat": 20.0,
            },
            {
                "product_code": "TRACKER-X",
                "tariff_code": "E-1R-TRACKER-X-G",
                "rate_type": "standing",
                "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "valid_to": None,
                "value_exc_vat": 15.0,
                "value_inc_vat": 15.0,
            },
        ]
    )

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "E-1R-TRACKER-X-G"].iloc[0]

    assert row["rate_basis"] == "recent_28_day_average"
    assert row["template_days"] == 1
    assert row["status"] == "incomplete_rates"
    assert pd.isna(row["total_cost_gbp"])


def test_template_uses_previous_complete_day_when_latest_is_partial(
    db: Database,
) -> None:
    add_product(db)
    rows = []
    for day, slots, price in (
        (datetime(2026, 1, 7, tzinfo=timezone.utc), range(48), 10.0),
        (datetime(2026, 1, 8, tzinfo=timezone.utc), range(46), 20.0),
    ):
        for slot in slots:
            start = day + timedelta(minutes=30 * slot)
            rows.append(
                {
                    "product_code": "PROD-D",
                    "tariff_code": "TARIFF-D",
                    "rate_type": "unit",
                    "valid_from": start,
                    "valid_to": start + timedelta(minutes=30),
                    "value_exc_vat": price,
                    "value_inc_vat": price,
                }
            )
    rows.append(
        {
            "product_code": "PROD-D",
            "tariff_code": "TARIFF-D",
            "rate_type": "standing",
            "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
            "valid_to": None,
            "value_exc_vat": 15.0,
            "value_inc_vat": 15.0,
        }
    )
    db.upsert_rates(rows)

    comparison = run_tariffs(db).tables["comparison"]
    row = comparison[comparison["tariff_code"] == "TARIFF-D"].iloc[0]
    expected_kwh = sum(
        helpers.consumption_for(slot)
        for _ in range(helpers.DAYS)
        for slot in range(48)
    )

    assert row["status"] == "ok"
    assert row["template_date"] == "2026-01-07"
    assert row["total_cost_gbp"] == pytest.approx(
        expected_kwh * 10.0 / 100 * 365 / helpers.DAYS + 15.0 * 365 / 100
    )


def test_only_latest_catalogue_refresh_is_used(db: Database) -> None:
    add_product(db, refreshed_at=AS_OF - timedelta(days=1))

    comparison = run_tariffs(db).tables["comparison"]

    assert "TARIFF-D" not in set(comparison["tariff_code"])


def test_incomplete_current_tariff_raises(db: Database) -> None:
    db._conn.execute(
        "DELETE FROM rates WHERE product_code = ? AND rate_type = 'unit'",
        (helpers.PRODUCT_A,),
    )

    with pytest.raises(AnalysisError, match="missing or incomplete"):
        run_tariffs(db)


def test_no_refreshed_catalogue_raises(tmp_path) -> None:
    with helpers.make_analysis_db(tmp_path / "analysis.duckdb") as db:
        with pytest.raises(AnalysisError, match="refresh-tariffs"):
            run_tariffs(db)
