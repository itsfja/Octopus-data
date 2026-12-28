"""Tariff comparison: what your actual usage would cost on each tracked tariff."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from octopus_data.analysis.base import (
    AnalysisError,
    AnalysisModule,
    AnalysisResult,
    PointOfInterest,
)
from octopus_data.analysis.common import (
    analysis_period,
    current_agreement,
)
from octopus_data.analysis.registry import register
from octopus_data.storage.database import Database


class TariffCompare(AnalysisModule):
    name = "tariff_compare"
    title = "Tariff comparison"
    description = (
        "Costs your actual consumption under every tariff present in the "
        "rates table, including standing charges, and ranks them."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        agreement = current_agreement(db)
        start, end = analysis_period(db, agreement, params)
        total_readings = db.query(
            "SELECT COUNT(*) FROM readings WHERE mpan = ? AND serial_number = ? "
            "AND direction = ? AND interval_start >= ? AND interval_start < ?",
            (
                agreement["mpan"],
                agreement["serial_number"],
                agreement["direction"],
                start,
                end,
            ),
        )[0][0]

        comparison = db.query_df(
            """
            SELECT rt.product_code, rt.tariff_code,
                   SUM(rd.consumption_kwh * rt.value_inc_vat) / 100 AS unit_cost_gbp,
                   SUM(rd.consumption_kwh) AS kwh,
                   COUNT(*) AS priced_intervals
            FROM readings rd
            JOIN rates rt
              ON rt.rate_type = 'unit'
             AND rd.interval_start >= rt.valid_from
             AND (rt.valid_to IS NULL OR rd.interval_start < rt.valid_to)
            WHERE rd.mpan = ? AND rd.serial_number = ? AND rd.direction = ?
              AND rd.interval_start >= ? AND rd.interval_start < ?
            GROUP BY rt.product_code, rt.tariff_code
            """,
            (
                agreement["mpan"],
                agreement["serial_number"],
                agreement["direction"],
                start,
                end,
            ),
        )
        if comparison.empty:
            raise AnalysisError(
                "No unit rates overlap your readings. Run 'octopus sync' first, "
                "and use --extra-tariff to track alternatives."
            )

        comparison["standing_cost_gbp"] = comparison.apply(
            lambda row: _standing_cost(
                db, row["product_code"], row["tariff_code"], start, end
            ),
            axis=1,
        )
        comparison["total_cost_gbp"] = (
            comparison["unit_cost_gbp"] + comparison["standing_cost_gbp"]
        )
        comparison["coverage"] = comparison["priced_intervals"] / total_readings

        actual_key = (agreement["product_code"], agreement["tariff_code"])
        actual = comparison[
            (comparison["product_code"] == actual_key[0])
            & (comparison["tariff_code"] == actual_key[1])
        ]
        if actual.empty:
            raise AnalysisError(
                f"No rates found for your current tariff {actual_key[1]}. "
                "Run 'octopus sync' first."
            )
        actual_total = float(actual.iloc[0]["total_cost_gbp"])
        comparison["vs_actual_pct"] = (
            (comparison["total_cost_gbp"] - actual_total) / actual_total * 100
        )
        comparison = comparison.sort_values("total_cost_gbp").reset_index(drop=True)

        daily = db.query_df(
            """
            SELECT CAST(rd.interval_start AS DATE) AS day,
                   SUM(rd.consumption_kwh * rt.value_inc_vat) / 100 AS unit_cost_gbp,
                   SUM(rd.consumption_kwh) AS kwh
            FROM readings rd
            JOIN rates rt
              ON rt.rate_type = 'unit'
             AND rt.product_code = ?
             AND rt.tariff_code = ?
             AND rd.interval_start >= rt.valid_from
             AND (rt.valid_to IS NULL OR rd.interval_start < rt.valid_to)
            WHERE rd.mpan = ? AND rd.serial_number = ? AND rd.direction = ?
              AND rd.interval_start >= ? AND rd.interval_start < ?
            GROUP BY day ORDER BY day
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

        days = (end - start).days or 1
        cheapest = comparison.iloc[0]
        saving = actual_total - float(cheapest["total_cost_gbp"])
        summary = (
            f"Over {days} days you used {float(comparison.iloc[0]['kwh']):,.0f} kWh. "
            f"Your current tariff ({actual_key[1]}) cost £{actual_total:,.2f}. "
            f"Cheapest tracked alternative: {cheapest['tariff_code']} at "
            f"£{float(cheapest['total_cost_gbp']):,.2f} "
            f"({'save' if saving >= 0 else 'cost'} £{abs(saving):,.2f})."
        )

        points = []
        if saving > 0:
            points.append(
                PointOfInterest(
                    title=f"Switching to {cheapest['tariff_code']} could save "
                    f"£{saving:,.2f} per {days} days",
                    detail=f"Based on your actual usage pattern; "
                    f"{float(cheapest['vs_actual_pct']):.1f}% vs current tariff.",
                    severity="good",
                )
            )
        else:
            points.append(
                PointOfInterest(
                    title="Your current tariff is the cheapest tracked option",
                    detail="No tracked alternative beats it for your usage pattern.",
                    severity="good",
                )
            )
        for _, row in comparison.iterrows():
            if row["coverage"] < 0.98:
                points.append(
                    PointOfInterest(
                        title=f"Incomplete rate coverage for {row['tariff_code']}",
                        detail=f"Only {row['coverage']:.0%} of readings have a "
                        "matching unit rate; its cost is understated.",
                        severity="warning",
                    )
                )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables={"comparison": comparison, "daily_actual": daily},
            points_of_interest=points,
        )


def _standing_cost(
    db: Database, product_code: str, tariff_code: str, start: datetime, end: datetime
) -> float:
    rows = db.query(
        "SELECT valid_from, valid_to, value_inc_vat FROM rates "
        "WHERE rate_type = 'standing' AND product_code = ? AND tariff_code = ? "
        "ORDER BY valid_from",
        (product_code, tariff_code),
    )
    if not rows:
        return 0.0
    cost = 0.0
    day = start.date()
    while day < end.date():
        day_start = datetime(day.year, day.month, day.day, tzinfo=start.tzinfo)
        applicable = [
            row
            for row in rows
            if row[0] <= day_start and (row[1] is None or day_start < row[1])
        ]
        if applicable:
            cost += applicable[-1][2] / 100
        day += timedelta(days=1)
    return cost


register(TariffCompare())
