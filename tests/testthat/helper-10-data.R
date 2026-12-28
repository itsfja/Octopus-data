new_test_connection <- function() {
  con <- DBI::dbConnect(duckdb::duckdb(), dbdir = ":memory:")
  octopus_init_db(con)
  con
}

test_page <- function(starts, energy, next_page = NULL) {
  starts <- as.POSIXct(starts, tz = "UTC")
  results <- lapply(seq_along(starts), function(index) {
    list(
      consumption = energy[[index]],
      interval_start = format(starts[[index]], "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
      interval_end = format(starts[[index]] + 1800, "%Y-%m-%dT%H:%M:%SZ", tz = "UTC")
    )
  })
  list(results = results, `next` = next_page)
}

add_test_intervals <- function(con,
                               direction,
                               starts,
                               energy,
                               mpan = "test-mpan",
                               serial_number = "test-serial") {
  starts <- as.POSIXct(starts, tz = "UTC")
  meter_id <- octopus_register_meter(con, direction, mpan, serial_number)
  page <- test_page(starts, energy)
  intervals <- octopus_results_to_intervals(page$results, meter_id, "raw-test")
  octopus_upsert_intervals(con, intervals)
  meter_id
}

local_day_intervals <- function(date) {
  start <- as.POSIXct(paste(date, "00:00:00"), tz = "Europe/London")
  end <- as.POSIXct(paste(date + 1L, "00:00:00"), tz = "Europe/London")
  slots <- seq(start, end, by = 1800)
  slots[-length(slots)]
}
