octopus_schema_statements <- function() {
  c(
    "CREATE TABLE IF NOT EXISTS schema_metadata (
      metadata_key VARCHAR PRIMARY KEY,
      metadata_value VARCHAR NOT NULL
    )",
    "CREATE TABLE IF NOT EXISTS ingestion_runs (
      run_id VARCHAR PRIMARY KEY,
      source VARCHAR NOT NULL,
      meter_id VARCHAR,
      direction VARCHAR,
      status VARCHAR NOT NULL,
      started_at TIMESTAMPTZ NOT NULL,
      finished_at TIMESTAMPTZ,
      period_from TIMESTAMPTZ,
      period_to TIMESTAMPTZ,
      records_read BIGINT NOT NULL DEFAULT 0,
      records_written BIGINT NOT NULL DEFAULT 0,
      error_message VARCHAR
    )",
    "CREATE TABLE IF NOT EXISTS meters (
      meter_id VARCHAR PRIMARY KEY,
      direction VARCHAR NOT NULL CHECK (direction IN ('import', 'export', 'generation')),
      mpan VARCHAR NOT NULL,
      serial_number VARCHAR NOT NULL,
      first_seen_at TIMESTAMPTZ NOT NULL,
      last_seen_at TIMESTAMPTZ NOT NULL,
      UNIQUE (direction, mpan, serial_number)
    )",
    "CREATE TABLE IF NOT EXISTS raw_pages (
      raw_id VARCHAR PRIMARY KEY,
      run_id VARCHAR NOT NULL,
      meter_id VARCHAR NOT NULL,
      page_number INTEGER NOT NULL,
      file_path VARCHAR NOT NULL,
      content_hash VARCHAR NOT NULL,
      record_count INTEGER NOT NULL,
      ingested_at TIMESTAMPTZ NOT NULL,
      UNIQUE (run_id, page_number)
    )",
    "CREATE TABLE IF NOT EXISTS intervals (
      meter_id VARCHAR NOT NULL,
      interval_start TIMESTAMPTZ NOT NULL,
      interval_end TIMESTAMPTZ NOT NULL,
      local_date DATE NOT NULL,
      local_minute INTEGER NOT NULL,
      interval_seconds INTEGER NOT NULL,
      energy_kwh DOUBLE NOT NULL,
      quality_flag VARCHAR NOT NULL,
      source VARCHAR NOT NULL,
      raw_id VARCHAR NOT NULL,
      ingested_at TIMESTAMPTZ NOT NULL,
      PRIMARY KEY (meter_id, interval_start)
    )",
    "CREATE INDEX IF NOT EXISTS intervals_start_idx ON intervals (interval_start)",
    "CREATE INDEX IF NOT EXISTS intervals_local_date_idx ON intervals (local_date)",
    "CREATE INDEX IF NOT EXISTS raw_pages_meter_idx ON raw_pages (meter_id)",
    "INSERT INTO schema_metadata (metadata_key, metadata_value)
     VALUES ('schema_version', '1')
     ON CONFLICT (metadata_key) DO NOTHING"
  )
}

octopus_init_db <- function(con) {
  for (statement in octopus_schema_statements()) {
    DBI::dbExecute(con, statement)
  }
  invisible(TRUE)
}

octopus_connect <- function(db_path = octopus_db_path(), read_only = FALSE) {
  if (read_only && !file.exists(db_path)) {
    stop("DuckDB database does not exist. Run the ingestion script first.", call. = FALSE)
  }
  if (!read_only) {
    dir.create(dirname(db_path), recursive = TRUE, showWarnings = FALSE)
  }
  con <- DBI::dbConnect(
    duckdb::duckdb(),
    dbdir = db_path,
    read_only = read_only
  )
  if (!read_only) {
    octopus_init_db(con)
  }
  con
}

octopus_disconnect <- function(con) {
  if (!is.null(con) && DBI::dbIsValid(con)) {
    DBI::dbDisconnect(con, shutdown = TRUE)
  }
  invisible(TRUE)
}

octopus_register_meter <- function(con,
                                   direction,
                                   mpan,
                                   serial_number,
                                   ingested_at = Sys.time()) {
  meter_id <- octopus_meter_id(direction, mpan, serial_number)
  DBI::dbExecute(
    con,
    "INSERT INTO meters (
      meter_id, direction, mpan, serial_number, first_seen_at, last_seen_at
    ) VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT (meter_id) DO UPDATE SET last_seen_at = excluded.last_seen_at",
    params = list(
      meter_id,
      direction,
      mpan,
      serial_number,
      ingested_at,
      ingested_at
    )
  )
  meter_id
}

octopus_start_run <- function(con,
                              run_id,
                              meter_id,
                              direction,
                              period_from = NULL,
                              period_to = NULL,
                              started_at = Sys.time()) {
  null_time <- as.POSIXct(NA, tz = "UTC")
  DBI::dbExecute(
    con,
    "INSERT INTO ingestion_runs (
      run_id, source, meter_id, direction, status, started_at, period_from, period_to
    ) VALUES (?, 'octopus', ?, ?, 'running', ?, ?, ?)",
    params = list(
      run_id,
      meter_id,
      direction,
      started_at,
      period_from %||% null_time,
      period_to %||% null_time
    )
  )
  invisible(run_id)
}

octopus_finish_run <- function(con,
                               run_id,
                               status,
                               records_read = 0L,
                               records_written = 0L,
                               error_message = NULL,
                               finished_at = Sys.time()) {
  match.arg(status, c("completed", "failed"))
  DBI::dbExecute(
    con,
    "UPDATE ingestion_runs SET
      status = ?, finished_at = ?, records_read = ?, records_written = ?, error_message = ?
    WHERE run_id = ?",
    params = list(
      status,
      finished_at,
      as.numeric(records_read),
      as.numeric(records_written),
      error_message %||% NA_character_,
      run_id
    )
  )
  invisible(TRUE)
}

octopus_insert_raw_page <- function(con,
                                    raw_id,
                                    run_id,
                                    meter_id,
                                    page_number,
                                    file_path,
                                    content_hash,
                                    record_count,
                                    ingested_at = Sys.time()) {
  DBI::dbExecute(
    con,
    "INSERT INTO raw_pages (
      raw_id, run_id, meter_id, page_number, file_path, content_hash,
      record_count, ingested_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    params = list(
      raw_id,
      run_id,
      meter_id,
      as.integer(page_number),
      file_path,
      content_hash,
      as.integer(record_count),
      ingested_at
    )
  )
  invisible(raw_id)
}

octopus_upsert_intervals <- function(con, intervals) {
  required <- c(
    "meter_id", "interval_start", "interval_end", "local_date", "local_minute",
    "interval_seconds", "energy_kwh", "quality_flag", "source", "raw_id", "ingested_at"
  )
  missing <- setdiff(required, names(intervals))
  if (length(missing)) {
    stop(sprintf("Interval data is missing columns: %s", paste(missing, collapse = ", ")), call. = FALSE)
  }
  if (!nrow(intervals)) {
    return(0L)
  }
  staging <- "_octopus_intervals_staging"
  DBI::dbWriteTable(con, staging, intervals[, required], temporary = TRUE, overwrite = TRUE)
  on.exit(
    try(DBI::dbExecute(con, sprintf("DROP TABLE IF EXISTS %s", staging)), silent = TRUE),
    add = TRUE
  )
  DBI::dbExecute(
    con,
    sprintf(
      "INSERT INTO intervals (
        meter_id, interval_start, interval_end, local_date, local_minute,
        interval_seconds, energy_kwh, quality_flag, source, raw_id, ingested_at
      )
      SELECT
        meter_id, interval_start, interval_end, local_date, local_minute,
        interval_seconds, energy_kwh, quality_flag, source, raw_id, ingested_at
      FROM %s
      ON CONFLICT (meter_id, interval_start) DO UPDATE SET
        interval_end = excluded.interval_end,
        local_date = excluded.local_date,
        local_minute = excluded.local_minute,
        interval_seconds = excluded.interval_seconds,
        energy_kwh = excluded.energy_kwh,
        quality_flag = excluded.quality_flag,
        source = excluded.source,
        raw_id = excluded.raw_id,
        ingested_at = excluded.ingested_at",
      staging
    )
  )
  as.integer(nrow(intervals))
}
