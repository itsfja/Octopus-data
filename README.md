# Octopus-data

Consume, store, analyse and visualise your Octopus Energy electricity data —
with a view to answering questions like *is my tariff right for me?*, *would
more solar panels pay off?* and *how could I use my tariff better?*.

## Architecture

The project is deliberately modular, in four layers:

```
src/octopus_data/
├── config.py      # Settings from environment / .env
├── logging.py     # Logging setup
├── cli.py         # `octopus` command line entry point
├── sources/       # Ingestion adapters: Octopus API, CSV, solar, weather, ...
├── storage/       # DuckDB storage: schema and normalized tables
├── analysis/      # Independent analysis modules (registry-based)
└── report/        # Presentation: Streamlit dashboard, exported reports
```

- **Sources** each produce normalized tables; adding a data provider means
  adding one adapter, not changing the rest.
- **Storage** is DuckDB: raw JSON landing zone plus normalized tables
  (`readings`, `rates`, `products`), with idempotent upserts.
- **Analysis** modules answer one question each (`tariff_compare`,
  `solar_sizing`, `load_shift`, ...). New question = new module.
- **Report** only consumes analysis outputs, so front ends can change
  independently of the data logic.

## Roadmap

1. **Scaffold** (merged): package layout, config, CLI, tests, CI.
2. **Ingestion** (merged): Octopus API client, backfill + incremental sync, `octopus sync`.
3. **Analysis** (merged): module registry + tariff comparison, solar sizing, load shifting.
4. **Reporting** (this PR): Streamlit dashboard with graphs and points of interest.
5. **Hardening**: full test suite, docs, scheduled refresh script.

## Setup (local machine)

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env          # Windows: copy .env.example .env
# edit .env: add your Octopus API key and set OCTOPUS_DATA_DIR (e.g. R:\OctopusData)
```

Configuration is via environment variables (see `.env.example`):

| Variable                 | Default               | Purpose                          |
| ------------------------ | --------------------- | -------------------------------- |
| `OCTOPUS_API_KEY`        | —                     | Octopus Energy API key (secret)  |
| `OCTOPUS_ACCOUNT_NUMBER` | —                     | Account number (e.g. `A-12345678`) |
| `OCTOPUS_DATA_DIR`       | `./data`              | Data directory (e.g. `R:\...`)   |
| `OCTOPUS_DB_PATH`        | `<data_dir>/octopus.duckdb` | DuckDB database file      |
| `LOG_LEVEL`              | `INFO`                | Logging verbosity                |

`.env`, the DuckDB file and all exports are gitignored — data and secrets
stay on your machine.

## Usage

```bash
octopus --version
octopus info       # show config and data locations (never prints the API key)
octopus sync       # sync account, consumption and tariff data into DuckDB
```

## Syncing data

`octopus sync` pulls your account details, meter agreements, half-hourly
consumption and tariff rates (unit rates + standing charges) from the Octopus
API into DuckDB. Tables: `meter_agreements`, `readings`, `rates`, `sync_state`,
`sync_runs`.

- **First run** fetches all published rates and the last 7 days of consumption
  (`--consumption-days` to change).
- **Later runs** are incremental: each meter/tariff has a high-water mark in
  `sync_state`, and the last 2 days (`--overlap-days`) are re-fetched to catch
  late-arriving data. Upserts make this idempotent.
- **Backfill** further history with `octopus sync --from 2025-01-01`.
- Use `octopus sync --account A-12345678` to override the configured account.
- **Track alternative tariffs** for comparison with
  `octopus sync --extra-tariff PRODUCT_CODE:TARIFF_CODE` (repeatable). Find
  product codes with `octopus products --search agile`; tariff codes are listed
  on the product pages at https://developer.octopus.energy.

## Analysis

```bash
octopus analyse --list                                  # available modules
octopus analyse tariff_compare                          # actual vs tracked tariffs
octopus analyse solar_sizing --set system_size_kwp=6 --set install_cost_gbp=9000
octopus analyse load_shift --days 90 --set flexible_fraction=0.3
```

Each module returns a summary, tables (for charts) and points of interest.
Modules register themselves in `analysis/registry.py`'s registry, so new
analyses are additive. Current modules:

- **tariff_compare** — costs your actual consumption under every tariff in the
  `rates` table (unit + standing charges) and ranks them against your current
  tariff. Track alternatives via `--extra-tariff` to compare properly.
- **solar_sizing** — estimates generation, self-consumption, export income and
  payback for a candidate PV system. Uses a typical UK generation profile, not
  roof-specific modelling; treat as indicative.
- **load_shift** — spend by price band, your most expensive half-hour slots,
  and estimated savings from moving flexible usage to cheaper periods.

## Dashboard

```bash
octopus report            # serves http://localhost:8501
octopus report --port 8502
```

A local Streamlit dashboard on the same analysis registry — data never leaves
your machine:

- **Overview** — current tariff, consumption, estimated cost and average price
  KPIs, plus a daily usage/cost chart.
- **One tab per analysis module** — summary, colour-coded points of interest,
  interactive Plotly charts and the underlying tables. Solar system size,
  yield, export rate, install cost and flexible-usage share are adjustable in
  the UI; the analysis window is a sidebar slider.
- **Data** — recent readings and sync-run history.

Chart builders live in `report/charts.py` as pure DataFrame → Figure functions
mapped by `(module, table)`, so new charts need no Streamlit changes.

## Development

```bash
pip install -e ".[dev]"
pytest
```

CI runs the test suite on Python 3.11 and 3.12 for every PR.

## License

MIT — see [LICENSE](LICENSE).
