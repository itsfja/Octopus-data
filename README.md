# Octopus-data

A personal energy dashboard that answers questions about your Octopus Energy
electricity supply:

- **Is my tariff still the right one for me?** — compares what you actually paid
  with what your usage would have cost on other tariffs.
- **Would more solar panels pay off?** — estimates generation, self-consumption,
  export income and payback for different system sizes.
- **Could I use my tariff better?** — shows when you use power vs when it is
  expensive, and what shifting usage could save.

Everything runs **locally on your own computer**. Your data and API key never
leave your machine.

---

## What you will end up with

1. A database on your computer (a single file, e.g. `R:\OctopusData\octopus.duckdb`)
   containing your half-hourly consumption and tariff prices.
2. A command `octopus sync` that downloads the latest data (run it anytime).
3. A command `octopus report` that opens an interactive dashboard in your
   browser with graphs, comparisons and "points of interest".

The guide below assumes **no prior experience**. Follow the steps in order and
check the "You should see…" checkpoints. Windows instructions are given first
(because your data lives on `R:`); macOS/Linux alternatives are included.

---

## Step 1 — Install Python

You need **Python 3.11 or newer**.

1. Go to <https://www.python.org/downloads/> and download the installer.
2. Run it. **On Windows, tick the box "Add Python to PATH" before clicking
   Install** — this is the step people most often miss.
3. Open a **terminal**:
   - Windows: press `Win`, type `PowerShell`, press Enter.
   - macOS: open **Terminal** from Applications → Utilities.
   - Linux: press `Ctrl+Alt+T`.
4. Check Python is available. Windows:

   ```powershell
   py --version
   ```

   macOS/Linux:

   ```bash
   python3 --version
   ```

   **You should see:** `Python 3.11.x`, `3.12.x` or newer. If you get an error,
   Python is not installed correctly — repeat step 1 and make sure "Add Python
   to PATH" was ticked.

## Step 2 — Get the code

Either clone the repository (if you use Git):

```powershell
cd \
# choose a folder you like, e.g. your home directory
git clone https://github.com/itsfja/Octopus-data.git
cd Octopus-data
```

…or download it as a ZIP from
<https://github.com/itsfja/Octopus-data> (**Code → Download ZIP**), extract it,
and open a terminal **inside the extracted folder** (on Windows: hold `Shift`,
right-click the folder → "Open in Terminal").

**Checkpoint:** running `dir` (Windows) or `ls` (macOS/Linux) in this folder
shows files including `README.md`, `pyproject.toml` and `.env.example`.
All commands below are run from this folder.

## Step 3 — Create a virtual environment and install

A virtual environment (`.venv`) is an isolated Python workspace for this
project. You only do this step **once**.

**Windows (PowerShell):**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

**Windows (Command Prompt)** — use this instead if PowerShell refuses to
activate (execution policy error):

```bat
py -m venv .venv
.venv\Scripts\activate.bat
pip install -e ".[dev]"
```

**macOS/Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

**You should see:** some `Successfully installed ...` lines ending with your
package (`octopus-data`) being installed. The install pulls in DuckDB, pandas,
Streamlit and Plotly, so it may take a minute.

> **Every time you open a new terminal for this project**, re-run the activate
> line (e.g. `.venv\Scripts\Activate.ps1` on Windows) before using `octopus`.
> You do **not** need to re-run `pip install` unless the code was updated.

## Step 4 — Get your Octopus API key and account number

You need two things from Octopus:

1. **API key** — sign in to your Octopus Energy online account, open your
   account/settings pages and look for **"API access"** or **"Developer
   settings"**, then generate a key. If you cannot find it, the official docs at
   <https://developer.octopus.energy/> describe the current location. Keep the
   key private — it gives access to your account data.
2. **Account number** — formatted like `A-12345678`. It is on your electricity
   bill/statement and shown in your online account.

## Step 5 — Create your `.env` configuration file

Settings live in a file called `.env` in the project folder. It is
git-ignored, so secrets in it are never uploaded.

**Windows:**

```powershell
copy .env.example .env
notepad .env
```

**macOS/Linux:**

```bash
cp .env.example .env
nano .env   # or any editor you prefer
```

Fill in the values so it looks like this (use your real key and account number):

```ini
OCTOPUS_API_KEY=sk_live_your_real_key_here
OCTOPUS_ACCOUNT_NUMBER=A-12345678
OCTOPUS_DATA_DIR=R:\OctopusData
```

| Setting | What it is | Example |
| --- | --- | --- |
| `OCTOPUS_API_KEY` | Your secret API key from step 4 | `sk_live_...` |
| `OCTOPUS_ACCOUNT_NUMBER` | Your account number from step 4 | `A-12345678` |
| `OCTOPUS_DATA_DIR` | Folder where the database and data live | `R:\OctopusData` |
| `OCTOPUS_DB_PATH` | Optional: exact database file path. Defaults to `<data dir>\octopus.duckdb` | `R:\OctopusData\octopus.duckdb` |
| `LOG_LEVEL` | Optional: `INFO` (default) or `DEBUG` for more detail | `INFO` |
| `HA_URL` | Optional: Home Assistant address, for battery data (see below) | `http://192.168.1.50:8123` |
| `HA_TOKEN` | Optional: HA long-lived access token. Keep secret | `eyJ...` |
| `HA_ENTITIES` | Optional: comma-separated HA entity IDs to sync. Defaults to standard Powerwall sensors | `sensor.powerwall_percentage_charged,...` |

Notes:

- No quotes, no spaces around the `=`.
- The data folder is created automatically on first sync.
- Save the file and close the editor.

**Checkpoint:** run

```powershell
octopus info
```

**You should see:** your data dir and database path, `API key: set` and
`account: A-...` (your number). The key itself is never printed. If it says
`NOT set`, the `.env` file is not being read — check it is named exactly
`.env` (not `.env.txt`) and sits in the project folder, then open a **new**
terminal and try again.

## Step 6 — Download your data (first sync)

```powershell
octopus sync --from 2025-01-01
```

Replace `2025-01-01` with how far back you want to go. The first run downloads
your account details, meters, half-hourly consumption and all published tariff
prices, so it can take a few minutes. Later runs are quick and incremental:

```powershell
octopus sync
```

**You should see:** log lines for consumption and rates, then a summary like
`sync complete: 1 meter agreements, 17520 readings, 3102 rates`.

Useful options:

```powershell
octopus sync --from 2024-01-01     # backfill further history
octopus sync --consumption-days 30 # first-run window if you skip --from
octopus products --search agile    # find alternative tariffs to compare
octopus sync --extra-tariff PRODUCT_CODE:TARIFF_CODE   # track one for comparison
octopus diagnose                   # list your meters and test each consumption endpoint
```

For `--extra-tariff`, get the product code from `octopus products --search`
and the tariff code from the product's page on
<https://developer.octopus.energy/products>. Your current tariff code (shown on
the dashboard Overview tab) illustrates the format, including the region
suffix — pick the alternative that matches your region.

> **Import vs export meters (solar owners):** your account has separate import
> and export MPANs, often sharing the same physical meters. Both are synced and
> readings are tagged `import`/`export`; the analyses use your import supply by
> default, so exported solar never inflates your consumption. If one meter or
> tariff endpoint fails (e.g. an old meter), the sync now skips it with a
> warning and carries on — the summary shows an error count if anything was
> skipped.

## Step 7 — Open the dashboard

```powershell
octopus report
```

**You should see:** `Starting dashboard on http://localhost:8501`, and your
browser opens the dashboard (if not, visit <http://localhost:8501> yourself).
Keep the terminal window open while using it; press `Ctrl+C` there to stop.

What is inside:

- **Overview** — your current tariff, consumption, estimated cost and average
  price for the selected period, plus a daily usage/cost chart.
- **Tariff comparison** — what your actual usage cost on your tariff vs
  alternatives you could actually switch to. Only tariffs with complete price
  data are ranked; old tariffs from your own history and tariffs with partial
  data are labelled and excluded, so a cheap-looking tariff from 2020 can't
  produce a misleading "switch and save" recommendation.
- **Solar panel sizing** — adjust system size, yield, export rate and install
  cost; see self-consumption, export income and payback update live.
- **Load shifting opportunities** — your usage vs prices by half-hour, spend by
  price band, and estimated savings from shifting flexible usage. It first
  checks whether your usage is *already* shifted towards cheap periods (common
  if a battery does the shifting for you) and treats savings as an upper bound
  in that case. Tick **"I have a home battery"** to see what share of peak
  usage your battery could cover — an upper bound, since winter solar shortfall
  can stop it recharging fully.
- **Battery (Powerwall)** — *measured* state of charge by day, half-hour slot
  and tariff price band, from Home Assistant history (`sync-ha`) or a Tesla
  history download (`import-tesla`) — pick the source in the tab. Also shows
  daily energy totals, round-trip efficiency and outages when Tesla energy
  data is imported. Set your backup reserve to see time spent below it.
- **Heat pump (myVAILLANT)** — measured heating/hot-water electricity, heat
  output, COP, daily costs and tariff-band alignment from myPyllant's hourly
  Home Assistant statistics. No eBUS adapter is required.
- **Data** — recent raw readings and the sync-run history.

Use the **sidebar slider** to change the analysis window (7–365 days).

## Step 8 — Optional: analyses from the command line

The same analyses can run without the dashboard:

```powershell
octopus analyse --list
octopus analyse tariff_compare
octopus analyse tariffs
octopus analyse heat_pump --days 30
octopus analyse solar_sizing --set system_size_kwp=6 --set install_cost_gbp=9000
octopus analyse load_shift --days 90 --set flexible_fraction=0.3
octopus analyse load_shift --set has_battery=true --set battery_capacity_kwh=8
```

Each prints a summary, points of interest and the underlying tables.

## Optional: quarterly tariff refresh automation

`refresh-tariffs` downloads the current public Octopus catalogue for your region,
including single-rate, Economy 7 and EV day/night rates. It filters to import
tariffs paid by Direct Debit, applies the latest rates to your actual recent
usage, and saves an annualised comparison as a timestamped CSV. Your current
tariff is included even if it is no longer offered to new customers.

```powershell
octopus sync                     # refresh usage first
octopus refresh-tariffs          # default: trailing 365 days
octopus refresh-tariffs --days 180 --output exports\tariffs.csv
octopus analyse tariffs          # reprint the latest snapshot without downloading
```

By default, snapshots go to `data\tariff-refreshes\`. The CSV includes the rate
basis, coverage, availability, standing charges and annualised costs. Incomplete
rates, unavailable products and special bundle prices are not ranked. Agile and
Tracker use an average of up to 28 recent days rather than one unusual day, and
are ranked only against tariffs on the same basis.

This is a **current-rate snapshot, not a forecast**. Variable prices can change,
and a cheaper result does not mean you are eligible or that your battery schedule
matches the cheap hours. Check the product description, exit fees and eligibility
before switching. Competitor tariffs that are quote-only are **not** refreshed
automatically.

### Windows Task Scheduler (quarterly)

From the project folder, run:

```powershell
powershell -NoProfile -File .\scripts\Install-QuarterlyTariffRefresh.ps1
```

The installer registers a task for **09:00 on 1 January, 1 April, 1 July and
1 October**, then runs an initial sync and refresh so you can check it works.
The scheduled task runs `octopus sync` followed by `octopus refresh-tariffs`.
It runs as your Windows user when you are logged in; leave the PC switched on.
Logs append to `data\logs\tariff-refresh.log` and CSVs remain in
`data\tariff-refreshes\`.

Optional choices:

```powershell
# Choose a different time, and register without running immediately
powershell -NoProfile -File .\scripts\Install-QuarterlyTariffRefresh.ps1 -Time "18:30" -SkipInitialRun

# Preview without changing anything
powershell -NoProfile -File .\scripts\Install-QuarterlyTariffRefresh.ps1 -WhatIf

# Inspect or remove the task later
Get-ScheduledTask -TaskName "OctopusData Quarterly Tariff Refresh"
Unregister-ScheduledTask -TaskName "OctopusData Quarterly Tariff Refresh" -Confirm:$false
```

### macOS/Linux cron (quarterly)

Create `data/logs`, then add this to `crontab -e`, replacing the project path:

```cron
0 9 1 1,4,7 * cd /path/to/Octopus-data && .venv/bin/octopus sync && .venv/bin/octopus refresh-tariffs --days 365 >> data/logs/tariff-refresh.log 2>&1
```

---

## Optional: Powerwall battery data via Home Assistant

If you have a Tesla Powerwall already integrated with Home Assistant, you can
pull its **measured** history into the same database — real state of charge vs
your tariff's price bands, instead of estimates.

**Setup (once):**

1. In Home Assistant, click your **username** (bottom left) → **Security** →
   **Long-lived access tokens** → **Create token**. Name it `octopus-data` and
   copy the token immediately (it's shown only once).
2. Add to your `.env` (keep it secret; `.env` is never uploaded):

   ```ini
   HA_URL=http://192.168.1.50:8123
   HA_TOKEN=eyJ...your_token_here
   ```

3. Test from this PC (replace address and token):

   ```powershell
   curl.exe -H "Authorization: Bearer YOUR_TOKEN" http://192.168.1.50:8123/api/states/sensor.powerwall_percentage_charged
   ```

   **You should see:** JSON with a `state` like `50.93`. `401` means the token
   is wrong; a timeout means the PC can't reach HA (check they're on the same
   network).

**Sync and analyse:**

```powershell
octopus sync-ha                  # first run: last 7 days of HA history
octopus sync-ha --from 2026-12-01 --days 30
octopus analyse battery --set reserve_percent=15
```

- Default entities are the standard Powerwall sensors (SoC, battery/solar/grid/
  load power, backup reserve). Override with `--entities sensor.a,sensor.b` or
  `HA_ENTITIES` in `.env`.
- Later runs are incremental; run `sync-ha` regularly (add it to your routine
  below) because **HA only retains about 10 days of history by default** — the
  database keeps everything it has collected, so history builds from your first
  sync onwards.
- The dashboard gains a **Battery (Powerwall)** tab automatically, with a
  backup-reserve input.
- You can revoke the token anytime from the same HA Security page.

## Optional: Vaillant heat pump data via myVAILLANT

If you already use the **myPyllant** Home Assistant integration, no additional
Vaillant account, API key or eBUS adapter is needed. The `vaillant` group finds
the aroTHERM energy entities, temperatures and operating-state sensors by their
entity-name suffixes, then imports myPyllant's separate **(hourly)** external
statistics through Home Assistant's authenticated WebSocket API. The same HA
token is used; no token is printed or stored in the repository.

**Sync Powerwall and heat-pump history together:**

```powershell
octopus sync-ha --entities powerwall,vaillant --days 30
octopus analyse heat_pump --days 30
```

**Or sync only the heat pump:**

```powershell
octopus sync-ha --entities vaillant --days 30
```

If you have more than one myVAILLANT system, add the entity prefix to avoid
ambiguous matches:

```powershell
octopus sync-ha --entities vaillant:number38 --days 30
octopus analyse heat_pump --days 30 --set prefix=number38
```

- `powerwall` means the standard Powerwall entities, `vaillant` means discovered
  myVAILLANT entities, and `all` selects both. Explicit entity IDs still work.
  The default remains Powerwall-only, so existing setups are unchanged.
- For regular collection, set `HA_ENTITIES=powerwall,vaillant` in `.env`, or keep
  passing `--entities` to `sync-ha`. Ordinary state history is limited by HA
  Recorder retention. Long-term hourly statistics are retained longer, but only
  for periods myPyllant has actually fetched; regular syncs build the local copy.
- The analysis prefers myPyllant's external **(hourly)** statistics and calculates
  each hour from the change in cumulative `sum`. It does not treat the visible
  entity states as lifetime counters: those states are daily totals that reset
  at midnight. If hourly statistics are unavailable, the old state method is
  only a labelled fallback and may have misleading daily/tariff allocation.
- **Measured COP is heat output divided by electricity input**, not an average
  of the reported efficiency sensor. Negative cumulative-sum jumps and rows
  without a baseline are excluded and audited rather than counted as energy.
- Daily tables separate heating and hot water. Optional outdoor/flow temperature
  tables show COP by temperature band, and the profile table shows observed
  hourly slots without inventing readings for gaps.
- Cost estimates use your current tariff's historical unit rates. **Standing
  charges are excluded.** Hourly buckets are priced at their ending timestamps,
  which is approximate when the two half-hours have different rates; gaps over
  90 minutes are excluded from price matching but remain in energy
  totals. Check the `coverage` table before drawing conclusions. Adjust the gap
  with `--set max_pricing_gap_minutes=120` if appropriate.
- Override the source explicitly when needed:
  ```powershell
  octopus analyse heat_pump --days 30 --set source=statistics
  octopus analyse heat_pump --days 30 --set source=states
  ```
  The dashboard gains a **Heat pump (myVAILLANT)** tab with daily, price-band
  and coverage tables.

**If hourly statistics are missing or the report says it is using daily counter
history:** open Home Assistant → **Developer Tools → Statistics** and look for
the energy entities' names ending in **(hourly)**. Update myPyllant, refresh its
energy data, check for Vaillant API quota/service warnings, then run:

```powershell
octopus sync-ha --entities vaillant --from 2026-11-29 --days 30
octopus analyse heat_pump --days 30 --set source=statistics
```

An explicit `--from` backfill merges freshly downloaded rows without deleting
existing local history. Hourly syncs use a seven-day baseline lookback and a
26-hour incremental overlap for late corrections. Multiple statistics matching
the same role are rejected rather than double-counted.

Versions before 0.8.1 could also import reduced ordinary state history with
missing units and synthetic readings at daily chunk boundaries. The fallback
state analysis can recover missing units, but the hourly statistics above are
the preferred source.

## Optional: Tesla history CSV import (backfill)

If you downloaded your Powerwall history with **powerwall-history** (or a
similar tool), import the whole folder in one command:

```powershell
octopus import-tesla C:\Users\you\Powerwall-data
octopus analyse battery --set soc_source=tesla --days 400
```

Expected files (all optional; missing ones are skipped):

| File | Contents | How it's stored |
| --- | --- | --- |
| `battery_level_15min.csv` | `timestamp,soe` — SoC % every 15 min | `tesla_battery_level` |
| `power_5min.csv` | solar/battery/grid/home power in **watts** every 5 min | `tesla_power`, converted to **kW**; signs kept (battery negative = charging, grid positive = import) |
| `energy.csv` | per-interval energy components in **Wh** | `tesla_energy` — drives daily totals and round-trip efficiency |
| `outages.csv` | outage start/end/duration | `tesla_outages` |
| `site_info.json` | installation date, reserve, mode | `tesla_site` metadata |

- Mixed timezones (`+01:00` and `Z`) are normalised to UTC.
- Folders are searched **recursively**, so point it at the top of the download
  (e.g. `Powerwall data`) even though the CSVs live in a site-named subfolder.
  If nothing is found you'll get a warning and a non-zero exit code.
- Re-running the import is safe — it's idempotent, so re-import after a fresh
  download to extend history.
- In the dashboard's **Battery** tab, choose **SoC data source → Tesla CSV
  import** (or Home Assistant) to switch between backfill and live data.
- Round-trip efficiency is computed from Tesla's component columns and is
  **indicative** — it isn't a cell-level measurement.

## Your regular routine

Whenever you want fresh data and an updated dashboard:

```powershell
.venv\Scripts\Activate.ps1   # macOS/Linux: source .venv/bin/activate
octopus sync
octopus sync-ha              # optional: Powerwall; use --entities powerwall,vaillant for both
octopus report
```

## Updating the software

```powershell
git pull
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

(If you installed from a ZIP, download the new ZIP and replace the folder, then
re-run the `pip install` line.)

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| `'octopus' is not recognized` / `command not found` | The virtual environment is not active. Re-run the activate line from step 3. Fallback that always works: `py -m octopus_data.cli sync` (Windows) or `python3 -m octopus_data.cli sync` (macOS/Linux) instead of `octopus sync`. |
| `sync failed: No Octopus API key provided` | `.env` is missing or not read. See the checkpoint at the end of step 5. |
| `sync failed: No Octopus account number provided` | Add `OCTOPUS_ACCOUNT_NUMBER=A-...` to `.env`, or pass `--account A-...`. |
| API error `401` | Your API key was rejected — check it was copied completely into `.env`. |
| API error `404` on `/accounts/...` | The account number is wrong — check the `A-...` number on your bill. |
| Every consumption endpoint returns `404`, but rates download fine | Fixed in **0.4.3** — the consumption endpoint is `/v1/electricity-meter-points/<MPAN>/meters/<serial>/consumption/` (per the [official docs](https://docs.octopus.energy/rest/guides/endpoints/)). Update: `git pull`, `pip install -e ".[dev]"`, then re-run `octopus sync`. `octopus diagnose` should now report OK for your meters. |
| Dashboard says "No database found yet" | Run `octopus sync` first, and check `octopus info` points at the database you expect. |
| Dashboard shows little or no data | Your sync window may be too small — try `octopus sync --from 2025-01-01` and widen the sidebar slider. |
| `tariff_compare` says tariffs were excluded from ranking | They have incomplete price data, so their apparent costs would be misleading — this is expected for old tariffs. Backfill earlier with `--from` if you want them included, or track current alternatives with `--extra-tariff`. |
| `analyse tariffs` says no refreshed catalogue or current rates are incomplete | Run `octopus sync` and then `octopus refresh-tariffs`. Check `data\logs\tariff-refresh.log` for individual product errors; incomplete products are excluded rather than ranked with misleading costs. |
| `heat_pump` says core myVAILLANT history or hourly statistics are missing | Check the myPyllant integration and Developer Tools → Statistics for names ending in `(hourly)`, then run `octopus sync-ha --entities vaillant --days 30`. For multiple systems, use a prefix such as `--entities vaillant:number38` and `--set prefix=number38`. Duplicate statistics matching one role are rejected to prevent double-counting. |
| The quarterly task did not run | Open Task Scheduler and check the task history. The task runs only when your Windows user is logged in; check the PC was on and see `data\logs\tariff-refresh.log`. Re-run the installer to recreate it. |
| Tariff comparison recommends an old tariff that looks suspiciously cheap | Fixed in **0.4.4**: only switchable alternatives with complete rate data are ranked; historical and partial-data tariffs are excluded. Update: `git pull`, `pip install -e ".[dev]"`, then re-run the analysis. |
| DuckDB "lock" / IO error | Another program (another terminal, a database browser) has the database open. Close it and retry. |
| PowerShell: "running scripts is disabled" | Use Command Prompt and `.venv\Scripts\activate.bat` instead (step 3). |
| First sync is slow | Normal — it downloads half-hourly history. Later syncs only fetch recent data. |
| Sync finishes with `0 meter agreements, 0 readings` and many "skipped incomplete meter agreement" warnings | Fixed in **0.4.1** (product codes are now derived from tariff codes). Update: `git pull`, then `pip install -e ".[dev]"`, then re-run `octopus sync`. Your existing database is migrated automatically. |

## Where your data lives, and privacy

- The database is a single file: `OCTOPUS_DB_PATH` (default
  `<OCTOPUS_DATA_DIR>\octopus.duckdb`).
- `.env`, the database and all exports are **git-ignored** — they are never
  committed to GitHub.
- The dashboard binds to `localhost` only; nothing is exposed to the internet.
- To delete everything, stop the dashboard and delete the data folder and the
  project folder.

## Project layout (for the curious)

```
src/octopus_data/
├── sources/    # Octopus API client (add new data sources here)
├── storage/    # DuckDB schema and upserts
├── analysis/   # Independent analysis modules + registry
├── report/     # Streamlit dashboard + Plotly chart builders
├── sync.py     # Incremental synchronisation service
├── tariff_refresh.py  # Public rate-card refresh + CSV snapshots
└── cli.py      # The `octopus` command
scripts/
├── Install-QuarterlyTariffRefresh.ps1  # Windows quarterly task setup
└── Start-TariffRefresh.ps1             # Scheduled sync + refresh + logging
```

## License

MIT — see [LICENSE](LICENSE).
