# HyperAgent 一键启动：后端 + Tauri App（含前端）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Write-Host "=== HyperAgent 一键启动 ===" -ForegroundColor Cyan

# 1. 启动后端 (FastAPI)
Write-Host "[1/2] 启动后端 (port 8765)..." -ForegroundColor Yellow
$backendJob = Start-Job -Name "hyperagent-backend" -ArgumentList $root {
    param($root)
    Set-Location "$root\backend"
    & python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload 2>&1
}

# 等待后端就绪
Write-Host "  等待后端启动..." -ForegroundColor Gray
do {
    Start-Sleep -Seconds 1
    try {
        $null = Invoke-WebRequest -Uri "http://127.0.0.1:8765/docs" -TimeoutSec 2 -ErrorAction SilentlyContinue
        $ready = $true
    } catch {
        $ready = $false
    }
} while (-not $ready)
Write-Host "  后端已就绪 ✅" -ForegroundColor Green

# 2. 启动 Tauri App（会自动启动前端 Vite dev server）
Write-Host "[2/2] 启动 Tauri App (含前端)..." -ForegroundColor Yellow
Set-Location "$root\frontend"
npm run tauri dev

# Tauri dev 结束后清理
Write-Host "`n=== 关闭中 ===" -ForegroundColor Cyan
if ($backendJob.State -eq "Running") {
    Stop-Job -Name "hyperagent-backend"
}
Remove-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
Write-Host "已停止所有服务。" -ForegroundColor Green
