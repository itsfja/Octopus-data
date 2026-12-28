octopus_quality_ui <- function(id) {
  ns <- shiny::NS(id)
  shiny::tagList(
    bslib::card(
      bslib::card_header("Coverage checks"),
      shiny::fluidRow(
        shiny::column(
          4,
          shiny::dateRangeInput(ns("dates"), "Local dates", width = "100%")
        ),
        shiny::column(
          3,
          shiny::selectInput(
            ns("direction"),
            "Direction",
            choices = c("import", "export")
          )
        ),
        shiny::column(
          5,
          shiny::checkboxInput(ns("issues_only"), "Show only meter-days needing attention", TRUE),
          shiny::textOutput(ns("quality_summary"))
        )
      )
    ),
    bslib::card(
      bslib::card_header("Interval coverage"),
      shiny::plotOutput(ns("coverage_plot"), height = "340px")
    ),
    bslib::card(
      bslib::card_header("Meter-day details"),
      DT::DTOutput(ns("quality_table"))
    )
  )
}

octopus_quality_server <- function(id, con) {
  shiny::moduleServer(id, function(input, output, session) {
    available_range <- shiny::reactive({
      shiny::req(con())
      octopus_date_range(con())
    })
    shiny::observeEvent(available_range(), {
      range <- available_range()
      shiny::updateDateRangeInput(
        session,
        "dates",
        start = range$from,
        end = range$to,
        min = range$from,
        max = range$to
      )
      directions <- octopus_available_directions(con())
      if (length(directions)) {
        shiny::updateSelectInput(
          session,
          "direction",
          choices = directions,
          selected = if (length(input$direction) == 1L && input$direction %in% directions) {
            input$direction
          } else {
            directions[[1L]]
          }
        )
      }
    })
    quality <- shiny::reactive({
      shiny::req(con())
      shiny::validate(shiny::need(length(input$dates) == 2L, "Select a date range."))
      octopus_data_quality(con(), input$dates[[1L]], input$dates[[2L]])
    })
    selected <- shiny::reactive({
      data <- quality()
      data[data$direction == input$direction, , drop = FALSE]
    })
    displayed <- shiny::reactive({
      data <- selected()
      if (isTRUE(input$issues_only)) {
        data <- data[data$quality_flag == "check", , drop = FALSE]
      }
      data
    })
    output$quality_summary <- shiny::renderText({
      data <- selected()
      sprintf(
        "%d missing intervals across %d meter-days needing attention",
        sum(data$missing_intervals),
        sum(data$quality_flag == "check")
      )
    })
    output$coverage_plot <- shiny::renderPlot({
      data <- selected()
      shiny::validate(shiny::need(nrow(data), "No meter data is available for this window."))
      ggplot2::ggplot(
        data,
        ggplot2::aes(x = energy_date, y = coverage_pct, group = meter_id, colour = meter_id)
      ) +
        ggplot2::geom_hline(yintercept = 100, linetype = "dashed", colour = "#777777") +
        ggplot2::geom_line(show.legend = FALSE) +
        ggplot2::geom_point(
          data = data[data$quality_flag == "check", , drop = FALSE],
          colour = "#b63a3a"
        ) +
        ggplot2::labs(x = NULL, y = "Expected intervals present (%)") +
        ggplot2::theme_minimal(base_size = 13)
    })
    output$quality_table <- DT::renderDT({
      data <- displayed()
      data$meter_id <- substr(data$meter_id, 1L, 12L)
      DT::datatable(
        data,
        rownames = FALSE,
        options = list(pageLength = 15L, scrollX = TRUE)
      )
    })
  })
}
