"""Application settings loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_DATA_DIR = Path("data")
DEFAULT_DB_NAME = "octopus.duckdb"


@dataclass(frozen=True)
class Settings:
    octopus_api_key: str | None
    octopus_account_number: str | None
    data_dir: Path
    db_path: Path
    log_level: str
    ha_url: str | None
    ha_token: str | None
    ha_entities: tuple[str, ...]


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    if env_file is not None:
        load_dotenv(env_file)

    data_dir = Path(os.environ.get("OCTOPUS_DATA_DIR", str(DEFAULT_DATA_DIR)))
    db_path = Path(
        os.environ.get("OCTOPUS_DB_PATH", str(data_dir / DEFAULT_DB_NAME))
    )
    api_key = os.environ.get("OCTOPUS_API_KEY") or None
    account_number = os.environ.get("OCTOPUS_ACCOUNT_NUMBER") or None
    ha_entities = tuple(
        entity.strip()
        for entity in os.environ.get("HA_ENTITIES", "").split(",")
        if entity.strip()
    )

    return Settings(
        octopus_api_key=api_key,
        octopus_account_number=account_number,
        data_dir=data_dir,
        db_path=db_path,
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        ha_url=os.environ.get("HA_URL") or None,
        ha_token=os.environ.get("HA_TOKEN") or None,
        ha_entities=ha_entities,
    )
