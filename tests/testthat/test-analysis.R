test_that("daily energy and summary keep import and export separate", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  starts <- as.POSIXct("2024-01-01", tz = "UTC") + seq(0, 5400, by = 1800)
  add_test_intervals(con, "import", starts, c(1, 2, 3, 4), mpan = "import-mpan")
  add_test_intervals(con, "export", starts, c(0.5, 0.5, 1, 1), mpan = "export-mpan")
  daily <- octopus_daily_energy(con, as.Date("2024-01-01"), as.Date("2024-01-01"))
  expect_equal(daily$energy_kwh[daily$direction == "import"], 10)
  expect_equal(daily$energy_kwh[daily$direction == "export"], 3)
  totals <- octopus_summary(con)
  expect_equal(totals$energy_kwh[totals$direction == "import"], 10)
  expect_equal(totals$energy_kwh[totals$direction == "export"], 3)
  profile <- octopus_half_hourly_profile(con)
  expect_equal(nrow(profile), 8L)
  expect_equal(octopus_available_directions(con), c("export", "import"))
})

test_that("DST days have the correct expected interval counts", {
  dates <- as.Date(c("2024-03-30", "2024-03-31", "2024-10-27"))
  expect_equal(octopus_expected_intervals(dates), c(48L, 46L, 50L))
  expect_length(local_day_intervals(dates[[2L]]), 46L)
  expect_length(local_day_intervals(dates[[3L]]), 50L)
})

test_that("quality checks identify a missing DST interval", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  date <- as.Date("2024-03-31")
  starts <- local_day_intervals(date)
  meter_id <- add_test_intervals(con, "import", starts, rep(1, length(starts)))
  DBI::dbExecute(
    con,
    "DELETE FROM intervals WHERE meter_id = ? AND interval_start = ?",
    params = list(meter_id, starts[[1L]])
  )
  quality <- octopus_data_quality(con, date, date)
  expect_equal(quality$expected_intervals, 46L)
  expect_equal(quality$actual_intervals, 45L)
  expect_equal(quality$missing_intervals, 1L)
  expect_equal(quality$quality_flag, "check")
  expect_equal(quality$coverage_pct, round(100 * 45 / 46, 2))
})

test_that("date filters use local rather than UTC dates", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  starts <- as.POSIXct(c(
    "2024-01-01T23:30:00Z",
    "2024-01-02T00:00:00Z"
  ), tz = "UTC")
  add_test_intervals(con, "import", starts, c(1, 2))
  daily <- octopus_daily_energy(con)
  expect_equal(as.character(daily$energy_date), c("2024-01-01", "2024-01-02"))
  expect_equal(daily$energy_kwh, c(1, 2))
})
