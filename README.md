# Octopus Data

A local-first R pipeline and Shiny dashboard for Octopus electricity import and export data. Code is versioned in Git, while raw responses and the DuckDB database live outside the repository on a configurable data drive.

## Current scope

- Incremental, paginated Octopus consumption ingestion for configured import and export meters.
- Immutable raw JSON response archiving before curated data is written.
- Idempotent interval upserts, so rerunning an overlapping window does not create duplicates.
- DuckDB tables for schema metadata, meters, ingestion runs, raw-page lineage, and half-hourly intervals.
- Daily import/export energy, average half-hourly profiles, CSV export, and ingestion history.
- Local-date coverage checks, including 46-, 48-, and 50-interval daylight-saving days.
- A modular Shiny interface bound to loopback only.

Tariff rates, cost calculations, account agreements, solar generation, and scenario modelling are not part of this first slice. The dashboard therefore does not show estimated costs or pretend that export data is available when Octopus has not returned it.

## Requirements

- R 4.3 or newer; the verification run used R 4.5.0.
- An Octopus API key with read access to the relevant meters.
- A writable data directory. The default is `R:/Octopus`.
- The following Windows user environment variables:

| Variable | Purpose |
| --- | --- |
| `Octopus_API_KEY` | Octopus API credential; required for ingestion, not for viewing existing data. |
| `Octopus_Import_MPAN` | Import meter MPAN. |
| `Octopus_Import_Serial` | Import meter serial number. |
| `Octopus_Export_MPAN` | Export meter MPAN; optional if both export variables are unset. |
| `Octopus_Export_Serial` | Export meter serial number; must be set with the export MPAN. |
| `OCTOPUS_DATA_DIR` | Optional data-directory override; defaults to `R:/Octopus`. |

Both values in each meter pair must be set together. The current ingestion slice does not require an account number. Export history depends on what Octopus exposes for the export meter and API key.

## Install and check

Open `Octopus-data.Rproj` in RStudio, or run commands from the repository root:

```sh
Rscript -e 'renv::restore()'
Rscript scripts/check_setup.R
```

The setup check reports only whether variables are set; it never prints their values.

## Ingest data

Close the Shiny app before ingestion so DuckDB does not have concurrent read/write processes open on the same file.

```sh
Rscript scripts/ingest_octopus.R
```

With no arguments, every configured meter is requested without a time-window filter. Optional ISO dates or timestamps limit the window:

```sh
Rscript scripts/ingest_octopus.R 2024-01-01 2025-01-01
Rscript scripts/ingest_octopus.R 2025-01-01T00:00:00Z
```

Each API page is archived as JSON under the raw-data directory and registered in `raw_pages`. Interval rows are then upserted by hashed meter ID and interval start. A failed run is marked in `ingestion_runs`; a raw page remains available when parsing fails after archiving.

## Run the dashboard

```sh
Rscript scripts/run_app.R
```

The launcher uses `127.0.0.1`, not a public interface. Restart it after ingestion. The Setup tab shows environment status, local paths, configured meter directions, and recent runs without displaying credentials, MPANs, or serial numbers.

To run the app from RStudio instead, open `app.R` and use **Run App**.

## Test

```sh
Rscript scripts/run_tests.R
```

Tests use in-memory DuckDB databases, temporary raw directories, and synthetic API responses. They make no Octopus network requests and require no real credentials.

## Data layout

```text
R:/Octopus/
├── duckdb/
│   └── octopus.duckdb
└── raw/
    └── *.json
```

Set `OCTOPUS_DATA_DIR` to use another location. Back up the data directory independently of the Git repository.

### Main tables

- `schema_metadata`: schema version and future migration metadata.
- `meters`: direction, source identifiers, and first/last seen timestamps. Other tables use a hashed `meter_id`.
- `ingestion_runs`: status, optional request window, counts, timestamps, and redacted errors.
- `raw_pages`: raw-file path, content hash, page number, record count, and run lineage.
- `intervals`: UTC interval start/end, derived local date/minute and duration, kWh, quality flag, source, raw-page reference, and ingestion timestamp.

Intervals are stored as UTC-aware timestamps. Local date, local minute, and duration are derived in R using `Europe/London`, so dashboard queries need no DuckDB ICU extension or network access and DST transitions are handled explicitly.

## Security and privacy

- Do not commit `.Renviron`, `.env`, raw data, DuckDB files, or logs.
- Do not paste the API key into source files or command arguments.
- API errors and displayed run errors redact configured credential and meter values.
- Raw responses and the `meters` table still contain source identifiers; protect the data drive and its backups accordingly.
- Environment variables are available to processes running as the same Windows user. Use a dedicated secret store if another application supports one.

## Extend the project

- Add source adapters beside `R/20_octopus_client.R` and keep raw archiving independent of normalization.
- Add schema migrations through `schema_metadata` rather than rewriting existing history.
- Add reusable queries in `R/40_analysis.R` or later numbered analysis modules.
- Add Shiny UI/server module pairs and register them in `R/90_app.R`.
- Keep scenario assumptions and results in separate versioned tables so analyses are reproducible.

Likely next modules are account/agreement ingestion, actual import and export tariff rates, like-for-like cost analysis, inverter generation data, additional-solar scenarios, battery modelling, and flexible-load recommendations.
