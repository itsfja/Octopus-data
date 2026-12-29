[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$ProjectDir = (Split-Path -Parent $PSScriptRoot),
    [string]$TaskName = "OctopusData Quarterly Tariff Refresh",
    [ValidatePattern('^([01]\d|2[0-3]):[0-5]\d$')]
    [string]$Time = "09:00",
    [switch]$SkipInitialRun
)

$ErrorActionPreference = "Stop"
$ProjectDir = (Resolve-Path $ProjectDir).Path
$python = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Python not found at $python. Activate the project virtualenv and install the package first."
}

$logDir = Join-Path $ProjectDir "data\logs"
$null = New-Item -ItemType Directory -Force -Path $logDir
$logFile = Join-Path $logDir "tariff-refresh.log"
$now = Get-Date
$currentQuarterMonth = 3 * [math]::Floor(($now.Month - 1) / 3) + 1
$nextMonth = $currentQuarterMonth + 3
$year = $now.Year
if ($nextMonth -gt 12) {
    $nextMonth = 1
    $year += 1
}
$timeParts = $Time.Split(":")
$start = Get-Date -Year $year -Month $nextMonth -Day 1 `
    -Hour ([int]$timeParts[0]) -Minute ([int]$timeParts[1]) -Second 0
$startBoundary = $start.ToString("yyyy-MM-ddTHH:mm:ss")
$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$wrapper = Join-Path $PSScriptRoot "Start-TariffRefresh.ps1"

$arguments = "-NoProfile -File `"$wrapper`""
$escapedArguments = [System.Security.SecurityElement]::Escape($arguments)
$escapedProject = [System.Security.SecurityElement]::Escape($ProjectDir)
$escapedUser = [System.Security.SecurityElement]::Escape($userId)
$escapedDescription = [System.Security.SecurityElement]::Escape(
    "Runs octopus sync and refresh-tariffs every January, April, July and October."
)

$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>$escapedDescription</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$startBoundary</StartBoundary>
      <ScheduleByMonth>
        <DaysOfMonth><Day>1</Day></DaysOfMonth>
        <Months><January/><April/><July/><October/></Months>
      </ScheduleByMonth>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$escapedUser</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>$escapedArguments</Arguments>
      <WorkingDirectory>$escapedProject</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

if ($PSCmdlet.ShouldProcess($TaskName, "Register quarterly scheduled task")) {
    Register-ScheduledTask -TaskName $TaskName -Xml $xml -Force | Out-Null
}

if (-not $SkipInitialRun -and $PSCmdlet.ShouldProcess("Octopus data", "Run initial sync and tariff refresh")) {
    & $wrapper -ProjectDir $ProjectDir
    if ($LASTEXITCODE -ne 0) {
        throw "Initial sync and tariff refresh failed with exit code $LASTEXITCODE."
    }
}

Write-Host "Task: $TaskName"
Write-Host "Next scheduled run: $($start.ToString('dd MMMM yyyy HH:mm'))"
Write-Host "Log: $logFile"
Write-Host "CSV snapshots: $(Join-Path $ProjectDir 'data\tariff-refreshes')"
Write-Host "The task runs when $userId is logged in. Use -SkipInitialRun to register without running now."
