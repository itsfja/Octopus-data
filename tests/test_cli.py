from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import helpers
import octopus_data.cli as cli_module
from octopus_data import __version__
from octopus_data.cli import main
from octopus_data.sources.octopus_api import OctopusApiError
from octopus_data.sources.tesla_csv import TeslaImportResult
from octopus_data.sync import SyncResult
from octopus_data.sync_ha import SyncHAResult
from octopus_data.tariff_refresh import TariffRefreshError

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
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == __version__


def test_info_without_api_key(clean_env: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["info"]) == 0

    out = capsys.readouterr().out
    assert "API key:     NOT set" in out
    assert "account:     NOT set" in out
    assert "database:" in out


def test_info_with_api_key_does_not_leak_secret(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "super-secret")
    monkeypatch.setenv("OCTOPUS_ACCOUNT_NUMBER", "A-12345678")

    assert main(["info"]) == 0

    out = capsys.readouterr().out
    assert "API key:     set" in out
    assert "account:     A-12345678" in out
    assert "super-secret" not in out


def test_no_command_prints_help(clean_env: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0

    assert "usage: octopus" in capsys.readouterr().out


def test_sync_without_account_fails_cleanly(
    clean_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["sync"]) == 2

    assert "account number" in capsys.readouterr().err


def test_sync_success(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "key")
    monkeypatch.setenv("OCTOPUS_ACCOUNT_NUMBER", "A-12345678")
    monkeypatch.setattr(
        cli_module, "run_sync", lambda settings, **kwargs: SyncResult(1, 2, 3)
    )

    assert main(["sync"]) == 0

    assert "sync complete: 1 meter agreements, 2 readings, 3 rates" in (
        capsys.readouterr().out
    )


def test_sync_passes_cli_arguments(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "key")
    captured = {}

    def fake_run_sync(settings, **kwargs):
        captured.update(kwargs)
        return SyncResult()

    monkeypatch.setattr(cli_module, "run_sync", fake_run_sync)

    assert (
        main(
            [
                "sync",
                "--account",
                "A-999",
                "--from",
                "2026-01-01",
                "--consumption-days",
                "30",
                "--overlap-days",
                "5",
            ]
        )
        == 0
    )

    assert captured["account_number"] == "A-999"
    assert captured["backfill_from"] == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert captured["consumption_days"] == 30
    assert captured["overlap_days"] == 5


def test_sync_extra_tariff_parsing(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "key")
    captured = {}
    monkeypatch.setattr(
        cli_module,
        "run_sync",
        lambda settings, **kwargs: captured.update(kwargs) or SyncResult(),
    )

    assert main(["sync", "--extra-tariff", "PROD-X:TARIFF-X"]) == 0

    assert captured["extra_tariffs"] == [("PROD-X", "TARIFF-X")]


def test_sync_invalid_extra_tariff(
    clean_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["sync", "--extra-tariff", "bad"]) == 2

    assert "PRODUCT:TARIFF" in capsys.readouterr().err


def test_products_requires_api_key(
    clean_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["products"]) == 2

    assert "OCTOPUS_API_KEY" in capsys.readouterr().err


def test_products_lists(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "key")

    class StubClient:
        def __init__(self, api_key: str) -> None:
            pass

        def list_products(self, search=None):
            return iter([{"code": "AGILE-24-04-03", "full_name": "Agile 2024"}])

    monkeypatch.setattr(cli_module, "OctopusClient", StubClient)

    assert main(["products", "--search", "agile"]) == 0

    assert "AGILE-24-04-03: Agile 2024" in capsys.readouterr().out


def test_analyse_list(clean_env: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["analyse", "--list"]) == 0

    out = capsys.readouterr().out
    assert "tariff_compare" in out
    assert "tariffs: Current tariff snapshot" in out
    assert "heat_pump: Heat pump (myVAILLANT)" in out
    assert "solar_sizing" in out
    assert "load_shift" in out


def test_analyse_unknown_module(
    clean_env: None, tmp_path, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(tmp_path / "x.duckdb"))

    assert main(["analyse", "nope"]) == 2

    assert "Unknown analysis module" in capsys.readouterr().err


def test_analyse_tariff_compare(
    clean_env: None, tmp_path, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "analysis.duckdb"
    helpers.make_analysis_db(db_path).close()
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(db_path))

    assert main(["analyse", "tariff_compare"]) == 0

    out = capsys.readouterr().out
    assert "Tariff comparison" in out
    assert helpers.TARIFF_B in out


def test_analyse_heat_pump(
    clean_env: None, tmp_path, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "analysis.duckdb"
    db = helpers.make_analysis_db(db_path)
    helpers.add_vaillant_states(db)
    db.close()
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(db_path))

    assert main(["analyse", "heat_pump", "--days", "2"]) == 0

    out = capsys.readouterr().out
    assert "Heat pump (myVAILLANT)" in out
    assert "Measured combined COP: 3.42" in out
    assert "NaN" not in out


def test_analyse_tariffs(
    clean_env: None, tmp_path, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "analysis.duckdb"
    db = helpers.make_analysis_db(db_path)
    helpers.add_tariff_products(db)
    db.close()
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(db_path))

    assert (
        main(
            [
                "analyse",
                "tariffs",
                "--set",
                "as_of=2026-01-08T12:00:00Z",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "Current tariff snapshot" in out
    assert helpers.TARIFF_B in out


def test_refresh_tariffs_success(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captured = {}

    def fake_refresh(settings, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            products=2,
            tariffs=3,
            rates=4,
            errors=0,
            output_path="snapshot.csv",
            analysis=None,
        )

    monkeypatch.setattr(cli_module, "run_tariff_refresh", fake_refresh)

    assert main(["refresh-tariffs", "--days", "180", "--output", "x.csv"]) == 0

    assert captured == {"days": 180, "output": "x.csv"}
    out = capsys.readouterr().out
    assert "2 products, 3 tariffs, 4 rates" in out
    assert "snapshot: snapshot.csv" in out


def test_refresh_tariffs_failure(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_refresh(settings, **kwargs):
        raise TariffRefreshError("API unavailable")

    monkeypatch.setattr(cli_module, "run_tariff_refresh", fake_refresh)

    assert main(["refresh-tariffs"]) == 2

    assert "API unavailable" in capsys.readouterr().err


def test_analyse_requires_module(
    clean_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["analyse"]) == 2

    assert "name a module" in capsys.readouterr().err


def test_sync_reports_errors(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "key")
    monkeypatch.setenv("OCTOPUS_ACCOUNT_NUMBER", "A-12345678")
    monkeypatch.setattr(
        cli_module,
        "run_sync",
        lambda settings, **kwargs: SyncResult(1, 2, 3, errors=2),
    )

    assert main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "sync complete: 1 meter agreements, 2 readings, 3 rates" in out
    assert "2 errors" in out


def test_import_tesla_success(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    monkeypatch.setattr(
        cli_module,
        "import_folder",
        lambda db, folder: TeslaImportResult(
            battery_level=2, power=3, energy=4, outages=1, site_keys=5
        ),
    )

    assert main(["import-tesla", str(tmp_path)]) == 0

    assert (
        "2 SoC readings, 3 power rows, 4 energy rows, 1 outages, 5 site keys"
        in capsys.readouterr().out
    )


def test_import_tesla_missing_folder(
    clean_env: None, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    assert main(["import-tesla", str(tmp_path / "nope")]) == 2

    assert "not found" in capsys.readouterr().err


def test_import_tesla_no_files_found(
    clean_env: None, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert main(["import-tesla", str(empty)]) == 2

    assert "no recognised Tesla files found" in capsys.readouterr().err


def test_sync_ha_requires_config(
    clean_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["sync-ha"]) == 2

    assert "HA_URL" in capsys.readouterr().err


def test_sync_ha_success(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HA_URL", "http://ha.local:8123")
    monkeypatch.setenv("HA_TOKEN", "tok")
    monkeypatch.setattr(
        cli_module,
        "run_sync_ha",
        lambda settings, **kwargs: SyncHAResult(
            states=10, entities=2, statistic_rows=48, statistic_ids=6
        ),
    )

    assert main(["sync-ha"]) == 0

    out = capsys.readouterr().out
    assert "ha sync complete: 10 states across 2 entities" in out
    assert "48 hourly rows across 6 Vaillant statistics" in out


def test_sync_ha_passes_arguments(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("HA_URL", "http://ha.local:8123")
    monkeypatch.setenv("HA_TOKEN", "tok")
    captured = {}

    def fake_run_sync_ha(settings, **kwargs):
        captured.update(kwargs)
        return SyncHAResult()

    monkeypatch.setattr(cli_module, "run_sync_ha", fake_run_sync_ha)

    assert (
        main(
            [
                "sync-ha",
                "--days",
                "3",
                "--from",
                "2026-01-01",
                "--overlap-minutes",
                "30",
                "--entities",
                "sensor.a, sensor.b",
            ]
        )
        == 0
    )

    assert captured["entities"] == ["sensor.a", "sensor.b"]
    assert captured["days"] == 3
    assert captured["overlap_minutes"] == 30
    assert captured["backfill_from"] == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_sync_ha_accepts_named_groups(clean_env: None, monkeypatch) -> None:
    monkeypatch.setenv("HA_URL", "http://ha.local:8123")
    monkeypatch.setenv("HA_TOKEN", "tok")
    captured = {}

    def fake_run_sync_ha(settings, **kwargs):
        captured.update(kwargs)
        return SyncHAResult()

    monkeypatch.setattr(cli_module, "run_sync_ha", fake_run_sync_ha)

    assert (
        main(["sync-ha", "--entities", "powerwall,vaillant:number38"]) == 0
    )

    assert captured["entities"] == ["powerwall", "vaillant:number38"]


def test_diagnose_requires_credentials(
    clean_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["diagnose"]) == 2

    assert "OCTOPUS_API_KEY" in capsys.readouterr().err


def test_diagnose_lists_meters_and_probes_endpoints(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "key")
    monkeypatch.setenv("OCTOPUS_ACCOUNT_NUMBER", "A-12345678")

    class StubClient:
        def __init__(self, api_key: str) -> None:
            pass

        def get_account(self, account_number: str) -> dict:
            return {
                "properties": [
                    {
                        "electricity_meter_points": [
                            {
                                "mpan": "123",
                                "meters": [
                                    {"serial_number": "GOOD"},
                                    {"serial_number": "BAD"},
                                ],
                                "agreements": [
                                    {
                                        "tariff_code": "E-1R-AGILE-24-04-03-L",
                                        "valid_from": "2026-01-01T00:00:00Z",
                                        "valid_to": "2099-01-01T00:00:00Z",
                                    }
                                ],
                            }
                        ]
                    }
                ]
            }

        def iter_consumption(self, mpan, serial_number, **kwargs):
            if serial_number == "BAD":
                raise OctopusApiError("404 not found")
            return iter([{"consumption": 0.5}])

    monkeypatch.setattr(cli_module, "OctopusClient", StubClient)

    assert main(["diagnose"]) == 0

    out = capsys.readouterr().out
    assert "meter/MPAN combinations: 2" in out
    assert "123 / GOOD" in out
    assert "current tariffs: E-1R-AGILE-24-04-03-L" in out
    assert "consumption endpoint: OK" in out
    assert "123 / BAD" in out
    assert "consumption endpoint: FAILED" in out


def test_report_launches_streamlit(clean_env: None, monkeypatch) -> None:
    captured = {}

    def fake_call(command) -> int:
        captured["command"] = command
        return 0

    monkeypatch.setattr(cli_module.subprocess, "call", fake_call)

    assert main(["report", "--port", "8502"]) == 0

    command = captured["command"]
    assert "streamlit" in command
    assert "run" in command
    assert "8502" in command
    assert "localhost" in command
    assert any(part.endswith("app.py") for part in command)
