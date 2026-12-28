octopus_overview_ui <- function(id) {
  ns <- shiny::NS(id)
  shiny::tagList(
    bslib::layout_columns(
      col_widths = c(4L, 4L, 4L),
      bslib::value_box(
        title = "Import energy",
        value = shiny::textOutput(ns("import_energy"), inline = TRUE)
      ),
      bslib::value_box(
        title = "Export energy",
        value = shiny::textOutput(ns("export_energy"), inline = TRUE)
      ),
      bslib::value_box(
        title = "Days with data",
        value = shiny::textOutput(ns("days_with_data"), inline = TRUE)
      )
    ),
    bslib::card(
      bslib::card_header("Reporting window"),
      shiny::dateRangeInput(
        ns("dates"),
        "Local dates",
        start = Sys.Date() - 30L,
        end = Sys.Date(),
        width = "100%"
      ),
      shiny::downloadButton(ns("download_daily"), "Download daily CSV")
    ),
    bslib::card(
      bslib::card_header("Daily import and export"),
      shiny::plotOutput(ns("daily_plot"), height = "360px")
    ),
    bslib::card(
      bslib::card_header("Average half-hourly profile"),
      shiny::plotOutput(ns("profile_plot"), height = "360px")
    ),
    bslib::card(
      bslib::card_header("Daily data"),
      DT::DTOutput(ns("daily_table"))
    )
  )
}

octopus_direction_value <- function(totals, direction) {
  if (!nrow(totals) || !direction %in% totals$direction) {
    return("No data")
  }
  value <- totals$energy_kwh[[match(direction, totals$direction)]]
  sprintf("%.1f kWh", value)
}

octopus_overview_server <- function(id, con) {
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
    })
    dates <- shiny::reactive({
      shiny::validate(
        shiny::need(
          length(input$dates) == 2L && !anyNA(input$dates),
          "Select a valid date range."
        )
      )
      shiny::validate(shiny::need(input$dates[[1L]] <= input$dates[[2L]], "Invalid date range."))
      list(from = input$dates[[1L]], to = input$dates[[2L]])
    })
    daily <- shiny::reactive({
      shiny::req(con())
      range <- dates()
      octopus_daily_energy(con(), range$from, range$to)
    })
    totals <- shiny::reactive({
      shiny::req(con())
      range <- dates()
      octopus_summary(con(), range$from, range$to)
    })
    profile <- shiny::reactive({
      shiny::req(con())
      range <- dates()
      octopus_half_hourly_profile(con(), range$from, range$to)
    })
    output$import_energy <- shiny::renderText({
      octopus_direction_value(totals(), "import")
    })
    output$export_energy <- shiny::renderText({
      octopus_direction_value(totals(), "export")
    })
    output$days_with_data <- shiny::renderText({
      data <- daily()
      as.character(length(unique(data$energy_date)))
    })
    output$daily_plot <- shiny::renderPlot({
      data <- daily()
      shiny::validate(shiny::need(nrow(data), "No interval data is available for this window."))
      ggplot2::ggplot(
        data,
        ggplot2::aes(x = energy_date, y = energy_kwh, fill = direction)
      ) +
        ggplot2::geom_col(show.legend = FALSE) +
        ggplot2::facet_grid(direction ~ ., scales = "free_y") +
        ggplot2::scale_fill_manual(
          values = c(import = "#3568b8", export = "#2d8a64", generation = "#d48a22")
        ) +
        ggplot2::labs(x = NULL, y = "kWh per local day") +
        ggplot2::theme_minimal(base_size = 13)
    })
    output$profile_plot <- shiny::renderPlot({
      data <- profile()
      shiny::validate(shiny::need(nrow(data), "No interval data is available for this window."))
      ggplot2::ggplot(
        data,
        ggplot2::aes(
          x = minute_of_day,
          y = average_kwh,
          colour = direction,
          group = direction
        )
      ) +
        ggplot2::geom_line(linewidth = 0.8) +
        ggplot2::scale_x_continuous(
          breaks = seq(0L, 1440L, by = 120L),
          labels = function(x) sprintf("%02d:%02d", x %/% 60L, x %% 60L)
        ) +
        ggplot2::scale_colour_manual(
          values = c(import = "#3568b8", export = "#2d8a64", generation = "#d48a22")
        ) +
        ggplot2::labs(x = "Local time", y = "Average kWh per interval", colour = NULL) +
        ggplot2::theme_minimal(base_size = 13)
    })
    output$daily_table <- DT::renderDT({
      DT::datatable(
        daily(),
        rownames = FALSE,
        options = list(pageLength = 10L, scrollX = TRUE)
      )
    })
    output$download_daily <- shiny::downloadHandler(
      filename = function() {
        sprintf("octopus-daily-%s-to-%s.csv", dates()$from, dates()$to)
      },
      content = function(file) {
        utils::write.csv(daily(), file, row.names = FALSE, na = "")
      }
    )
  })
}
