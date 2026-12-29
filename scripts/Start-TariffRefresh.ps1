param(
    [string]$ProjectDir = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"
$ProjectDir = (Resolve-Path $ProjectDir).Path
$python = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Python not found at $python."
}

$logDir = Join-Path $ProjectDir "data\logs"
$null = New-Item -ItemType Directory -Force -Path $logDir
$logFile = Join-Path $logDir "tariff-refresh.log"
Start-Transcript -Path $logFile -Append | Out-Null
try {
    Set-Location $ProjectDir
    & $python -m octopus_data.cli sync
    if ($LASTEXITCODE -ne 0) {
        throw "octopus sync failed with exit code $LASTEXITCODE."
    }
    & $python -m octopus_data.cli refresh-tariffs --days 365
    if ($LASTEXITCODE -ne 0) {
        throw "octopus refresh-tariffs failed with exit code $LASTEXITCODE."
    }
}
finally {
    Stop-Transcript | Out-Null
}
