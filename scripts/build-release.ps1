param(
    [string]$Target = "x86_64-pc-windows-msvc",
    [string]$Version = "",
    [switch]$SkipSidecar
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Missing backend\.venv\Scripts\python.exe. Create the backend virtual environment first."
}

Push-Location $root
try {
    $args = @("scripts\build-release.py", "--target", $Target)
    if ($Version) {
        $args += "--version"
        $args += $Version
    }
    if ($SkipSidecar) {
        $args += "--skip-sidecar"
    }
    & $python @args
    if ($LASTEXITCODE -ne 0) {
        throw "Tauri release build failed."
    }
} finally {
    Pop-Location
}
