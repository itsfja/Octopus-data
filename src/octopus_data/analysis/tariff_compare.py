"""Tariff comparison: what your actual usage would cost on each tracked tariff.

Only tariffs with (near) complete rate coverage and standing charges are
ranked, and only tariffs you could actually switch to ("alternative" — synced
via ``--extra-tariff``) are recommended. Historical tariffs from your own
agreements are shown for reference but never recommended, and export (OUTGOING)
tariffs are excluded from import comparisons entirely.
"""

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

COVERAGE_THRESHOLD = 0.98


class TariffCompare(AnalysisModule):
    name = "tariff_compare"
    title = "Tariff comparison"
    description = (
        "Costs your actual consumption under every tracked import tariff with "
        "complete rate data, and ranks only the alternatives you could switch to."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        agreement = current_agreement(db)
        start, end = analysis_period(db, agreement, params)
        meter_params = (
            agreement["mpan"],
            agreement["serial_number"],
            agreement["direction"],
            start,
            end,
        )
        total_readings = db.query(
            "SELECT COUNT(*) FROM readings WHERE mpan = ? AND serial_number = ? "
            "AND direction = ? AND interval_start >= ? AND interval_start < ?",
            meter_params,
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
            meter_params,
        )
        if comparison.empty:
            raise AnalysisError(
                "No unit rates overlap your readings. Run 'octopus sync' first, "
                "and use --extra-tariff to track alternatives."
            )

        standing = comparison.apply(
            lambda row: _standing_info(
                db, row["product_code"], row["tariff_code"], start, end
            ),
            axis=1,
        )
        comparison["standing_cost_gbp"] = [value for value, _ in standing]
        comparison["has_standing"] = [found for _, found in standing]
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

        agreement_pairs = {
            (row[0], row[1])
            for row in db.query(
                "SELECT DISTINCT product_code, tariff_code FROM meter_agreements "
                "WHERE direction = 'import'"
            )
        }
        comparison["category"] = comparison.apply(
            lambda row: (
                "current"
                if (row["product_code"], row["tariff_code"]) == actual_key
                else (
                    "historical"
                    if (row["product_code"], row["tariff_code"]) in agreement_pairs
                    else "alternative"
                )
            ),
            axis=1,
        )
        comparison = comparison[
            ~comparison["tariff_code"].str.upper().str.contains("OUTGOING")
        ].copy()
        if comparison.empty:
            raise AnalysisError("No import tariffs with rates found.")

        comparison["ranked"] = (
            (comparison["coverage"] >= COVERAGE_THRESHOLD)
            & comparison["has_standing"]
            & (comparison["category"] != "historical")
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
        kwh = float(comparison.iloc[0]["kwh"])
        summary = (
            f"Over {days} days you used {kwh:,.0f} kWh. "
            f"Your current tariff ({actual_key[1]}) cost £{actual_total:,.2f}."
        )
        points: list[PointOfInterest] = []

        alternatives = comparison[
            (comparison["category"] == "alternative") & comparison["ranked"]
        ]
        if not alternatives.empty:
            cheapest = alternatives.iloc[0]
            cheapest_total = float(cheapest["total_cost_gbp"])
            saving = actual_total - cheapest_total
            if saving > 0:
                summary += (
                    f" Cheapest tracked alternative: {cheapest['tariff_code']} at "
                    f"£{cheapest_total:,.2f} (save £{saving:,.2f})."
                )
                points.append(
                    PointOfInterest(
                        title=f"Switching to {cheapest['tariff_code']} could save "
                        f"£{saving:,.2f} per {days} days",
                        detail=f"Based on your actual usage pattern; "
                        f"{float(cheapest['vs_actual_pct']):.1f}% vs current tariff. "
                        "Check the product is still available before switching.",
                        severity="good",
                    )
                )
            else:
                summary += (
                    f" Your current tariff beats the tracked alternatives "
                    f"(cheapest: {cheapest['tariff_code']} at £{cheapest_total:,.2f})."
                )
                points.append(
                    PointOfInterest(
                        title="Your current tariff is the cheapest tracked option",
                        detail="No tracked alternative with full rate data beats it "
                        "for your usage pattern.",
                        severity="good",
                    )
                )
        else:
            summary += (
                " No tracked alternatives with full rate coverage yet — add some "
                "with 'octopus sync --extra-tariff PRODUCT:TARIFF'."
            )
            points.append(
                PointOfInterest(
                    title="No switchable alternatives tracked yet",
                    detail="Find products with 'octopus products --search agile', "
                    "then track them with 'octopus sync --extra-tariff "
                    "PRODUCT:TARIFF' and re-run this analysis.",
                )
            )

        historical = comparison[
            (comparison["category"] == "historical")
            & (comparison["coverage"] >= COVERAGE_THRESHOLD)
            & comparison["has_standing"]
            & (comparison["total_cost_gbp"] < actual_total)
        ]
        for _, row in historical.head(2).iterrows():
            points.append(
                PointOfInterest(
                    title=f"For reference: {row['tariff_code']} would have been cheaper",
                    detail=f"£{float(row['total_cost_gbp']):,.2f} vs "
                    f"£{actual_total:,.2f}, but this is a historical tariff from "
                    "your own agreements — not available to switch to.",
                )
            )

        partial = comparison[
            (comparison["coverage"] < COVERAGE_THRESHOLD)
            | (~comparison["has_standing"])
        ]
        partial = partial[partial["category"] != "current"]
        if not partial.empty:
            codes = ", ".join(partial["tariff_code"].head(3))
            suffix = " …" if len(partial) > 3 else ""
            points.append(
                PointOfInterest(
                    title=f"{len(partial)} tariffs excluded from ranking "
                    "(incomplete rate data)",
                    detail=f"{codes}{suffix}. Their apparent costs are based on "
                    "partial data and would be misleading.",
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


def _standing_info(
    db: Database, product_code: str, tariff_code: str, start: datetime, end: datetime
) -> tuple[float, bool]:
    rows = db.query(
        "SELECT valid_from, valid_to, value_inc_vat FROM rates "
        "WHERE rate_type = 'standing' AND product_code = ? AND tariff_code = ? "
        "ORDER BY valid_from",
        (product_code, tariff_code),
    )
    if not rows:
        return 0.0, False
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
    return cost, True


register(TariffCompare())
