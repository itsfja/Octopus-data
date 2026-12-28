candidates <- c(getwd(), file.path(getwd(), "..", ".."))
roots <- candidates[file.exists(file.path(candidates, "source_modules.R"))]
if (!length(roots)) {
  stop("Could not locate the project root.")
}
project_root <- normalizePath(roots[[1L]])
source(file.path(project_root, "source_modules.R"))
source_modules(file.path(project_root, "R"))
