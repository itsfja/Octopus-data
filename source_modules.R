source_modules <- function(path = "R", envir = parent.frame()) {
  files <- sort(list.files(path, pattern = "\\.[Rr]$", full.names = TRUE))
  for (file in files) {
    sys.source(file, envir = envir)
  }
  invisible(files)
}
