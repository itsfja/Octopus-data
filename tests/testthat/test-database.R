test_that("schema creation is repeatable", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  expect_error(octopus_init_db(con), NA)
  version <- DBI::dbGetQuery(
    con,
    "SELECT metadata_value FROM schema_metadata WHERE metadata_key = 'schema_version'"
  )
  expect_equal(version$metadata_value, "1")
})

test_that("interval upserts update existing values without duplicates", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  start <- as.POSIXct("2024-01-01", tz = "UTC")
  meter_id <- add_test_intervals(con, "import", start, 1)
  intervals <- octopus_results_to_intervals(
    test_page(start, 2)$results,
    meter_id,
    "raw-test-2"
  )
  octopus_upsert_intervals(con, intervals)
  result <- DBI::dbGetQuery(con, "SELECT energy_kwh FROM intervals")
  expect_equal(nrow(result), 1L)
  expect_equal(result$energy_kwh, 2)
})

test_that("file-backed connections persist data", {
  db_path <- file.path(tempdir(), "octopus-test.duckdb")
  unlink(db_path)
  con <- octopus_connect(db_path)
  add_test_intervals(con, "import", as.POSIXct("2024-01-01", tz = "UTC"), 1)
  octopus_disconnect(con)
  read_con <- octopus_connect(db_path, read_only = TRUE)
  on.exit({
    octopus_disconnect(read_con)
    unlink(db_path)
  }, add = TRUE)
  expect_equal(DBI::dbGetQuery(read_con, "SELECT COUNT(*) AS n FROM intervals")$n, 1L)
  expect_error(octopus_connect(file.path(tempdir(), "missing.duckdb"), read_only = TRUE), "does not exist")
})
