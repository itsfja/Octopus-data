octopus_setup_ui <- function(id) {
  ns <- shiny::NS(id)
  shiny::tagList(
    bslib::layout_columns(
      col_widths = c(6L, 6L),
      bslib::card(
        bslib::card_header("Environment status"),
        DT::DTOutput(ns("environment_table"))
      ),
      bslib::card(
        bslib::card_header("Local configuration"),
        shiny::verbatimTextOutput(ns("configuration"))
      )
    ),
    bslib::card(
      bslib::card_header("Recent ingestion runs"),
      DT::DTOutput(ns("ingestion_table"))
    ),
    bslib::card(
      bslib::card_header("Commands"),
      shiny::tags$p("Run these from the repository root. Close the app before running ingestion."),
      shiny::tags$pre(
        "Rscript scripts/ingest_octopus.R\nRscript scripts/run_app.R\nRscript scripts/run_tests.R"
      )
    )
  )
}

octopus_setup_server <- function(id, con) {
  shiny::moduleServer(id, function(input, output, session) {
    output$environment_table <- DT::renderDT({
      status <- octopus_env_status()
      data <- data.frame(
        Variable = names(status),
        Status = ifelse(status, "Set", "Not set"),
        stringsAsFactors = FALSE
      )
      DT::datatable(
        data,
        rownames = FALSE,
        options = list(dom = "t", paging = FALSE)
      )
    })
    output$configuration <- shiny::renderText({
      meter_status <- tryCatch(
        paste(names(octopus_meter_config()), collapse = ", "),
        error = function(e) conditionMessage(e)
      )
      paste(
        c(
          paste("Data directory:", octopus_data_dir()),
          paste("DuckDB:", octopus_db_path()),
          paste("Raw responses:", octopus_raw_dir()),
          paste("Configured meters:", meter_status)
        ),
        collapse = "\n"
      )
    })
    output$ingestion_table <- DT::renderDT({
      if (is.null(con())) {
        data <- data.frame(Message = "Run ingestion and restart the app to load history.")
      } else {
        data <- octopus_ingestion_history(con())
        data$run_id <- substr(data$run_id, 1L, 17L)
      }
      DT::datatable(
        data,
        rownames = FALSE,
        options = list(pageLength = 10L, scrollX = TRUE)
      )
    })
  })
}
