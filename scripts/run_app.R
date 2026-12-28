source("source_modules.R")
source_modules()

shiny::runApp(
  octopus_app(),
  host = "127.0.0.1",
  port = getOption("shiny.port"),
  launch.browser = TRUE
)
