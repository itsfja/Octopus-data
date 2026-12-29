from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

import helpers
import octopus_data.tariff_refresh as refresh_module
from octopus_data.config import Settings
from octopus_data.storage.database import Database
from octopus_data.tariff_refresh import (
    TariffRefreshError,
    refresh_tariff_rates,
    run_tariff_refresh,
)

AS_OF = datetime(2026, 1, 8, 12, 0, tzinfo=timezone.utc)


def product(
    code: str,
    tariff: str,
    *,
    structure: str = "single_register_electricity_tariffs",
    payment: str = "direct_debit_monthly",
    available_from: str | None = "2025-01-01T00:00:00Z",
) -> dict:
    return {
        "code": code,
        "full_name": f"Product {code}",
        "description": f"Description {code}",
        "is_business": False,
        "is_variable": False,
        "is_tracker": False,
        "is_restricted": False,
        "term": 12,
        "available_from": available_from,
        "available_to": None,
        structure: {
            "_G": {
                payment: {
                    "code": tariff,
                }
            }
        },
    }


def rate(value: float = 10.0, payment: str | None = "DIRECT_DEBIT") -> dict:
    return {
        "valid_from": "2025-01-01T00:00:00Z",
        "valid_to": None,
        "value_exc_vat": value,
        "value_inc_vat": value,
        "payment_method": payment,
    }


class FakeClient:
    def __init__(
        self,
        products: dict[str, dict],
        *,
        failures: set[str] | None = None,
        empty_rates: set[str] | None = None,
        listed: set[str] | None = None,
    ) -> None:
        self.products = products
        self.failures = failures or set()
        self.empty_rates = empty_rates or set()
        self.listed = set(products) if listed is None else listed

    def list_products(self):
        return iter([{"code": code} for code in self.listed])

    def get_product(self, product_code: str) -> dict:
        if product_code in self.failures:
            raise RuntimeError("product unavailable")
        return self.products[product_code]

    def iter_rates(
        self,
        product_code: str,
        tariff_code: str,
        endpoint: str,
        *,
        period_from=None,
        page_size: int = 1500,
    ):
        if product_code in self.empty_rates:
            return iter([])
        value = 20.0 if endpoint == "standing-charges" else 10.0
        rows = [rate(value), rate(99.0, "NON_DIRECT_DEBIT")]
        return iter(rows)


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "refresh.duckdb")
    yield database
    database.close()


def test_refresh_filters_products_payment_methods_and_stores_dual_rates(
    db: Database,
) -> None:
    products = {
        "PROD-A": product("PROD-A", "E-1R-PROD-A-G"),
        "PROD-B": product(
            "PROD-B",
            "E-2R-PROD-B-G",
            structure="dual_register_electricity_tariffs",
            payment="varying",
        ),
        "EXPORT-X": product("EXPORT-X", "E-1R-EXPORT-X-G"),
        "FUTURE-X": product(
            "FUTURE-X",
            "E-1R-FUTURE-X-G",
            available_from="2027-01-01T00:00:00Z",
        ),
    }
    products["PROD-A"]["single_register_electricity_tariffs"]["_G"]["prepayment"] = {
        "code": "E-1R-PROD-A-PPY-G"
    }
    client = FakeClient(products)

    result = refresh_tariff_rates(db=db, client=client, region="G", now=AS_OF)

    assert result.products == 2
    assert result.tariffs == 2
    assert result.errors == 0
    metadata = db.query_df("SELECT * FROM tariff_products ORDER BY product_code")
    assert set(metadata["product_code"]) == {"PROD-A", "PROD-B"}
    assert set(metadata["payment_method"]) == {"direct_debit_monthly", "varying"}
    assert set(metadata["structure"]) == {"single_register", "dual_register"}
    rates = db.query_df("SELECT * FROM rates ORDER BY product_code, rate_type")
    assert set(rates["value_inc_vat"]) == {10.0, 20.0}
    assert set(rates[rates["product_code"] == "PROD-B"]["rate_type"]) == {
        "day_unit",
        "night_unit",
        "standing",
    }


def test_refresh_contains_product_and_rate_failures(db: Database) -> None:
    products = {
        "PROD-A": product("PROD-A", "E-1R-PROD-A-G"),
        "PROD-B": product("PROD-B", "E-1R-PROD-B-G"),
        "PROD-C": product("PROD-C", "E-1R-PROD-C-G"),
    }
    client = FakeClient(
        products, failures={"PROD-B"}, empty_rates={"PROD-C"}
    )

    result = refresh_tariff_rates(db=db, client=client, region="G", now=AS_OF)

    assert result.products == 1
    assert result.tariffs == 1
    assert result.errors == 2
    assert db.query("SELECT product_code FROM tariff_products") == [("PROD-A",)]


def test_current_product_is_refreshed_even_when_not_in_product_list(
    db: Database,
) -> None:
    client = FakeClient(
        {"PROD-A": product("PROD-A", "E-1R-PROD-A-G")}, listed=set()
    )

    result = refresh_tariff_rates(
        db=db,
        client=client,
        region="G",
        current_product="PROD-A",
        current_tariff="E-1R-PROD-A-G",
        now=AS_OF,
    )

    assert result.products == 1
    assert result.tariffs == 1
    assert result.errors == 0


def make_settings(db_path: Path, data_dir: Path, api_key: str | None = "key") -> Settings:
    return Settings(
        octopus_api_key=api_key,
        octopus_account_number="A-12345678",
        data_dir=data_dir,
        db_path=db_path,
        log_level="INFO",
        ha_url=None,
        ha_token=None,
        ha_entities=(),
    )


def test_run_refresh_writes_snapshot_and_records_run(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "analysis.duckdb"
    db = helpers.make_analysis_db(db_path)
    db._conn.execute("DELETE FROM rates")
    db._conn.execute(
        "UPDATE meter_agreements SET tariff_code = 'E-1R-PROD-A-G'"
    )
    db.close()
    products = {
        "PROD-A": product("PROD-A", "E-1R-PROD-A-G"),
        "PROD-B": product("PROD-B", "E-1R-PROD-B-G"),
    }
    client = FakeClient(products)
    monkeypatch.setattr(refresh_module, "OctopusClient", lambda key: client)
    output = tmp_path / "snapshot.csv"

    result = run_tariff_refresh(
        make_settings(db_path, tmp_path),
        output=output,
        now=AS_OF,
    )

    assert result.products == 2
    assert result.tariffs == 2
    assert result.rates == 4
    assert result.errors == 0
    assert result.output_path == output
    frame = pd.read_csv(output)
    assert len(frame) == 2
    assert frame["refreshed_at"].nunique() == 1
    assert set(frame["tariff_code"]) == {"E-1R-PROD-A-G", "E-1R-PROD-B-G"}
    assert result.analysis is not None
    with Database(db_path) as check:
        assert check.query("SELECT status FROM sync_runs") == [("ok",)]


def test_run_refresh_requires_api_key(tmp_path) -> None:
    with pytest.raises(TariffRefreshError, match="API key"):
        run_tariff_refresh(make_settings(tmp_path / "x.duckdb", tmp_path, None))


def test_run_refresh_rejects_invalid_days(tmp_path) -> None:
    with pytest.raises(TariffRefreshError, match="greater than zero"):
        run_tariff_refresh(make_settings(tmp_path / "x.duckdb", tmp_path), days=0)
