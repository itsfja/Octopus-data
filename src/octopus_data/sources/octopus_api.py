"""Client for the Octopus Energy REST API (https://developer.octopus.energy)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterator
from urllib.parse import urljoin

import requests

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.octopus.energy/v1/"
DEFAULT_PAGE_SIZE = 1500
DEFAULT_TIMEOUT = 30


class OctopusApiError(RuntimeError):
    """Raised when the Octopus API returns an error response."""


@dataclass(frozen=True)
class MeterAgreement:
    mpan: str | None
    serial_number: str | None
    product_code: str | None
    tariff_code: str | None
    valid_from: datetime | None
    valid_to: datetime | None
    direction: str = "import"


def derive_product_code(tariff_code: str | None) -> str | None:
    """Derive a product code from a tariff code.

    Tariff codes look like ``E-1R-<PRODUCT>-<REGION>`` where the product
    itself contains hyphens (e.g. ``E-1R-AGILE-24-04-03-L`` -> ``AGILE-24-04-03``).
    The account endpoint does not always include a product code, so this is
    the reliable fallback.
    """
    if not tariff_code:
        return None
    parts = tariff_code.split("-")
    if len(parts) < 4:
        return None
    product = "-".join(parts[2:-1])
    return product or None


def classify_direction(tariff_code: str | None) -> str:
    """Classify a tariff as import or export (outgoing) electricity."""
    if tariff_code and "OUTGOING" in tariff_code.upper():
        return "export"
    return "import"


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class OctopusClient:
    def __init__(
        self,
        api_key: str,
        *,
        session: Any | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        if not api_key:
            raise ValueError("An Octopus API key is required")
        self._auth = (api_key, "")
        self._session = session or requests.Session()
        self._base_url = base_url
        self._timeout = timeout

    def _get(self, url: str, params: dict | None = None) -> dict:
        if not url.startswith("http"):
            url = urljoin(self._base_url, url.lstrip("/"))
        response = self._session.get(
            url, params=params, auth=self._auth, timeout=self._timeout
        )
        if response.status_code != 200:
            raise OctopusApiError(
                f"GET {url} failed with status {response.status_code}: "
                f"{response.text[:200]}"
            )
        return response.json()

    def iter_results(
        self, path: str, params: dict | None = None
    ) -> Iterator[dict]:
        url: str | None = path
        while url:
            payload = self._get(url, params=params)
            params = None
            yield from payload.get("results", [])
            url = payload.get("next")

    def get_account(self, account_number: str) -> dict:
        return self._get(f"/accounts/{account_number}/")

    def get_product(self, product_code: str) -> dict:
        return self._get(f"/products/{product_code}/")

    def list_products(
        self, search: str | None = None, page_size: int = 100
    ) -> Iterator[dict]:
        params: dict[str, Any] = {"page_size": page_size}
        if search:
            params["search"] = search
        return self.iter_results("/products/", params)

    def iter_consumption(
        self,
        mpan: str,
        serial_number: str,
        *,
        period_from: datetime | None = None,
        period_to: datetime | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Iterator[dict]:
        """Half-hourly consumption for a meter.

        Endpoint per the official docs:
        /v1/electricity-meter-points/{mpan}/meters/{serial}/consumption/
        Export MPANs report exported energy as "consumption".
        """
        params: dict[str, Any] = {"page_size": page_size, "order_by": "period"}
        if period_from is not None:
            params["period_from"] = period_from.isoformat()
        if period_to is not None:
            params["period_to"] = period_to.isoformat()
        return self.iter_results(
            f"/electricity-meter-points/{mpan}/meters/{serial_number}/consumption/",
            params,
        )

    def iter_rates(
        self,
        product_code: str,
        tariff_code: str,
        endpoint: str,
        *,
        period_from: datetime | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Iterator[dict]:
        return self._iter_rates(
            product_code, tariff_code, endpoint, period_from, page_size
        )

    def iter_unit_rates(
        self,
        product_code: str,
        tariff_code: str,
        *,
        period_from: datetime | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Iterator[dict]:
        return self.iter_rates(
            product_code,
            tariff_code,
            "standard-unit-rates",
            period_from=period_from,
            page_size=page_size,
        )

    def iter_standing_charges(
        self,
        product_code: str,
        tariff_code: str,
        *,
        period_from: datetime | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Iterator[dict]:
        return self.iter_rates(
            product_code,
            tariff_code,
            "standing-charges",
            period_from=period_from,
            page_size=page_size,
        )

    def _iter_rates(
        self,
        product_code: str,
        tariff_code: str,
        endpoint: str,
        period_from: datetime | None,
        page_size: int,
    ) -> Iterator[dict]:
        params: dict[str, Any] = {"page_size": page_size}
        if period_from is not None:
            params["period_from"] = period_from.isoformat()
        return self.iter_results(
            f"/products/{product_code}/electricity-tariffs/{tariff_code}/{endpoint}/",
            params,
        )


def direct_debit_rate_rows(rows: list[dict]) -> list[dict]:
    direct = [
        row for row in rows if row.get("payment_method") == "DIRECT_DEBIT"
    ]
    if direct:
        return direct
    return [row for row in rows if not row.get("payment_method")]


def extract_meter_agreements(account: dict) -> list[MeterAgreement]:
    agreements: list[MeterAgreement] = []
    for property_ in account.get("properties", []):
        for point in property_.get("electricity_meter_points", []):
            mpan = point.get("mpan")
            is_export = point.get("is_export")
            serials = [
                meter.get("serial_number") for meter in point.get("meters", [])
            ]
            for agreement in point.get("agreements", []):
                tariff_code = agreement.get("tariff_code")
                product_code = agreement.get("product_code") or derive_product_code(
                    tariff_code
                )
                if is_export is not None:
                    direction = "export" if is_export else "import"
                else:
                    direction = classify_direction(tariff_code)
                for serial in serials:
                    agreements.append(
                        MeterAgreement(
                            mpan=mpan,
                            serial_number=serial,
                            product_code=product_code,
                            tariff_code=tariff_code,
                            valid_from=parse_dt(agreement.get("valid_from")),
                            valid_to=parse_dt(agreement.get("valid_to")),
                            direction=direction,
                        )
                    )
    return agreements
