from __future__ import annotations

import pytest

from octopus_data import __version__
from octopus_data.cli import main


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "OCTOPUS_API_KEY",
        "OCTOPUS_DATA_DIR",
        "OCTOPUS_DB_PATH",
        "LOG_LEVEL",
    ):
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
    assert "database:" in out


def test_info_with_api_key_does_not_leak_secret(
    clean_env: None, monkeypatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OCTOPUS_API_KEY", "super-secret")

    assert main(["info"]) == 0

    out = capsys.readouterr().out
    assert "API key:     set" in out
    assert "super-secret" not in out


def test_no_command_prints_help(clean_env: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0

    assert "usage: octopus" in capsys.readouterr().out
