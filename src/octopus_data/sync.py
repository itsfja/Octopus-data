"""Synchronisation service: Octopus API -> DuckDB.

Incremental syncs keep a high-water mark per meter/tariff in ``sync_state``.
Each run re-fetches an overlap window before the high-water mark so that
late-arriving data is captured; upserts make re-fetching idempotent.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

from octopus_data.config import Settings
from octopus_data.sources.octopus_api import (
    MeterAgreement,
    OctopusClient,
    direct_debit_rate_rows,
    extract_meter_agreements,
    parse_dt,
)
from octopus_data.storage.database import Database

logger = logging.getLogger(__name__)

DEFAULT_CONSUMPTION_DAYS = 7
DEFAULT_OVERLAP_DAYS = 2


class SyncError(RuntimeError):
    """Raised for configuration and synchronisation failures."""


@dataclass
class SyncResult:
    meter_agreements: int = 0
    readings: int = 0
    rates: int = 0
    errors: int = 0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def run_sync(
    settings: Settings,
    *,
    account_number: str | None = None,
    backfill_from: datetime | None = None,
    consumption_days: int = DEFAULT_CONSUMPTION_DAYS,
    overlap_days: int = DEFAULT_OVERLAP_DAYS,
    extra_tariffs: list[tuple[str, str]] | None = None,
) -> SyncResult:
    account = account_number or settings.octopus_account_number
    if not account:
        raise SyncError(
            "No Octopus account number provided. "
            "Set OCTOPUS_ACCOUNT_NUMBER in .env or pass --account."
        )
    if not settings.octopus_api_key:
        raise SyncError("No Octopus API key provided. Set OCTOPUS_API_KEY in .env.")
    client = OctopusClient(settings.octopus_api_key)
    with Database(settings.db_path) as db:
        return sync_all(
            client,
            db,
            account,
            backfill_from=backfill_from,
            consumption_days=consumption_days,
            overlap_days=overlap_days,
            extra_tariffs=extra_tariffs,
        )


def sync_all(
    client: OctopusClient,
    db: Database,
    account_number: str,
    *,
    backfill_from: datetime | None = None,
    consumption_days: int = DEFAULT_CONSUMPTION_DAYS,
    overlap_days: int = DEFAULT_OVERLAP_DAYS,
    extra_tariffs: list[tuple[str, str]] | None = None,
    now: datetime | None = None,
) -> SyncResult:
    now = now or _utcnow()
    overlap = timedelta(days=overlap_days)
    started = _utcnow()
    result = SyncResult()
    try:
        account = client.get_account(account_number)
        agreements = _complete_agreements(extract_meter_agreements(account))
        result.meter_agreements = db.upsert_meter_agreements(
            asdict(agreement) for agreement in agreements
        )
        meters = sorted({(a.mpan, a.serial_number, a.direction) for a in agreements})
        tariffs = sorted(
            {(a.product_code, a.tariff_code) for a in agreements}
            | set(extra_tariffs or [])
        )

        for mpan, serial_number, direction in meters:
            try:
                result.readings += _sync_consumption(
                    client,
                    db,
                    mpan,
                    serial_number,
                    direction,
                    now=now,
                    overlap=overlap,
                    backfill_from=backfill_from,
                    default_from=now - timedelta(days=consumption_days),
                )
            except Exception as exc:
                result.errors += 1
                logger.warning(
                    "consumption sync failed for %s/%s (%s): %s: %s",
                    mpan,
                    serial_number,
                    direction,
                    type(exc).__name__,
                    exc,
                )
        for product_code, tariff_code in tariffs:
            for rate_type in ("unit", "standing"):
                try:
                    result.rates += _sync_rates(
                        client,
                        db,
                        product_code,
                        tariff_code,
                        rate_type,
                        now=now,
                        overlap=overlap,
                        backfill_from=backfill_from,
                    )
                except Exception as exc:
                    result.errors += 1
                    logger.warning(
                        "rate sync failed for %s/%s (%s): %s: %s",
                        product_code,
                        tariff_code,
                        rate_type,
                        type(exc).__name__,
                        exc,
                    )
    except Exception as exc:
        db.record_run(started, _utcnow(), "error", str(exc)[:500])
        raise

    db.record_run(started, _utcnow(), "ok", str(result))
    logger.info("sync complete: %s", result)
    return result


def _complete_agreements(
    agreements: list[MeterAgreement],
) -> list[MeterAgreement]:
    complete = []
    skipped = []
    for agreement in agreements:
        if None in (
            agreement.mpan,
            agreement.serial_number,
            agreement.product_code,
            agreement.tariff_code,
            agreement.valid_from,
        ):
            skipped.append(agreement)
            continue
        complete.append(agreement)
    if skipped:
        logger.warning(
            "skipped %d incomplete meter agreements (missing mpan, serial, "
            "product/tariff code or valid_from)",
            len(skipped),
        )
        for agreement in skipped[:5]:
            logger.debug("skipped agreement: %s", agreement)
    return complete


def period_start(
    db: Database,
    sync_key: str,
    *,
    overlap: timedelta,
    backfill_from: datetime | None,
    default_from: datetime,
) -> datetime:
    if backfill_from is not None:
        return backfill_from
    high_water = db.get_high_water(sync_key)
    if high_water is not None:
        return high_water - overlap
    return default_from


def _sync_consumption(
    client: OctopusClient,
    db: Database,
    mpan: str,
    serial_number: str,
    direction: str,
    *,
    now: datetime,
    overlap: timedelta,
    backfill_from: datetime | None,
    default_from: datetime,
) -> int:
    sync_key = f"consumption:{direction}:{mpan}:{serial_number}"
    period_from = period_start(
        db,
        sync_key,
        overlap=overlap,
        backfill_from=backfill_from,
        default_from=default_from,
    )
    rows = []
    high_water: datetime | None = None
    skipped = 0
    for item in client.iter_consumption(
        mpan, serial_number, period_from=period_from, period_to=now
    ):
        interval_start = parse_dt(item.get("interval_start"))
        if interval_start is None:
            skipped += 1
            continue
        interval_end = parse_dt(item.get("interval_end"))
        rows.append(
            {
                "mpan": mpan,
                "serial_number": serial_number,
                "interval_start": interval_start,
                "interval_end": interval_end,
                "consumption_kwh": item.get("consumption"),
                "direction": direction,
            }
        )
        if interval_end is not None:
            high_water = max(high_water, interval_end) if high_water else interval_end
    if skipped:
        logger.debug(
            "consumption %s/%s: skipped %d rows without interval_start",
            mpan,
            serial_number,
            skipped,
        )
    count = db.upsert_readings(rows)
    db.set_high_water(sync_key, high_water or now)
    logger.info(
        "consumption %s/%s (%s): %d readings (from %s)",
        mpan,
        serial_number,
        direction,
        count,
        period_from,
    )
    return count


def _sync_rates(
    client: OctopusClient,
    db: Database,
    product_code: str,
    tariff_code: str,
    rate_type: str,
    *,
    now: datetime,
    overlap: timedelta,
    backfill_from: datetime | None,
) -> int:
    sync_key = f"rates:{rate_type}:{product_code}:{tariff_code}"
    period_from = period_start(
        db,
        sync_key,
        overlap=overlap,
        backfill_from=backfill_from,
        default_from=datetime(1970, 1, 1, tzinfo=timezone.utc),
    )
    fetch = (
        client.iter_unit_rates
        if rate_type == "unit"
        else client.iter_standing_charges
    )
    rows = []
    high_water: datetime | None = None
    skipped = 0
    items = direct_debit_rate_rows(
        list(fetch(product_code, tariff_code, period_from=period_from))
    )
    for item in items:
        valid_from = parse_dt(item.get("valid_from"))
        if valid_from is None:
            skipped += 1
            continue
        rows.append(
            {
                "product_code": product_code,
                "tariff_code": tariff_code,
                "rate_type": rate_type,
                "valid_from": valid_from,
                "valid_to": parse_dt(item.get("valid_to")),
                "value_exc_vat": item.get("value_exc_vat"),
                "value_inc_vat": item.get("value_inc_vat"),
            }
        )
        high_water = max(high_water, valid_from) if high_water else valid_from
    if skipped:
        logger.debug(
            "rates %s/%s (%s): skipped %d rows without valid_from",
            product_code,
            tariff_code,
            rate_type,
            skipped,
        )
    high_water = max((row["valid_from"] for row in rows), default=None)
    count = db.upsert_rates(rows)
    db.set_high_water(sync_key, high_water or now)
    logger.info(
        "rates %s %s/%s: %d rows (from %s)",
        rate_type,
        product_code,
        tariff_code,
        count,
        period_from,
    )
    return count
