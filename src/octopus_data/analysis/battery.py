"""Battery analysis: actual Powerwall state of charge vs tariff price bands.

SoC comes from Home Assistant history (``soc_source="ha"``, default) or from a
Tesla history download imported with ``octopus import-tesla``
(``soc_source="tesla"``). Daily energy totals, round-trip efficiency and
outages come from the imported Tesla energy/outage tables when present.
History depth is limited by HA's recorder retention, the Tesla download range,
and when collection first ran.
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
        "price band, plus imported energy totals and round-trip efficiency."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        days = int(params.get("days", DEFAULT_DAYS))
        source = str(params.get("soc_source", "ha"))
        if source not in ("ha", "tesla"):
            raise AnalysisError("soc_source must be 'ha' or 'tesla'.")
        soc_entity = str(params.get("soc_entity", DEFAULT_SOC_ENTITY))
        reserve = params.get("reserve_percent")
        reserve = float(reserve) if reserve is not None else None

        df, first, last, start, end = self._soc_frame(
            db, source, soc_entity, days
        )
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
        bands = self._price_bands(db, source, soc_entity, start, end, reserve)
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

        energy_daily = self._energy_daily(db, start, end)
        if energy_daily is not None:
            tables["energy_daily"] = energy_daily
            charge = float(energy_daily["charge_kwh"].sum())
            discharge = float(energy_daily["discharge_kwh"].sum())
            if charge > 0:
                efficiency = discharge / charge
                summary += (
                    f" Battery charged {charge:,.1f} kWh and discharged "
                    f"{discharge:,.1f} kWh (round-trip efficiency "
                    f"{efficiency:.0%})."
                )
                points.append(
                    PointOfInterest(
                        title=f"Round-trip efficiency {efficiency:.0%}",
                        detail=f"Charged {charge:,.1f} kWh vs discharged "
                        f"{discharge:,.1f} kWh from measured interval energy.",
                    )
                )

        outages = self._outages(db, start, end)
        if outages is not None:
            tables["outages"] = outages
            total_minutes = float(outages["duration_minutes"].sum())
            points.append(
                PointOfInterest(
                    title=f"{len(outages)} grid outages in period",
                    detail=f"Total {total_minutes:.0f} minutes off-grid; longest "
                    f"{float(outages['duration_minutes'].max()):.0f} minutes.",
                )
            )

        points.append(
            PointOfInterest(
                title="Measured history, not a model",
                detail=(
                    f"Readings span {first.date()} → {last.date()}. "
                    + (
                        "Depth is limited by HA recorder retention and by when "
                        "'octopus sync-ha' first ran; keep it running to build "
                        "history."
                        if source == "ha"
                        else "Imported from a Tesla download; re-run "
                        "'octopus import-tesla' with a newer download to extend it."
                    )
                ),
            )
        )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables=tables,
            points_of_interest=points,
        )

    def _soc_frame(
        self, db: Database, source: str, soc_entity: str, days: int
    ) -> tuple[pd.DataFrame, object, object, object, object]:
        if source == "tesla":
            bounds = db.query(
                "SELECT MIN(ts), MAX(ts) FROM tesla_battery_level "
                "WHERE soe IS NOT NULL"
            )
            id_column = ""
            params: tuple = ()
        else:
            bounds = db.query(
                "SELECT MIN(last_updated), MAX(last_updated) FROM ha_states "
                "WHERE entity_id = ? AND numeric_state IS NOT NULL",
                (soc_entity,),
            )
            id_column = "entity_id = ? AND "
            params = (soc_entity,)
        if not bounds or bounds[0][0] is None:
            raise AnalysisError(
                f"No {'Tesla import' if source == 'tesla' else 'HA history'} "
                f"available. Run 'octopus import-tesla' or 'octopus sync-ha' "
                "first."
            )
        first, last = bounds[0]
        end = last
        start = max(first, end - timedelta(days=days))
        if source == "tesla":
            df = db.query_df(
                "SELECT ts AS last_updated, soe FROM tesla_battery_level "
                "WHERE soe IS NOT NULL AND ts >= ? AND ts <= ? "
                "ORDER BY ts",
                (start, end),
            )
        else:
            df = db.query_df(
                "SELECT last_updated, numeric_state AS soe FROM ha_states "
                f"WHERE {id_column}numeric_state IS NOT NULL "
                "AND last_updated >= ? AND last_updated <= ? "
                "ORDER BY last_updated",
                params + (start, end),
            )
        if df.empty:
            raise AnalysisError("No battery readings in this period.")
        return df, first, last, start, end

    def _price_bands(
        self,
        db: Database,
        source: str,
        soc_entity: str,
        start,
        end,
        reserve: float | None,
    ) -> pd.DataFrame | None:
        try:
            agreement = current_agreement(db)
        except AnalysisError:
            return None
        if source == "tesla":
            sql = """
                SELECT h.ts AS last_updated, h.soe AS soe,
                       rt.value_inc_vat AS price_p
                FROM tesla_battery_level h
                LEFT JOIN rates rt
                  ON rt.rate_type = 'unit'
                 AND rt.product_code = ?
                 AND rt.tariff_code = ?
                 AND h.ts >= rt.valid_from
                 AND (rt.valid_to IS NULL OR h.ts < rt.valid_to)
                WHERE h.soe IS NOT NULL AND h.ts >= ? AND h.ts <= ?
            """
            params = (
                agreement["product_code"],
                agreement["tariff_code"],
                start,
                end,
            )
        else:
            sql = """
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
            """
            params = (
                agreement["product_code"],
                agreement["tariff_code"],
                soc_entity,
                start,
                end,
            )
        priced = db.query_df(sql, params).dropna(subset=["price_p"])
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

    def _energy_daily(self, db: Database, start, end) -> pd.DataFrame | None:
        count = db.query(
            "SELECT COUNT(*) FROM tesla_energy WHERE ts >= ? AND ts <= ?",
            (start, end),
        )[0][0]
        if not count:
            return None
        return db.query_df(
            """
            SELECT CAST(ts AS DATE) AS day,
                   SUM(COALESCE(battery_energy_imported_from_grid, 0)
                     + COALESCE(battery_energy_imported_from_solar, 0)
                     + COALESCE(battery_energy_imported_from_generator, 0))
                     / 1000 AS charge_kwh,
                   SUM(COALESCE(battery_energy_exported, 0)) / 1000 AS discharge_kwh,
                   SUM(COALESCE(solar_energy_exported, 0)) / 1000 AS solar_kwh,
                   SUM(COALESCE(grid_energy_imported, 0)) / 1000 AS grid_import_kwh,
                   SUM(COALESCE(consumer_energy_imported_from_grid, 0)
                     + COALESCE(consumer_energy_imported_from_solar, 0)
                     + COALESCE(consumer_energy_imported_from_battery, 0)
                     + COALESCE(consumer_energy_imported_from_generator, 0))
                     / 1000 AS home_kwh
            FROM tesla_energy
            WHERE ts >= ? AND ts <= ?
            GROUP BY day ORDER BY day
            """,
            (start, end),
        )

    def _outages(self, db: Database, start, end) -> pd.DataFrame | None:
        outages = db.query_df(
            "SELECT start_ts, end_ts, duration_minutes FROM tesla_outages "
            "WHERE start_ts >= ? AND start_ts <= ? ORDER BY start_ts",
            (start, end),
        )
        return None if outages.empty else outages


register(Battery())
