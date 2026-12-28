test_that("timestamps are normalized to UTC", {
  parsed <- octopus_parse_timestamp(c(
    "2024-01-01T00:00:00Z",
    "2024-01-01T01:00:00+01:00"
  ))
  expect_equal(parsed[[1L]], parsed[[2L]])
  expect_equal(format(parsed[[1L]], "%Y-%m-%d %H:%M:%S", tz = "UTC"), "2024-01-01 00:00:00")
  expect_error(octopus_parse_timestamp("not-a-time"), "Invalid ISO 8601")
})

test_that("meter identifiers are stable and direction-specific", {
  import_id <- octopus_meter_id("import", "mpan", "serial")
  expect_equal(import_id, octopus_meter_id("import", "mpan", "serial"))
  expect_false(import_id == octopus_meter_id("export", "mpan", "serial"))
  expect_equal(nchar(import_id), 32L)
})

test_that("meter configuration accepts complete pairs only", {
  withr::local_envvar(
    `Octopus_Import_MPAN` = "import-mpan",
    `Octopus_Import_Serial` = "import-serial",
    `Octopus_Export_MPAN` = NA,
    `Octopus_Export_Serial` = NA
  )
  config <- octopus_meter_config()
  expect_equal(names(config), "import")
  expect_equal(config$import$direction, "import")
  withr::local_envvar(`Octopus_Import_Serial` = NA)
  expect_error(octopus_meter_config(), "Both Octopus_Import_MPAN and Octopus_Import_Serial")
})

test_that("environment status and errors do not expose values", {
  withr::local_envvar(`Octopus_API_KEY` = "not-a-real-key")
  status <- octopus_env_status()
  expect_true(status[["Octopus_API_KEY"]])
  expect_false(any(grepl("not-a-real-key", capture.output(print(status)), fixed = TRUE)))
  error <- simpleError("failed for not-a-real-key and private-mpan")
  message <- octopus_safe_error(error, c("not-a-real-key", "private-mpan"))
  expect_false(grepl("not-a-real-key", message, fixed = TRUE))
  expect_false(grepl("private-mpan", message, fixed = TRUE))
  expect_equal(gregexpr("[redacted]", message, fixed = TRUE)[[1L]] |> length(), 2L)
})
