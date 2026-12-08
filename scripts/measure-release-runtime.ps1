param(
    [string]$Executable = "frontend\src-tauri\target\x86_64-pc-windows-msvc\release\hyperagent.exe",
    [string]$RuntimeExecutable = "",
    [string]$DataRoot = "",
    [int]$Port = 8867,
    [string]$HealthUrl = "",
    [string]$Output = "docs\s6-3-runtime-observation.json",
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$launchRelative = if ($RuntimeExecutable) { $RuntimeExecutable } else { $Executable }
$executablePath = (Resolve-Path (Join-Path $root $launchRelative)).Path
$directRuntime = [bool]$RuntimeExecutable
$healthEndpoint = if ($HealthUrl) { $HealthUrl } else { "http://127.0.0.1:$Port/health" }
$runtimeName = [IO.Path]::GetFileNameWithoutExtension($executablePath)
$runtimeProcessName = if ($directRuntime) { $runtimeName } else { "hyperagent-runtime" }
$existing = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
    ($directRuntime -and $_.ProcessName -eq $runtimeName) -or (-not $directRuntime -and $_.ProcessName -eq $runtimeName -and $_.Path -eq $executablePath)
})
if ($existing.Count -gt 0) {
    throw "HyperAgent release processes are already running; stop them before measuring."
}
$dataRoot = if ($DataRoot) { (Resolve-Path $DataRoot -ErrorAction SilentlyContinue).Path } else { Join-Path $env:USERPROFILE ".hyperagent" }
if (-not $dataRoot) { throw "DataRoot does not exist: $DataRoot" }
$logRoot = Join-Path $dataRoot "logs"
function Measure-DirectoryBytes([string]$Path) {
    if (-not (Test-Path $Path)) { return 0 }
    $value = (Get-ChildItem $Path -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
    if ($null -eq $value) { return 0 }
    return [int64]$value
}
$dataBytesBefore = Measure-DirectoryBytes $dataRoot
$logBytesBefore = Measure-DirectoryBytes $logRoot
$startedAt = Get-Date
$startParams = @{
    FilePath = $executablePath
    WorkingDirectory = Split-Path $executablePath
    PassThru = $true
}
if ($directRuntime) {
    $startParams.Environment = @{
        HYPERAGENT_DATA_DIR = $dataRoot
        HYPERAGENT_LOG_DIR = $logRoot
        HYPERAGENT_RUNTIME_PORT = "$Port"
    }
}
$process = Start-Process @startParams
$health = $null
$readyAt = $null
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 250
    try {
        $candidate = Invoke-RestMethod $healthEndpoint -TimeoutSec 1
        if ($candidate.ok) {
            $health = $candidate
            $readyAt = Get-Date
            break
        }
    } catch {
        # The sidecar is still starting.
    }
}

$processes = Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.Id -eq $process.Id -or ($_.ProcessName -eq $runtimeProcessName -and $_.StartTime -ge $startedAt)
}
$processRows = @($processes | ForEach-Object {
    [pscustomobject]@{
        process_name = $_.ProcessName
        pid = $_.Id
        working_set_bytes = $_.WorkingSet64
        started_at = $_.StartTime.ToUniversalTime().ToString("o")
        path = $_.Path
    }
})
$channelRows = @()
if ($health) {
    $channelRows = @($health.im_channels.PSObject.Properties | ForEach-Object {
        $connectedAt = if ($_.Value.last_connected_at) { [datetime]::Parse($_.Value.last_connected_at).ToUniversalTime() } else { $null }
        [ordered]@{
            channel_id = $_.Name
            status = $_.Value.status
            last_connected_at = $_.Value.last_connected_at
            connection_ms = if ($connectedAt) { [math]::Round(($connectedAt - $startedAt.ToUniversalTime()).TotalMilliseconds, 0) } else { $null }
        }
    })
}
$dataBytesAfter = Measure-DirectoryBytes $dataRoot
$logBytesAfter = Measure-DirectoryBytes $logRoot
$observation = [ordered]@{
    schema = "hyperagent.release_runtime_observation.v1"
    measured_at = (Get-Date).ToUniversalTime().ToString("o")
    executable = $executablePath
    health_url = $healthEndpoint
    cold_start_ms = if ($readyAt) { [math]::Round(($readyAt - $startedAt).TotalMilliseconds, 0) } else { $null }
    total_working_set_bytes = [int64](($processRows | Measure-Object working_set_bytes -Sum).Sum)
    processes = $processRows
    channels = $channelRows
    first_channel_connection_ms = $null
    schema_version = if ($health) { $health.schema_version } else { $null }
    health_ok = [bool]($health -and $health.ok)
    data_dir_bytes_before = $dataBytesBefore
    data_dir_bytes = $dataBytesAfter
    data_dir_growth_bytes = $dataBytesAfter - $dataBytesBefore
    log_dir_bytes_before = $logBytesBefore
    log_dir_bytes = $logBytesAfter
    log_dir_growth_bytes = $logBytesAfter - $logBytesBefore
    process_cleanup_verified = $false
}

$connected = @($channelRows | Where-Object { $null -ne $_.connection_ms })
if ($connected.Count -gt 0) {
    $observation.first_channel_connection_ms = ($connected | ForEach-Object { $_.connection_ms } | Measure-Object -Minimum).Minimum
}

if (-not $process.HasExited) {
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 2
$runtimeChildren = Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessName -eq $runtimeProcessName -and $_.StartTime -ge $startedAt
}
$runtimeChildren | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$remaining = Get-Process -ErrorAction SilentlyContinue | Where-Object {
    ($directRuntime -and $_.ProcessName -eq $runtimeName) -or (-not $directRuntime -and $_.ProcessName -eq $runtimeName -and $_.Path -eq $executablePath)
}
$observation.process_cleanup_verified = @($remaining).Count -eq 0

$outputPath = Join-Path $root $Output
New-Item -ItemType Directory -Force -Path (Split-Path $outputPath) | Out-Null
$observation | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $outputPath -Encoding UTF8
Write-Output "wrote $outputPath"
if (-not $observation.health_ok) { exit 1 }
if (-not $observation.process_cleanup_verified) { exit 2 }
