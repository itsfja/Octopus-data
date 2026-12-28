from __future__ import annotations

import pytest

from octopus_data.config import DEFAULT_DATA_DIR, load_settings


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OCTOPUS_API_KEY",
        "OCTOPUS_DATA_DIR",
        "OCTOPUS_DB_PATH",
        "LOG_LEVEL",
    ):
        monkeypatch.delenv(name, raising=False)


def test_defaults(clean_env: None, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = load_settings(env_file=None)

    assert settings.octopus_api_key is None
    assert settings.data_dir == DEFAULT_DATA_DIR
    assert settings.db_path == DEFAULT_DATA_DIR / "octopus.duckdb"
    assert settings.log_level == "INFO"


def test_env_overrides(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "secret-key")
    monkeypatch.setenv("OCTOPUS_DATA_DIR", "R:\\OctopusData")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    settings = load_settings(env_file=None)

    assert settings.octopus_api_key == "secret-key"
    assert str(settings.data_dir) == "R:\\OctopusData"
    assert str(settings.db_path) == "R:\\OctopusData/octopus.duckdb"
    assert settings.log_level == "DEBUG"


def test_explicit_db_path(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_DATA_DIR", "ignored")
    monkeypatch.setenv("OCTOPUS_DB_PATH", "custom/place.duckdb")

    settings = load_settings(env_file=None)

    assert str(settings.db_path) == "custom/place.duckdb"


def test_loads_dotenv_file(clean_env: None, tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OCTOPUS_API_KEY=key-from-file\n")

    settings = load_settings(env_file=env_file)

    assert settings.octopus_api_key == "key-from-file"
