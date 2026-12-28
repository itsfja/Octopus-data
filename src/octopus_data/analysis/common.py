"""Shared helpers for analysis modules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from octopus_data.analysis.base import AnalysisError
from octopus_data.storage.database import Database

DEFAULT_DAYS = 30


def current_agreement(db: Database, direction: str = "import") -> dict:
    """Pick the agreement to analyse.

    Accounts can have several meters (and separate import/export MPANs that
    share physical meters). Prefer current agreements (valid_to null or in
    the future), then the meter with the most readings, so analyses cover
    real data rather than an arbitrary or dead meter.
    """
    now = datetime.now(timezone.utc)
    rows = db.query_df(
        """
        SELECT ma.mpan, ma.serial_number, ma.product_code, ma.tariff_code,
               ma.valid_from, ma.valid_to, ma.direction,
               (SELECT COUNT(*) FROM readings r
                WHERE r.mpan = ma.mpan AND r.serial_number = ma.serial_number
                  AND r.direction = ma.direction) AS reading_count
        FROM meter_agreements ma
        WHERE ma.direction = ?
        ORDER BY (ma.valid_to IS NULL OR ma.valid_to > ?) DESC,
                 reading_count DESC, ma.valid_from DESC
        LIMIT 1
        """,
        (direction, now),
    )
    if rows.empty:
        raise AnalysisError(
            f"No {direction} meter agreements found. Run 'octopus sync' first."
        )
    return rows.iloc[0].to_dict()


def analysis_period(
    db: Database, agreement: dict, params: dict[str, Any]
) -> tuple[datetime, datetime]:
    rows = db.query(
        "SELECT MIN(interval_start), MAX(interval_end) FROM readings "
        "WHERE mpan = ? AND serial_number = ? AND direction = ?",
        (agreement["mpan"], agreement["serial_number"], agreement["direction"]),
    )
    if not rows or rows[0][0] is None:
        raise AnalysisError("No readings found. Run 'octopus sync' first.")
    first, last = rows[0]
    days = int(params.get("days", DEFAULT_DAYS))
    end = last
    start = max(first, end - timedelta(days=days))
    return start, end


def priced_readings(
    db: Database, agreement: dict, start: datetime, end: datetime
) -> pd.DataFrame:
    return db.query_df(
        """
        SELECT rd.interval_start, rd.interval_end, rd.consumption_kwh,
               rt.value_inc_vat AS price_p
        FROM readings rd
        LEFT JOIN rates rt
          ON rt.rate_type = 'unit'
         AND rt.product_code = ?
         AND rt.tariff_code = ?
         AND rd.interval_start >= rt.valid_from
         AND (rt.valid_to IS NULL OR rd.interval_start < rt.valid_to)
        WHERE rd.mpan = ? AND rd.serial_number = ? AND rd.direction = ?
          AND rd.interval_start >= ? AND rd.interval_start < ?
        ORDER BY rd.interval_start
        """,
        (
            agreement["product_code"],
            agreement["tariff_code"],
            agreement["mpan"],
            agreement["serial_number"],
            agreement["direction"],
            start,
            end,
        ),
    )


def add_slot_column(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["slot"] = df["interval_start"].dt.hour * 2 + df["interval_start"].dt.minute // 30
    return df
