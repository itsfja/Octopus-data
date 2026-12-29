from __future__ import annotations

import pytest

import helpers
from octopus_data.analysis import AnalysisError, registry
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    helpers.add_powerwall_states(database)
    yield database
    database.close()


def test_daily_and_profile_tables(db: Database) -> None:
    result = registry.run("battery", db, {})
    daily = result.tables["daily"]
    profile = result.tables["profile"]

    assert len(daily) == 2
    assert daily["min_soe"].min() == 53
    assert daily["max_soe"].max() == 100
    assert daily["avg_soe"].iloc[0] == pytest.approx(76.5)
    assert len(profile) == 48
    assert profile.loc[profile["slot"] == 0, "avg_soe"].iloc[0] == 100
    assert "Powerwall SoC averaged" in result.summary


def test_price_band_soc(db: Database) -> None:
    result = registry.run("battery", db, {})
    bands = result.tables["bands"]

    cheap = bands[bands["max_price_p"] == 10].iloc[0]
    peak = bands[bands["min_price_p"] == 30].iloc[0]
    assert cheap["avg_soe"] == pytest.approx(92.5)
    assert peak["avg_soe"] == pytest.approx(68.5)
    assert "highest price band" in result.summary


def test_reserve_breach_stats(db: Database) -> None:
    result = registry.run("battery", db, {"reserve_percent": 60})
    bands = result.tables["bands"]

    peak = bands[bands["min_price_p"] == 30].iloc[0]
    cheap = bands[bands["max_price_p"] == 10].iloc[0]
    assert peak["pct_below_reserve"] == pytest.approx(7 / 32)
    assert cheap["pct_below_reserve"] == pytest.approx(0.0)
    assert any("reserve" in point.title for point in result.points_of_interest)


def test_lowest_slot_point(db: Database) -> None:
    result = registry.run("battery", db, {})

    assert any("23:30" in point.title for point in result.points_of_interest)


def test_tesla_source(db: Database) -> None:
    helpers.add_tesla_battery_level(db)

    result = registry.run("battery", db, {"soc_source": "tesla"})
    daily = result.tables["daily"]

    assert len(daily) == 2
    assert daily["min_soe"].min() == 53
    assert daily["avg_soe"].iloc[0] == pytest.approx(76.5)
    assert any(
        "octopus import-tesla" in point.detail
        for point in result.points_of_interest
    )


def test_energy_daily_and_efficiency(db: Database) -> None:
    helpers.add_tesla_energy(db)

    result = registry.run("battery", db, {})
    energy = result.tables["energy_daily"]

    assert len(energy) == 2
    assert energy["charge_kwh"].iloc[0] == pytest.approx(3.0)
    assert energy["discharge_kwh"].iloc[0] == pytest.approx(2.7)
    assert energy["solar_kwh"].iloc[0] == pytest.approx(5.0)
    assert energy["home_kwh"].iloc[0] == pytest.approx(6.7)
    assert any(
        "Round-trip efficiency 90%" in point.title
        for point in result.points_of_interest
    )
    assert "round-trip efficiency 90%" in result.summary


def test_outages_table_and_point(db: Database) -> None:
    helpers.add_tesla_outages(db)

    result = registry.run("battery", db, {})

    assert "outages" in result.tables
    assert any(
        "grid outages" in point.title for point in result.points_of_interest
    )


def test_no_ha_data_raises(tmp_path) -> None:
    with Database(tmp_path / "empty.duckdb") as db:
        with pytest.raises(AnalysisError, match="sync-ha"):
            registry.run("battery", db, {})
