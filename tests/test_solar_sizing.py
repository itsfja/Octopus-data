from __future__ import annotations

import re

import pytest

import helpers
from octopus_data.analysis import registry
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    yield database
    database.close()


def test_generation_and_self_consumption(db: Database) -> None:
    result = registry.run(
        "solar_sizing", db, {"system_size_kwp": 4, "yield_kwh_per_kwp": 950}
    )
    monthly = result.tables["monthly"]

    assert len(monthly) == 12
    assert monthly["generation_kwh"].sum() == pytest.approx(3800.0)
    total_self = monthly["self_consumed_kwh"].sum()
    assert 0 < total_self <= 3800.0
    assert total_self <= monthly["load_kwh"].sum()
    assert monthly["exported_kwh"].sum() == pytest.approx(3800.0 - total_self)
    assert len(result.tables["profile"]) == 48
    assert "self-consume" in result.summary


def test_self_consumption_point(db: Database) -> None:
    result = registry.run("solar_sizing", db, {})

    titles = [point.title for point in result.points_of_interest]
    assert any(title.startswith("Self-consumption ratio") for title in titles)
    assert any(title == "Estimate only" for title in titles)


def test_payback_only_with_install_cost(db: Database) -> None:
    without = registry.run("solar_sizing", db, {})
    assert not any(
        "payback" in point.title.lower() for point in without.points_of_interest
    )

    with_cost = registry.run("solar_sizing", db, {"install_cost_gbp": 4000})
    payback_points = [
        point for point in with_cost.points_of_interest if "payback" in point.title.lower()
    ]
    assert len(payback_points) == 1
    assert re.search(r"~\d+\.\d years", payback_points[0].title)
