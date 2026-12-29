"""Battery analysis: actual Powerwall state of charge vs tariff price bands.

Uses Home Assistant history stored by ``octopus sync-ha`` — measured data, not
modelled estimates. History depth is limited by HA's recorder retention and by
when sync-ha first ran.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pandas as pd

from octopus_data.analysis.base import (
    AnalysisError,
    AnalysisModule,
    AnalysisResult,
    PointOfInterest,
)
from octopus_data.analysis.common import current_agreement
from octopus_data.analysis.registry import register
from octopus_data.storage.database import Database

DEFAULT_SOC_ENTITY = "sensor.powerwall_percentage_charged"
DEFAULT_DAYS = 30


def _slot_label(slot: int) -> str:
    return f"{slot // 2:02d}:{'00' if slot % 2 == 0 else '30'}"


class Battery(AnalysisModule):
    name = "battery"
    title = "Battery (Powerwall)"
    description = (
        "Measured Powerwall state of charge by day, half-hour slot and tariff "
        "price band, from Home Assistant history."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        days = int(params.get("days", DEFAULT_DAYS))
        soc_entity = str(params.get("soc_entity", DEFAULT_SOC_ENTITY))
        reserve = params.get("reserve_percent")
        reserve = float(reserve) if reserve is not None else None

        bounds = db.query(
            "SELECT MIN(last_updated), MAX(last_updated) FROM ha_states "
            "WHERE entity_id = ? AND numeric_state IS NOT NULL",
            (soc_entity,),
        )
        if not bounds or bounds[0][0] is None:
            raise AnalysisError(
                f"No HA history for {soc_entity}. Run 'octopus sync-ha' first."
            )
        first, last = bounds[0]
        end = last
        start = max(first, end - timedelta(days=days))

        df = db.query_df(
            "SELECT last_updated, numeric_state AS soe FROM ha_states "
            "WHERE entity_id = ? AND numeric_state IS NOT NULL "
            "AND last_updated >= ? AND last_updated <= ? ORDER BY last_updated",
            (soc_entity, start, end),
        )
        if df.empty:
            raise AnalysisError(f"No HA history for {soc_entity} in this period.")
        df["day"] = df["last_updated"].dt.date
        df["slot"] = (
            df["last_updated"].dt.hour * 2 + df["last_updated"].dt.minute // 30
        )

        daily = (
            df.groupby("day")
            .agg(
                min_soe=("soe", "min"),
                max_soe=("soe", "max"),
                avg_soe=("soe", "mean"),
                samples=("soe", "size"),
            )
            .reset_index()
        )
        profile = (
            df.groupby("slot")
            .agg(avg_soe=("soe", "mean"), min_soe=("soe", "min"))
            .reset_index()
        )

        tables = {"daily": daily, "profile": profile}
        bands = self._price_bands(db, soc_entity, start, end, reserve)
        if bands is not None:
            tables["bands"] = bands

        avg_soe = float(df["soe"].mean())
        summary = (
            f"Over {days} days ({start.date()} → {end.date()}), Powerwall SoC "
            f"averaged {avg_soe:.0f}% (min {float(df['soe'].min()):.0f}%, max "
            f"{float(df['soe'].max()):.0f}%) across {len(df):,} readings."
        )
        points: list[PointOfInterest] = []

        lowest = profile.loc[profile["avg_soe"].idxmin()]
        points.append(
            PointOfInterest(
                title=f"Lowest average SoC at {_slot_label(int(lowest['slot']))} "
                f"({float(lowest['avg_soe']):.0f}%)",
                detail="Typical daily depletion pattern from measured data; "
                "compare with your tariff's peak band times.",
            )
        )

        if bands is not None and not bands.empty:
            peak = bands.loc[bands["max_price_p"].idxmax()]
            cheap = bands.loc[bands["min_price_p"].idxmin()]
            summary += (
                f" In the highest price band ({float(peak['max_price_p']):.0f} "
                f"p/kWh) SoC averaged {float(peak['avg_soe']):.0f}%, vs "
                f"{float(cheap['avg_soe']):.0f}% in the cheapest band "
                f"({float(cheap['min_price_p']):.0f} p/kWh)."
            )
            points.append(
                PointOfInterest(
                    title=f"Peak-band SoC averages {float(peak['avg_soe']):.0f}% "
                    f"vs {float(cheap['avg_soe']):.0f}% off-peak",
                    detail="Measured state of charge while prices were at their "
                    "highest vs lowest. A falling SoC through the peak band shows "
                    "the battery covering the peak; running empty early shows "
                    "winter recharge limits.",
                    severity=(
                        "warning" if float(peak["avg_soe"]) < 20 else "info"
                    ),
                )
            )
            if reserve is not None and "pct_below_reserve" in bands.columns:
                below = float(peak["pct_below_reserve"])
                if below > 0:
                    points.append(
                        PointOfInterest(
                            title=f"Below {reserve:.0f}% reserve for {below:.0%} "
                            "of peak-band time",
                            detail="Measured share of highest-price-band readings "
                            "under your backup reserve.",
                            severity="warning",
                        )
                    )
                else:
                    points.append(
                        PointOfInterest(
                            title=f"Stayed above the {reserve:.0f}% reserve "
                            "through the peak band",
                            detail="No measured readings under your backup "
                            "reserve while prices were at their highest.",
                            severity="good",
                        )
                    )

        points.append(
            PointOfInterest(
                title="Measured history, not a model",
                detail=f"Readings span {first.date()} → {last.date()}. Depth is "
                "limited by HA recorder retention and by when 'octopus sync-ha' "
                "first ran; keep it running to build history.",
            )
        )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables=tables,
            points_of_interest=points,
        )

    def _price_bands(
        self,
        db: Database,
        soc_entity: str,
        start,
        end,
        reserve: float | None,
    ) -> pd.DataFrame | None:
        try:
            agreement = current_agreement(db)
        except AnalysisError:
            return None
        priced = db.query_df(
            """
            SELECT h.last_updated, h.numeric_state AS soe,
                   rt.value_inc_vat AS price_p
            FROM ha_states h
            LEFT JOIN rates rt
              ON rt.rate_type = 'unit'
             AND rt.product_code = ?
             AND rt.tariff_code = ?
             AND h.last_updated >= rt.valid_from
             AND (rt.valid_to IS NULL OR h.last_updated < rt.valid_to)
            WHERE h.entity_id = ? AND h.numeric_state IS NOT NULL
              AND h.last_updated >= ? AND h.last_updated <= ?
            """,
            (
                agreement["product_code"],
                agreement["tariff_code"],
                soc_entity,
                start,
                end,
            ),
        ).dropna(subset=["price_p"])
        if priced.empty:
            return None
        if priced["price_p"].nunique() >= 2:
            priced["band"] = pd.cut(
                priced["price_p"], bins=5, labels=False, include_lowest=True
            )
        else:
            priced["band"] = 0
        bands = (
            priced.groupby("band")
            .agg(
                avg_soe=("soe", "mean"),
                min_soe=("soe", "min"),
                min_price_p=("price_p", "min"),
                max_price_p=("price_p", "max"),
                samples=("soe", "size"),
            )
            .reset_index()
        )
        if reserve is not None:
            below = (
                priced.assign(below=priced["soe"] < reserve)
                .groupby("band")["below"]
                .mean()
            )
            bands["pct_below_reserve"] = bands["band"].map(below)
        return bands


register(Battery())
