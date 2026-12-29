from __future__ import annotations

import plotly.graph_objects as go
import pytest

import helpers
from octopus_data.analysis import registry
from octopus_data.report.charts import CHART_BUILDERS, daily_usage_figure, slot_label
from octopus_data.report.overview import compute_overview
from octopus_data.storage.database import Database


@pytest.fixture
def db(tmp_path):
    database = helpers.make_analysis_db(tmp_path / "analysis.duckdb")
    helpers.add_powerwall_states(database)
    helpers.add_tesla_energy(database)
    helpers.add_vaillant_states(database)
    yield database
    database.close()


def test_slot_label() -> None:
    assert slot_label(0) == "00:00"
    assert slot_label(17) == "08:30"
    assert slot_label(47) == "23:30"


@pytest.mark.parametrize(
    ("module", "table"),
    sorted(CHART_BUILDERS),
)
def test_chart_builders_produce_figures(db: Database, module: str, table: str) -> None:
    result = registry.run(module, db, {})
    frame = result.tables[table]

    fig = CHART_BUILDERS[(module, table)](frame)

    assert isinstance(fig, go.Figure)
    assert len(fig.data) > 0


def test_daily_usage_figure_has_dual_axis(db: Database) -> None:
    overview = compute_overview(db, days=10)

    fig = daily_usage_figure(overview["daily"])

    assert len(fig.data) == 2
    assert fig.data[1].yaxis == "y2"
