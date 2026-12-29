"""Synthetic data builders shared by the analysis tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from octopus_data.storage.database import Database
from octopus_data.sources.vaillant import VAILLANT_ROLE_SUFFIXES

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


def add_tesla_battery_level(db: Database, days: int = 2) -> None:
    rows = []
    for day in range(days):
        for slot in range(48):
            rows.append(
                {
                    "ts": START + timedelta(days=day, minutes=30 * slot),
                    "soe": float(100 - slot),
                }
            )
    db.upsert_tesla_battery_level(rows)


def add_tesla_energy(db: Database, days: int = 2) -> None:
    """One interval row per day: 3 kWh charge, 2.7 kWh discharge (90%)."""
    rows = []
    for day in range(days):
        rows.append(
            {
                "ts": START + timedelta(days=day),
                "solar_energy_exported": 5000.0,
                "generator_energy_exported": None,
                "grid_energy_imported": 3000.0,
                "grid_services_energy_imported": None,
                "grid_services_energy_exported": None,
                "grid_energy_exported_from_solar": None,
                "grid_energy_exported_from_generator": None,
                "grid_energy_exported_from_battery": None,
                "battery_energy_exported": 2700.0,
                "battery_energy_imported_from_grid": 1000.0,
                "battery_energy_imported_from_solar": 2000.0,
                "battery_energy_imported_from_generator": None,
                "consumer_energy_imported_from_grid": 3000.0,
                "consumer_energy_imported_from_solar": 1000.0,
                "consumer_energy_imported_from_battery": 2700.0,
                "consumer_energy_imported_from_generator": None,
            }
        )
    db.upsert_tesla_energy(rows)


def add_tesla_outages(db: Database) -> None:
    db.upsert_tesla_outages(
        [
            {
                "start_ts": START + timedelta(days=1),
                "end_ts": START + timedelta(days=1, minutes=30),
                "duration_minutes": 30.0,
            }
        ]
    )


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


def add_tariff_products(
    db: Database, refreshed_at: datetime | None = None
) -> None:
    refreshed_at = refreshed_at or datetime(2026, 1, 8, tzinfo=timezone.utc)
    db.upsert_tariff_products(
        [
            {
                "product_code": product,
                "tariff_code": tariff,
                "region": "G",
                "product_name": f"Product {product[-1]}",
                "description": "Test tariff",
                "payment_method": "direct_debit_monthly",
                "structure": "single_register",
                "is_variable": False,
                "is_tracker": False,
                "is_restricted": False,
                "term_months": 12,
                "available_from": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "available_to": None,
                "refreshed_at": refreshed_at,
            }
            for product, tariff in TARIFFS
        ]
    )


def add_vaillant_states(db: Database, days: int = 2) -> None:
    rows = []
    for hour in range(days * 24 + 1):
        ts = START + timedelta(hours=hour)
        values = {
            "heating_electricity": (hour * 1000.0, "Wh"),
            "dhw_electricity": (hour * 200.0, "Wh"),
            "heating_output": (hour * 3500.0, "Wh"),
            "dhw_output": (hour * 600.0, "Wh"),
            "heating_environment": (hour * 2500.0, "Wh"),
            "dhw_environment": (hour * 400.0, "Wh"),
            "reported_efficiency": (3.5, None),
            "outdoor_temperature": (5.0 + hour % 15, "°C"),
            "flow_temperature": (30.0 + hour % 10, "°C"),
            "flow_setpoint": (35.0, "°C"),
            "energy_state": (None, None),
            "circuit_state": (None, None),
            "dhw_temperature": (45.0, "°C"),
            "dhw_setpoint": (55.0, "°C"),
        }
        for role, (value, unit) in values.items():
            rows.append(
                {
                    "entity_id": f"sensor.number38{VAILLANT_ROLE_SUFFIXES[role]}",
                    "last_updated": ts,
                    "state": "HEATING" if value is None else str(value),
                    "numeric_state": value,
                    "unit": unit,
                }
            )
    db.upsert_ha_states(rows)
