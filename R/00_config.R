`%||%` <- function(x, y) {
  if (is.null(x)) y else x
}

octopus_data_dir <- function() {
  value <- Sys.getenv("OCTOPUS_DATA_DIR", unset = "")
  if (nzchar(value)) value else file.path("R:", "Octopus")
}

octopus_db_path <- function(data_dir = octopus_data_dir()) {
  file.path(data_dir, "duckdb", "octopus.duckdb")
}

octopus_raw_dir <- function(data_dir = octopus_data_dir()) {
  file.path(data_dir, "raw")
}

octopus_api_base_url <- function() {
  value <- Sys.getenv("OCTOPUS_API_BASE_URL", unset = "")
  if (nzchar(value)) value else "https://api.octopus.energy/v1"
}

octopus_api_key <- function() {
  value <- Sys.getenv("Octopus_API_KEY", unset = "")
  if (!nzchar(value)) {
    stop("Octopus_API_KEY is not set.", call. = FALSE)
  }
  value
}

octopus_meter_config <- function() {
  configs <- list()
  for (direction in c("import", "export")) {
    prefix <- if (direction == "import") "Octopus_Import" else "Octopus_Export"
    mpan_name <- paste0(prefix, "_MPAN")
    serial_name <- paste0(prefix, "_Serial")
    mpan <- Sys.getenv(mpan_name, unset = "")
    serial_number <- Sys.getenv(serial_name, unset = "")
    if (xor(nzchar(mpan), nzchar(serial_number))) {
      stop(sprintf("Both %s and %s must be set.", mpan_name, serial_name), call. = FALSE)
    }
    if (nzchar(mpan)) {
      configs[[direction]] <- list(
        direction = direction,
        mpan = mpan,
        serial_number = serial_number
      )
    }
  }
  if (!length(configs)) {
    stop("No import or export meter variables are set.", call. = FALSE)
  }
  configs
}

octopus_env_status <- function() {
  variables <- c(
    "Octopus_API_KEY",
    "Octopus_Import_MPAN",
    "Octopus_Import_Serial",
    "Octopus_Export_MPAN",
    "Octopus_Export_Serial",
    "OCTOPUS_DATA_DIR"
  )
  values <- Sys.getenv(variables, unset = "")
  stats::setNames(nzchar(values), variables)
}

octopus_meter_id <- function(direction, mpan, serial_number) {
  direction <- match.arg(direction, c("import", "export", "generation"))
  input <- paste(direction, mpan, serial_number, sep = "\r")
  substr(digest::digest(input, algo = "sha256"), 1L, 32L)
}

octopus_new_id <- function(prefix) {
  entropy <- list(
    time = Sys.time(),
    pid = Sys.getpid(),
    random = stats::runif(1L)
  )
  paste0(prefix, "_", substr(digest::digest(entropy, algo = "sha256"), 1L, 32L))
}

octopus_parse_timestamp <- function(x) {
  x <- as.character(x)
  if (!length(x)) {
    return(as.POSIXct(character(), tz = "UTC"))
  }
  normalized <- sub("Z$", "+0000", x)
  normalized <- sub("([+-][0-9]{2}):([0-9]{2})$", "\\1\\2", normalized)
  parsed <- suppressWarnings(
    as.POSIXct(normalized, format = "%Y-%m-%dT%H:%M:%OS%z", tz = "UTC")
  )
  if (anyNA(parsed)) {
    stop("Invalid ISO 8601 timestamp.", call. = FALSE)
  }
  parsed
}

octopus_as_utc <- function(x, label = "time") {
  if (is.null(x)) {
    return(NULL)
  }
  if (inherits(x, "POSIXct")) {
    return(as.POSIXct(x, tz = "UTC"))
  }
  if (inherits(x, "Date")) {
    return(as.POSIXct(x, tz = "UTC"))
  }
  value <- as.character(x)
  parsed <- if (grepl("T", value, fixed = TRUE)) {
    tryCatch(octopus_parse_timestamp(value), error = function(e) as.POSIXct(NA))
  } else {
    suppressWarnings(as.POSIXct(value, tz = "UTC"))
  }
  if (length(parsed) != 1L || is.na(parsed)) {
    stop(sprintf("Invalid %s value; use an ISO 8601 date or timestamp.", label), call. = FALSE)
  }
  as.POSIXct(parsed, tz = "UTC")
}

octopus_format_query_time <- function(x) {
  format(octopus_as_utc(x), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC")
}

octopus_safe_error <- function(error, redactions = character()) {
  message <- conditionMessage(error)
  redactions <- as.character(redactions)
  redactions <- redactions[!is.na(redactions) & nchar(redactions) >= 4L]
  for (value in redactions) {
    message <- gsub(value, "[redacted]", message, fixed = TRUE)
  }
  message
}
