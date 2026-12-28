octopus_as_date <- function(x, label = "date") {
  if (is.null(x)) {
    return(NULL)
  }
  value <- if (inherits(x, "POSIXct")) {
    as.Date(x, tz = "Europe/London")
  } else {
    as.Date(x)
  }
  if (length(value) != 1L || is.na(value)) {
    stop(sprintf("Invalid %s.", label), call. = FALSE)
  }
  value
}

octopus_date_filter <- function(from = NULL, to = NULL, alias = "i") {
  from <- octopus_as_date(from, "from")
  to <- octopus_as_date(to, "to")
  if (!is.null(from) && !is.null(to) && from > to) {
    stop("from must not be after to.", call. = FALSE)
  }
  local_date <- sprintf("%s.local_date", alias)
  clauses <- character()
  params <- list()
  if (!is.null(from)) {
    clauses <- c(clauses, paste(local_date, ">= ?"))
    params <- c(params, list(from))
  }
  if (!is.null(to)) {
    clauses <- c(clauses, paste(local_date, "<= ?"))
    params <- c(params, list(to))
  }
  list(
    sql = if (length(clauses)) paste("WHERE", paste(clauses, collapse = " AND ")) else "",
    params = params
  )
}

octopus_date_range <- function(con) {
  result <- DBI::dbGetQuery(
    con,
    "SELECT
      MIN(local_date) AS from_date,
      MAX(local_date) AS to_date
    FROM intervals"
  )
  if (is.na(result$from_date[[1L]])) {
    return(NULL)
  }
  list(from = as.Date(result$from_date[[1L]]), to = as.Date(result$to_date[[1L]]))
}

octopus_available_directions <- function(con) {
  result <- DBI::dbGetQuery(
    con,
    "SELECT DISTINCT m.direction
    FROM intervals i
    INNER JOIN meters m ON i.meter_id = m.meter_id
    ORDER BY m.direction"
  )
  as.character(result$direction)
}

octopus_daily_energy <- function(con, from = NULL, to = NULL) {
  filter <- octopus_date_filter(from, to)
  result <- DBI::dbGetQuery(
    con,
    sprintf(
      "SELECT
        i.local_date AS energy_date,
        m.direction,
        SUM(i.energy_kwh) AS energy_kwh,
        COUNT(*) AS interval_count,
        COUNT(DISTINCT i.meter_id) AS meter_count
      FROM intervals i
      INNER JOIN meters m ON i.meter_id = m.meter_id
      %s
      GROUP BY i.local_date, m.direction
      ORDER BY energy_date, m.direction",
      filter$sql
    ),
    params = filter$params
  )
  result$energy_date <- as.Date(result$energy_date)
  result
}

octopus_summary <- function(con, from = NULL, to = NULL) {
  filter <- octopus_date_filter(from, to)
  DBI::dbGetQuery(
    con,
    sprintf(
      "SELECT
        m.direction,
        SUM(i.energy_kwh) AS energy_kwh,
        COUNT(*) AS interval_count,
        COUNT(DISTINCT i.meter_id) AS meter_count
      FROM intervals i
      INNER JOIN meters m ON i.meter_id = m.meter_id
      %s
      GROUP BY m.direction
      ORDER BY m.direction",
      filter$sql
    ),
    params = filter$params
  )
}

octopus_half_hourly_profile <- function(con, from = NULL, to = NULL) {
  filter <- octopus_date_filter(from, to)
  result <- DBI::dbGetQuery(
    con,
    sprintf(
      "WITH localized AS (
        SELECT
          i.energy_kwh,
          m.direction,
          i.local_minute
        FROM intervals i
        INNER JOIN meters m ON i.meter_id = m.meter_id
        %s
      )
      SELECT
        local_minute AS minute_of_day,
        direction,
        AVG(energy_kwh) AS average_kwh,
        COUNT(*) AS sample_count
      FROM localized
      GROUP BY local_minute, direction
      ORDER BY local_minute, direction",
      filter$sql
    ),
    params = filter$params
  )
  result$minute_of_day <- as.integer(result$minute_of_day)
  result$interval_label <- sprintf(
    "%02d:%02d",
    result$minute_of_day %/% 60L,
    result$minute_of_day %% 60L
  )
  result[, c("interval_label", "minute_of_day", "direction", "average_kwh", "sample_count")]
}

octopus_expected_intervals <- function(dates) {
  vapply(dates, function(date) {
    start <- as.POSIXct(paste(date, "00:00:00"), tz = "Europe/London")
    end <- as.POSIXct(paste(date + 1L, "00:00:00"), tz = "Europe/London")
    as.integer(round(as.numeric(difftime(end, start, units = "secs")) / 1800))
  }, integer(1L))
}

octopus_data_quality <- function(con, from = NULL, to = NULL) {
  available <- octopus_date_range(con)
  from <- octopus_as_date(from, "from") %||% available$from
  to <- octopus_as_date(to, "to") %||% available$to
  empty <- data.frame(
    energy_date = as.Date(character()),
    meter_id = character(),
    direction = character(),
    actual_intervals = integer(),
    expected_intervals = integer(),
    missing_intervals = integer(),
    unexpected_intervals = integer(),
    invalid_duration_intervals = integer(),
    coverage_pct = numeric(),
    quality_flag = character(),
    stringsAsFactors = FALSE
  )
  if (is.null(from) || is.null(to)) {
    return(empty)
  }
  if (from > to) {
    stop("from must not be after to.", call. = FALSE)
  }
  dates <- seq(from, to, by = "day")
  meters <- DBI::dbGetQuery(
    con,
    "SELECT meter_id, direction FROM meters ORDER BY direction, meter_id"
  )
  if (!nrow(meters)) {
    return(empty)
  }
  grid <- expand.grid(
    energy_date = dates,
    meter_id = meters$meter_id,
    stringsAsFactors = FALSE
  )
  grid <- merge(grid, meters, by = "meter_id", sort = FALSE)
  filter <- octopus_date_filter(from, to)
  actual <- DBI::dbGetQuery(
    con,
    sprintf(
      "SELECT
        i.meter_id,
        i.local_date AS energy_date,
        COUNT(*) AS actual_intervals,
        SUM(CASE
          WHEN i.interval_seconds <> 30 THEN 1
          ELSE 0
        END) AS invalid_duration_intervals
      FROM intervals i
      %s
      GROUP BY i.meter_id, i.local_date",
      filter$sql
    ),
    params = filter$params
  )
  actual$energy_date <- as.Date(actual$energy_date)
  result <- merge(
    grid,
    actual,
    by = c("meter_id", "energy_date"),
    all.x = TRUE,
    sort = FALSE
  )
  result$actual_intervals[is.na(result$actual_intervals)] <- 0L
  result$invalid_duration_intervals[is.na(result$invalid_duration_intervals)] <- 0L
  expected <- octopus_expected_intervals(dates)
  names(expected) <- as.character(dates)
  result$expected_intervals <- unname(expected[as.character(result$energy_date)])
  result$missing_intervals <- pmax(
    result$expected_intervals - result$actual_intervals,
    0L
  )
  result$unexpected_intervals <- pmax(
    result$actual_intervals - result$expected_intervals,
    0L
  )
  result$coverage_pct <- round(
    100 * result$actual_intervals / result$expected_intervals,
    2
  )
  result$quality_flag <- ifelse(
    result$missing_intervals == 0L &
      result$unexpected_intervals == 0L &
      result$invalid_duration_intervals == 0L,
    "ok",
    "check"
  )
  result <- result[, names(empty)]
  result[order(result$direction, result$meter_id, result$energy_date), ]
}

octopus_ingestion_history <- function(con, limit = 50L) {
  DBI::dbGetQuery(
    con,
    "SELECT
      run_id,
      source,
      COALESCE(direction, '') AS direction,
      status,
      started_at,
      finished_at,
      records_read,
      records_written,
      COALESCE(error_message, '') AS error_message
    FROM ingestion_runs
    ORDER BY started_at DESC
    LIMIT ?",
    params = list(as.integer(limit))
  )
}
