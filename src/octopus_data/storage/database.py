"""DuckDB storage layer: schema, upserts and sync state."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import duckdb
import pandas as pd

logger = logging.getLogger(__name__)

TIMESTAMP_COLUMNS = {
    "valid_from",
    "valid_to",
    "interval_start",
    "interval_end",
    "last_updated",
    "ts",
    "start_ts",
    "end_ts",
    "last_reset",
    "available_from",
    "available_to",
    "refreshed_at",
}

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS meter_agreements (
        mpan VARCHAR NOT NULL,
        serial_number VARCHAR NOT NULL,
        product_code VARCHAR NOT NULL,
        tariff_code VARCHAR NOT NULL,
        valid_from TIMESTAMPTZ NOT NULL,
        valid_to TIMESTAMPTZ,
        direction VARCHAR NOT NULL DEFAULT 'import',
        PRIMARY KEY (mpan, serial_number, product_code, tariff_code, valid_from)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS readings (
        mpan VARCHAR NOT NULL,
        serial_number VARCHAR NOT NULL,
        interval_start TIMESTAMPTZ NOT NULL,
        interval_end TIMESTAMPTZ,
        consumption_kwh DOUBLE,
        direction VARCHAR NOT NULL DEFAULT 'import',
        PRIMARY KEY (mpan, serial_number, interval_start)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rates (
        product_code VARCHAR NOT NULL,
        tariff_code VARCHAR NOT NULL,
        rate_type VARCHAR NOT NULL,
        valid_from TIMESTAMPTZ NOT NULL,
        valid_to TIMESTAMPTZ,
        value_exc_vat DOUBLE,
        value_inc_vat DOUBLE,
        PRIMARY KEY (product_code, tariff_code, rate_type, valid_from)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tariff_products (
        product_code VARCHAR NOT NULL,
        tariff_code VARCHAR NOT NULL,
        region VARCHAR NOT NULL,
        product_name VARCHAR,
        description VARCHAR,
        payment_method VARCHAR NOT NULL,
        structure VARCHAR NOT NULL,
        is_variable BOOLEAN,
        is_tracker BOOLEAN,
        is_restricted BOOLEAN,
        term_months INTEGER,
        available_from TIMESTAMPTZ,
        available_to TIMESTAMPTZ,
        refreshed_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (product_code, tariff_code, payment_method, region)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ha_states (
        entity_id VARCHAR NOT NULL,
        last_updated TIMESTAMPTZ NOT NULL,
        state VARCHAR,
        numeric_state DOUBLE,
        unit VARCHAR,
        PRIMARY KEY (entity_id, last_updated)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS vaillant_statistics (
        statistic_id VARCHAR NOT NULL,
        role VARCHAR NOT NULL,
        entity_id VARCHAR,
        ts TIMESTAMPTZ NOT NULL,
        end_ts TIMESTAMPTZ,
        sum_kwh DOUBLE,
        state_kwh DOUBLE,
        last_reset TIMESTAMPTZ,
        PRIMARY KEY (statistic_id, ts)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tesla_battery_level (
        ts TIMESTAMPTZ PRIMARY KEY,
        soe DOUBLE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tesla_power (
        ts TIMESTAMPTZ PRIMARY KEY,
        solar_kw DOUBLE,
        battery_kw DOUBLE,
        grid_kw DOUBLE,
        home_kw DOUBLE,
        generator_kw DOUBLE,
        grid_services_kw DOUBLE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tesla_energy (
        ts TIMESTAMPTZ PRIMARY KEY,
        solar_energy_exported DOUBLE,
        generator_energy_exported DOUBLE,
        grid_energy_imported DOUBLE,
        grid_services_energy_imported DOUBLE,
        grid_services_energy_exported DOUBLE,
        grid_energy_exported_from_solar DOUBLE,
        grid_energy_exported_from_generator DOUBLE,
        grid_energy_exported_from_battery DOUBLE,
        battery_energy_exported DOUBLE,
        battery_energy_imported_from_grid DOUBLE,
        battery_energy_imported_from_solar DOUBLE,
        battery_energy_imported_from_generator DOUBLE,
        consumer_energy_imported_from_grid DOUBLE,
        consumer_energy_imported_from_solar DOUBLE,
        consumer_energy_imported_from_battery DOUBLE,
        consumer_energy_imported_from_generator DOUBLE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tesla_outages (
        start_ts TIMESTAMPTZ PRIMARY KEY,
        end_ts TIMESTAMPTZ,
        duration_minutes DOUBLE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tesla_site (
        key VARCHAR PRIMARY KEY,
        value VARCHAR
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_state (
        sync_key VARCHAR PRIMARY KEY,
        high_water TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_runs (
        started_at TIMESTAMPTZ PRIMARY KEY,
        finished_at TIMESTAMPTZ,
        status VARCHAR NOT NULL,
        details VARCHAR
    )
    """,
]

METER_AGREEMENT_COLUMNS = (
    "mpan",
    "serial_number",
    "product_code",
    "tariff_code",
    "valid_from",
    "valid_to",
    "direction",
)
READING_COLUMNS = (
    "mpan",
    "serial_number",
    "interval_start",
    "interval_end",
    "consumption_kwh",
    "direction",
)
RATE_COLUMNS = (
    "product_code",
    "tariff_code",
    "rate_type",
    "valid_from",
    "valid_to",
    "value_exc_vat",
    "value_inc_vat",
)
TARIFF_PRODUCT_COLUMNS = (
    "product_code",
    "tariff_code",
    "region",
    "product_name",
    "description",
    "payment_method",
    "structure",
    "is_variable",
    "is_tracker",
    "is_restricted",
    "term_months",
    "available_from",
    "available_to",
    "refreshed_at",
)
HA_STATE_COLUMNS = (
    "entity_id",
    "last_updated",
    "state",
    "numeric_state",
    "unit",
)
VAILLANT_STATISTIC_COLUMNS = (
    "statistic_id",
    "role",
    "entity_id",
    "ts",
    "end_ts",
    "sum_kwh",
    "state_kwh",
    "last_reset",
)
TESLA_BATTERY_LEVEL_COLUMNS = ("ts", "soe")
TESLA_POWER_COLUMNS = (
    "ts",
    "solar_kw",
    "battery_kw",
    "grid_kw",
    "home_kw",
    "generator_kw",
    "grid_services_kw",
)
TESLA_ENERGY_COLUMNS = (
    "ts",
    "solar_energy_exported",
    "generator_energy_exported",
    "grid_energy_imported",
    "grid_services_energy_imported",
    "grid_services_energy_exported",
    "grid_energy_exported_from_solar",
    "grid_energy_exported_from_generator",
    "grid_energy_exported_from_battery",
    "battery_energy_exported",
    "battery_energy_imported_from_grid",
    "battery_energy_imported_from_solar",
    "battery_energy_imported_from_generator",
    "consumer_energy_imported_from_grid",
    "consumer_energy_imported_from_solar",
    "consumer_energy_imported_from_battery",
    "consumer_energy_imported_from_generator",
)
TESLA_OUTAGE_COLUMNS = ("start_ts", "end_ts", "duration_minutes")
TESLA_SITE_COLUMNS = ("key", "value")


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(self.path)
        for statement in SCHEMA_STATEMENTS:
            self._conn.execute(statement)
        self._ensure_column(
            "meter_agreements", "direction", "VARCHAR NOT NULL DEFAULT 'import'"
        )
        self._ensure_column(
            "readings", "direction", "VARCHAR NOT NULL DEFAULT 'import'"
        )

    def _ensure_column(self, table: str, column: str, ddl: str) -> None:
        existing = {
            row[1]
            for row in self._conn.execute(f"PRAGMA table_info('{table}')").fetchall()
        }
        if column not in existing:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def query(self, sql: str, params: tuple = ()) -> list[tuple]:
        return self._conn.execute(sql, params).fetchall()

    def query_df(self, sql: str, params: tuple = ()):
        return self._conn.execute(sql, params).fetchdf()

    def _upsert(
        self, table: str, columns: tuple[str, ...], rows: Iterable[dict] | pd.DataFrame
    ) -> int:
        if isinstance(rows, pd.DataFrame):
            frame = rows.loc[:, list(columns)].copy()
            if frame.empty:
                return 0
            for column in columns:
                if column in TIMESTAMP_COLUMNS:
                    frame[column] = pd.to_datetime(frame[column], utc=True)
                else:
                    values = frame[column].astype(object)
                    frame[column] = values.where(values.notna(), None)
            self._conn.execute(
                f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) "
                f"SELECT {', '.join(columns)} FROM frame"
            )
            return len(frame)
        rows = list(rows)
        if not rows:
            return 0
        data = {}
        for column in columns:
            values = [row[column] for row in rows]
            if column in TIMESTAMP_COLUMNS:
                data[column] = pd.to_datetime(values, utc=True)
            else:
                data[column] = pd.Series(values, dtype=object)
        frame = pd.DataFrame(data)
        self._conn.execute(
            f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) "
            f"SELECT {', '.join(columns)} FROM frame"
        )
        return len(rows)

    def upsert_meter_agreements(self, rows: Iterable[dict]) -> int:
        return self._upsert("meter_agreements", METER_AGREEMENT_COLUMNS, rows)

    def upsert_readings(self, rows: Iterable[dict]) -> int:
        return self._upsert("readings", READING_COLUMNS, rows)

    def upsert_rates(self, rows: Iterable[dict]) -> int:
        return self._upsert("rates", RATE_COLUMNS, rows)

    def upsert_tariff_products(self, rows: Iterable[dict]) -> int:
        return self._upsert("tariff_products", TARIFF_PRODUCT_COLUMNS, rows)

    def upsert_ha_states(self, rows: Iterable[dict]) -> int:
        return self._upsert("ha_states", HA_STATE_COLUMNS, rows)

    def upsert_vaillant_statistics(self, rows: Iterable[dict]) -> int:
        return self._upsert(
            "vaillant_statistics", VAILLANT_STATISTIC_COLUMNS, rows
        )

    def upsert_tesla_battery_level(self, rows) -> int:
        return self._upsert("tesla_battery_level", TESLA_BATTERY_LEVEL_COLUMNS, rows)

    def upsert_tesla_power(self, rows) -> int:
        return self._upsert("tesla_power", TESLA_POWER_COLUMNS, rows)

    def upsert_tesla_energy(self, rows) -> int:
        return self._upsert("tesla_energy", TESLA_ENERGY_COLUMNS, rows)

    def upsert_tesla_outages(self, rows) -> int:
        return self._upsert("tesla_outages", TESLA_OUTAGE_COLUMNS, rows)

    def upsert_tesla_site(self, rows) -> int:
        return self._upsert("tesla_site", TESLA_SITE_COLUMNS, rows)

    def get_high_water(self, sync_key: str) -> datetime | None:
        rows = self.query(
            "SELECT high_water FROM sync_state WHERE sync_key = ?", (sync_key,)
        )
        return rows[0][0] if rows else None

    def set_high_water(self, sync_key: str, value: datetime) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO sync_state (sync_key, high_water, updated_at) "
            "VALUES (?, ?, ?)",
            (sync_key, value, datetime.now(timezone.utc)),
        )

    def record_run(
        self, started_at: datetime, finished_at: datetime, status: str, details: str
    ) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO sync_runs "
            "(started_at, finished_at, status, details) VALUES (?, ?, ?, ?)",
            (started_at, finished_at, status, details),
        )
