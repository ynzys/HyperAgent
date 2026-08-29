param(
    [string]$Target = "x86_64-pc-windows-msvc",
    [switch]$SkipSidecar
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root ".env.release.local"
$tauriConfig = Join-Path $root "frontend\src-tauri\tauri.conf.json"
$tauriConfigBackup = Join-Path $env:TEMP "hyperagent-tauri.conf.$([guid]::NewGuid().ToString('N')).json"

if (-not (Test-Path -LiteralPath $envFile)) {
    throw "Missing .env.release.local. Copy .env.release.local.example and fill in the release values."
}

function Import-LocalEnv([string]$path) {
    foreach ($line in Get-Content -LiteralPath $path) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) {
            continue
        }
        $separator = $trimmed.IndexOf("=")
        if ($separator -lt 1) {
            throw "Invalid release env line: $trimmed"
        }
        $name = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim()
        if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        [Environment]::SetEnvironmentVariable($name, $value, "Process")
    }
}

Import-LocalEnv $envFile

$required = @(
    "TAURI_SIGNING_PRIVATE_KEY",
    "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
    "TAURI_UPDATER_PUBLIC_KEY",
    "TAURI_UPDATER_ENDPOINT"
)
foreach ($name in $required) {
    $value = [Environment]::GetEnvironmentVariable($name, "Process")
    if ([string]::IsNullOrWhiteSpace($value)) {
        throw "$name is empty in .env.release.local"
    }
}

$privateKey = [Environment]::GetEnvironmentVariable("TAURI_SIGNING_PRIVATE_KEY", "Process")
if (Test-Path -LiteralPath $privateKey) {
    $privateKey = (Resolve-Path -LiteralPath $privateKey).Path
    [Environment]::SetEnvironmentVariable("TAURI_SIGNING_PRIVATE_KEY", $privateKey, "Process")
}

Push-Location $root
try {
    Copy-Item -LiteralPath $tauriConfig -Destination $tauriConfigBackup
    & ".\backend\.venv\Scripts\python.exe" "scripts\prepare-tauri-release-config.py"
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to prepare Tauri release configuration."
    }

    if (-not $SkipSidecar) {
        & ".\backend\.venv\Scripts\python.exe" "scripts\build-sidecar.py" "--target" $Target
        if ($LASTEXITCODE -ne 0) {
            throw "Unable to build the Runtime sidecar."
        }
    }

    Push-Location (Join-Path $root "frontend")
    try {
        & "npm.cmd" "run" "tauri" "build" "--" "--target" $Target
        if ($LASTEXITCODE -ne 0) {
            throw "Tauri release build failed."
        }
    } finally {
        if (Test-Path -LiteralPath $tauriConfigBackup) {
            Move-Item -LiteralPath $tauriConfigBackup -Destination $tauriConfig -Force
        }
        Pop-Location
    }
} finally {
    Pop-Location
}
