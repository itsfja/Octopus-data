"""Load shifting: when you use power vs when it is cheap.

Grid readings are net of any battery shifting, so the module first measures
how aligned your usage already is (actual peak-band share vs an even-usage
baseline). Savings are presented as an upper bound when you are already
shifted. With ``has_battery`` and ``battery_capacity_kwh`` params, it also
estimates what share of peak-band usage a battery could cover — an upper
bound, since winter solar shortfall often prevents a full recharge.
"""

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
        "Measures how aligned your usage already is with prices, estimates "
        "shifting headroom, and (optionally) battery coverage of peak periods."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        flexible_fraction = float(params.get("flexible_fraction", 0.2))
        has_battery = bool(params.get("has_battery", False))
        battery_capacity = float(params.get("battery_capacity_kwh", 0) or 0)
        usable_fraction = float(params.get("battery_usable_fraction", 0.9))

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
                intervals=("price_p", "size"),
                min_price_p=("price_p", "min"),
                max_price_p=("price_p", "max"),
            )
            .reset_index()
        )
        bands["avg_price_p"] = bands["cost_gbp"] * 100 / bands["kwh"]
        bands["spend_share"] = bands["cost_gbp"] / total_cost if total_cost else 0.0
        bands["interval_share"] = bands["intervals"] / len(readings)
        bands["kwh_share"] = bands["kwh"] / total_kwh if total_kwh else 0.0

        peak = bands.loc[bands["avg_price_p"].idxmax()]
        cheap = bands.loc[bands["avg_price_p"].idxmin()]
        peak_kwh = float(peak["kwh"])
        peak_share = float(peak["kwh_share"])
        flat_share = float(peak["interval_share"])
        shift_ratio = peak_share / flat_share if flat_share > 0 else 1.0

        if len(bands) == 1 or 0.85 < shift_ratio < 1.15:
            alignment = "flat"
        elif shift_ratio <= 0.85:
            alignment = "already_shifted"
        else:
            alignment = "peak_heavy"

        shiftable_kwh = flexible_fraction * peak_kwh
        saving_period = (
            shiftable_kwh * (float(peak["avg_price_p"]) - float(cheap["avg_price_p"]))
            / 100
        )
        saving_annual = saving_period * 365 / days

        summary = (
            f"In the last {days} days you used {total_kwh:,.0f} kWh costing "
            f"£{total_cost:,.2f} (average {avg_price:.1f} p/kWh)."
        )
        if alignment == "already_shifted":
            summary += (
                f" Your usage is already shifted towards cheaper periods: "
                f"{peak_share:.0%} of your energy falls in the highest price band, "
                f"vs {flat_share:.0%} if usage were spread evenly."
            )
            summary += (
                f" Moving a further {flexible_fraction:.0%} of peak-band usage to "
                f"the cheapest band would theoretically save ~£{saving_annual:,.0f}/yr, "
                "but with usage already aligned there may be little practical "
                "headroom left."
            )
        elif alignment == "peak_heavy":
            summary += (
                f" {peak_share:.0%} of your energy falls in the highest price band "
                f"vs {flat_share:.0%} for even usage — clear shifting potential."
            )
            summary += (
                f" Shifting {flexible_fraction:.0%} of that peak usage to the "
                f"cheapest periods could save ~£{saving_annual:,.0f}/yr."
            )
        else:
            summary += (
                f" Your usage is spread roughly evenly across price bands "
                f"({peak_share:.0%} of energy in the highest band vs "
                f"{flat_share:.0%} of the time)."
            )
            summary += (
                f" Shifting {flexible_fraction:.0%} of peak-band usage to the "
                f"cheapest periods could save ~£{saving_annual:,.0f}/yr."
            )

        points: list[PointOfInterest] = []
        if alignment == "already_shifted":
            points.append(
                PointOfInterest(
                    title="You are already shifted towards cheap periods",
                    detail=f"Peak-band share {peak_share:.0%} vs {flat_share:.0%} "
                    "for even usage. Further savings depend on how much flexible "
                    "load remains (EV, immersion, appliances), not on when you "
                    "use power.",
                    severity="good",
                )
            )
        elif alignment == "peak_heavy":
            points.append(
                PointOfInterest(
                    title="Peak-heavy usage — shifting opportunity",
                    detail=f"Peak-band share {peak_share:.0%} vs {flat_share:.0%} "
                    "for even usage.",
                    severity="warning",
                )
            )
        else:
            points.append(
                PointOfInterest(
                    title="Usage roughly flat across price bands",
                    detail=f"Peak-band share {peak_share:.0%} vs {flat_share:.0%} "
                    "of the time.",
                )
            )

        points.append(
            PointOfInterest(
                title=f"Theoretical shifting saving ~£{saving_annual:,.0f}/yr",
                detail=f"Assumes {flexible_fraction:.0%} of consumption in the "
                f"highest band ({float(peak['avg_price_p']):.1f} p/kWh) moves to "
                f"the lowest band ({float(cheap['avg_price_p']):.1f} p/kWh). "
                + (
                    "Treat as an upper bound, not a forecast, given your "
                    "already-aligned usage."
                    if alignment == "already_shifted"
                    else "Actual savings depend on how much load is genuinely "
                    "flexible."
                ),
                severity="good" if saving_annual > 0 else "info",
            )
        )

        if has_battery and battery_capacity > 0:
            daily_peak_kwh = peak_kwh / days
            usable_kwh = battery_capacity * usable_fraction
            coverable_kwh = min(daily_peak_kwh, usable_kwh)
            coverage = coverable_kwh / daily_peak_kwh if daily_peak_kwh > 0 else 0.0
            summary += (
                f" With a {battery_capacity:.1f} kWh battery, up to ~{coverage:.0%} "
                "of an average day's peak-band usage could be battery-covered."
            )
            points.append(
                PointOfInterest(
                    title=f"Battery could cover ~{coverage:.0%} of peak-band usage",
                    detail=f"Average peak-band usage {daily_peak_kwh:.1f} kWh/day "
                    f"vs {battery_capacity:.1f} kWh battery "
                    f"({usable_fraction:.0%} usable = {usable_kwh:.1f} kWh). "
                    "Upper bound only: in winter, shorter solar days and longer "
                    "evenings mean the battery may run out before the peak ends, "
                    "so actual coverage will be lower.",
                    severity="warning" if coverage < 1 else "info",
                )
            )

        top_slots = profile.nlargest(3, "cost_gbp")
        slot_labels = ", ".join(
            f"{int(row['slot']) // 2:02d}:{'00' if row['slot'] % 2 == 0 else '30'}"
            for _, row in top_slots.iterrows()
        )
        points.append(
            PointOfInterest(
                title="Most expensive half-hour slots",
                detail=f"Highest total cost slots on average: {slot_labels}.",
            )
        )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables={"profile": profile, "bands": bands},
            points_of_interest=points,
        )


register(LoadShift())
