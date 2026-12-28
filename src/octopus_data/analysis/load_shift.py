"""Load shifting: when you use power vs when it is cheap, and saving potential."""

from __future__ import annotations

from typing import Any

import pandas as pd

from octopus_data.analysis.base import (
    AnalysisError,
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


class LoadShift(AnalysisModule):
    name = "load_shift"
    title = "Load shifting opportunities"
    description = (
        "Compares your half-hourly usage with your tariff's prices, shows "
        "spend by price band, and estimates savings from shifting flexible load."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        flexible_fraction = float(params.get("flexible_fraction", 0.2))
        agreement = current_agreement(db)
        start, end = analysis_period(db, agreement, params)
        readings = add_slot_column(priced_readings(db, agreement, start, end))
        readings = readings.dropna(subset=["price_p"])
        if readings.empty:
            raise AnalysisError(
                "No priced readings found. Run 'octopus sync' first."
            )
        readings["cost_gbp"] = (
            readings["consumption_kwh"] * readings["price_p"] / 100
        )

        total_kwh = float(readings["consumption_kwh"].sum())
        total_cost = float(readings["cost_gbp"].sum())
        avg_price = total_cost * 100 / total_kwh if total_kwh else 0.0
        days = max((end - start).days, 1)

        profile = (
            readings.groupby("slot")
            .agg(
                avg_kwh=("consumption_kwh", "mean"),
                avg_price_p=("price_p", "mean"),
                cost_gbp=("cost_gbp", "sum"),
            )
            .reset_index()
        )

        if readings["price_p"].nunique() >= 2:
            readings["band"] = pd.cut(
                readings["price_p"], bins=5, labels=False, include_lowest=True
            )
        else:
            readings["band"] = 0
        bands = (
            readings.groupby("band")
            .agg(
                kwh=("consumption_kwh", "sum"),
                cost_gbp=("cost_gbp", "sum"),
                min_price_p=("price_p", "min"),
                max_price_p=("price_p", "max"),
            )
            .reset_index()
        )
        bands["avg_price_p"] = bands["cost_gbp"] * 100 / bands["kwh"]
        bands["spend_share"] = bands["cost_gbp"] / total_cost if total_cost else 0.0

        high = bands.loc[bands["band"].idxmax()]
        low = bands.loc[bands["band"].idxmin()]
        shiftable_kwh = flexible_fraction * float(high["kwh"])
        saving_period = (
            shiftable_kwh * (float(high["avg_price_p"]) - float(low["avg_price_p"])) / 100
        )
        saving_annual = saving_period * 365 / days

        summary = (
            f"In the last {days} days you used {total_kwh:,.0f} kWh costing "
            f"£{total_cost:,.2f} (average {avg_price:.1f} p/kWh). "
            f"Shifting {flexible_fraction:.0%} of your highest-price usage to the "
            f"cheapest periods could save ~£{saving_annual:,.0f}/yr."
        )

        top_slots = profile.nlargest(3, "cost_gbp")
        slot_labels = ", ".join(
            f"{int(row['slot']) // 2:02d}:{'00' if row['slot'] % 2 == 0 else '30'}"
            for _, row in top_slots.iterrows()
        )
        points = [
            PointOfInterest(
                title=f"{float(high['spend_share']):.0%} of spend in the most "
                f"expensive price band",
                detail=f"Half-hours priced "
                f"{float(high['min_price_p']):.1f}-{float(high['max_price_p']):.1f} p/kWh "
                f"account for £{float(high['cost_gbp']):,.2f} of £{total_cost:,.2f}.",
                severity="warning" if float(high["spend_share"]) > 0.3 else "info",
            ),
            PointOfInterest(
                title=f"Shifting could save ~£{saving_annual:,.0f}/yr",
                detail=f"Assumes {flexible_fraction:.0%} of consumption in the "
                f"highest band moves to the lowest band "
                f"(~{float(low['avg_price_p']):.1f} p/kWh).",
                severity="good" if saving_annual > 0 else "info",
            ),
            PointOfInterest(
                title="Most expensive half-hour slots",
                detail=f"Highest total cost slots on average: {slot_labels}. "
                "Candidates for shifting flexible usage elsewhere.",
            ),
        ]

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables={"profile": profile, "bands": bands},
            points_of_interest=points,
        )


register(LoadShift())
