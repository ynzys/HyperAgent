# HyperAgent 一键启动：后端 + Vite + Tauri App
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

$dataRoot = if ($env:HYPERAGENT_DATA_DIR) { $env:HYPERAGENT_DATA_DIR } else { Join-Path $env:USERPROFILE ".hyperagent" }
$stateRoot = Join-Path $dataRoot "hyperagent"
$logRoot = if ($env:HYPERAGENT_LOG_DIR) { $env:HYPERAGENT_LOG_DIR } else { Join-Path $stateRoot "logs" }
New-Item -ItemType Directory -Force -Path $logRoot | Out-Null
$env:HYPERAGENT_DATA_DIR = $dataRoot
$env:HYPERAGENT_LOG_DIR = $logRoot
$env:HYPERAGENT_RUNTIME_PORT = "8765"

$backendLog = Join-Path $logRoot "backend.log"
$backendErrorLog = Join-Path $logRoot "backend.error.log"
$viteLog = Join-Path $logRoot "vite.log"
$viteErrorLog = Join-Path $logRoot "vite.error.log"

function Resolve-Executable([string]$name) {
    $command = Get-Command $name -ErrorAction Stop
    if ($command.Source) { return $command.Source }
    if ($command.Path) { return $command.Path }
    return $name
}

function Stop-ProcessTree([System.Diagnostics.Process]$process) {
    if (-not $process -or $process.HasExited) { return }
    & taskkill.exe /PID $process.Id /T /F *> $null
    if (-not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
}

function Show-LogTail([string]$path) {
    if (Test-Path -LiteralPath $path) {
        Write-Host "`n--- $path (last 30 lines) ---" -ForegroundColor DarkGray
        Get-Content -LiteralPath $path -Tail 30 -ErrorAction SilentlyContinue
    }
}

function Wait-ForRuntime([int]$port, [int]$timeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 2
            if ($response.ok -eq $true) { return $response }
        } catch {
            # Runtime is still starting.
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $null
}

Write-Host "=== HyperAgent 一键启动 ===" -ForegroundColor Cyan
Write-Host "数据目录: $dataRoot" -ForegroundColor DarkGray
Write-Host "日志目录: $logRoot" -ForegroundColor DarkGray

$backendProcess = $null
$viteProcess = $null
$ownsBackend = $false
$ownsVite = $false

try {
    $backendPort = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
    if ($backendPort) {
        Write-Host "[1/3] 端口 8765 已被占用，复用已有后端..." -ForegroundColor Yellow
        $health = Wait-ForRuntime -port 8765 -timeoutSeconds 10
    } else {
        Write-Host "[1/3] 启动后端 (port 8765)..." -ForegroundColor Yellow
        $python = Resolve-Executable "python"
        $backendProcess = Start-Process `
            -FilePath $python `
            -ArgumentList @("-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "8765", "--reload") `
            -WorkingDirectory $root `
            -RedirectStandardOutput $backendLog `
            -RedirectStandardError $backendErrorLog `
            -WindowStyle Hidden `
            -PassThru
        $ownsBackend = $true
        $health = Wait-ForRuntime -port 8765 -timeoutSeconds 60
    }
    if (-not $health) {
        Show-LogTail $backendLog
        Show-LogTail $backendErrorLog
        throw "HyperAgent Runtime 启动失败或超时。"
    }
    Write-Host "  后端已就绪 ✅" -ForegroundColor Green
    Write-Host "  Runtime data_root: $($health.data_root)" -ForegroundColor DarkGray
    Write-Host "  Runtime log_root: $($health.log_root)" -ForegroundColor DarkGray

    $vitePort = Get-NetTCPConnection -LocalPort 7173 -State Listen -ErrorAction SilentlyContinue
    if ($vitePort) {
        Write-Host "[2/3] 端口 7173 已被占用，复用已有前端..." -ForegroundColor Yellow
    } else {
        Write-Host "[2/3] 启动前端 Vite (port 7173)..." -ForegroundColor Yellow
        $npm = Resolve-Executable "npm.cmd"
        $viteProcess = Start-Process `
            -FilePath $npm `
            -ArgumentList @("run", "dev") `
            -WorkingDirectory (Join-Path $root "frontend") `
            -RedirectStandardOutput $viteLog `
            -RedirectStandardError $viteErrorLog `
            -WindowStyle Hidden `
            -PassThru
        $ownsVite = $true
        $deadline = (Get-Date).AddSeconds(30)
        do {
            $viteReady = Get-NetTCPConnection -LocalPort 7173 -State Listen -ErrorAction SilentlyContinue
            if ($viteReady) { break }
            Start-Sleep -Milliseconds 500
        } while ((Get-Date) -lt $deadline)
        if (-not $viteReady) {
            Show-LogTail $viteLog
            Show-LogTail $viteErrorLog
            throw "Vite 启动失败或超时。"
        }
    }
    Write-Host "  前端已就绪 ✅" -ForegroundColor Green

    Write-Host "[3/3] 启动 Tauri App..." -ForegroundColor Yellow
    Push-Location (Join-Path $root "frontend")
    try {
        npm.cmd run tauri dev
        if ($LASTEXITCODE -ne 0) {
            throw "Tauri App 退出，代码: $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
} catch {
    Write-Host "启动失败: $($_.Exception.Message)" -ForegroundColor Red
    Show-LogTail $backendLog
    Show-LogTail $backendErrorLog
    Show-LogTail $viteLog
    Show-LogTail $viteErrorLog
    exit 1
} finally {
    Write-Host "`n=== 关闭中 ===" -ForegroundColor Cyan
    if ($ownsVite) {
        Stop-ProcessTree $viteProcess
        Write-Host "  已停止本次启动的 Vite" -ForegroundColor Gray
    }
    if ($ownsBackend) {
        Stop-ProcessTree $backendProcess
        Write-Host "  已停止本次启动的 Runtime" -ForegroundColor Gray
    }
    Set-Location $root
}

Write-Host "已停止本次启动的服务。" -ForegroundColor Green
