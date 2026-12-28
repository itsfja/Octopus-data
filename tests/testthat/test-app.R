test_that("the Shiny application and its modules construct", {
  app <- octopus_app(db_path = file.path(tempdir(), "app-test.duckdb"))
  expect_s3_class(app, "shiny.appobj")
  ui <- octopus_app_ui()
  expect_true(inherits(ui, "shiny.tag") || inherits(ui, "shiny.tag.list"))
  expect_true(inherits(octopus_overview_ui("overview"), "shiny.tag.list"))
  expect_true(inherits(octopus_quality_ui("quality"), "shiny.tag.list"))
  expect_true(inherits(octopus_setup_ui("setup"), "shiny.tag.list"))
})

test_that("the Shiny server renders outputs from file-backed data", {
  db_path <- file.path(tempdir(), "shiny-server-test.duckdb")
  unlink(c(db_path, paste0(db_path, ".wal")))
  con <- octopus_connect(db_path)
  on.exit({
    if (DBI::dbIsValid(con)) {
      octopus_disconnect(con)
    }
    unlink(c(db_path, paste0(db_path, ".wal")))
  }, add = TRUE)
  starts <- as.POSIXct("2024-01-01", tz = "UTC") + seq(0, 5400, by = 1800)
  add_test_intervals(con, "import", starts, c(1, 2, 3, 4))
  octopus_disconnect(con)
  server <- function(input, output, session) {
    octopus_app_server(input, output, session, db_path)
  }
  shiny::testServer(server, {
    session$setInputs(
      `overview-dates` = as.Date(c("2024-01-01", "2024-01-01")),
      `quality-dates` = as.Date(c("2024-01-01", "2024-01-01")),
      `quality-direction` = "import",
      `quality-issues_only` = TRUE
    )
    expect_equal(output$`overview-import_energy`, "10.0 kWh")
    expect_equal(output$`overview-days_with_data`, "1")
    expect_equal(
      output$`quality-quality_summary`,
      "44 missing intervals across 1 meter-days needing attention"
    )
  })
})
