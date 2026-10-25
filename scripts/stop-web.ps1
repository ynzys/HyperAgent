# 停止实验 Web API 与 Web UI
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "product.ps1")
$dataRoot = Join-Path (Join-Path $env:USERPROFILE "$($Product.paths.dataDirName)-web-dev") "data"

foreach ($name in @("web-backend.pid", "web-vite.pid")) {
    $pidPath = Join-Path $dataRoot $name
    if (-not (Test-Path -LiteralPath $pidPath)) { continue }
    $pidValue = (Get-Content -LiteralPath $pidPath -Raw).Trim()
    $processId = 0
    if ([int]::TryParse($pidValue, [ref]$processId)) {
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($process) {
            Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
            try { Wait-Process -Id $processId -Timeout 5 -ErrorAction Stop } catch { }
        }
    }
    Remove-Item -LiteralPath $pidPath -Force
}

$remaining = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -in $Product.ports.webDevelopmentRuntime, $Product.ports.webViteDevelopment)
if ($remaining.Count -gt 0) {
    throw "实验 Web 服务仍占用端口: $($remaining.LocalPort -join ', ')"
}
Write-Host "实验 Web 服务已停止。" -ForegroundColor Green
