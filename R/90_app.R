octopus_app_ui <- function() {
  bslib::page_fillable(
    shiny::uiOutput("connection_status"),
    bslib::navset_tab(
      bslib::nav_panel("Overview", octopus_overview_ui("overview")),
      bslib::nav_panel("Data quality", octopus_quality_ui("quality")),
      bslib::nav_panel("Setup", octopus_setup_ui("setup"))
    )
  )
}

octopus_app_server <- function(input, output, session, db_path = octopus_db_path()) {
  con <- shiny::reactiveVal(NULL)
  connection_error <- shiny::reactiveVal(NULL)
  shiny::observe({
    if (!file.exists(db_path)) {
      connection_error("No DuckDB database exists. Run scripts/ingest_octopus.R and restart the app.")
      return()
    }
    tryCatch({
      con(octopus_connect(db_path, read_only = TRUE))
      connection_error(NULL)
    }, error = function(e) {
      connection_error(octopus_safe_error(e))
    })
  })
  output$connection_status <- shiny::renderUI({
    message <- connection_error()
    if (!is.null(message)) {
      return(shiny::div(class = "alert alert-warning", role = "alert", message))
    }
    if (is.null(con())) {
      return(shiny::div(class = "alert alert-info", role = "status", "Opening local data..."))
    }
    NULL
  })
  session$onSessionEnded(function() {
    shiny::isolate({
      current <- con()
      if (!is.null(current)) {
        octopus_disconnect(current)
      }
    })
  })
  octopus_overview_server("overview", con)
  octopus_quality_server("quality", con)
  octopus_setup_server("setup", con)
}

octopus_app <- function(db_path = octopus_db_path()) {
  shiny::shinyApp(
    ui = octopus_app_ui(),
    server = function(input, output, session) {
      octopus_app_server(input, output, session, db_path)
    }
  )
}
