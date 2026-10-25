param(
    [ValidateSet("start", "status", "stop")]
    [string]$Action = "status"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Project virtual environment is missing: $python"
}
& $python (Join-Path $root "backend\runtime_entry.py") --publisher-admin $Action
if ($LASTEXITCODE -ne 0) { throw "Publisher action failed: $Action" }
