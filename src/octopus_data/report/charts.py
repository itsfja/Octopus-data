"""Plotly chart builders for analysis tables.

Pure functions: DataFrame in, Figure out. The Streamlit app maps
``(module name, table name)`` to a builder via ``CHART_BUILDERS``; tables
without a builder are shown as plain data frames.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

FigureBuilder = Callable[[pd.DataFrame], go.Figure]

TEMPLATE = "plotly_white"


def slot_label(slot: int) -> str:
    return f"{slot // 2:02d}:{'00' if slot % 2 == 0 else '30'}"


def _style(fig: go.Figure, title: str) -> go.Figure:
    fig.update_layout(template=TEMPLATE, title=title, margin=dict(t=60, b=40))
    return fig


def tariff_comparison_figure(df: pd.DataFrame) -> go.Figure:
    if "ranked" in df.columns:
        df = df[df["ranked"] | (df["category"] == "current")]
    df = df.sort_values("total_cost_gbp")
    fig = px.bar(
        df,
        x="tariff_code",
        y="total_cost_gbp",
        color="category" if "category" in df.columns else None,
        text_auto=".2f",
        hover_data=["unit_cost_gbp", "standing_cost_gbp", "kwh", "vs_actual_pct"],
        labels={
            "tariff_code": "Tariff",
            "total_cost_gbp": "Total cost (£)",
            "vs_actual_pct": "vs actual (%)",
        },
    )
    return _style(fig, "Total cost by tariff for your actual usage")


def daily_cost_figure(df: pd.DataFrame) -> go.Figure:
    fig = px.area(df, x="day", y="unit_cost_gbp", labels={"day": "Day", "unit_cost_gbp": "Unit cost (£)"})
    return _style(fig, "Daily unit cost on your current tariff")


def daily_usage_figure(df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_bar(x=df["day"], y=df["kwh"], name="kWh", marker_color="#9ecae1")
    fig.add_trace(
        go.Scatter(
            x=df["day"],
            y=df["cost_gbp"],
            name="Cost (£)",
            yaxis="y2",
            line=dict(color="#de2d26"),
        )
    )
    fig.update_layout(
        yaxis=dict(title="kWh"),
        yaxis2=dict(title="£", overlaying="y", side="right"),
    )
    return _style(fig, "Daily consumption and cost")


def solar_monthly_figure(df: pd.DataFrame) -> go.Figure:
    fig = px.bar(
        df,
        x="month",
        y=["generation_kwh", "self_consumed_kwh", "exported_kwh", "load_kwh"],
        barmode="group",
        labels={"month": "Month", "value": "kWh", "variable": ""},
    )
    return _style(fig, "Monthly generation vs consumption")


def solar_profile_figure(df: pd.DataFrame) -> go.Figure:
    labels = [slot_label(slot) for slot in df["slot"]]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=labels, y=df["avg_load_kwh"], name="Your usage"))
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=df["avg_generation_kwh"],
            name="Solar generation",
            fill="tozeroy",
        )
    )
    fig.update_layout(xaxis_title="Half-hour slot", yaxis_title="Avg kWh per half-hour")
    return _style(fig, "Average day: usage vs solar generation")


def load_shift_profile_figure(df: pd.DataFrame) -> go.Figure:
    labels = [slot_label(slot) for slot in df["slot"]]
    fig = go.Figure()
    fig.add_bar(x=labels, y=df["avg_kwh"], name="Avg kWh", marker_color="#9ecae1")
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=df["avg_price_p"],
            name="Avg price (p/kWh)",
            yaxis="y2",
            line=dict(color="#de2d26"),
        )
    )
    fig.update_layout(
        xaxis_title="Half-hour slot",
        yaxis=dict(title="Avg kWh"),
        yaxis2=dict(title="p/kWh", overlaying="y", side="right"),
    )
    return _style(fig, "When you use power vs when it is expensive")


def load_shift_bands_figure(df: pd.DataFrame) -> go.Figure:
    df = df.copy()
    df["price_band"] = df.apply(
        lambda row: f"{row['min_price_p']:.1f}–{row['max_price_p']:.1f} p", axis=1
    )
    fig = px.bar(
        df,
        x="price_band",
        y="spend_share",
        text_auto=".1%",
        hover_data=["kwh", "cost_gbp"],
        labels={"price_band": "Price band", "spend_share": "Share of spend"},
    )
    fig.update_yaxes(tickformat=".0%")
    fig.update_traces(marker_color="#1f77b4")
    return _style(fig, "Share of spend by price band")


def battery_daily_figure(df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df["day"], y=df["max_soe"], name="Max SoC %"))
    fig.add_trace(go.Scatter(x=df["day"], y=df["avg_soe"], name="Avg SoC %"))
    fig.add_trace(go.Scatter(x=df["day"], y=df["min_soe"], name="Min SoC %"))
    fig.update_layout(yaxis=dict(title="SoC %", range=[0, 100]), xaxis_title="Day")
    return _style(fig, "Daily battery state of charge")


def battery_profile_figure(df: pd.DataFrame) -> go.Figure:
    labels = [slot_label(slot) for slot in df["slot"]]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=labels, y=df["avg_soe"], name="Avg SoC %"))
    fig.add_trace(
        go.Scatter(
            x=labels, y=df["min_soe"], name="Min SoC %", line=dict(dash="dash")
        )
    )
    fig.update_layout(
        yaxis=dict(title="SoC %", range=[0, 100]), xaxis_title="Half-hour slot"
    )
    return _style(fig, "Average day: battery state of charge")


def battery_bands_figure(df: pd.DataFrame) -> go.Figure:
    df = df.copy()
    df["price_band"] = df.apply(
        lambda row: f"{row['min_price_p']:.1f}–{row['max_price_p']:.1f} p", axis=1
    )
    fig = px.bar(
        df,
        x="price_band",
        y="avg_soe",
        text_auto=".0f",
        hover_data=["min_soe", "samples"],
        labels={"price_band": "Price band", "avg_soe": "Avg SoC %"},
    )
    fig.update_yaxes(range=[0, 100])
    fig.update_traces(marker_color="#2ca02c")
    return _style(fig, "Average SoC by tariff price band")


def battery_energy_figure(df: pd.DataFrame) -> go.Figure:
    fig = px.bar(
        df,
        x="day",
        y=["charge_kwh", "discharge_kwh", "solar_kwh", "grid_import_kwh", "home_kwh"],
        barmode="group",
        labels={"day": "Day", "value": "kWh", "variable": ""},
    )
    return _style(fig, "Daily energy: battery charge/discharge, solar, grid, home")


def heat_pump_daily_figure(df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_bar(x=df["day"], y=df["total_electricity_kwh"], name="Electricity")
    fig.add_bar(x=df["day"], y=df["total_output_kwh"], name="Heat output")
    fig.add_trace(
        go.Scatter(
            x=df["day"],
            y=df["combined_cop"],
            name="Combined COP",
            yaxis="y2",
            line=dict(color="#de2d26"),
        )
    )
    fig.update_layout(
        barmode="group",
        yaxis=dict(title="kWh"),
        yaxis2=dict(title="COP", overlaying="y", side="right"),
    )
    return _style(fig, "Daily heat-pump electricity, heat output and COP")


def heat_pump_bands_figure(df: pd.DataFrame) -> go.Figure:
    fig = px.bar(
        df,
        x="price_band",
        y="electricity_kwh",
        text_auto=".1f",
        hover_data=["cost_gbp", "energy_share_pct", "samples"],
        labels={
            "price_band": "Tariff price band",
            "electricity_kwh": "Electricity (kWh)",
        },
    )
    fig.update_traces(marker_color="#1f77b4")
    return _style(fig, "Heat-pump electricity by tariff price band")


CHART_BUILDERS: dict[tuple[str, str], FigureBuilder] = {
    ("battery", "daily"): battery_daily_figure,
    ("battery", "profile"): battery_profile_figure,
    ("battery", "bands"): battery_bands_figure,
    ("battery", "energy_daily"): battery_energy_figure,
    ("tariff_compare", "comparison"): tariff_comparison_figure,
    ("tariff_compare", "daily_actual"): daily_cost_figure,
    ("solar_sizing", "monthly"): solar_monthly_figure,
    ("solar_sizing", "profile"): solar_profile_figure,
    ("load_shift", "profile"): load_shift_profile_figure,
    ("load_shift", "bands"): load_shift_bands_figure,
    ("heat_pump", "daily"): heat_pump_daily_figure,
    ("heat_pump", "price_bands"): heat_pump_bands_figure,
}
