"""Synthetic data builders shared by the analysis tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from octopus_data.storage.database import Database

MPAN = "1234567890123"
SERIAL = "21A1234567"
PRODUCT_A, TARIFF_A = "PROD-A", "TARIFF-A"
PRODUCT_B, TARIFF_B = "PROD-B", "TARIFF-B"
PRODUCT_C, TARIFF_C = "PROD-C", "TARIFF-C"
TARIFFS = ((PRODUCT_A, TARIFF_A), (PRODUCT_B, TARIFF_B), (PRODUCT_C, TARIFF_C))
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAYS = 10
STANDING_P = {PRODUCT_A: 20.0, PRODUCT_B: 25.0, PRODUCT_C: 10.0}


def consumption_for(slot: int) -> float:
    return 0.3 + (0.5 if 32 <= slot < 40 else 0.1)


def price_a_for(slot: int) -> float:
    return 10.0 if slot < 16 else 30.0


def price_for(product: str, slot: int) -> float:
    if product == PRODUCT_A:
        return price_a_for(slot)
    return {PRODUCT_B: 20.0, PRODUCT_C: 50.0}[product]


def expected_unit_cost(product: str) -> float:
    return sum(
        consumption_for(slot) * price_for(product, slot) / 100
        for _ in range(DAYS)
        for slot in range(48)
    )


def expected_total_cost(product: str) -> float:
    return expected_unit_cost(product) + STANDING_P[product] * DAYS / 100


SOC_ENTITY = "sensor.powerwall_percentage_charged"


def add_powerwall_states(db: Database, days: int = 2) -> None:
    """Synthetic SoC series: 100% at slot 0, falling 1% per half-hour slot."""
    rows = []
    for day in range(days):
        for slot in range(48):
            ts = START + timedelta(days=day, minutes=30 * slot)
            rows.append(
                {
                    "entity_id": SOC_ENTITY,
                    "last_updated": ts,
                    "state": str(100 - slot),
                    "numeric_state": float(100 - slot),
                    "unit": "%",
                }
            )
    db.upsert_ha_states(rows)


def make_analysis_db(path) -> Database:
    db = Database(path)
    db.upsert_meter_agreements(
        [
            {
                "mpan": MPAN,
                "serial_number": SERIAL,
                "product_code": PRODUCT_A,
                "tariff_code": TARIFF_A,
                "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "valid_to": None,
                "direction": "import",
            }
        ]
    )
    readings = []
    rates = []
    for day in range(DAYS):
        for slot in range(48):
            start = START + timedelta(days=day, minutes=30 * slot)
            end = start + timedelta(minutes=30)
            readings.append(
                {
                    "mpan": MPAN,
                    "serial_number": SERIAL,
                    "interval_start": start,
                    "interval_end": end,
                    "consumption_kwh": consumption_for(slot),
                    "direction": "import",
                }
            )
            for product, tariff in TARIFFS:
                rates.append(
                    {
                        "product_code": product,
                        "tariff_code": tariff,
                        "rate_type": "unit",
                        "valid_from": start,
                        "valid_to": end,
                        "value_exc_vat": price_for(product, slot),
                        "value_inc_vat": price_for(product, slot),
                    }
                )
    for product, tariff in TARIFFS:
        rates.append(
            {
                "product_code": product,
                "tariff_code": tariff,
                "rate_type": "standing",
                "valid_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "valid_to": None,
                "value_exc_vat": STANDING_P[product],
                "value_inc_vat": STANDING_P[product],
            }
        )
    db.upsert_readings(readings)
    db.upsert_rates(rates)
    return db
