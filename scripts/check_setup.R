source("source_modules.R")
source_modules()

required <- c(
  "DBI",
  "duckdb",
  "digest",
  "httr2",
  "jsonlite",
  "shiny",
  "bslib",
  "ggplot2",
  "DT"
)
available <- vapply(required, requireNamespace, logical(1L), quietly = TRUE)
if (any(!available)) {
  stop(
    sprintf("Missing packages: %s. Run renv::restore().", paste(required[!available], collapse = ", ")),
    call. = FALSE
  )
}
status <- octopus_env_status()
print(data.frame(Variable = names(status), Status = ifelse(status, "Set", "Not set")), row.names = FALSE)
cat("Data directory:", octopus_data_dir(), "\n")
cat("DuckDB path:", octopus_db_path(), "\n")
cat("Setup check completed without displaying credential values.\n")
