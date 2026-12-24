# 开发模式启动：后端 + 前端（不含 Tauri App，适合浏览器调试）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "product.ps1")

$dataRoot = Resolve-ProductDevelopmentStateRoot
$stateRoot = $dataRoot
$logRoot = Join-Path $stateRoot "logs"
New-Item -ItemType Directory -Force -Path $logRoot | Out-Null
Set-ProductEnvValue "DATA_DIR" $dataRoot
Set-ProductEnvValue "LOG_DIR" $logRoot
$runtimePort = [int]$Product.ports.developmentRuntime
$vitePort = [int]$Product.ports.viteDevelopment
Set-ProductEnvValue "RUNTIME_PORT" "$runtimePort"

$backendLog = Join-Path $logRoot "backend.log"
$backendErrorLog = Join-Path $logRoot "backend.error.log"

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

function Wait-ForRuntime([int]$timeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri "http://127.0.0.1:$runtimePort/health" -TimeoutSec 2
            if ($response.ok -eq $true) { return $response }
        } catch {
            # Runtime is still starting.
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $null
}

Write-Host "=== $($Product.productName) 开发模式 ===" -ForegroundColor Cyan
Write-Host "数据目录: $dataRoot" -ForegroundColor DarkGray
Write-Host "日志目录: $logRoot" -ForegroundColor DarkGray

$backendProcess = $null
$ownsBackend = $false

try {
    $portCheck = Get-NetTCPConnection -LocalPort $runtimePort -State Listen -ErrorAction SilentlyContinue
    if ($portCheck) {
        Write-Host "[1/2] 端口 $runtimePort 已被占用，复用已有后端..." -ForegroundColor Yellow
    } else {
        Write-Host "[1/2] 启动后端 (port $runtimePort)..." -ForegroundColor Yellow
        $venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
        $python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { Resolve-Executable "python" }
        $backendProcess = Start-Process `
            -FilePath $python `
            -ArgumentList @(
                "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "$runtimePort",
                # Watch the app package only and bound graceful shutdown so open SSE
                # streams cannot wedge the reloader while it holds the port.
                "--reload", "--reload-dir", (Join-Path $root "backend\app"),
                "--timeout-graceful-shutdown", "3"
            ) `
            -WorkingDirectory $root `
            -RedirectStandardOutput $backendLog `
            -RedirectStandardError $backendErrorLog `
            -WindowStyle Hidden `
            -PassThru
        $ownsBackend = $true
    }

    $health = Wait-ForRuntime -timeoutSeconds 30
    if (-not $health) {
        Show-LogTail $backendLog
        Show-LogTail $backendErrorLog
        throw "$($Product.productName) Runtime 启动失败或超时。"
    }
    Write-Host "  后端已就绪 ✅" -ForegroundColor Green

    Write-Host "[2/2] 启动前端 (port $vitePort)..." -ForegroundColor Yellow
    Set-Location (Join-Path $root "frontend")
    npm.cmd run dev
    if ($LASTEXITCODE -ne 0) {
        throw "Vite 退出，代码: $LASTEXITCODE"
    }
} catch {
    Write-Host "启动失败: $($_.Exception.Message)" -ForegroundColor Red
    Show-LogTail $backendLog
    Show-LogTail $backendErrorLog
    exit 1
} finally {
    Write-Host "`n=== 关闭中 ===" -ForegroundColor Cyan
    if ($ownsBackend) {
        Stop-ProcessTree $backendProcess
        Write-Host "  已停止本次启动的 Runtime" -ForegroundColor Gray
    }
    Set-Location $root
}

Write-Host "已停止本次启动的服务。" -ForegroundColor Green
