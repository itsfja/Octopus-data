source("source_modules.R")
source_modules()

main <- function() {
  args <- commandArgs(trailingOnly = TRUE)
  if (length(args) > 2L) {
    stop("Usage: Rscript scripts/ingest_octopus.R [from] [to]", call. = FALSE)
  }
  from <- if (length(args) >= 1L) octopus_as_utc(args[[1L]], "from") else NULL
  to <- if (length(args) >= 2L) octopus_as_utc(args[[2L]], "to") else NULL
  con <- octopus_connect()
  on.exit(octopus_disconnect(con), add = TRUE)
  redactions <- Sys.getenv(
    c(
      "Octopus_API_KEY",
      "Octopus_Import_MPAN",
      "Octopus_Import_Serial",
      "Octopus_Export_MPAN",
      "Octopus_Export_Serial"
    ),
    unset = ""
  )
  result <- tryCatch(
    octopus_ingest_octopus(con, from = from, to = to),
    error = function(e) {
      stop(octopus_safe_error(e, redactions), call. = FALSE)
    }
  )
  print(result, row.names = FALSE)
}

main()
