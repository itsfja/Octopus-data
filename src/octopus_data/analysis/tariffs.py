"""Annualised tariff costs using the latest refreshed Octopus rate cards."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from octopus_data.analysis.base import (
    AnalysisError,
    AnalysisModule,
    AnalysisResult,
    PointOfInterest,
)
from octopus_data.analysis.common import analysis_period, current_agreement
from octopus_data.analysis.registry import register
from octopus_data.storage.database import Database

LONDON = ZoneInfo("Europe/London")
COVERAGE_THRESHOLD = 0.98
RATE_TYPES = {
    "single_register": ("unit",),
    "dual_register": ("day_unit", "night_unit"),
    "four_rate_ev": ("day_unit", "night_unit"),
}


class Tariffs(AnalysisModule):
    name = "tariffs"
    title = "Current tariff snapshot"
    description = (
        "Annualises recent actual usage against the latest refreshed rate cards, "
        "with availability and incomplete-data safeguards."
    )

    def run(self, db: Database, params: dict[str, Any]) -> AnalysisResult:
        agreement = current_agreement(db)
        start, end = analysis_period(db, agreement, params)
        as_of = _as_of(params.get("as_of"))
        readings = db.query_df(
            """
            SELECT interval_start, consumption_kwh
            FROM readings
            WHERE mpan = ? AND serial_number = ? AND direction = ?
              AND interval_start >= ? AND interval_start < ?
            ORDER BY interval_start
            """,
            (
                agreement["mpan"],
                agreement["serial_number"],
                agreement["direction"],
                start,
                end,
            ),
        )
        if readings.empty:
            raise AnalysisError("No readings found in the analysis window.")

        products = db.query_df(
            """
            SELECT * FROM tariff_products
            WHERE refreshed_at = (SELECT MAX(refreshed_at) FROM tariff_products)
            ORDER BY product_code, tariff_code, payment_method
            """
        )
        if products.empty:
            raise AnalysisError(
                "No refreshed tariff catalogue found. Run 'octopus refresh-tariffs' first."
            )

        actual_key = (agreement["product_code"], agreement["tariff_code"])
        rows = [
            _cost_product(db, product, readings, start, end, as_of, actual_key)
            for _, product in products.iterrows()
        ]
        comparison = pd.DataFrame(rows)
        actual = comparison[
            (comparison["product_code"] == actual_key[0])
            & (comparison["tariff_code"] == actual_key[1])
            & (comparison["status"] == "ok")
        ]
        if actual.empty:
            raise AnalysisError(
                f"Current rates for {actual_key[1]} are missing or incomplete. "
                "Run 'octopus refresh-tariffs' and check the log for errors."
            )

        actual_total = float(actual.iloc[0]["total_cost_gbp"])
        actual_basis = actual.iloc[0]["rate_basis"]
        comparison["vs_current_pct"] = float("nan")
        same_basis = comparison["rate_basis"] == actual_basis
        comparison.loc[same_basis, "vs_current_pct"] = (
            (comparison.loc[same_basis, "total_cost_gbp"] - actual_total)
            / actual_total
            * 100
        )
        comparison["ranked"] = (
            (comparison["status"] == "ok")
            & (comparison["category"] == "alternative")
            & comparison["available"]
            & same_basis
        )
        comparison = comparison.sort_values(
            ["total_cost_gbp", "tariff_code"], na_position="last"
        ).reset_index(drop=True)

        period_days = max((end - start).total_seconds() / 86400, 1 / 48)
        total_kwh = float(readings["consumption_kwh"].sum())
        basis_text = (
            "Current rates"
            if actual_basis == "current_template"
            else "Trailing up-to-28-day average rates"
        )
        summary = (
            f"{basis_text} applied to your last {period_days:.1f} days "
            f"({total_kwh:,.1f} kWh), annualised. Your current tariff "
            f"({actual_key[1]}) costs £{actual_total:,.2f}/year on that basis."
        )
        alternatives = comparison[comparison["ranked"]]
        points = [
            PointOfInterest(
                title="This is a current-rate snapshot, not a forecast",
                detail=(
                    "Variable and wholesale-linked prices can change. Check eligibility, "
                    "exit fees and whether your battery schedule matches each cheap window "
                    "before switching. Quote-only competitor tariffs are not refreshed "
                    "automatically."
                ),
                severity="warning",
            )
        ]
        averaged = comparison[
            (comparison["rate_basis"] == "recent_28_day_average")
            & (comparison["status"] == "ok")
        ]
        if not averaged.empty:
            points.append(
                PointOfInterest(
                    title="Wholesale-linked tariffs use recent average rates",
                    detail=(
                        "Agile and Tracker are costed with up to 28 days of recent "
                        "prices, not one unusual day or a forecast. They are ranked only "
                        "against tariffs using the same basis."
                    ),
                )
            )
        if not alternatives.empty:
            cheapest = alternatives.iloc[0]
            cheapest_total = float(cheapest["total_cost_gbp"])
            difference = actual_total - cheapest_total
            if difference > 0:
                summary += (
                    f" Lowest-priced available alternative on usage alone: "
                    f"{cheapest['tariff_code']} at £{cheapest_total:,.2f}/year "
                    f"(£{difference:,.2f} less)."
                )
            else:
                summary += (
                    f" Your current tariff is cheaper than the lowest-priced available "
                    f"alternative ({cheapest['tariff_code']} at "
                    f"£{cheapest_total:,.2f}/year)."
                )
        else:
            summary += " No available alternatives have complete current rate data."

        excluded = comparison[
            (comparison["category"] != "current") & ~comparison["ranked"]
        ]
        if not excluded.empty:
            points.append(
                PointOfInterest(
                    title=f"{len(excluded)} products not ranked",
                    detail=(
                        "Unavailable products, incomplete current rates, missing standing "
                        "charges and special bundle pricing are excluded rather than "
                        "presented as misleadingly cheap."
                    ),
                    severity="warning",
                )
            )

        return AnalysisResult(
            module=self.name,
            title=self.title,
            summary=summary,
            tables={"comparison": comparison},
            points_of_interest=points,
        )


def _cost_product(
    db: Database,
    product: pd.Series,
    readings: pd.DataFrame,
    start: datetime,
    end: datetime,
    as_of: datetime,
    actual_key: tuple[str, str],
) -> dict[str, Any]:
    product_code = product["product_code"]
    tariff_code = product["tariff_code"]
    structure = product["structure"]
    rate_types = RATE_TYPES.get(structure, ("unit",))
    averaged = structure == "single_register" and (
        product_code.startswith("AGILE-") or _bool(product["is_tracker"])
    )
    rate_basis = "recent_28_day_average" if averaged else "current_template"
    local_start = as_of.astimezone(LONDON).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    lookback_days = 35 if averaged else 8
    window_start = local_start.astimezone(timezone.utc) - timedelta(
        days=lookback_days
    )
    window_end = local_start.astimezone(timezone.utc) + timedelta(days=8)
    placeholders = ", ".join("?" for _ in rate_types)
    rate_rows = db.query(
        f"""
        SELECT rate_type, valid_from, valid_to, value_inc_vat
        FROM rates
        WHERE product_code = ? AND tariff_code = ?
          AND rate_type IN ({placeholders}, 'standing')
          AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)
        ORDER BY valid_from
        """,
        (product_code, tariff_code, *rate_types, window_end, window_start),
    )
    night_start, night_end, night_assumed = _night_window(product)
    if averaged:
        template, template_date, template_days = _average_template(
            rate_rows, as_of, tracker=_bool(product["is_tracker"])
        )
    else:
        template, template_date = _rate_template(
            rate_rows, rate_types, structure, as_of, night_start, night_end
        )
        template_days = 1
    standing = _as_of_rate(rate_rows, "standing", as_of)

    local_slots = readings["interval_start"].dt.tz_convert(LONDON)
    slots = local_slots.dt.hour * 2 + local_slots.dt.minute // 30
    prices = slots.map(template)
    priced = prices.notna() & readings["consumption_kwh"].notna()
    coverage = float(priced.mean()) if len(readings) else 0.0
    complete_template = all(
        value is not None for value in template.values()
    ) and (not averaged or template_days >= 7)
    period_days = max((end - start).total_seconds() / 86400, 1 / 48)
    annual_kwh = float(readings["consumption_kwh"].sum()) * 365 / period_days

    status = "ok"
    if complete_template and standing == 0 and all(
        value == 0 for value in template.values()
    ):
        status = "special_pricing"
    elif not complete_template or coverage < COVERAGE_THRESHOLD:
        status = "incomplete_rates"
    elif standing is None:
        status = "missing_standing"

    energy_cost = None
    standing_cost = None
    total_cost = None
    if status == "ok":
        period_energy = float(
            (readings.loc[priced, "consumption_kwh"] * prices[priced]).sum() / 100
        )
        energy_cost = period_energy * 365 / period_days
        standing_cost = float(standing) * 365 / 100
        total_cost = energy_cost + standing_cost

    pair = (product_code, tariff_code)
    available = _available(product, as_of)
    category = (
        "current"
        if pair == actual_key
        else ("alternative" if available else "unavailable")
    )
    return {
        "product_code": product_code,
        "tariff_code": tariff_code,
        "product_name": product["product_name"],
        "category": category,
        "available": available,
        "structure": structure,
        "payment_method": product["payment_method"],
        "is_variable": _bool(product["is_variable"]),
        "is_tracker": _bool(product["is_tracker"]),
        "is_restricted": _bool(product["is_restricted"]),
        "term_months": product["term_months"],
        "status": status,
        "coverage": coverage,
        "annual_kwh": annual_kwh,
        "energy_cost_gbp": energy_cost,
        "standing_cost_gbp": standing_cost,
        "total_cost_gbp": total_cost,
        "rate_basis": rate_basis,
        "template_date": (
            template_date.date().isoformat()
            if isinstance(template_date, datetime)
            else template_date
        ),
        "template_days": template_days,
        "night_window_assumed": night_assumed,
        "description": product["description"],
        "available_from": product["available_from"],
        "available_to": product["available_to"],
    }


def _average_template(
    rows: list[tuple], as_of: datetime, *, tracker: bool
) -> tuple[dict[int, float | None], str, int]:
    local_day = as_of.astimezone(LONDON).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    dates = [local_day - timedelta(days=offset) for offset in range(1, 29)]
    if tracker:
        values = []
        used_dates = []
        for date in dates:
            timestamp = (date + timedelta(hours=12)).astimezone(timezone.utc)
            value = _as_of_rate(rows, "unit", timestamp)
            if value is not None:
                values.append(value)
                used_dates.append(date)
        if not values:
            return {slot: None for slot in range(48)}, "no recent rates", 0
        mean = sum(values) / len(values)
        label = f"{min(used_dates).date()}..{max(used_dates).date()}"
        return {slot: mean for slot in range(48)}, label, len(values)

    template: dict[int, float | None] = {}
    counts = []
    used_dates = []
    for slot in range(48):
        values = []
        for date in dates:
            timestamp = (date + timedelta(minutes=30 * slot)).astimezone(
                timezone.utc
            )
            value = _as_of_rate(rows, "unit", timestamp)
            if value is not None:
                values.append(value)
                used_dates.append(date)
        counts.append(len(values))
        template[slot] = sum(values) / len(values) if values else None
    if not used_dates:
        return template, "no recent rates", 0
    label = f"{min(used_dates).date()}..{max(used_dates).date()}"
    return template, label, min(counts)


def _rate_template(
    rows: list[tuple],
    rate_types: tuple[str, ...],
    structure: str,
    as_of: datetime,
    night_start: int,
    night_end: int,
) -> tuple[dict[int, float | None], datetime]:
    local_day = as_of.astimezone(LONDON).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    best: dict[int, float | None] = {}
    best_date = local_day
    best_coverage = -1
    offsets = sorted(range(-7, 8), key=lambda value: (abs(value), value > 0))
    for offset in offsets:
        date = local_day + timedelta(days=offset)
        template: dict[int, float | None] = {}
        for slot in range(48):
            local = date + timedelta(minutes=30 * slot)
            timestamp = local.astimezone(timezone.utc)
            rate_type = rate_types[0]
            if structure in ("dual_register", "four_rate_ev"):
                minute = slot * 30
                is_night = (
                    night_start <= minute < night_end
                    if night_start < night_end
                    else minute >= night_start or minute < night_end
                )
                rate_type = "night_unit" if is_night else "day_unit"
            template[slot] = _as_of_rate(rows, rate_type, timestamp)
        coverage = sum(value is not None for value in template.values())
        if coverage > best_coverage:
            best = template
            best_date = date
            best_coverage = coverage
        if coverage == 48:
            break
    return best, best_date


def _as_of_rate(
    rows: list[tuple], rate_type: str, timestamp: datetime
) -> float | None:
    applicable = [
        row
        for row in rows
        if row[0] == rate_type
        and row[1] <= timestamp
        and (row[2] is None or timestamp < row[2])
        and row[3] is not None
    ]
    if not applicable:
        return None
    return float(max(applicable, key=lambda row: row[1])[3])


def _night_window(product: pd.Series) -> tuple[int, int, bool]:
    structure = product["structure"]
    if structure not in ("dual_register", "four_rate_ev"):
        return 0, 0, False
    default = (
        (0, 7 * 60)
        if structure == "dual_register"
        else (23 * 60 + 30, 5 * 60 + 30)
    )
    description = product["description"]
    if not isinstance(description, str):
        description = ""
    match = re.search(
        r"between\s+(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})",
        description,
        re.IGNORECASE,
    )
    if not match:
        return default[0], default[1], True
    start = _minutes(match.group(1))
    end = _minutes(match.group(2))
    return start, end, False


def _minutes(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def _bool(value: Any) -> bool:
    return bool(value) if not pd.isna(value) else False


def _available(product: pd.Series, as_of: datetime) -> bool:
    available_from = product["available_from"]
    available_to = product["available_to"]
    if not pd.isna(available_from) and pd.Timestamp(available_from) > as_of:
        return False
    if not pd.isna(available_to) and pd.Timestamp(available_to) <= as_of:
        return False
    return True


def _as_of(value: Any) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


register(Tariffs())
