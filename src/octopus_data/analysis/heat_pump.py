"""Heat-pump energy, COP and tariff analysis from myVAILLANT HA history."""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from octopus_data.analysis.base import (
    AnalysisError,
    AnalysisModule,
    AnalysisResult,
    PointOfInterest,
)
from octopus_data.analysis.common import current_agreement
from octopus_data.analysis.registry import register
from octopus_data.sources.vaillant import (
    VAILLANT_CORE_ROLES,
    VAILLANT_ENERGY_ROLES,
    VaillantEntityError,
    match_vaillant_entities,
)
from octopus_data.storage.database import Database

LONDON = ZoneInfo("Europe/London")
DEFAULT_DAYS = 30
DEFAULT_MAX_PRICING_GAP_MINUTES = 90
ELECTRICITY_ROLES = ("heating_electricity", "dhw_electricity")
OUTPUT_ROLES = ("heating_output", "dhw_output")
COLUMN_NAMES = {
    "heating_electricity": "heating_electricity_kwh",
    "dhw_electricity": "dhw_electricity_kwh",
    "heating_output": "heating_output_kwh",
    "dhw_output": "dhw_output_kwh",
    "heating_environment": "heating_environment_kwh",
    "dhw_environment": "dhw_environment_kwh",
}
DELTA_COLUMNS = ["ts", "price_ts", "role", "kwh", "gap_minutes", "is_reset"]


class HeatPump(AnalysisModule):
    name = "heat_pump"
    title = "Heat pump (myVAILLANT)"
    description = (
        "Measured aroTHERM electricity, heat output, COP and tariff-band costs "
        "from myPyllant hourly statistics, with daily-state fallback."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        days = int(params.get("days", DEFAULT_DAYS))
        if days <= 0:
            raise AnalysisError("days must be greater than zero.")
        max_gap = float(
            params.get("max_pricing_gap_minutes", DEFAULT_MAX_PRICING_GAP_MINUTES)
        )
        if max_gap <= 0:
            raise AnalysisError("max_pricing_gap_minutes must be greater than zero.")
        prefix = str(params.get("prefix") or "") or None
        source = str(params.get("source", "auto")).lower()
        if source not in ("auto", "statistics", "states"):
            raise AnalysisError("source must be auto, statistics or states.")
        entities = self._entities(db, prefix)
        use_statistics = self._use_statistics(db, source)
        start, end = self._bounds(db, entities, days, use_statistics)

        frames = []
        coverage = []
        for role in VAILLANT_ENERGY_ROLES:
            if use_statistics:
                frame, info = self._role_statistic_deltas(
                    db, role, start, end, max_gap
                )
            else:
                if role not in entities:
                    continue
                frame, info = self._role_deltas(
                    db, role, entities[role], start, end, max_gap
                )
            if use_statistics and not info["statistic_id"]:
                continue
            if not frame.empty:
                frames.append(frame)
            coverage.append(info)
        self._validate_coverage(coverage, start, days, use_statistics)
        if not frames:
            raise AnalysisError(
                "No myVAILLANT energy intervals could be calculated from "
                + ("hourly statistics." if use_statistics else "counter history.")
            )
        energy = pd.concat(frames, ignore_index=True)
        energy, rate_error = self._attach_prices(db, energy, start, end, max_gap)
        energy["day"] = energy["ts"].dt.tz_convert(LONDON).dt.date
        local = energy["ts"].dt.tz_convert(LONDON)
        energy["slot"] = local.dt.hour * 2 + local.dt.minute // 30
        energy["is_electricity"] = energy["role"].isin(ELECTRICITY_ROLES)
        energy["priced_electricity_kwh"] = energy["kwh"].where(
            energy["is_electricity"] & energy["price_p"].notna(), 0.0
        )

        for info in coverage:
            role_frame = energy[energy["role"] == info["role"]]
            priced = float(role_frame["priced_electricity_kwh"].sum())
            info["priced_kwh"] = priced
            total = float(role_frame["kwh"].sum())
            info["price_coverage_pct"] = (
                priced / total * 100
                if total and info["role"] in ELECTRICITY_ROLES
                else None
            )

        totals = {
            role: float(energy.loc[energy["role"] == role, "kwh"].sum())
            for role in VAILLANT_ENERGY_ROLES
        }
        electricity = totals["heating_electricity"] + totals["dhw_electricity"]
        output = totals["heating_output"] + totals["dhw_output"]
        no_movement = electricity <= 0 and output <= 0

        daily = _daily_table(energy)
        bands = _price_band_table(energy)
        profile = _profile_table(energy)
        if no_movement:
            daily = daily.iloc[0:0].copy()
            bands = bands.iloc[0:0].copy()
            profile = profile.iloc[0:0].copy()
        tables = {
            "daily": daily,
            "price_bands": bands,
            "profile": profile,
            "coverage": pd.DataFrame(coverage),
        }
        if not no_movement:
            for role, key in (
                ("outdoor_temperature", "cop_outdoor"),
                ("flow_temperature", "cop_flow"),
            ):
                if role not in entities:
                    continue
                temperatures = self._temperature_frame(
                    db, entities[role], start, end
                )
                table = _cop_temperature_table(energy, temperatures)
                if not table.empty:
                    tables[key] = table

        cop = output / electricity if electricity else None
        period_days = max((end - start).total_seconds() / 86400, 1 / 48)
        if no_movement:
            summary = (
                f"Over {period_days:.1f} days ({start.date()} → {end.date()}), "
                "no energy-counter movement was measured in the available "
                "history; this does not prove zero consumption."
            )
        else:
            summary = (
                f"Over {period_days:.1f} days ({start.date()} → {end.date()}), "
                f"the heat pump used {electricity:,.1f} kWh electricity "
                f"({totals['heating_electricity']:,.1f} heating + "
                f"{totals['dhw_electricity']:,.1f} hot water) and delivered "
                f"{output:,.1f} kWh heat."
            )
        if cop is not None:
            summary += f" Measured combined COP: {cop:.2f}."
        heating_cop = _ratio(totals["heating_output"], totals["heating_electricity"])
        dhw_cop = _ratio(totals["dhw_output"], totals["dhw_electricity"])
        if heating_cop is not None:
            summary += f" Heating COP: {heating_cop:.2f}."
        if dhw_cop is not None:
            summary += f" Hot-water COP: {dhw_cop:.2f}."

        priced_electricity = float(energy["priced_electricity_kwh"].sum())
        price_coverage = priced_electricity / electricity * 100 if electricity else 0.0
        total_cost = energy["cost_gbp"].sum(min_count=1)
        if pd.notna(total_cost) and not no_movement:
            summary += (
                f" Estimated unit-energy cost: £{float(total_cost):,.2f} "
                f"(standing charges excluded; {price_coverage:.0f}% of "
                "electricity price-matched)."
            )

        if use_statistics:
            points = [
                PointOfInterest(
                    title="COP calculated from hourly energy statistics",
                    detail=(
                        "Heat output divided by electricity input over the same "
                        "period; this is not the nameplate COP or an average of "
                        "the reported efficiency sensor."
                    ),
                ),
                PointOfInterest(
                    title="Hourly statistics and price-allocation limits",
                    detail=(
                        "Costs use myPyllant external hourly statistics at "
                        f"hour-ending timestamps; this is approximate when rates "
                        f"change within an hour. Gaps over {max_gap:.0f} minutes "
                        "are excluded from price matching, not from energy totals."
                    ),
                    severity="warning",
                ),
            ]
        else:
            fallback_reason = (
                "Manual state source selected."
                if source == "states"
                else "No complete myPyllant hourly statistics were found."
            )
            points = [
                PointOfInterest(
                    title="COP calculated from measured energy counters",
                    detail=(
                        "Heat output divided by electricity input over the same "
                        "period; this is not the nameplate COP or an average of "
                        "the reported efficiency sensor."
                    ),
                ),
                PointOfInterest(
                    title="Using sparse daily counter history",
                    detail=(
                        fallback_reason
                        + " These entity states are daily totals that reset at "
                        "midnight, so daily and tariff-band allocation can be "
                        "misleading. Run sync-ha with the vaillant group to "
                        "import the separate '(hourly)' statistics."
                    ),
                    severity="warning",
                ),
            ]
        if no_movement:
            points.append(
                PointOfInterest(
                    title="No usable energy movement",
                    detail=(
                        "The available counters are flat. The heat pump may have "
                        "been off, but sparse or stale myVAILLANT cloud data can "
                        "look identical; check each energy sensor's last_updated "
                        "time in Home Assistant before drawing conclusions."
                    ),
                    severity="warning",
                )
            )
        inferred_units = int(sum(info["inferred_units"] for info in coverage))
        if inferred_units:
            points.append(
                PointOfInterest(
                    title=f"Recovered units for {inferred_units} history rows",
                    detail=(
                        "Home Assistant omitted unit metadata from these rows; "
                        "the entity's other readings supplied it. An explicit "
                        "sync-ha --from backfill adds full-metadata rows without "
                        "deleting existing local history."
                    ),
                    severity="warning",
                )
            )
        if rate_error:
            points.append(
                PointOfInterest(
                    title="Tariff costs unavailable",
                    detail=rate_error,
                    severity="warning",
                )
            )
        elif electricity and price_coverage < 95:
            points.append(
                PointOfInterest(
                    title=f"Only {price_coverage:.0f}% of electricity has tariff prices",
                    detail=(
                        "Long gaps and missing rate intervals are excluded from "
                        "cost estimates; review the coverage table before "
                        "comparing tariffs."
                    ),
                    severity="warning",
                )
            )
        if not bands.empty:
            peak = bands.loc[bands["max_price_p"].idxmax()]
            share = float(peak["energy_share_pct"])
            points.append(
                PointOfInterest(
                    title=f"{share:.0f}% of priced electricity in the highest band",
                    detail=(
                        f"Highest band {peak['price_band']}. This shows "
                        "existing alignment, not automatically recoverable savings; "
                        "comfort, hot water and battery constraints still apply."
                    ),
                    severity="warning" if share > 20 else "info",
                )
            )
        resets = int(sum(info["resets"] for info in coverage))
        long_gaps = int(sum(info["long_gaps"] for info in coverage))
        if use_statistics:
            negative = int(sum(info["negative_deltas"] for info in coverage))
            missing = int(sum(info["missing_baselines"] for info in coverage))
            if negative or missing or long_gaps:
                points.append(
                    PointOfInterest(
                        title=(
                            f"Statistics audit: {negative} negative deltas, "
                            f"{missing} missing baselines, {long_gaps} long gaps"
                        ),
                        detail=(
                            "Negative cumulative-sum movements and rows without "
                            "a baseline are excluded rather than counted as "
                            "energy. Long gaps remain in energy totals but are "
                            "excluded from price matching."
                        ),
                        severity="warning",
                    )
                )
        elif resets or long_gaps:
            points.append(
                PointOfInterest(
                    title=(
                        f"Counter audit: {resets} reset{'s' if resets != 1 else ''}, "
                        f"{long_gaps} long gap{'s' if long_gaps != 1 else ''}"
                    ),
                    detail=(
                        "Negative counter movements are treated as resets and "
                        "the new counter value is counted. Long gaps remain in "
                        "energy totals but are excluded from price matching."
                    ),
                    severity="warning",
                )
            )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables=tables,
            points_of_interest=points,
        )

    def _entities(self, db: Database, prefix: str | None) -> dict[str, str]:
        rows = db.query(
            "SELECT entity_id FROM ha_states "
            "UNION SELECT entity_id FROM vaillant_statistics "
            "WHERE entity_id IS NOT NULL"
        )
        try:
            entities = match_vaillant_entities(
                [row[0] for row in rows], prefix
            )
        except VaillantEntityError as exc:
            raise AnalysisError(str(exc)) from exc
        missing = [role for role in VAILLANT_CORE_ROLES if role not in entities]
        if missing:
            raise AnalysisError(
                "No complete myVAILLANT heating energy history "
                f"(missing: {', '.join(missing)}). Run 'octopus sync-ha "
                "--entities vaillant' first, or add a prefix such as "
                "--set prefix=number38."
            )
        return entities

    def _validate_coverage(
        self,
        coverage: list[dict[str, Any]],
        start: datetime,
        days: int,
        use_statistics: bool,
    ) -> None:
        problems = []
        for info in coverage:
            if info["role"] in VAILLANT_CORE_ROLES and (
                info["usable_samples"] < 2
                or (use_statistics and info["intervals"] < 1)
            ):
                problems.append(
                    f"{info['role']}: {info['usable_samples']} of "
                    f"{info['samples']} readings are usable across "
                    f"{info['intervals']} intervals; "
                    f"{info['unknown_units']} have no recognised unit"
                )
        if not problems:
            return
        details = "; ".join(problems)
        if use_statistics:
            raise AnalysisError(
                f"Not enough usable myPyllant hourly statistics ({details}). "
                "Run 'octopus sync-ha --entities vaillant --from "
                f"{start.date()} --days {days}' and check Developer Tools → "
                "Statistics for matching '(hourly)' entries."
            )
        raise AnalysisError(
            f"Not enough usable myVAILLANT counter history ({details}). "
            "Re-run 'octopus sync-ha --entities vaillant --from "
            f"{start.date()} --days {days}' to refresh reduced history "
            "rows, and check that the myPyllant energy sensors are "
            "updating in Home Assistant."
        )

    def _use_statistics(self, db: Database, source: str) -> bool:
        placeholders = ",".join("?" for _ in VAILLANT_CORE_ROLES)
        rows = db.query(
            f"SELECT DISTINCT role FROM vaillant_statistics "
            f"WHERE role IN ({placeholders})",
            VAILLANT_CORE_ROLES,
        )
        available = {row[0] for row in rows} == set(VAILLANT_CORE_ROLES)
        if source == "statistics" and not available:
            raise AnalysisError(
                "No complete myPyllant hourly statistics found. Run "
                "'octopus sync-ha --entities vaillant --days 30' first."
            )
        return source == "statistics" or (source == "auto" and available)

    def _bounds(
        self,
        db: Database,
        entities: dict[str, str],
        days: int,
        use_statistics: bool,
    ) -> tuple[datetime, datetime]:
        if use_statistics:
            placeholders = ",".join("?" for _ in VAILLANT_CORE_ROLES)
            rows = db.query(
                f"SELECT MIN(ts), MAX(ts) FROM vaillant_statistics "
                f"WHERE role IN ({placeholders})",
                VAILLANT_CORE_ROLES,
            )
            if rows and rows[0][0] is not None and rows[0][1] is not None:
                first, last = rows[0]
                end = last + timedelta(hours=1)
                earliest = first + timedelta(hours=1)
                if earliest >= end:
                    raise AnalysisError(
                        "At least two myPyllant hourly rows are required."
                    )
                return max(earliest, end - timedelta(days=days)), end
            raise AnalysisError("No myPyllant hourly statistics found.")

        ids = [entities[role] for role in VAILLANT_CORE_ROLES]
        placeholders = ",".join("?" for _ in ids)
        rows = db.query(
            f"SELECT MIN(last_updated), MAX(last_updated) FROM ha_states "
            f"WHERE entity_id IN ({placeholders}) AND numeric_state IS NOT NULL",
            tuple(ids),
        )
        if not rows or rows[0][0] is None or rows[0][1] is None:
            raise AnalysisError("No myVAILLANT history found. Run sync-ha first.")
        first, last = rows[0]
        return max(first, last - timedelta(days=days)), last

    def _role_deltas(
        self,
        db: Database,
        role: str,
        entity_id: str,
        start: datetime,
        end: datetime,
        max_gap: float,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        frame = db.query_df(
            """
            SELECT last_updated, numeric_state, unit
            FROM ha_states
            WHERE entity_id = ? AND last_updated >= ? AND last_updated <= ?
              AND numeric_state IS NOT NULL
            ORDER BY last_updated
            """,
            (entity_id, start, end),
        )
        unit_rows = db.query(
            "SELECT DISTINCT unit FROM ha_states "
            "WHERE entity_id = ? AND unit IS NOT NULL",
            (entity_id,),
        )
        known_units = {
            normalized
            for row in unit_rows
            if (normalized := _normalized_energy_unit(row[0])) is not None
        }
        default_unit = known_units.pop() if len(known_units) == 1 else None
        original_units = frame["unit"].map(_normalized_energy_unit)
        resolved_units = original_units.ffill().bfill()
        if default_unit is not None:
            resolved_units = resolved_units.fillna(default_unit)
        inferred_units = int(
            (original_units.isna() & resolved_units.notna()).sum()
        )
        frame["resolved_unit"] = resolved_units

        rows = []
        previous: tuple[datetime, float] | None = None
        resets = 0
        unknown_units = 0
        usable_samples = 0
        for row in frame.itertuples(index=False):
            factor = _energy_factor(row.resolved_unit)
            if factor is None:
                unknown_units += 1
                previous = None
                continue
            timestamp = row.last_updated.to_pydatetime()
            value = float(row.numeric_state) * factor
            if value < 0:
                previous = None
                continue
            usable_samples += 1
            if previous is not None:
                previous_ts, previous_value = previous
                gap = (timestamp - previous_ts).total_seconds() / 60
                if gap > 0:
                    delta = value - previous_value
                    is_reset = delta < 0
                    kwh = value if is_reset else delta
                    resets += int(is_reset)
                    rows.append(
                        {
                            "ts": timestamp,
                            "price_ts": timestamp,
                            "role": role,
                            "kwh": kwh,
                            "gap_minutes": gap,
                            "is_reset": is_reset,
                        }
                    )
            previous = (timestamp, value)
        result = pd.DataFrame(rows, columns=DELTA_COLUMNS)
        info = {
            "role": role,
            "entity_id": entity_id,
            "first_reading": frame["last_updated"].min() if not frame.empty else None,
            "last_reading": frame["last_updated"].max() if not frame.empty else None,
            "samples": len(frame),
            "usable_samples": usable_samples,
            "intervals": len(result),
            "energy_kwh": float(result["kwh"].sum()) if not result.empty else 0.0,
            "resets": resets,
            "long_gaps": int((result["gap_minutes"] > max_gap).sum())
            if not result.empty
            else 0,
            "inferred_units": inferred_units,
            "unknown_units": unknown_units,
            "negative_deltas": 0,
            "missing_baselines": 0,
            "statistic_id": "",
            "source": "states",
        }
        return result, info

    def _role_statistic_deltas(
        self,
        db: Database,
        role: str,
        start: datetime,
        end: datetime,
        max_gap: float,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        metadata = db.query(
            "SELECT DISTINCT statistic_id FROM vaillant_statistics WHERE role = ?",
            (role,),
        )
        if len(metadata) > 1:
            ids = ", ".join(row[0] for row in metadata)
            raise AnalysisError(
                f"Multiple hourly statistics are stored for {role}: {ids}. "
                "Remove the stale statistic and sync again."
            )
        statistic_id = metadata[0][0] if metadata else ""
        entity_rows = db.query(
            "SELECT entity_id FROM vaillant_statistics "
            "WHERE role = ? AND entity_id IS NOT NULL "
            "ORDER BY ts DESC LIMIT 1",
            (role,),
        )
        entity_id = entity_rows[0][0] if entity_rows else ""
        frame = db.query_df(
            """
            SELECT ts, sum_kwh, state_kwh, last_reset
            FROM vaillant_statistics
            WHERE role = ? AND ts >= ? AND ts < ?
            ORDER BY ts
            """,
            (role, start - timedelta(days=7), end),
        )
        emitted = frame[frame["ts"] >= start] if not frame.empty else frame
        rows = []
        previous: tuple[datetime, float] | None = None
        negative_deltas = 0
        missing_baselines = 0
        usable_samples = 0
        for row in frame.itertuples(index=False):
            timestamp = row.ts.to_pydatetime()
            if pd.isna(row.sum_kwh):
                previous = None
                continue
            sum_kwh = float(row.sum_kwh)
            state_kwh = (
                None if pd.isna(row.state_kwh) else float(row.state_kwh)
            )
            last_reset = (
                None
                if pd.isna(row.last_reset)
                else row.last_reset.to_pydatetime()
            )
            in_window = timestamp >= start
            if in_window:
                usable_samples += 1
            if previous is None:
                if in_window:
                    if (
                        last_reset == timestamp
                        and state_kwh is not None
                        and state_kwh >= 0
                    ):
                        rows.append(
                            {
                                "ts": timestamp,
                                "price_ts": timestamp + timedelta(hours=1),
                                "role": role,
                                "kwh": state_kwh,
                                "gap_minutes": 60.0,
                                "is_reset": False,
                            }
                        )
                    else:
                        missing_baselines += 1
            elif in_window:
                previous_ts, previous_sum = previous
                gap = (timestamp - previous_ts).total_seconds() / 60
                delta = sum_kwh - previous_sum
                if gap > 0 and delta >= 0:
                    rows.append(
                        {
                            "ts": timestamp,
                            "price_ts": timestamp + timedelta(hours=1),
                            "role": role,
                            "kwh": delta,
                            "gap_minutes": gap,
                            "is_reset": False,
                        }
                    )
                elif delta < 0:
                    negative_deltas += 1
            previous = (timestamp, sum_kwh)

        result = pd.DataFrame(rows, columns=DELTA_COLUMNS)
        info = {
            "role": role,
            "entity_id": entity_id,
            "first_reading": emitted["ts"].min() if not emitted.empty else None,
            "last_reading": emitted["ts"].max() if not emitted.empty else None,
            "samples": len(emitted),
            "usable_samples": usable_samples,
            "intervals": len(result),
            "energy_kwh": float(result["kwh"].sum()) if not result.empty else 0.0,
            "resets": 0,
            "long_gaps": int((result["gap_minutes"] > max_gap).sum())
            if not result.empty
            else 0,
            "inferred_units": 0,
            "unknown_units": 0,
            "negative_deltas": negative_deltas,
            "missing_baselines": missing_baselines,
            "statistic_id": statistic_id,
            "source": "statistics",
        }
        return result, info

    def _attach_prices(
        self,
        db: Database,
        energy: pd.DataFrame,
        start: datetime,
        end: datetime,
        max_gap: float,
    ) -> tuple[pd.DataFrame, str | None]:
        energy = energy.copy()
        energy["price_p"] = float("nan")
        energy["cost_gbp"] = float("nan")
        try:
            agreement = current_agreement(db)
        except AnalysisError as exc:
            return energy, str(exc)
        rows = db.query(
            """
            SELECT valid_from, valid_to, value_inc_vat
            FROM rates
            WHERE rate_type = 'unit' AND product_code = ? AND tariff_code = ?
              AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)
            ORDER BY valid_from
            """,
            (
                agreement["product_code"],
                agreement["tariff_code"],
                end,
                start,
            ),
        )
        if not rows:
            return energy, "No unit rates overlap the heat-pump history. Run 'octopus sync' first."
        starts = [row[0] for row in rows]
        for index, row in energy.iterrows():
            if row["role"] not in ELECTRICITY_ROLES or row["gap_minutes"] > max_gap:
                continue
            timestamp = row["price_ts"].to_pydatetime()
            rate_index = bisect_right(starts, timestamp) - 1
            if rate_index < 0:
                continue
            valid_from, valid_to, value = rows[rate_index]
            if valid_to is not None and timestamp >= valid_to:
                continue
            if value is None:
                continue
            energy.at[index, "price_p"] = float(value)
            energy.at[index, "cost_gbp"] = float(row["kwh"]) * float(value) / 100
        return energy, None

    def _temperature_frame(
        self, db: Database, entity_id: str, start: datetime, end: datetime
    ) -> pd.DataFrame:
        frame = db.query_df(
            """
            SELECT last_updated AS ts, numeric_state, unit
            FROM ha_states
            WHERE entity_id = ? AND last_updated >= ? AND last_updated <= ?
              AND numeric_state IS NOT NULL
            ORDER BY last_updated
            """,
            (entity_id, start - timedelta(days=7), end),
        )
        if frame.empty:
            return pd.DataFrame(columns=["ts", "temperature_c"])
        frame["temperature_c"] = frame.apply(
            lambda row: _temperature_c(row.numeric_state, row.unit), axis=1
        )
        return frame[["ts", "temperature_c"]].dropna()


def _normalized_energy_unit(unit: object) -> str | None:
    normalized = str(unit or "").strip().lower()
    return normalized if normalized in ("wh", "kwh", "mwh") else None


def _energy_factor(unit: object) -> float | None:
    normalized = _normalized_energy_unit(unit)
    return {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}.get(normalized)


def _temperature_c(value: object, unit: object) -> float | None:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    normalized = str(unit or "").strip().lower().replace("°", "")
    if normalized in ("c", "celcius", "celsius"):
        return numeric
    if normalized in ("f", "fahrenheit"):
        return (numeric - 32) * 5 / 9
    return None


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _daily_table(energy: pd.DataFrame) -> pd.DataFrame:
    daily = _pivot_energy(energy, "day")
    grouped = energy.groupby("day")
    daily = daily.merge(
        grouped["cost_gbp"].sum(min_count=1).rename("total_cost_gbp"),
        on="day",
        how="left",
    )
    daily = daily.merge(
        grouped["priced_electricity_kwh"].sum().rename("priced_electricity_kwh"),
        on="day",
        how="left",
    )
    daily = daily.merge(
        grouped["is_reset"].sum().rename("resets"), on="day", how="left"
    )
    return _drop_all_na_columns(_add_derived_columns(daily, "day"))


def _profile_table(energy: pd.DataFrame) -> pd.DataFrame:
    profile = _pivot_energy(energy, "slot")
    grouped = energy.groupby("slot")
    profile = profile.merge(
        grouped["cost_gbp"].sum(min_count=1).rename("total_cost_gbp"),
        on="slot",
        how="left",
    )
    profile = profile.merge(
        grouped["priced_electricity_kwh"].sum().rename("priced_electricity_kwh"),
        on="slot",
        how="left",
    )
    return _drop_all_na_columns(_add_derived_columns(profile, "slot"))


def _pivot_energy(energy: pd.DataFrame, index: str) -> pd.DataFrame:
    pivot = energy.pivot_table(
        index=index, columns="role", values="kwh", aggfunc="sum"
    ).rename(columns=COLUMN_NAMES)
    result = pivot.reset_index()
    for column in COLUMN_NAMES.values():
        if column not in result:
            result[column] = 0.0
    return result


def _add_derived_columns(frame: pd.DataFrame, index: str) -> pd.DataFrame:
    frame = frame.copy()
    frame["total_electricity_kwh"] = (
        frame["heating_electricity_kwh"] + frame["dhw_electricity_kwh"]
    )
    frame["total_output_kwh"] = (
        frame["heating_output_kwh"] + frame["dhw_output_kwh"]
    )
    frame["heating_cop"] = frame["heating_output_kwh"] / frame[
        "heating_electricity_kwh"
    ].replace(0, float("nan"))
    frame["dhw_cop"] = frame["dhw_output_kwh"] / frame[
        "dhw_electricity_kwh"
    ].replace(0, float("nan"))
    frame["combined_cop"] = frame["total_output_kwh"] / frame[
        "total_electricity_kwh"
    ].replace(0, float("nan"))
    if "priced_electricity_kwh" in frame:
        frame["price_coverage_pct"] = (
            frame["priced_electricity_kwh"]
            / frame["total_electricity_kwh"].replace(0, float("nan"))
            * 100
        )
    return frame.sort_values(index).reset_index(drop=True)


def _drop_all_na_columns(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    return frame.dropna(axis=1, how="all")


def _price_band_table(energy: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "price_band",
        "min_price_p",
        "max_price_p",
        "electricity_kwh",
        "cost_gbp",
        "energy_share_pct",
        "samples",
    ]
    priced = energy[
        energy["is_electricity"] & energy["price_p"].notna()
    ].copy()
    if priced.empty:
        return pd.DataFrame(columns=columns)
    if priced["price_p"].nunique() <= 12:
        priced["band_key"] = priced["price_p"].round(6)
    else:
        priced["band_key"] = pd.cut(priced["price_p"], bins=5, labels=False)
    bands = (
        priced.groupby("band_key")
        .agg(
            min_price_p=("price_p", "min"),
            max_price_p=("price_p", "max"),
            electricity_kwh=("kwh", "sum"),
            cost_gbp=("cost_gbp", "sum"),
            samples=("kwh", "size"),
        )
        .reset_index()
    )
    bands["price_band"] = bands.apply(
        lambda row: (
            f"{row['min_price_p']:.1f} p/kWh"
            if row["min_price_p"] == row["max_price_p"]
            else f"{row['min_price_p']:.1f}–{row['max_price_p']:.1f} p/kWh"
        ),
        axis=1,
    )
    total = float(bands["electricity_kwh"].sum())
    bands["energy_share_pct"] = bands["electricity_kwh"] / total * 100
    return bands[columns].sort_values("min_price_p").reset_index(drop=True)


def _cop_temperature_table(
    energy: pd.DataFrame, temperatures: pd.DataFrame
) -> pd.DataFrame:
    columns = [
        "temperature_band",
        "avg_temperature_c",
        "electricity_kwh",
        "output_kwh",
        "cop",
        "samples",
    ]
    if temperatures.empty:
        return pd.DataFrame(columns=columns)
    heating = energy[energy["role"].isin(("heating_electricity", "heating_output"))]
    if heating.empty:
        return pd.DataFrame(columns=columns)
    temperatures = temperatures.sort_values("ts")
    merged = []
    for role, frame in heating.groupby("role"):
        aligned = pd.merge_asof(
            frame.sort_values("ts"),
            temperatures,
            on="ts",
            direction="backward",
            tolerance=pd.Timedelta(hours=6),
        ).dropna(subset=["temperature_c"])
        merged.append(aligned)
    if not merged:
        return pd.DataFrame(columns=columns)
    aligned = pd.concat(merged, ignore_index=True)
    aligned["band_start"] = (aligned["temperature_c"] // 5 * 5).astype(int)
    pivot = aligned.pivot_table(
        index="band_start", columns="role", values="kwh", aggfunc="sum"
    ).reset_index()
    for role in ("heating_electricity", "heating_output"):
        if role not in pivot:
            pivot[role] = 0.0
    averages = (
        aligned[aligned["role"] == "heating_electricity"]
        .groupby("band_start")["temperature_c"]
        .mean()
        .rename("avg_temperature_c")
        .reset_index()
    )
    samples = (
        aligned[aligned["role"] == "heating_electricity"]
        .groupby("band_start")
        .size()
        .rename("samples")
        .reset_index()
    )
    result = pivot.merge(averages, on="band_start").merge(samples, on="band_start")
    result["electricity_kwh"] = result["heating_electricity"]
    result["output_kwh"] = result["heating_output"]
    result["cop"] = result["output_kwh"] / result["electricity_kwh"].replace(
        0, float("nan")
    )
    result["temperature_band"] = result["band_start"].map(
        lambda value: f"{value}–{value + 5}°C"
    )
    return result[columns].sort_values("avg_temperature_c").reset_index(drop=True)


register(HeatPump())
