test_that("pagination archives raw pages and reruns are idempotent", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  raw_dir <- tempfile("octopus-raw-")
  starts <- as.POSIXct("2024-01-01", tz = "UTC") + c(0, 1800, 3600)
  pages <- list(
    test_page(starts[1:2], c(0.5, 0.6), "https://api.octopus.energy/next"),
    test_page(starts[3L], 0.7)
  )
  calls <- 0L
  fetch_page <- function(path, query) {
    calls <<- calls + 1L
    expect_equal(query$page, calls)
    expect_equal(query$page_size, 2L)
    pages[[calls]]
  }
  result <- octopus_ingest_meter(
    con,
    "import",
    "private-mpan",
    "private-serial",
    raw_dir = raw_dir,
    fetch_page = fetch_page,
    page_size = 2L
  )
  expect_equal(result$status, "completed")
  expect_equal(result$records_read, 3L)
  expect_equal(result$records_written, 3L)
  expect_equal(result$raw_pages, 2L)
  expect_length(list.files(raw_dir, pattern = "\\.json$"), 2L)
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM intervals")$n, 3L)
  calls <- 0L
  second <- octopus_ingest_meter(
    con,
    "import",
    "private-mpan",
    "private-serial",
    raw_dir = raw_dir,
    fetch_page = fetch_page,
    page_size = 2L
  )
  expect_equal(second$records_written, 3L)
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM intervals")$n, 3L)
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM raw_pages")$n, 4L)
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM ingestion_runs WHERE status = 'completed'")$n, 2L)
})

test_that("malformed results fail the run after preserving the raw page", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  raw_dir <- tempfile("octopus-raw-")
  page <- list(
    results = list(list(
      interval_start = "2024-01-01T00:00:00Z",
      interval_end = "2024-01-01T00:30:00Z"
    )),
    `next` = NULL
  )
  expect_error(
    octopus_ingest_meter(
      con,
      "export",
      "private-export-mpan",
      "private-export-serial",
      raw_dir = raw_dir,
      fetch_page = function(path, query) page
    ),
    "missing or non-numeric"
  )
  expect_equal(DBI::dbGetQuery(con, "SELECT status FROM ingestion_runs")$status, "failed")
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM raw_pages")$n, 1L)
  expect_length(list.files(raw_dir, pattern = "\\.json$"), 1L)
  error_message <- DBI::dbGetQuery(con, "SELECT error_message FROM ingestion_runs")$error_message
  expect_false(grepl("private-export-mpan", error_message, fixed = TRUE))
})

test_that("optional time windows are passed to the API", {
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  captured <- NULL
  result <- octopus_ingest_meter(
    con,
    "import",
    "mpan",
    "serial",
    from = "2024-01-01",
    to = "2024-01-02T00:00:00Z",
    raw_dir = tempfile("octopus-raw-"),
    fetch_page = function(path, query) {
      captured <<- query
      list(results = list(), `next` = NULL)
    }
  )
  expect_equal(result$records_read, 0L)
  expect_equal(captured$period_from, "2024-01-01T00:00:00Z")
  expect_equal(captured$period_to, "2024-01-02T00:00:00Z")
})

test_that("all configured meters are ingested through the top-level wrapper", {
  withr::local_envvar(
    `Octopus_Import_MPAN` = "import-mpan",
    `Octopus_Import_Serial` = "import-serial",
    `Octopus_Export_MPAN` = "export-mpan",
    `Octopus_Export_Serial` = "export-serial"
  )
  con <- new_test_connection()
  on.exit(octopus_disconnect(con), add = TRUE)
  start <- as.POSIXct("2024-01-01", tz = "UTC")
  fetch_page <- function(path, query) {
    energy <- if (grepl("import-mpan", path, fixed = TRUE)) 1 else 2
    test_page(start, energy)
  }
  result <- octopus_ingest_octopus(
    con,
    raw_dir = tempfile("octopus-raw-"),
    fetch_page = fetch_page
  )
  expect_equal(result$direction, c("import", "export"))
  expect_equal(result$records_read, c(1L, 1L))
  expect_equal(result$status, c("completed", "completed"))
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM intervals")$n, 2L)
  expect_equal(DBI::dbGetQuery(con, "SELECT COUNT(*) AS n FROM meters")$n, 2L)
})
