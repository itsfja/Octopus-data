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

- R 4.6.2 exactly; the lockfile and verification run use this version.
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

## Zero to running on Windows

This walkthrough assumes no previous experience with R, RStudio, or Git. It uses RStudio and a ZIP download, so Git is not required. Unless a step explicitly says **Terminal**, enter R commands in the RStudio **Console** pane, normally at the bottom left.

### 1. Install R

1. Download **R 4.6.2** from the [R for Windows download page](https://cran.r-project.org/bin/windows/base/). If that page offers a newer version, select R 4.6.2 from the [previous R for Windows releases](https://cran.r-project.org/bin/windows/base/old/).
2. Run the installer with the default options, including the recommended packages.
3. Start R once to confirm that it opens. In its console, enter:

   ```r
   R.version.string
   ```

   You should see text beginning with `R version 4.6.2`. You can then close R.

The lockfile requires R 4.6.2; do not combine it with R 4.5.0 or earlier. The default R installation includes recommended packages such as `lattice`, `MASS`, `Matrix`, `mgcv`, and `nlme`. The project uses those bundled versions instead of pinning older copies that might require compilation.

### 2. Install RStudio and `renv`

1. Download and run [RStudio Desktop for Windows](https://posit.co/download/rstudio-desktop/). Install R first, as described above.
2. Open RStudio. In the **Console**, enter:

   ```r
   install.packages("renv")
   ```

3. If R asks for a CRAN mirror, choose one near you or the cloud mirror. Wait until the installation finishes without an error.

`renv` reads the project's lockfile and installs the exact package versions used by the project. You only need to install `renv` itself manually; the next step handles the other packages.

### 3. Download and open the project

1. Open [the Octopus-data repository](https://github.com/itsfja/Octopus-data) and make sure the `main` branch is selected.
2. Select **Code**, then **Download ZIP**.
3. Right-click the downloaded ZIP file and choose **Extract All**. Extract it somewhere easy to find, such as your Documents folder.
4. In RStudio, choose **File > Open Project**. Browse into the extracted folder and select `Octopus-data.Rproj`. If the ZIP created a nested folder, select the inner folder that actually contains `Octopus-data.Rproj`.
5. In the RStudio **Console**, enter:

   ```r
   getwd()
   list.files()
   ```

   The listed files should include `app.R`, `README.md`, and `scripts`. If they do not, you have opened the wrong folder; return to step 4.

6. RStudio may ask whether to restore the project library. Choose **Restore** or **Yes**. Otherwise, enter this in the **Console**:

   ```r
   renv::restore()
   ```

7. Wait for all packages to install. This can take several minutes on the first run. With R 4.6.2 and the current lockfile, packages should install as prebuilt binaries; Rtools should not be needed.
8. Confirm the restoration with:

   ```r
   renv::status()
   ```

   If packages are listed as missing, run `renv::restore()` again and read any error message before continuing.

If the log says the lockfile was generated with R 4.5.0, or tries to compile `lattice`, `MASS`, `Matrix`, `mgcv`, or `nlme`, stop: you have an older project ZIP. Download the current project and follow the lockfile-mismatch instructions in **Troubleshooting** rather than installing Rtools to compile the old packages.

### 4. Set the Windows environment variables

An environment variable is a name/value pair that Windows makes available to applications. The project reads your API key and meter details from these variables instead of storing them in source files.

If you have already set the variables listed in **Requirements**, you can skip to the check below. Otherwise:

1. Open the Windows Start menu and search for **Edit environment variables for your account**.
2. Under **User variables**, select **New**.
3. Enter each variable name exactly as shown in the **Requirements** table, with its corresponding value:
   - `Octopus_API_KEY`: your private Octopus API key.
   - `Octopus_Import_MPAN` and `Octopus_Import_Serial`: your import meter's details.
   - `Octopus_Export_MPAN` and `Octopus_Export_Serial`: your export meter's details, if available.
   - `OCTOPUS_DATA_DIR`: optional; leave unset to use `R:/Octopus`.
4. Select **OK** to save the variables, then completely close and reopen RStudio so it receives the new values.

Use the API key and meter details from your Octopus account. Do not email the key, paste it into an R script, or upload it to GitHub. Both parts of each meter pair must be set together.

The default data location is `R:/Octopus`. If your computer has no `R:` drive, set `OCTOPUS_DATA_DIR` to a writable folder instead, for example `C:\Users\YourWindowsName\Documents\OctopusData`, replacing `YourWindowsName` with your Windows account name. The project creates the `duckdb` and `raw` subfolders automatically.

Check the setup in the RStudio **Console**:

```r
source("scripts/check_setup.R")
```

The output should say `Set` for `Octopus_API_KEY` and for each meter variable you configured. `OCTOPUS_DATA_DIR` can say `Not set` when you are happy with the default `R:/Octopus`. This check reports statuses and paths only; it does not print the API key, MPANs, or serial numbers.

### 5. Run the first ingestion

1. If the dashboard is running, stop it with RStudio's **Stop** button.
2. In the RStudio **Console**, enter:

   ```r
   source("scripts/ingest_octopus.R")
   ```

3. Wait for the request to finish. A full history can take several minutes, depending on how much data Octopus holds and how quickly the API responds.
4. The console prints one result row per configured meter. `status` should be `completed`, and `records_read` shows how many intervals Octopus returned. A zero can mean that no data is available for that meter; it is not necessarily an error.
5. By default, the run creates:

   ```text
   R:/Octopus/duckdb/octopus.duckdb
   R:/Octopus/raw/*.json
   ```

   If you set `OCTOPUS_DATA_DIR`, look beneath that folder instead.

Rerunning ingestion is safe: overlapping intervals are updated rather than duplicated. Each API page is also preserved as raw JSON for diagnosis and future reprocessing.

### 6. Open the dashboard

1. In RStudio's **Files** pane, click `app.R` to open it in the editor.
2. Select **Run App** near the top of the editor.
3. A browser should open a local address beginning with `http://127.0.0.1:`. If it does not, copy the local address printed in the R console into your browser. Keep the R session running while using the app.
4. Use the tabs as follows:
   - **Overview**: choose a date range, inspect daily import/export graphs and half-hourly profiles, or download the daily CSV.
   - **Data quality**: find missing intervals and days with unusual coverage.
   - **Setup**: check variable statuses, local paths, configured meter directions, and recent ingestion runs without displaying secret values.
5. Select RStudio's **Stop** button before running ingestion again. Restart the app after ingestion to see the new data.

The app binds to `127.0.0.1`, meaning your own computer only; the launcher does not expose it to your network or the internet.

### 7. Optional: verify the installation

In the RStudio **Console**, enter:

```r
source("scripts/run_tests.R")
```

The tests use synthetic data and temporary databases. They do not call Octopus and do not need your real API key. A successful run ends with `DONE` and no failed tests.

### Troubleshooting

| Message or symptom | What to do |
| --- | --- |
| `there is no package called 'renv'` | In a fresh RStudio session, run `install.packages("renv")`, then reopen the project. |
| `Missing packages` from the setup check | Run `renv::restore()` in the Console and wait for it to finish. |
| Lockfile generated with R 4.5.0, or `make` not found while installing `lattice`, `MASS`, `Matrix`, `mgcv`, or `nlme` | Close R and download the current project ZIP, which contains the R 4.6.2 lockfile. Prefer extracting it into a new folder. If reusing the same folder, delete only the generated `renv/library` and `renv/staging` folders; keep `renv/activate.R`, `renv/settings.json`, and `renv.lock`. Reopen the project and run `renv::restore()`. Do not install Rtools to compile the old lockfile. |
| A different package genuinely requires source compilation | Confirm `R.version.string` reports R 4.6.2 and that you downloaded the current project. If so, install the matching [Rtools for Windows](https://cran.r-project.org/bin/windows/Rtools/), restart RStudio, and restore again. |
| `cannot open file 'source_modules.R'` or `scripts/...` not found | You are not in the project folder. Reopen `Octopus-data.Rproj`, then check `getwd()` and `list.files()`. |
| `Octopus_API_KEY is not set` | Add the variable through Windows as described above, then fully restart RStudio. |
| `No import or export meter variables are set` | Set a complete import or export MPAN/serial pair with the exact names in **Requirements**, then restart RStudio. |
| `DuckDB database does not exist` | Run `source("scripts/ingest_octopus.R")` once before opening the dashboard. |
| Database lock or concurrent-access error | Stop the dashboard and any other R session using the same database, then rerun ingestion. |
| HTTP 401 or 403 from Octopus | Check that the API key is correct, active, and permitted to read the configured meters. Update the Windows variable and restart RStudio. |
| HTTP 429 from Octopus | Wait a few minutes and rerun. The client already retries transient requests, but repeated runs can still encounter rate limits. |
| Export ingestion completes with zero records | Check whether Octopus exposes export data for that meter and key. The dashboard cannot invent export history that the API did not return. |
| The dashboard shows no data or old data | Check the selected dates and **Setup > Recent ingestion runs**, then stop and restart the app after ingestion. |
| `R:` is not available | Set `OCTOPUS_DATA_DIR` to a writable folder and restart RStudio. |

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
