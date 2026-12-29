from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from octopus_data.sources.octopus_api import (
    OctopusApiError,
    OctopusClient,
    classify_direction,
    derive_product_code,
    direct_debit_rate_rows,
    extract_meter_agreements,
)

ACCOUNT_PAYLOAD = {
    "number": "A-12345678",
    "properties": [
        {
            "id": 1,
            "electricity_meter_points": [
                {
                    "mpan": "1234567890123",
                    "is_export": False,
                    "meters": [
                        {"serial_number": "21A1234567"},
                        {"serial_number": "21A7654321"},
                    ],
                    "agreements": [
                        {
                            "tariff_code": "E-1R-AGILE-24-04-03-L",
                            "valid_from": "2026-01-01T00:00:00Z",
                            "valid_to": None,
                        }
                    ],
                }
            ],
        }
    ],
}


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class FakeSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def get(self, url, params=None, auth=None, timeout=None):
        self.calls.append(
            {"url": url, "params": params, "auth": auth, "timeout": timeout}
        )
        return self._handler(url, params)


def test_missing_api_key_rejected() -> None:
    with pytest.raises(ValueError):
        OctopusClient("")


def test_get_account_uses_basic_auth_and_base_url() -> None:
    session = FakeSession(lambda url, params: FakeResponse(ACCOUNT_PAYLOAD))
    client = OctopusClient("secret-key", session=session)

    account = client.get_account("A-12345678")

    assert account["number"] == "A-12345678"
    call = session.calls[0]
    assert call["url"] == "https://api.octopus.energy/v1/accounts/A-12345678/"
    assert call["auth"] == ("secret-key", "")


def test_api_error_status_raises() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse({"detail": "denied"}, status_code=401)
    )
    client = OctopusClient("secret-key", session=session)

    with pytest.raises(OctopusApiError, match="401"):
        client.get_account("A-12345678")


def test_iter_results_follows_next_links() -> None:
    page_two_url = (
        "https://api.octopus.energy/v1/products/AGILE/electricity-tariffs/"
        "E-1R/standard-unit-rates/?page=2"
    )

    def handler(url, params):
        if url.endswith("/?page=2"):
            return FakeResponse({"next": None, "results": [{"value_inc_vat": 2.0}]})
        return FakeResponse(
            {"next": page_two_url, "results": [{"value_inc_vat": 1.0}]}
        )

    session = FakeSession(handler)
    client = OctopusClient("secret-key", session=session)

    results = list(client.iter_unit_rates("AGILE", "E-1R"))

    assert [r["value_inc_vat"] for r in results] == [1.0, 2.0]
    assert len(session.calls) == 2
    assert session.calls[1]["url"] == page_two_url
    assert session.calls[1]["params"] is None


def test_iter_consumption_passes_period_params() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse({"next": None, "results": []})
    )
    client = OctopusClient("secret-key", session=session)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 1, 8, tzinfo=timezone.utc)

    list(
        client.iter_consumption(
            "1234567890123", "21A1234567", period_from=start, period_to=end
        )
    )

    call = session.calls[0]
    assert call["url"].endswith(
        "/electricity-meter-points/1234567890123/meters/21A1234567/consumption/"
    )
    assert call["params"]["period_from"] == start.isoformat()
    assert call["params"]["period_to"] == end.isoformat()
    assert call["params"]["order_by"] == "period"


def test_list_products_passes_search() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse(
            {"next": None, "results": [{"code": "AGILE-24-04-03"}]}
        )
    )
    client = OctopusClient("secret-key", session=session)

    products = list(client.list_products(search="agile"))

    assert products[0]["code"] == "AGILE-24-04-03"
    call = session.calls[0]
    assert call["url"].endswith("/products/")
    assert call["params"]["search"] == "agile"


def test_get_product_uses_product_endpoint() -> None:
    session = FakeSession(
        lambda url, params: FakeResponse({"next": None, "code": "AGILE"})
    )
    client = OctopusClient("secret-key", session=session)

    result = client.get_product("AGILE")

    assert result["code"] == "AGILE"
    assert session.calls[0]["url"].endswith("/products/AGILE/")


def test_iter_rates_uses_requested_rate_endpoint() -> None:
    session = FakeSession(lambda url, params: FakeResponse({"next": None, "results": []}))
    client = OctopusClient("secret-key", session=session)

    list(client.iter_rates("PROD", "TARIFF", "day-unit-rates"))

    assert session.calls[0]["url"].endswith(
        "/products/PROD/electricity-tariffs/TARIFF/day-unit-rates/"
    )


def test_direct_debit_rate_rows_prefer_direct_debit() -> None:
    rows = [
        {"payment_method": "NON_DIRECT_DEBIT", "value": 30},
        {"payment_method": "DIRECT_DEBIT", "value": 20},
    ]

    assert direct_debit_rate_rows(rows) == [rows[1]]
    assert direct_debit_rate_rows([{"value": 10}]) == [{"value": 10}]
    assert direct_debit_rate_rows([rows[0]]) == []


def test_extract_meter_agreements() -> None:
    agreements = extract_meter_agreements(ACCOUNT_PAYLOAD)

    assert len(agreements) == 2
    first = agreements[0]
    assert first.mpan == "1234567890123"
    assert first.serial_number == "21A1234567"
    assert first.product_code == "AGILE-24-04-03"
    assert first.tariff_code == "E-1R-AGILE-24-04-03-L"
    assert first.valid_from == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert first.valid_to is None
    assert first.direction == "import"
    assert {a.serial_number for a in agreements} == {"21A1234567", "21A7654321"}


def test_derive_product_code() -> None:
    assert derive_product_code("E-1R-AGILE-24-04-03-L") == "AGILE-24-04-03"
    assert derive_product_code("E-1R-COSY-FIX-12M-26-09-22-G") == "COSY-FIX-12M-26-09-22"
    assert derive_product_code("E-1R-OUTGOING-VAR-24-10-26-G") == "OUTGOING-VAR-24-10-26"
    assert derive_product_code("E-1R-VAR-22-11-01-G") == "VAR-22-11-01"
    assert derive_product_code(None) is None
    assert derive_product_code("SHORT") is None


def test_classify_direction() -> None:
    assert classify_direction("E-1R-OUTGOING-VAR-24-10-26-G") == "export"
    assert classify_direction("E-1R-COSY-FIX-12M-26-09-22-G") == "import"
    assert classify_direction(None) == "import"


def test_extract_export_agreement() -> None:
    payload = {
        "properties": [
            {
                "electricity_meter_points": [
                    {
                        "mpan": "1650000138002",
                        "is_export": True,
                        "meters": [{"serial_number": "18P5003207"}],
                        "agreements": [
                            {
                                "tariff_code": "E-1R-OUTGOING-VAR-24-10-26-G",
                                "valid_from": "2025-12-05T00:00:00Z",
                                "valid_to": None,
                            }
                        ],
                    }
                ]
            }
        ]
    }

    agreements = extract_meter_agreements(payload)

    assert len(agreements) == 1
    assert agreements[0].product_code == "OUTGOING-VAR-24-10-26"
    assert agreements[0].direction == "export"


def test_is_export_flag_takes_precedence_over_tariff_code() -> None:
    payload = {
        "properties": [
            {
                "electricity_meter_points": [
                    {
                        "mpan": "1620000868768",
                        "is_export": False,
                        "meters": [{"serial_number": "A01M37639"}],
                        "agreements": [
                            {
                                "tariff_code": "E-1R-OUTGOING-VAR-24-10-26-G",
                                "valid_from": "2025-12-05T00:00:00Z",
                                "valid_to": None,
                            }
                        ],
                    }
                ]
            }
        ]
    }

    agreements = extract_meter_agreements(payload)

    assert agreements[0].direction == "import"


def test_direction_falls_back_to_tariff_code_without_is_export() -> None:
    payload = {
        "properties": [
            {
                "electricity_meter_points": [
                    {
                        "mpan": "1650000138002",
                        "meters": [{"serial_number": "18P5003207"}],
                        "agreements": [
                            {
                                "tariff_code": "E-1R-OUTGOING-VAR-24-10-26-G",
                                "valid_from": "2025-12-05T00:00:00Z",
                                "valid_to": None,
                            }
                        ],
                    }
                ]
            }
        ]
    }

    agreements = extract_meter_agreements(payload)

    assert agreements[0].direction == "export"
