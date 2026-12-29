"""Refresh public Octopus tariff rate cards and snapshot annualised costs."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

from octopus_data.analysis import AnalysisError, AnalysisResult
from octopus_data.analysis import registry as analysis_registry
from octopus_data.analysis.common import current_agreement
from octopus_data.config import Settings
from octopus_data.sources.octopus_api import (
    OctopusClient,
    direct_debit_rate_rows,
    parse_dt,
)
from octopus_data.storage.database import Database

logger = logging.getLogger(__name__)

LATEST_RATE_ROWS = 1500
DIRECT_DEBIT_METHODS = {"direct_debit", "direct_debit_monthly", "varying"}
STRUCTURE_ENDPOINTS = {
    "single_register_electricity_tariffs": (
        "single_register",
        {"unit": "standard-unit-rates"},
    ),
    "dual_register_electricity_tariffs": (
        "dual_register",
        {"day_unit": "day-unit-rates", "night_unit": "night-unit-rates"},
    ),
    "four_rate_ev_electricity_tariffs": (
        "four_rate_ev",
        {"day_unit": "day-unit-rates", "night_unit": "night-unit-rates"},
    ),
}


class TariffRefreshError(RuntimeError):
    """Raised when a tariff refresh cannot produce a reliable snapshot."""


@dataclass
class TariffRefreshResult:
    products: int = 0
    tariffs: int = 0
    rates: int = 0
    errors: int = 0
    output_path: Path | None = None
    analysis: AnalysisResult | None = field(default=None, repr=False)


def run_tariff_refresh(
    settings: Settings,
    *,
    days: int = 365,
    output: str | Path | None = None,
    now: datetime | None = None,
) -> TariffRefreshResult:
    if not settings.octopus_api_key:
        raise TariffRefreshError(
            "No Octopus API key provided. Set OCTOPUS_API_KEY in .env."
        )
    if days <= 0:
        raise TariffRefreshError("--days must be greater than zero.")
    as_of = now or datetime.now(timezone.utc)
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=timezone.utc)
    started = datetime.now(timezone.utc)
    client = OctopusClient(settings.octopus_api_key)

    with Database(settings.db_path) as db:
        try:
            agreement = current_agreement(db)
            region = _region(agreement["tariff_code"])
            result = refresh_tariff_rates(
                client,
                db,
                region=region,
                current_product=agreement["product_code"],
                current_tariff=agreement["tariff_code"],
                now=as_of,
            )
            if not result.tariffs:
                raise TariffRefreshError(
                    f"No import tariffs with rates could be refreshed for region {region}."
                )
            result.analysis = analysis_registry.run(
                "tariffs", db, {"days": days, "as_of": as_of.isoformat()}
            )
            frame = result.analysis.tables["comparison"].copy()
            frame.insert(0, "refreshed_at", as_of.isoformat())
            output_path = Path(output) if output else (
                settings.data_dir
                / "tariff-refreshes"
                / f"tariffs-{as_of:%Y%m%d-%H%M%S}.csv"
            )
            output_path.parent.mkdir(parents=True, exist_ok=True)
            frame.to_csv(output_path, index=False)
            result.output_path = output_path
            status = "partial" if result.errors else "ok"
            db.record_run(
                started,
                datetime.now(timezone.utc),
                status,
                f"region={region}; products={result.products}; "
                f"tariffs={result.tariffs}; rates={result.rates}; "
                f"errors={result.errors}; output={output_path}",
            )
            return result
        except Exception as exc:
            db.record_run(
                started, datetime.now(timezone.utc), "error", str(exc)[:500]
            )
            if isinstance(exc, TariffRefreshError):
                raise
            raise TariffRefreshError(str(exc)) from exc


def refresh_tariff_rates(
    client: OctopusClient,
    db: Database,
    *,
    region: str,
    current_product: str | None = None,
    current_tariff: str | None = None,
    now: datetime | None = None,
) -> TariffRefreshResult:
    as_of = now or datetime.now(timezone.utc)
    result = TariffRefreshResult()
    product_codes = {
        product["code"]
        for product in client.list_products()
        if product.get("code")
    }
    if current_product:
        product_codes.add(current_product)

    for product_code in sorted(product_codes):
        try:
            product = client.get_product(product_code)
        except Exception as exc:
            result.errors += 1
            logger.warning("tariff product refresh failed for %s: %s", product_code, exc)
            continue
        jobs = _product_jobs(
            product,
            region,
            as_of,
            current_product,
            current_tariff,
        )
        product_refreshed = False
        for metadata, endpoints in jobs:
            try:
                rows = _download_rates(client, metadata, endpoints)
                if not rows:
                    raise TariffRefreshError("no current rate rows returned")
                result.rates += db.upsert_rates(rows)
                db.upsert_tariff_products([metadata])
                result.tariffs += 1
                product_refreshed = True
            except Exception as exc:
                result.errors += 1
                logger.warning(
                    "tariff rate refresh failed for %s/%s: %s",
                    metadata["product_code"],
                    metadata["tariff_code"],
                    exc,
                )
        if product_refreshed:
            result.products += 1
    return result


def _product_jobs(
    product: dict,
    region: str,
    as_of: datetime,
    current_product: str | None,
    current_tariff: str | None,
) -> list[tuple[dict, dict[str, str]]]:
    product_code = product.get("code")
    if not product_code or product.get("is_business"):
        return []
    available_from = parse_dt(product.get("available_from"))
    available_to = parse_dt(product.get("available_to"))
    product_available = (not available_from or available_from <= as_of) and (
        not available_to or available_to > as_of
    )
    jobs = []
    for structure_key, (structure, endpoints) in STRUCTURE_ENDPOINTS.items():
        regional = (product.get(structure_key) or {}).get(f"_{region}") or {}
        for payment_method, tariff in regional.items():
            if payment_method not in DIRECT_DEBIT_METHODS:
                continue
            tariff_code = tariff.get("code")
            if not tariff_code or not _is_import(product_code, tariff_code):
                continue
            is_current = (
                product_code == current_product and tariff_code == current_tariff
            )
            if not product_available and not is_current:
                continue
            metadata = {
                "product_code": product_code,
                "tariff_code": tariff_code,
                "region": region,
                "product_name": (
                    product.get("full_name")
                    or product.get("display_name")
                    or product_code
                ),
                "description": product.get("description"),
                "payment_method": payment_method,
                "structure": structure,
                "is_variable": product.get("is_variable"),
                "is_tracker": product.get("is_tracker"),
                "is_restricted": product.get("is_restricted"),
                "term_months": product.get("term"),
                "available_from": available_from,
                "available_to": available_to,
                "refreshed_at": as_of,
            }
            jobs.append((metadata, {**endpoints, "standing": "standing-charges"}))
    return jobs


def _download_rates(
    client: OctopusClient, metadata: dict, endpoints: dict[str, str]
) -> list[dict]:
    rows = []
    for rate_type, endpoint in endpoints.items():
        latest = islice(
            client.iter_rates(
                metadata["product_code"],
                metadata["tariff_code"],
                endpoint,
                page_size=LATEST_RATE_ROWS,
            ),
            LATEST_RATE_ROWS,
        )
        for item in direct_debit_rate_rows(list(latest)):
            valid_from = parse_dt(item.get("valid_from"))
            if valid_from is None:
                continue
            rows.append(
                {
                    "product_code": metadata["product_code"],
                    "tariff_code": metadata["tariff_code"],
                    "rate_type": rate_type,
                    "valid_from": valid_from,
                    "valid_to": parse_dt(item.get("valid_to")),
                    "value_exc_vat": item.get("value_exc_vat"),
                    "value_inc_vat": item.get("value_inc_vat"),
                }
            )
    return rows


def _is_import(product_code: str, tariff_code: str) -> bool:
    text = f"{product_code} {tariff_code}".upper()
    return not any(marker in text for marker in ("OUTGOING", "EXPORT", "-SEG-"))


def _region(tariff_code: str) -> str:
    region = tariff_code.rsplit("-", 1)[-1]
    if len(region) != 1 or not region.isalpha():
        raise TariffRefreshError(
            f"Cannot determine Octopus region from tariff code {tariff_code}."
        )
    return region.upper()
