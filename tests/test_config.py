from __future__ import annotations

import pytest

from octopus_data.config import DEFAULT_DATA_DIR, load_settings

ENV_VARS = (
    "OCTOPUS_API_KEY",
    "OCTOPUS_ACCOUNT_NUMBER",
    "OCTOPUS_DATA_DIR",
    "OCTOPUS_DB_PATH",
    "LOG_LEVEL",
    "HA_URL",
    "HA_TOKEN",
    "HA_ENTITIES",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_defaults(clean_env: None, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = load_settings(env_file=None)

    assert settings.octopus_api_key is None
    assert settings.octopus_account_number is None
    assert settings.data_dir == DEFAULT_DATA_DIR
    assert settings.db_path == DEFAULT_DATA_DIR / "octopus.duckdb"
    assert settings.log_level == "INFO"
    assert settings.ha_url is None
    assert settings.ha_token is None
    assert settings.ha_entities == ()


def test_env_overrides(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "secret-key")
    monkeypatch.setenv("OCTOPUS_ACCOUNT_NUMBER", "A-12345678")
    monkeypatch.setenv("OCTOPUS_DATA_DIR", "R:\\OctopusData")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("HA_URL", "http://ha.local:8123")
    monkeypatch.setenv("HA_TOKEN", "ha-token")
    monkeypatch.setenv("HA_ENTITIES", "sensor.a, sensor.b")

    settings = load_settings(env_file=None)

    assert settings.octopus_api_key == "secret-key"
    assert settings.octopus_account_number == "A-12345678"
    assert str(settings.data_dir) == "R:\\OctopusData"
    assert str(settings.db_path) == "R:\\OctopusData/octopus.duckdb"
    assert settings.log_level == "DEBUG"
    assert settings.ha_url == "http://ha.local:8123"
    assert settings.ha_token == "ha-token"
    assert settings.ha_entities == ("sensor.a", "sensor.b")


def test_explicit_db_path(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_DATA_DIR", "ignored")
    monkeypatch.setenv("OCTOPUS_DB_PATH", "custom/place.duckdb")

    settings = load_settings(env_file=None)

    assert str(settings.db_path) == "custom/place.duckdb"


def test_loads_dotenv_file(clean_env: None, tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "OCTOPUS_API_KEY=key-from-file\nOCTOPUS_ACCOUNT_NUMBER=A-87654321\n"
    )

    settings = load_settings(env_file=env_file)

    assert settings.octopus_api_key == "key-from-file"
    assert settings.octopus_account_number == "A-87654321"
