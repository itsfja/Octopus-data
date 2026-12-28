"""Overview KPIs for the dashboard (pure functions, no Streamlit)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from octopus_data.analysis.base import AnalysisError
from octopus_data.analysis.common import (
    analysis_period,
    current_agreement,
    priced_readings,
)
from octopus_data.storage.database import Database


def compute_overview(db: Database, days: int = 30) -> dict[str, Any]:
    agreement = current_agreement(db)
    start, end = analysis_period(db, agreement, {"days": days})
    priced = priced_readings(db, agreement, start, end).dropna(subset=["price_p"])
    if priced.empty:
        raise AnalysisError(
            "No priced readings in this period. Run 'octopus sync' first."
        )
    priced = priced.copy()
    priced["cost_gbp"] = priced["consumption_kwh"] * priced["price_p"] / 100
    priced["day"] = priced["interval_start"].dt.date

    kwh = float(priced["consumption_kwh"].sum())
    cost = float(priced["cost_gbp"].sum())
    daily = (
        priced.groupby("day")
        .agg(kwh=("consumption_kwh", "sum"), cost_gbp=("cost_gbp", "sum"))
        .reset_index()
    )

    return {
        "product_code": agreement["product_code"],
        "tariff_code": agreement["tariff_code"],
        "kwh": kwh,
        "cost_gbp": cost,
        "avg_price_p": cost * 100 / kwh if kwh else 0.0,
        "daily": daily,
        "start": start,
        "end": end,
    }
