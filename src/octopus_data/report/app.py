"""Streamlit dashboard. Run with: octopus report (or streamlit run app.py)."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from octopus_data.analysis import AnalysisError, registry  # noqa: E402
from octopus_data.config import load_settings  # noqa: E402
from octopus_data.report.charts import CHART_BUILDERS, daily_usage_figure  # noqa: E402
from octopus_data.report.overview import compute_overview  # noqa: E402
from octopus_data.storage.database import Database  # noqa: E402


@st.cache_resource
def get_db(path: str) -> Database:
    return Database(path)


def show_result(module_name: str, result) -> None:
    st.write(result.summary)
    for point in result.points_of_interest:
        render = {"good": st.success, "warning": st.warning}.get(point.severity, st.info)
        render(f"**{point.title}**  \n{point.detail}")
    for name, table in result.tables.items():
        st.markdown(f"**{name.replace('_', ' ').title()}**")
        builder = CHART_BUILDERS.get((module_name, name))
        if builder is not None:
            st.plotly_chart(builder(table), width="stretch")
        with st.expander("Data"):
            st.dataframe(table, width="stretch")


def main() -> None:
    st.set_page_config(page_title="Octopus Energy Dashboard", page_icon="⚡", layout="wide")
    settings = load_settings()

    st.title("⚡ Octopus Energy Dashboard")
    st.caption(f"Database: `{settings.db_path}`")

    if not settings.db_path.exists():
        st.warning("No database found yet. Run `octopus sync` first.")
        st.stop()

    db = get_db(str(settings.db_path))
    modules = registry.all_modules()

    with st.sidebar:
        st.header("Settings")
        days = st.slider("Analysis window (days)", 7, 365, 30)

    tabs = st.tabs(["Overview"] + [module.title for module in modules] + ["Data"])
    overview_tab, module_tabs, data_tab = tabs[0], tabs[1:-1], tabs[-1]

    with overview_tab:
        try:
            overview = compute_overview(db, days)
        except AnalysisError as exc:
            st.warning(str(exc))
        else:
            cols = st.columns(4)
            cols[0].metric("Current tariff", overview["tariff_code"])
            cols[1].metric("Consumption", f"{overview['kwh']:,.0f} kWh")
            cols[2].metric("Estimated cost", f"£{overview['cost_gbp']:,.2f}")
            cols[3].metric("Avg unit price", f"{overview['avg_price_p']:.1f} p/kWh")
            st.plotly_chart(daily_usage_figure(overview["daily"]), width="stretch")

    for tab, module in zip(module_tabs, modules):
        with tab:
            params: dict = {"days": days}
            if module.name == "solar_sizing":
                cols = st.columns(4)
                params["system_size_kwp"] = cols[0].number_input(
                    "System size (kWp)", 1.0, 20.0, 4.0, 0.5
                )
                params["yield_kwh_per_kwp"] = cols[1].number_input(
                    "Yield (kWh/kWp/yr)", 800.0, 1200.0, 950.0, 10.0
                )
                params["export_rate_p"] = cols[2].number_input(
                    "Export rate (p/kWh)", 0.0, 50.0, 15.0, 1.0
                )
                install_cost = cols[3].number_input(
                    "Install cost (£, 0 = n/a)", 0.0, 100000.0, 0.0, 500.0
                )
                params["install_cost_gbp"] = install_cost or None
            elif module.name == "load_shift":
                params["flexible_fraction"] = st.slider(
                    "Flexible usage share", 0.0, 1.0, 0.2, 0.05
                )
                if st.checkbox("I have a home battery", value=False):
                    params["has_battery"] = True
                    params["battery_capacity_kwh"] = st.number_input(
                        "Battery capacity (kWh)", 1.0, 100.0, 8.0, 0.5
                    )
            elif module.name == "battery":
                source = st.selectbox(
                    "SoC data source",
                    ["ha", "tesla"],
                    format_func=lambda value: (
                        "Home Assistant (live)" if value == "ha" else "Tesla CSV import"
                    ),
                )
                params["soc_source"] = source
                if source == "ha":
                    params["soc_entity"] = st.text_input(
                        "SoC entity", "sensor.powerwall_percentage_charged"
                    )
                params["reserve_percent"] = st.number_input(
                    "Backup reserve (%)", 0.0, 100.0, 15.0, 1.0
                )
            elif module.name == "heat_pump":
                params["prefix"] = st.text_input(
                    "myVAILLANT entity prefix (optional)", ""
                )
            try:
                result = module.run(db, params)
            except AnalysisError as exc:
                st.warning(str(exc))
                continue
            show_result(module.name, result)

    with data_tab:
        st.markdown("**Recent readings**")
        readings = db.query_df(
            "SELECT interval_start, consumption_kwh FROM readings "
            "ORDER BY interval_start DESC LIMIT 500"
        )
        st.dataframe(readings, width="stretch")
        st.markdown("**Sync runs**")
        runs = db.query_df(
            "SELECT started_at, finished_at, status, details FROM sync_runs "
            "ORDER BY started_at DESC LIMIT 20"
        )
        st.dataframe(runs, width="stretch")


main()
