"""Import myPyllant hourly external statistics from Home Assistant."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from octopus_data.sources.octopus_api import parse_dt
from octopus_data.sources.vaillant import (
    VAILLANT_CORE_ROLES,
    VAILLANT_ENERGY_ROLES,
    VaillantEntityError,
    discover_vaillant_entities,
)
from octopus_data.storage.database import Database
from octopus_data.sync import period_start

logger = logging.getLogger(__name__)

STATISTICS_OVERLAP = timedelta(hours=26)
BASELINE_LOOKBACK = timedelta(days=7)


@dataclass(frozen=True)
class StatisticTarget:
    role: str
    statistic_id: str
    entity_id: str
    unit: str


@dataclass
class VaillantStatisticsResult:
    rows: int = 0
    statistic_ids: int = 0
    errors: int = 0


def discover_statistic_targets(
    states: list[dict], metadata: list[dict], prefix: str | None = None
) -> dict[str, StatisticTarget]:
    entities = discover_vaillant_entities(states, prefix)
    states_by_id = {state.get("entity_id"): state for state in states}
    names: dict[str, tuple[str, str]] = {}
    for role, entity_id in entities.items():
        state = states_by_id.get(entity_id) or {}
        attributes = state.get("attributes") or {}
        name = _normalise_name(attributes.get("friendly_name") or entity_id)
        names[name] = (role, entity_id)

    candidates: dict[str, list[StatisticTarget]] = {
        role: [] for role in VAILLANT_ENERGY_ROLES
    }
    for item in metadata:
        statistic_id = str(item.get("statistic_id") or "")
        if (
            item.get("source") != "mypyllant"
            or not item.get("has_sum")
            or not statistic_id.startswith("mypyllant:")
        ):
            continue
        match = names.get(_normalise_name(item.get("name")))
        if match is None:
            continue
        role, entity_id = match
        if role not in candidates:
            continue
        unit = str(
            item.get("statistics_unit_of_measurement")
            or item.get("display_unit_of_measurement")
            or item.get("unit_of_measurement")
            or ""
        )
        candidates[role].append(
            StatisticTarget(role, statistic_id, entity_id, unit)
        )

    targets: dict[str, StatisticTarget] = {}
    for role, matches in candidates.items():
        if len(matches) > 1:
            ids = ", ".join(match.statistic_id for match in matches)
            raise VaillantEntityError(
                f"Multiple myPyllant hourly statistics match {role}: {ids}. "
                "Remove or rename the stale statistic before syncing."
            )
        if matches:
            targets[role] = matches[0]

    missing = [role for role in VAILLANT_CORE_ROLES if role not in targets]
    if missing:
        raise VaillantEntityError(
            "No myPyllant hourly statistics found for "
            f"{', '.join(missing)}. In Home Assistant, check Developer Tools → "
            "Statistics for matching names ending in '(hourly)'. Upgrade "
            "myPyllant and refresh its energy data, then retry sync-ha."
        )
    missing_optional = sorted(set(VAILLANT_ENERGY_ROLES) - set(targets))
    if missing_optional:
        logger.warning(
            "myPyllant hourly statistics not found for optional roles: %s",
            missing_optional,
        )
    return targets


def sync_vaillant_statistics(
    client: Any,
    db: Database,
    states: list[dict],
    *,
    prefix: str | None = None,
    backfill_from: datetime | None = None,
    days: int = 7,
    now: datetime | None = None,
) -> VaillantStatisticsResult:
    now = now or datetime.now(timezone.utc)
    metadata = client.command("recorder/get_statistics_metadata")
    targets = discover_statistic_targets(states, metadata, prefix)
    result = VaillantStatisticsResult()
    for target in targets.values():
        try:
            sync_key = f"ha-statistic:{target.statistic_id}"
            period_from = period_start(
                db,
                sync_key,
                overlap=STATISTICS_OVERLAP,
                backfill_from=backfill_from,
                default_from=now - timedelta(days=days),
            )
            payload = client.command(
                "recorder/statistics_during_period",
                start_time=(period_from - BASELINE_LOOKBACK).isoformat(),
                end_time=now.isoformat(),
                statistic_ids=[target.statistic_id],
                period="hour",
                types=["sum", "state", "last_reset"],
            )
            rows = _statistic_rows(
                payload.get(target.statistic_id, [])
                if isinstance(payload, dict)
                else [],
                target,
            )
            result.rows += db.upsert_vaillant_statistics(rows)
            new_rows = [row for row in rows if row["ts"] >= period_from]
            if new_rows:
                high_water = max(row["ts"] for row in new_rows)
                db.set_high_water(sync_key, high_water)
                result.statistic_ids += 1
            logger.info(
                "vaillant %s: %d hourly rows (from %s)",
                target.statistic_id,
                len(rows),
                period_from,
            )
        except Exception as exc:
            result.errors += 1
            logger.warning(
                "Vaillant statistics sync failed for %s: %s: %s",
                target.statistic_id,
                type(exc).__name__,
                exc,
            )
    return result


def _statistic_rows(rows: list[dict], target: StatisticTarget) -> list[dict]:
    factor = _energy_factor(target.unit)
    if factor is None:
        raise VaillantEntityError(
            f"Unsupported unit {target.unit!r} for {target.statistic_id}; "
            "expected Wh, kWh or MWh."
        )
    converted = []
    for row in rows:
        timestamp = _timestamp(row.get("start"))
        if timestamp is None:
            continue
        converted.append(
            {
                "statistic_id": target.statistic_id,
                "role": target.role,
                "entity_id": target.entity_id,
                "ts": timestamp,
                "end_ts": _timestamp(row.get("end")),
                "sum_kwh": _scaled(row.get("sum"), factor),
                "state_kwh": _scaled(row.get("state"), factor),
                "last_reset": _timestamp(row.get("last_reset")),
            }
        )
    return converted


def _normalise_name(value: object) -> str:
    text = re.sub(
        r"\s*\(\s*hourly\s*\)\s*$",
        "",
        str(value or ""),
        flags=re.IGNORECASE,
    )
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def _energy_factor(unit: str) -> float | None:
    return {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}.get(
        unit.strip().lower()
    )


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    return parse_dt(value)


def _scaled(value: object, factor: float) -> float | None:
    if value is None:
        return None
    try:
        return float(value) * factor
    except (TypeError, ValueError):
        return None
