# HyperAgent 一键启动：后端 + Tauri App（含前端）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Write-Host "=== HyperAgent 一键启动 ===" -ForegroundColor Cyan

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

# 2. 启动前端 Vite dev server (port 7173)
Write-Host "[2/3] 启动前端 Vite (port 7173)..." -ForegroundColor Yellow
$viteCheck = Get-NetTCPConnection -LocalPort 7173 -State Listen -ErrorAction SilentlyContinue
$viteProcess = $null
if ($viteCheck) {
    Write-Host "  端口 7173 已被占用，复用已有前端..." -ForegroundColor Gray
} else {
    # npm 在 Windows 上是 npm.cmd，必须用 cmd.exe 包装才能可靠启动
    $viteProcess = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "npm run dev" -WorkingDirectory "$root\frontend" -WindowStyle Hidden -PassThru

    # 等待 Vite 就绪（最多 30 秒）
    Write-Host "  等待 Vite 启动..." -ForegroundColor Gray
    $maxRetries = 30
    $retry = 0
    do {
        Start-Sleep -Seconds 1
        $retry++
        try {
            $null = Invoke-WebRequest -Uri "http://127.0.0.1:7173" -TimeoutSec 2 -UseBasicParsing -ErrorAction SilentlyContinue
            $ready = $true
        } catch {
            $ready = $false
        }
    } while (-not $ready -and $retry -lt $maxRetries)

    if (-not $ready) {
        Write-Host "  前端启动超时！请检查 frontend 日志。" -ForegroundColor Red
        if ($viteProcess) { Stop-Process -Id $viteProcess.Id -Force -ErrorAction SilentlyContinue }
        Stop-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
        Remove-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
        exit 1
    }
}
Write-Host "  前端已就绪 ✅" -ForegroundColor Green

# 3. 启动 Tauri App（检测到 7173 已监听会自动跳过前端启动）
Write-Host "[3/3] 启动 Tauri App..." -ForegroundColor Yellow
Push-Location "$root\frontend"
try {
    npm run tauri dev
} finally {
    Pop-Location
}

# Tauri dev 结束后清理
Write-Host "`n=== 关闭中 ===" -ForegroundColor Cyan
if ($backendJob -and $backendJob.State -eq "Running") {
    Stop-Job -Name "hyperagent-backend"
}
# 后端：按端口 8765 清理 uvicorn reloader + worker 子进程（防止 socket 残留）
$backendProcs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "uvicorn.*8765" }
foreach ($bp in $backendProcs) {
    Write-Host "  停止后端进程 PID $($bp.ProcessId)" -ForegroundColor Gray
    Stop-Process -Id $bp.ProcessId -Force -ErrorAction SilentlyContinue
}
$workers = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.ParentProcessId -in $backendProcs.ProcessId }
foreach ($wp in $workers) {
    Write-Host "  停止后端 worker PID $($wp.ProcessId)" -ForegroundColor Gray
    Stop-Process -Id $wp.ProcessId -Force -ErrorAction SilentlyContinue
}
# 前端：按端口 7173 停止 Vite 及其所有子进程（cmd 包装 + node 本体）
$viteProcs = Get-CimInstance Win32_Process |
    Where-Object { $_.Name -match "cmd|node" -and $_.CommandLine -match "vite" }
foreach ($vp in $viteProcs) {
    Write-Host "  停止 Vite 相关进程 PID $($vp.ProcessId) ($($vp.Name))" -ForegroundColor Gray
    Stop-Process -Id $vp.ProcessId -Force -ErrorAction SilentlyContinue
}
# 兜底：若仍占用 7173，杀掉监听该端口的进程
Start-Sleep -Milliseconds 500
$still = netstat -ano | Select-String ":7173" | Select-String "LISTENING"
if ($still) {
    $pids = $still | ForEach-Object { ($_ -split '\s+')[-1] } | Select-Object -Unique
    foreach ($pid2 in $pids) {
        Write-Host "  7173 仍被 PID $pid2 占用，强制停止..." -ForegroundColor Gray
        Stop-Process -Id $pid2 -Force -ErrorAction SilentlyContinue
    }
}
Remove-Job -Name "hyperagent-backend" -ErrorAction SilentlyContinue
Set-Location $root
Write-Host "已停止所有服务。" -ForegroundColor Green
