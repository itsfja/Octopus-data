from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

import helpers

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "octopus_data" / "report" / "app.py"


def test_dashboard_renders_with_data(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "app.duckdb"
    db = helpers.make_analysis_db(db_path)
    helpers.add_powerwall_states(db)
    helpers.add_vaillant_states(db)
    db.close()
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(db_path))
    monkeypatch.setenv("OCTOPUS_DATA_DIR", str(tmp_path))

    app = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app.run()

    assert not app.exception
    assert any("Octopus Energy Dashboard" in title.value for title in app.title)
    assert len(app.metric) == 4
    assert app.metric[0].value == helpers.TARIFF_A


def test_dashboard_without_database_shows_warning(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(tmp_path / "missing.duckdb"))
    monkeypatch.setenv("OCTOPUS_DATA_DIR", str(tmp_path))

    app = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app.run()

    assert not app.exception
    assert any("octopus sync" in warning.value for warning in app.warning)
