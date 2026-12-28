octopus_archive_raw_page <- function(page_data,
                                     raw_dir,
                                     run_id,
                                     meter_id,
                                     page_number) {
  dir.create(raw_dir, recursive = TRUE, showWarnings = FALSE)
  temporary <- tempfile(tmpdir = raw_dir, fileext = ".json")
  on.exit(unlink(temporary), add = TRUE)
  jsonlite::write_json(
    page_data,
    temporary,
    auto_unbox = TRUE,
    null = "null",
    digits = NA,
    pretty = FALSE
  )
  content_hash <- digest::digest(file = temporary, algo = "sha256")
  timestamp <- format(Sys.time(), "%Y%m%dT%H%M%S", tz = "UTC")
  filename <- sprintf(
    "%s_%s_%s_page_%04d_%s.json",
    timestamp,
    run_id,
    substr(meter_id, 1L, 12L),
    page_number,
    substr(content_hash, 1L, 16L)
  )
  destination <- file.path(raw_dir, filename)
  if (file.exists(destination) || !file.rename(temporary, destination)) {
    stop("Could not archive the raw API response without overwriting a file.", call. = FALSE)
  }
  list(path = destination, content_hash = content_hash)
}

octopus_results_to_intervals <- function(results,
                                         meter_id,
                                         raw_id,
                                         ingested_at = Sys.time()) {
  if (!length(results)) {
    return(data.frame(
      meter_id = character(),
      interval_start = as.POSIXct(character(), tz = "UTC"),
      interval_end = as.POSIXct(character(), tz = "UTC"),
      local_date = as.Date(character()),
      local_minute = integer(),
      interval_seconds = integer(),
      energy_kwh = numeric(),
      quality_flag = character(),
      source = character(),
      raw_id = character(),
      ingested_at = as.POSIXct(character(), tz = "UTC")
    ))
  }
  starts <- vapply(results, function(x) {
    as.character(x$interval_start %||% NA_character_)
  }, character(1L))
  ends <- vapply(results, function(x) {
    as.character(x$interval_end %||% NA_character_)
  }, character(1L))
  energy <- vapply(results, function(x) {
    suppressWarnings(as.numeric(x$consumption %||% NA_real_))
  }, numeric(1L))
  quality <- vapply(results, function(x) {
    as.character(x$quality_flag %||% "reported")
  }, character(1L))
  interval_start <- octopus_parse_timestamp(starts)
  interval_end <- octopus_parse_timestamp(ends)
  if (any(!is.finite(energy))) {
    stop("Consumption results contain a missing or non-numeric value.", call. = FALSE)
  }
  if (any(interval_end <= interval_start)) {
    stop("Consumption results contain an invalid interval range.", call. = FALSE)
  }
  if (anyDuplicated(interval_start)) {
    stop("Consumption results contain duplicate interval starts.", call. = FALSE)
  }
  local_date <- as.Date(format(interval_start, "%Y-%m-%d", tz = "Europe/London"))
  local_minute <- as.integer(format(interval_start, "%H", tz = "Europe/London")) * 60L +
    as.integer(format(interval_start, "%M", tz = "Europe/London"))
  interval_seconds <- as.integer(round(
    as.numeric(difftime(interval_end, interval_start, units = "secs"))
  ))
  data.frame(
    meter_id = rep(meter_id, length(results)),
    interval_start = interval_start,
    interval_end = interval_end,
    local_date = local_date,
    local_minute = local_minute,
    interval_seconds = interval_seconds,
    energy_kwh = energy,
    quality_flag = quality,
    source = rep("octopus", length(results)),
    raw_id = rep(raw_id, length(results)),
    ingested_at = rep(ingested_at, length(results)),
    stringsAsFactors = FALSE
  )
}

octopus_ingest_meter <- function(con,
                                 direction,
                                 mpan,
                                 serial_number,
                                 from = NULL,
                                 to = NULL,
                                 raw_dir = octopus_raw_dir(),
                                 fetch_page = NULL,
                                 api_key = NULL,
                                 page_size = 1500L,
                                 max_pages = 10000L) {
  direction <- match.arg(direction, c("import", "export"))
  if (!nzchar(mpan) || !nzchar(serial_number)) {
    stop("MPAN and serial number are required.", call. = FALSE)
  }
  if (page_size < 1L || page_size > 1500L) {
    stop("page_size must be between 1 and 1500.", call. = FALSE)
  }
  from <- octopus_as_utc(from, "from")
  to <- octopus_as_utc(to, "to")
  if (!is.null(from) && !is.null(to) && from >= to) {
    stop("from must be earlier than to.", call. = FALSE)
  }
  meter_id <- octopus_meter_id(direction, mpan, serial_number)
  run_id <- octopus_new_id("run")
  started_at <- Sys.time()
  octopus_start_run(con, run_id, meter_id, direction, from, to, started_at)
  records_read <- 0L
  records_written <- 0L
  pages <- 0L
  key_for_redaction <- api_key %||% Sys.getenv("Octopus_API_KEY", unset = "")
  redactions <- c(key_for_redaction, mpan, serial_number)
  tryCatch({
    octopus_register_meter(con, direction, mpan, serial_number, started_at)
    if (is.null(fetch_page)) {
      key <- api_key %||% octopus_api_key()
      fetch_page <- function(path, query) {
        octopus_get_json(path, query, api_key = key)
      }
    }
    path <- octopus_consumption_path(mpan, serial_number)
    base_query <- list(order_by = "period")
    if (!is.null(from)) {
      base_query$period_from <- octopus_format_query_time(from)
    }
    if (!is.null(to)) {
      base_query$period_to <- octopus_format_query_time(to)
    }
    page <- 1L
    repeat {
      if (page > max_pages) {
        stop(sprintf("Pagination exceeded max_pages = %d.", max_pages), call. = FALSE)
      }
      query <- c(base_query, list(page = page, page_size = as.integer(page_size)))
      page_data <- fetch_page(path, query)
      results <- page_data$results %||% list()
      if (!is.list(results)) {
        stop("The API response results field is not a list.", call. = FALSE)
      }
      if (!length(results)) {
        break
      }
      raw_id <- octopus_new_id("raw")
      ingested_at <- Sys.time()
      archive <- octopus_archive_raw_page(page_data, raw_dir, run_id, meter_id, page)
      octopus_insert_raw_page(
        con,
        raw_id,
        run_id,
        meter_id,
        page,
        archive$path,
        archive$content_hash,
        length(results),
        ingested_at
      )
      intervals <- octopus_results_to_intervals(results, meter_id, raw_id, ingested_at)
      written <- octopus_upsert_intervals(con, intervals)
      records_read <- records_read + length(results)
      records_written <- records_written + written
      pages <- pages + 1L
      next_page <- page_data[["next"]]
      has_next <- !is.null(next_page) && length(next_page) == 1L &&
        !is.na(next_page) && nzchar(next_page)
      if (!has_next) {
        break
      }
      page <- page + 1L
    }
    octopus_finish_run(
      con,
      run_id,
      "completed",
      records_read,
      records_written
    )
    list(
      direction = direction,
      meter_id = meter_id,
      run_id = run_id,
      status = "completed",
      records_read = as.integer(records_read),
      records_written = as.integer(records_written),
      raw_pages = as.integer(pages)
    )
  }, error = function(e) {
    safe_message <- octopus_safe_error(e, redactions)
    try(
      octopus_finish_run(
        con,
        run_id,
        "failed",
        records_read,
        records_written,
        safe_message
      ),
      silent = TRUE
    )
    stop(safe_message, call. = FALSE)
  })
}

octopus_ingest_octopus <- function(con,
                                   directions = c("import", "export"),
                                   from = NULL,
                                   to = NULL,
                                   raw_dir = octopus_raw_dir(),
                                   fetch_page = NULL,
                                   api_key = NULL,
                                   page_size = 1500L,
                                   max_pages = 10000L) {
  directions <- match.arg(
    unique(directions),
    c("import", "export"),
    several.ok = TRUE
  )
  configs <- octopus_meter_config()
  configs <- configs[names(configs) %in% directions]
  if (!length(configs)) {
    stop("None of the requested meter directions are configured.", call. = FALSE)
  }
  summaries <- lapply(configs, function(config) {
    octopus_ingest_meter(
      con = con,
      direction = config$direction,
      mpan = config$mpan,
      serial_number = config$serial_number,
      from = from,
      to = to,
      raw_dir = raw_dir,
      fetch_page = fetch_page,
      api_key = api_key,
      page_size = page_size,
      max_pages = max_pages
    )
  })
  data.frame(
    direction = vapply(summaries, `[[`, character(1L), "direction"),
    meter_id = vapply(summaries, `[[`, character(1L), "meter_id"),
    run_id = vapply(summaries, `[[`, character(1L), "run_id"),
    status = vapply(summaries, `[[`, character(1L), "status"),
    records_read = vapply(summaries, `[[`, integer(1L), "records_read"),
    records_written = vapply(summaries, `[[`, integer(1L), "records_written"),
    raw_pages = vapply(summaries, `[[`, integer(1L), "raw_pages"),
    stringsAsFactors = FALSE
  )
}
