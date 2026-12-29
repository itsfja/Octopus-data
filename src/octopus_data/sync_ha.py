"""Synchronisation service: Home Assistant sensor history -> DuckDB.

Pulls history for configured entities (Powerwall sensors by default, or named
Powerwall/myVAILLANT groups) in one-day chunks, storing the long-format
``ha_states`` table. Vaillant groups also import myPyllant hourly external
statistics. Incremental runs use per-entity high-water marks with overlap
windows; ordinary history deeper than HA's recorder retention is unavailable.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from octopus_data.config import Settings
from octopus_data.sources.home_assistant import (
    DEFAULT_HA_ENTITIES,
    HAApiError,
    HomeAssistantClient,
    HomeAssistantWebSocketClient,
)
from octopus_data.sources.octopus_api import parse_dt
from octopus_data.sources.vaillant import VaillantEntityError, resolve_entity_groups
from octopus_data.storage.database import Database
from octopus_data.sync import SyncError, period_start
from octopus_data.sync_vaillant import sync_vaillant_statistics

logger = logging.getLogger(__name__)

DEFAULT_HA_DAYS = 7
DEFAULT_HA_OVERLAP_MINUTES = 60
CHUNK_SIZE = timedelta(days=1)


@dataclass
class SyncHAResult:
    states: int = 0
    entities: int = 0
    errors: int = 0
    statistic_rows: int = 0
    statistic_ids: int = 0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _to_float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _vaillant_selection(requested: list[str]) -> tuple[bool, str | None]:
    selected = False
    prefixes = []
    for item in requested:
        if item in ("vaillant", "all"):
            selected = True
        elif item.startswith(("vaillant:", "all:")):
            selected = True
            prefixes.append(item.split(":", 1)[1] or None)
    if len(set(prefixes)) > 1:
        raise SyncError("Use only one myVAILLANT prefix per sync-ha run.")
    return selected, prefixes[0] if prefixes else None


def run_sync_ha(
    settings: Settings,
    *,
    entities: list[str] | None = None,
    backfill_from: datetime | None = None,
    days: int = DEFAULT_HA_DAYS,
    overlap_minutes: int = DEFAULT_HA_OVERLAP_MINUTES,
) -> SyncHAResult:
    if not settings.ha_url or not settings.ha_token:
        raise SyncError(
            "Home Assistant not configured. Set HA_URL and HA_TOKEN in .env "
            "(token: HA profile → Security → Long-lived access tokens)."
        )
    requested = list(entities or settings.ha_entities or DEFAULT_HA_ENTITIES)
    entity_list = requested
    client = HomeAssistantClient(settings.ha_url, settings.ha_token)
    try:
        entity_list = resolve_entity_groups(client, entity_list)
    except (VaillantEntityError, HAApiError) as exc:
        raise SyncError(str(exc)) from exc
    vaillant_selected, prefix = _vaillant_selection(requested)
    with Database(settings.db_path) as db:
        result = sync_ha(
            client,
            db,
            entity_list,
            backfill_from=backfill_from,
            days=days,
            overlap_minutes=overlap_minutes,
        )
        if vaillant_selected:
            try:
                with HomeAssistantWebSocketClient(
                    settings.ha_url, settings.ha_token
                ) as websocket_client:
                    statistics = sync_vaillant_statistics(
                        websocket_client,
                        db,
                        client.get_states(),
                        prefix=prefix,
                        backfill_from=backfill_from,
                        days=days,
                    )
                result.statistic_rows += statistics.rows
                result.statistic_ids += statistics.statistic_ids
                result.errors += statistics.errors
            except Exception as exc:
                result.errors += 1
                logger.warning(
                    "Vaillant hourly statistics sync failed: %s: %s",
                    type(exc).__name__,
                    exc,
                )
        return result


def sync_ha(
    client: HomeAssistantClient,
    db: Database,
    entity_ids: list[str],
    *,
    backfill_from: datetime | None = None,
    days: int = DEFAULT_HA_DAYS,
    overlap_minutes: int = DEFAULT_HA_OVERLAP_MINUTES,
    now: datetime | None = None,
) -> SyncHAResult:
    now = now or _utcnow()
    overlap = timedelta(minutes=overlap_minutes)
    result = SyncHAResult()
    for entity_id in entity_ids:
        try:
            result.states += _sync_entity(
                client,
                db,
                entity_id,
                now=now,
                overlap=overlap,
                backfill_from=backfill_from,
                default_from=now - timedelta(days=days),
            )
            result.entities += 1
        except Exception as exc:
            result.errors += 1
            logger.warning(
                "HA sync failed for %s: %s: %s",
                entity_id,
                type(exc).__name__,
                exc,
            )
    logger.info("HA sync complete: %s", result)
    return result


def _sync_entity(
    client: HomeAssistantClient,
    db: Database,
    entity_id: str,
    *,
    now: datetime,
    overlap: timedelta,
    backfill_from: datetime | None,
    default_from: datetime,
) -> int:
    sync_key = f"ha:{entity_id}"
    period_from = period_start(
        db,
        sync_key,
        overlap=overlap,
        backfill_from=backfill_from,
        default_from=default_from,
    )
    rows: list[dict] = []
    high_water: datetime | None = None
    chunk_start = period_from
    while chunk_start < now:
        chunk_end = min(chunk_start + CHUNK_SIZE, now)
        for entry in client.get_history(entity_id, chunk_start, chunk_end):
            last_updated = parse_dt(
                entry.get("last_updated") or entry.get("last_changed")
            )
            if last_updated is None:
                continue
            state = entry.get("state")
            rows.append(
                {
                    "entity_id": entity_id,
                    "last_updated": last_updated,
                    "state": state,
                    "numeric_state": _to_float(state),
                    "unit": (entry.get("attributes") or {}).get(
                        "unit_of_measurement"
                    ),
                }
            )
            high_water = (
                max(high_water, last_updated) if high_water else last_updated
            )
        chunk_start = chunk_end
    count = db.upsert_ha_states(rows)
    db.set_high_water(sync_key, high_water or now)
    logger.info(
        "ha %s: %d states (from %s)", entity_id, count, period_from
    )
    return count
