from __future__ import annotations

from datetime import timedelta

import pytest

import helpers
from octopus_data.analysis import AnalysisError, registry
from octopus_data.sources.vaillant import VAILLANT_ROLE_SUFFIXES
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "heat-pump.duckdb")
    helpers.add_vaillant_states(database, days=2)
    yield database
    database.close()


def run_analysis(db: Database, **params):
    return registry.run("heat_pump", db, params)


def expected_cost(hours=range(1, 49), electricity_kwh=1.2) -> float:
    total = 0.0
    for hour in hours:
        ts = helpers.START + timedelta(hours=hour)
        slot = ts.hour * 2 + ts.minute // 30
        total += electricity_kwh * helpers.price_a_for(slot) / 100
    return total


def test_energy_and_cop_match_independent_calculation(db: Database) -> None:
    result = run_analysis(db, days=2)
    daily = result.tables["daily"]

    assert daily["heating_electricity_kwh"].sum() == pytest.approx(48.0)
    assert daily["dhw_electricity_kwh"].sum() == pytest.approx(9.6)
    assert daily["heating_output_kwh"].sum() == pytest.approx(168.0)
    assert daily["dhw_output_kwh"].sum() == pytest.approx(28.8)
    assert daily["total_electricity_kwh"].sum() == pytest.approx(57.6)
    assert daily["total_output_kwh"].sum() == pytest.approx(196.8)
    assert "Measured combined COP: 3.42" in result.summary
    assert "Heating COP: 3.50" in result.summary
    assert "Hot-water COP: 3.00" in result.summary


def test_cost_matches_independent_tariff_calculation(db: Database) -> None:
    result = run_analysis(db, days=2)
    daily = result.tables["daily"]
    bands = result.tables["price_bands"]
    expected = expected_cost()

    assert daily["total_cost_gbp"].sum() == pytest.approx(expected)
    assert bands["cost_gbp"].sum() == pytest.approx(expected)
    assert bands["electricity_kwh"].sum() == pytest.approx(57.6)
    assert "standing charges excluded" in result.summary
    assert "100% of electricity price-matched" in result.summary


def test_profile_and_coverage_tables(db: Database) -> None:
    result = run_analysis(db, days=2)
    profile = result.tables["profile"]
    coverage = result.tables["coverage"].set_index("role")

    assert len(profile) == 24
    assert profile["heating_electricity_kwh"].sum() == pytest.approx(48.0)
    assert profile["slot"].tolist() == list(range(0, 48, 2))
    assert coverage.loc["heating_electricity", "price_coverage_pct"] == pytest.approx(100.0)
    assert coverage.loc["dhw_electricity", "price_coverage_pct"] == pytest.approx(100.0)
    assert coverage.loc["heating_electricity", "resets"] == 0
    assert coverage.loc["heating_electricity", "long_gaps"] == 0


def test_temperature_cop_tables_use_measured_output(db: Database) -> None:
    result = run_analysis(db, days=2)

    for table_name in ("cop_outdoor", "cop_flow"):
        table = result.tables[table_name]
        assert not table.empty
        assert table["cop"].dropna().eq(3.5).all()
        assert table["electricity_kwh"].sum() == pytest.approx(48.0)
        assert table["output_kwh"].sum() == pytest.approx(168.0)


def add_counter(
    db: Database,
    role: str,
    readings: list[tuple[int, float]],
    units: list[str | None] | None = None,
) -> None:
    rows = []
    for index, (hour, kwh) in enumerate(readings):
        value = kwh * 1000
        rows.append(
            {
                "entity_id": f"sensor.number38{VAILLANT_ROLE_SUFFIXES[role]}",
                "last_updated": helpers.START + timedelta(hours=hour),
                "state": str(value),
                "numeric_state": value,
                "unit": units[index] if units is not None else "Wh",
            }
        )
    db.upsert_ha_states(rows)


def add_statistic(
    db: Database,
    role: str,
    readings: list[tuple[int, float, float]],
) -> None:
    rows = []
    for hour, sum_kwh, state_kwh in readings:
        timestamp = helpers.START + timedelta(hours=hour)
        rows.append(
            {
                "statistic_id": f"mypyllant:test_{role}",
                "role": role,
                "entity_id": f"sensor.number38{VAILLANT_ROLE_SUFFIXES[role]}",
                "ts": timestamp,
                "end_ts": timestamp + timedelta(hours=1),
                "sum_kwh": sum_kwh,
                "state_kwh": state_kwh,
                "last_reset": timestamp.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ),
            }
        )
    db.upsert_vaillant_statistics(rows)


def test_hourly_statistics_are_preferred_and_priced_at_hour_end(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "hourly.duckdb")
    helpers.add_vaillant_states(db, days=2)
    electricity = [(5, 10.0, 5.0), (6, 11.0, 6.0), (7, 13.0, 8.0), (8, 13.5, 8.5)]
    output = [(hour, sum_kwh * 3.5, state_kwh * 3.5) for hour, sum_kwh, state_kwh in electricity]
    add_statistic(db, "heating_electricity", electricity)
    add_statistic(db, "heating_output", output)

    result = run_analysis(db, days=2)
    coverage = result.tables["coverage"].set_index("role")
    row = coverage.loc["heating_electricity"]

    assert "used 3.5 kWh electricity" in result.summary
    assert "delivered 12.2 kWh heat" in result.summary
    assert "Measured combined COP: 3.50" in result.summary
    assert result.tables["daily"]["total_cost_gbp"].sum() == pytest.approx(0.85)
    assert result.tables["profile"]["slot"].tolist() == [12, 14, 16]
    assert row["source"] == "statistics"
    assert row["samples"] == 3
    assert row["usable_samples"] == 3
    assert row["intervals"] == 3
    assert row["missing_baselines"] == 0
    assert row["negative_deltas"] == 0
    assert row["price_coverage_pct"] == pytest.approx(100.0)
    assert result.tables["coverage"]["price_coverage_pct"].dtype.kind == "f"
    assert any(
        point.title == "COP calculated from hourly energy statistics"
        for point in result.points_of_interest
    )

    state_result = run_analysis(db, days=2, source="states")
    assert "used 57.6 kWh electricity" in state_result.summary
    db.close()


def test_hourly_statistics_cross_midnight_without_reset(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "midnight.duckdb")
    electricity = [(23, 10.0, 10.0), (24, 10.5, 0.5), (25, 11.0, 1.0)]
    output = [(hour, sum_kwh * 3.5, state_kwh * 3.5) for hour, sum_kwh, state_kwh in electricity]
    add_statistic(db, "heating_electricity", electricity)
    add_statistic(db, "heating_output", output)

    result = run_analysis(db, days=2)
    row = result.tables["coverage"].set_index("role").loc["heating_electricity"]

    assert result.tables["daily"]["heating_electricity_kwh"].sum() == pytest.approx(1.0)
    assert row["resets"] == 0
    assert row["negative_deltas"] == 0
    assert row["long_gaps"] == 0
    db.close()


def test_hourly_statistics_exclude_negative_cumulative_jumps(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "negative.duckdb")
    electricity = [(5, 10.0, 5.0), (6, 11.0, 6.0), (7, 9.0, 7.0), (8, 9.5, 7.5)]
    output = [(5, 35.0, 17.5), (6, 38.5, 21.0), (7, 42.0, 24.5), (8, 45.5, 28.0)]
    add_statistic(db, "heating_electricity", electricity)
    add_statistic(db, "heating_output", output)

    result = run_analysis(db, days=2)
    row = result.tables["coverage"].set_index("role").loc["heating_electricity"]

    assert row["energy_kwh"] == pytest.approx(1.5)
    assert row["negative_deltas"] == 1
    assert any(
        "1 negative deltas" in point.title
        for point in result.points_of_interest
    )
    db.close()


def test_counter_reset_and_long_gap_are_audited(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "reset.duckdb")
    hours = [0, 1, 2, 3, 6]
    electricity = [0.0, 1.0, 2.0, 0.5, 1.5]
    add_counter(db, "heating_electricity", list(zip(hours, electricity)))
    add_counter(
        db,
        "heating_output",
        [(hour, value * 3.5) for hour, value in zip(hours, electricity)],
    )

    result = run_analysis(db, days=2)
    daily = result.tables["daily"]
    coverage = result.tables["coverage"].set_index("role")
    row = coverage.loc["heating_electricity"]

    assert daily["heating_electricity_kwh"].sum() == pytest.approx(3.5)
    assert daily["heating_output_kwh"].sum() == pytest.approx(12.25)
    assert daily["combined_cop"].iloc[-1] == pytest.approx(3.5)
    assert row["resets"] == 1
    assert row["long_gaps"] == 1
    assert row["priced_kwh"] == pytest.approx(2.5)
    assert row["price_coverage_pct"] == pytest.approx(2.5 / 3.5 * 100)
    expected = sum(
        value * helpers.price_a_for((helpers.START + timedelta(hours=hour)).hour * 2) / 100
        for hour, value in ((1, 1.0), (2, 1.0), (3, 0.5))
    )
    assert daily["total_cost_gbp"].sum() == pytest.approx(expected)
    assert any(
        "2 resets, 2 long gaps" in point.title
        for point in result.points_of_interest
    )
    db.close()


def test_missing_history_units_are_inferred(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "missing-units.duckdb")
    hours = [0, 24, 48, 72]
    electricity = [0.0, 1.0, 2.0, 3.0]
    units = ["Wh", None, None, "Wh"]
    add_counter(db, "heating_electricity", list(zip(hours, electricity)), units)
    add_counter(
        db,
        "heating_output",
        [(hour, value * 3.5) for hour, value in zip(hours, electricity)],
        units,
    )

    result = run_analysis(db, days=4)
    coverage = result.tables["coverage"].set_index("role")
    row = coverage.loc["heating_electricity"]

    assert result.tables["daily"]["heating_electricity_kwh"].sum() == pytest.approx(3.0)
    assert result.tables["daily"]["heating_output_kwh"].sum() == pytest.approx(10.5)
    assert "Heating COP: 3.50" in result.summary
    assert "dhw_cop" not in result.tables["daily"].columns
    assert result.tables["profile"]["slot"].tolist() == [0]
    assert row["samples"] == 4
    assert row["usable_samples"] == 4
    assert row["inferred_units"] == 2
    assert row["unknown_units"] == 0
    assert row["long_gaps"] == 3
    assert result.tables["coverage"]["price_coverage_pct"].dtype.kind == "f"
    db.close()


def test_unusable_history_raises_actionable_error(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "unknown-units.duckdb")
    readings = [(0, 0.0), (1, 1.0), (2, 2.0)]
    add_counter(db, "heating_electricity", readings, [None, None, None])
    add_counter(db, "heating_output", readings, [None, None, None])

    with pytest.raises(AnalysisError, match="recognised unit"):
        run_analysis(db, days=2)

    db.close()


def test_flat_counters_are_not_reported_as_measured_zero_consumption(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "flat-counters.duckdb")
    readings = [(0, 5.0), (1, 5.0), (2, 5.0)]
    add_counter(db, "heating_electricity", readings)
    add_counter(db, "heating_output", [(hour, 17.5) for hour, _ in readings])

    result = run_analysis(db, days=2)

    assert "no energy-counter movement" in result.summary
    assert "Measured combined COP" not in result.summary
    assert result.tables["daily"].empty
    assert result.tables["profile"].empty
    assert any("stale" in point.detail for point in result.points_of_interest)
    db.close()


def test_days_parameter_limits_history(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "window.duckdb")
    helpers.add_vaillant_states(db, days=3)

    result = run_analysis(db, days=2)

    assert result.tables["daily"]["heating_electricity_kwh"].sum() == pytest.approx(48.0)
    db.close()


def test_missing_core_history_raises_helpful_error(tmp_path) -> None:
    db = helpers.make_analysis_db(tmp_path / "missing.duckdb")

    with pytest.raises(AnalysisError, match="sync-ha"):
        run_analysis(db)

    db.close()


def test_invalid_parameters_raise(db: Database) -> None:
    with pytest.raises(AnalysisError, match="days"):
        run_analysis(db, days=0)
    with pytest.raises(AnalysisError, match="max_pricing_gap_minutes"):
        run_analysis(db, max_pricing_gap_minutes=0)
    with pytest.raises(AnalysisError, match="source"):
        run_analysis(db, source="invalid")
