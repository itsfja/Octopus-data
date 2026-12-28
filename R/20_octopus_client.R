octopus_get_json <- function(path,
                             query = list(),
                             api_key = octopus_api_key(),
                             base_url = octopus_api_base_url()) {
  url <- paste0(sub("/+$", "", base_url), "/", sub("^/+", "", path))
  query <- Filter(Negate(is.null), query)
  request <- httr2::request(url) |>
    httr2::req_url_query(!!!query) |>
    httr2::req_auth_basic(username = api_key, password = "") |>
    httr2::req_headers(Accept = "application/json") |>
    httr2::req_timeout(30) |>
    httr2::req_retry(max_tries = 3)
  response <- httr2::req_perform(request)
  httr2::resp_check_status(response)
  httr2::resp_body_json(response, simplifyVector = FALSE)
}

octopus_consumption_path <- function(mpan, serial_number) {
  sprintf(
    "electricity-meter-points/%s/meters/%s/consumption/",
    utils::URLencode(mpan, reserved = TRUE),
    utils::URLencode(serial_number, reserved = TRUE)
  )
}
