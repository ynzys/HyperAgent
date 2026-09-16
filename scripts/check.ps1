# Quality gate: backend pytest + frontend test/build
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "product.ps1")

Write-Host "=== $($Product.productName) Quality Gate ===" -ForegroundColor Cyan

# --- Backend ---
Write-Host "[1/3] Backend pytest..." -ForegroundColor Yellow
Push-Location "$root\backend"
try {
    & ".\.venv\Scripts\python.exe" -m pytest -q
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[1/3] Backend tests FAILED" -ForegroundColor Red
        exit 1
    }
} finally {
    Pop-Location
}
Write-Host "[1/3] Backend tests PASSED" -ForegroundColor Green

# --- Frontend tests ---
Write-Host "[2/3] Frontend tests..." -ForegroundColor Yellow
Push-Location "$root\frontend"
try {
    & npm.cmd test -- --run
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[2/3] Frontend tests FAILED" -ForegroundColor Red
        exit 1
    }
} finally {
    Pop-Location
}
Write-Host "[2/3] Frontend tests PASSED" -ForegroundColor Green

# --- Frontend build ---
Write-Host "[3/3] Frontend build..." -ForegroundColor Yellow
Push-Location "$root\frontend"
try {
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[3/3] Frontend build FAILED" -ForegroundColor Red
        exit 1
    }
} finally {
    Pop-Location
}
Write-Host "[3/3] Frontend build PASSED" -ForegroundColor Green

Write-Host "=== All checks PASSED ===" -ForegroundColor Cyan
