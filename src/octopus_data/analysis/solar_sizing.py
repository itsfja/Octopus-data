"""Solar sizing: estimated benefit of adding PV panels.

Uses a simple generative model (monthly yield fractions + a daily bell
curve) against your actual half-hourly load profile. It is an estimate for
comparison purposes; a real generation data source can replace the model
later without changing the interface.
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from octopus_data.analysis.base import (
    AnalysisModule,
    AnalysisResult,
    PointOfInterest,
)
from octopus_data.analysis.common import (
    add_slot_column,
    analysis_period,
    current_agreement,
    priced_readings,
)
from octopus_data.analysis.registry import register
from octopus_data.storage.database import Database

DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
MONTH_FRACTIONS = [
    0.035, 0.05, 0.085, 0.11, 0.13, 0.13,
    0.125, 0.11, 0.09, 0.06, 0.04, 0.035,
]
GENERATION_SLOTS = range(16, 36)  # 08:00-18:00


def _daily_shape() -> list[float]:
    weights = [0.0] * 48
    for slot in GENERATION_SLOTS:
        weights[slot] = math.sin(math.pi * (slot - 16 + 0.5) / 20)
    total = sum(weights)
    return [weight / total for weight in weights]


DAILY_SHAPE = _daily_shape()


class SolarSizing(AnalysisModule):
    name = "solar_sizing"
    title = "Solar panel sizing"
    description = (
        "Estimates generation, self-consumption, export income and payback "
        "for a candidate PV system against your usage profile."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        size_kwp = float(params.get("system_size_kwp", 4.0))
        yield_per_kwp = float(params.get("yield_kwh_per_kwp", 950.0))
        export_rate_p = float(params.get("export_rate_p", 15.0))
        install_cost = params.get("install_cost_gbp")
        install_cost = float(install_cost) if install_cost is not None else None

        agreement = current_agreement(db)
        start, end = analysis_period(db, agreement, {**params, "days": params.get("days", 365)})
        readings = add_slot_column(
            db.query_df(
                "SELECT interval_start, consumption_kwh FROM readings "
                "WHERE mpan = ? AND serial_number = ? AND direction = ? "
                "AND interval_start >= ? AND interval_start < ?",
                (
                    agreement["mpan"],
                    agreement["serial_number"],
                    agreement["direction"],
                    start,
                    end,
                ),
            )
        )
        if readings.empty:
            raise AnalysisError("No readings found. Run 'octopus sync' first.")
        readings["month"] = readings["interval_start"].dt.month

        overall_slot = readings.groupby("slot")["consumption_kwh"].mean()
        monthly_slot = readings.groupby(["month", "slot"])["consumption_kwh"].mean()

        annual_generation = size_kwp * yield_per_kwp
        load_slot: dict[int, pd.Series] = {}
        for month in range(1, 13):
            if month in readings["month"].unique():
                load_slot[month] = monthly_slot.loc[month].reindex(range(48), fill_value=0.0)
            else:
                load_slot[month] = overall_slot.reindex(range(48), fill_value=0.0)

        monthly_rows = []
        total_self_consumed = 0.0
        total_load = 0.0
        for month in range(1, 13):
            days = DAYS_IN_MONTH[month - 1]
            generation = annual_generation * MONTH_FRACTIONS[month - 1]
            gen_per_slot = generation / days * pd.Series(DAILY_SHAPE)
            load = load_slot[month]
            self_consumed = float((gen_per_slot.clip(upper=load)).sum() * days)
            load_kwh = float(load.sum() * days)
            total_self_consumed += self_consumed
            total_load += load_kwh
            monthly_rows.append(
                {
                    "month": month,
                    "load_kwh": load_kwh,
                    "generation_kwh": generation,
                    "self_consumed_kwh": self_consumed,
                    "exported_kwh": generation - self_consumed,
                }
            )
        monthly = pd.DataFrame(monthly_rows)
        total_exported = annual_generation - total_self_consumed

        priced = priced_readings(db, agreement, start, end).dropna(subset=["price_p"])
        if not priced.empty and priced["consumption_kwh"].sum() > 0:
            avg_import_price_p = float(
                (priced["consumption_kwh"] * priced["price_p"]).sum()
                / priced["consumption_kwh"].sum()
            )
        else:
            avg_import_price_p = float(params.get("default_import_price_p", 24.5))

        self_ratio = (
            total_self_consumed / annual_generation if annual_generation else 0.0
        )
        bill_saving = total_self_consumed * avg_import_price_p / 100
        export_income = total_exported * export_rate_p / 100
        total_benefit = bill_saving + export_income
        payback = (
            install_cost / total_benefit
            if install_cost is not None and total_benefit > 0
            else None
        )

        profile = pd.DataFrame(
            {
                "slot": range(48),
                "avg_load_kwh": overall_slot.reindex(range(48), fill_value=0.0).values,
                "avg_generation_kwh": [
                    annual_generation / 365 * shape for shape in DAILY_SHAPE
                ],
            }
        )

        summary = (
            f"A {size_kwp:.1f} kWp system would generate ~{annual_generation:,.0f} kWh/yr. "
            f"You would self-consume {self_ratio:.0%} ({total_self_consumed:,.0f} kWh), "
            f"saving £{bill_saving:,.0f}/yr on imports and earning £{export_income:,.0f}/yr "
            f"in export payments (£{total_benefit:,.0f}/yr total)."
        )
        points = [
            PointOfInterest(
                title=f"Self-consumption ratio {self_ratio:.0%}",
                detail=(
                    "Good match between generation and usage."
                    if self_ratio >= 0.6
                    else "Low self-consumption; a battery or load shifting "
                    "(EV, immersion, storage heaters) would improve the economics."
                ),
                severity="good" if self_ratio >= 0.6 else "warning",
            )
        ]
        if payback is not None:
            points.append(
                PointOfInterest(
                    title=f"Simple payback ~{payback:.1f} years",
                    detail=f"Install cost £{install_cost:,.0f} vs estimated "
                    f"£{total_benefit:,.0f}/yr benefit, excluding maintenance "
                    "and financing.",
                )
            )
        points.append(
            PointOfInterest(
                title="Estimate only",
                detail="Generation uses a typical UK monthly/daily profile, not "
                "roof-specific modelling; actual yield depends on orientation, "
                "shading and weather.",
                severity="info",
            )
        )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables={"monthly": monthly, "profile": profile},
            points_of_interest=points,
        )


register(SolarSizing())
