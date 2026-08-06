# HyperAgent 开发模式启动：后端 + 前端（不含 Tauri App，适合浏览器调试）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Write-Host "=== HyperAgent 开发模式 ===" -ForegroundColor Cyan

# 1. 检查后端端口是否已被占用
$portCheck = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
$backendJob = $null
if ($portCheck) {
    Write-Host "[1/2] 端口 8765 已被占用，复用已有后端..." -ForegroundColor Yellow
} else {
    # 启动后端 (FastAPI)
    Write-Host "[1/2] 启动后端 (port 8765)..." -ForegroundColor Yellow
    $backendJob = Start-Job -Name "hyperagent-backend" -ArgumentList $root {
        param($root)
        Set-Location "$root\backend"
        & python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload 2>&1
    }

    # 等待后端就绪（最多 30 秒）
    Write-Host "  等待后端启动..." -ForegroundColor Gray
    $maxRetries = 30
    $retry = 0
    do {
        Start-Sleep -Seconds 1
        $retry++
        try {
            $null = Invoke-WebRequest -Uri "http://127.0.0.1:8765/docs" -TimeoutSec 2 -UseBasicParsing -ErrorAction SilentlyContinue
            $ready = $true
        } catch {
            $ready = $false
        }
    } while (-not $ready -and $retry -lt $maxRetries)

    if (-not $ready) {
        Write-Host "  后端启动超时！请检查 backend 日志。" -ForegroundColor Red
        Stop-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
        Remove-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
        exit 1
    }
}
Write-Host "  后端已就绪 ✅" -ForegroundColor Green

# 2. 启动前端 (Vite dev server)
Write-Host "[2/2] 启动前端 (port 7173)..." -ForegroundColor Yellow
Set-Location "$root\frontend"
npm run dev

# 结束后清理
Write-Host "`n=== 关闭中 ===" -ForegroundColor Cyan
if ($backendJob -and $backendJob.State -eq "Running") {
    Stop-Job -Name "hyperagent-backend"
}
Remove-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
Write-Host "已停止所有服务。" -ForegroundColor Green
