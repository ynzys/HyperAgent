# HyperAgent 一键启动：后端 + Vite + Tauri App
param(
    [switch]$RebuildSidecar
)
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
$viteModeVariable = "VITE_$($Product.technicalPrefix)_MODE"
$viteApiVariable = "VITE_$($Product.technicalPrefix)_API_URL"
$viteMobileVariable = "VITE_$($Product.technicalPrefix)_MOBILE_APP"
$previousViteEnvironment = @{}
foreach ($name in @($viteModeVariable, $viteApiVariable, $viteMobileVariable)) {
    $current = Get-Item -Path "Env:$name" -ErrorAction SilentlyContinue
    $previousViteEnvironment[$name] = if ($current) { [pscustomobject]@{ Exists = $true; Value = $current.Value } } else { [pscustomobject]@{ Exists = $false; Value = $null } }
}
$env:HYPERAGENT_MODE = "desktop"
$env:HYPERAGENT_ENVIRONMENT = "desktop-development"
Set-ProductEnvValue "RUNTIME_PORT" "$runtimePort"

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

# ---- Sidecar (runtime 二进制) 构建：默认只在缺失时构建 ----
$sidecarTarget = "x86_64-pc-windows-msvc"
$sidecarName = "$($Product.runtime.sidecarName)-$sidecarTarget.exe"
$sidecarBin = Join-Path $root "frontend\src-tauri\binaries\$sidecarName"
$sidecarLog = Join-Path $logRoot "sidecar.log"
$sidecarErrorLog = Join-Path $logRoot "sidecar.error.log"

function Update-SidecarIfNeeded {
    $sidecarExists = Test-Path -LiteralPath $sidecarBin
    if ($sidecarExists -and -not $RebuildSidecar) {
        Write-Host "  [0/4] Sidecar 已存在，跳过构建。" -ForegroundColor DarkGray
        return
    }
    if (-not $sidecarExists) {
        Write-Host "  [0/4] Sidecar 二进制缺失，开始构建..." -ForegroundColor Yellow
    } else {
        Write-Host "  [0/4] 按参数重建 Sidecar..." -ForegroundColor Yellow
    }
    $venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        $python = $venvPython
        Write-Host "  [0/4] 使用 backend\.venv 构建（产物较小）..." -ForegroundColor DarkGray
    } else {
        $python = Resolve-Executable "python"
        Write-Host "  [0/4] 未找到 venv，回退系统 Python（产物较大）..." -ForegroundColor DarkGray
    }
    Write-Host "  [0/4] 正在构建 Sidecar（PyInstaller，约数分钟）..." -ForegroundColor Yellow
    $buildProcess = Start-Process `
        -FilePath $python `
        -ArgumentList @((Join-Path $root "scripts\build-sidecar.py"), "--target", $sidecarTarget) `
        -WorkingDirectory $root `
        -RedirectStandardOutput $sidecarLog `
        -RedirectStandardError $sidecarErrorLog `
        -WindowStyle Hidden `
        -PassThru `
        -Wait
    if ($buildProcess.ExitCode -ne 0) {
        Show-LogTail $sidecarLog
        Show-LogTail $sidecarErrorLog
        throw "Sidecar 构建失败，退出码: $($buildProcess.ExitCode)"
    }
    Write-Host "  [0/4] Sidecar 构建完成 ✅" -ForegroundColor Green
}

function Clear-StaleTauriTarget {
    $srcTauri = Join-Path $root "frontend\src-tauri"
    $depFile = Join-Path $srcTauri "target\debug\hyperagent.d"
    if (-not (Test-Path -LiteralPath $depFile)) { return }
    $expected = [IO.Path]::GetFullPath($srcTauri)
    $line = Get-Content -LiteralPath $depFile -TotalCount 1 -ErrorAction SilentlyContinue
    if (-not $line) { return }
    if ($line.IndexOf($expected, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return }
    Write-Host "  检测到 Tauri 构建缓存仍指向旧目录，正在清理..." -ForegroundColor Yellow
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        throw "Tauri 构建缓存来自其他目录，但未找到 cargo，无法自动清理。"
    }
    Push-Location $srcTauri
    try {
        & cargo clean
        if ($LASTEXITCODE -ne 0) {
            throw "cargo clean 失败，退出码: $LASTEXITCODE"
        }
    } finally {
        Pop-Location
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

# Confirm Vite can serve the application document before Tauri opens its
# WebView. This checks page availability; it does not fully optimize modules.
function Wait-ViteWarmed([int]$port, [int]$timeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    do {
        try {
            $response = Invoke-WebRequest -Uri "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 10
            if ($response.StatusCode -eq 200 -and $response.Content -match 'id="root"') {
                return $true
            }
        } catch {
            # Vite is still starting.
        }
        Start-Sleep -Milliseconds 750
    } while ((Get-Date) -lt $deadline)
    return $false
}

Write-Host "=== $($Product.productName) 一键启动 ===" -ForegroundColor Cyan
Write-Host "数据目录: $dataRoot" -ForegroundColor DarkGray
Write-Host "日志目录: $logRoot" -ForegroundColor DarkGray

$backendProcess = $null
$viteProcess = $null
$ownsBackend = $false
$ownsVite = $false

try {
    # start-web.ps1 leaves Vite variables in the calling PowerShell session.
    # Force the desktop bundle to use the local Runtime and restore afterward.
    Set-Item -Path "Env:$viteModeVariable" -Value "desktop"
    Remove-Item -Path "Env:$viteApiVariable" -ErrorAction SilentlyContinue
    Set-Item -Path "Env:$viteMobileVariable" -Value "false"
    Update-SidecarIfNeeded
    $backendPort = Get-NetTCPConnection -LocalPort $runtimePort -State Listen -ErrorAction SilentlyContinue
    if ($backendPort) {
        Write-Host "[1/3] 端口 $runtimePort 已被占用，复用已有后端..." -ForegroundColor Yellow
        $health = Wait-ForRuntime -port $runtimePort -timeoutSeconds 10
    } else {
        Write-Host "[1/3] 启动后端 (port $runtimePort)..." -ForegroundColor Yellow
        $venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
        $python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { Resolve-Executable "python" }
        $backendProcess = Start-Process `
            -FilePath $python `
            -ArgumentList @(
                "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "$runtimePort",
                # Watch the app package only: watching the repository root makes the reloader
                # react to test runs, index rebuilds and git churn, which can leave it wedged
                # with the port open and every request timing out.
                "--reload", "--reload-dir", (Join-Path $root "backend\app"),
                # The desktop keeps SSE connections open; bound the graceful
                # shutdown so a reload cannot leave the reloader holding $runtimePort.
                "--timeout-graceful-shutdown", "3"
            ) `
            -WorkingDirectory $root `
            -RedirectStandardOutput $backendLog `
            -RedirectStandardError $backendErrorLog `
            -WindowStyle Hidden `
            -PassThru
        $ownsBackend = $true
        $health = Wait-ForRuntime -port $runtimePort -timeoutSeconds 60
    }
    if (-not $health) {
        Show-LogTail $backendLog
        Show-LogTail $backendErrorLog
        throw "$($Product.productName) Runtime 启动失败或超时。"
    }
    Write-Host "  后端已就绪 ✅" -ForegroundColor Green
    Write-Host "  Runtime data_root: $($health.data_root)" -ForegroundColor DarkGray
    Write-Host "  Runtime log_root: $($health.log_root)" -ForegroundColor DarkGray

    $viteListener = Get-NetTCPConnection -LocalPort $vitePort -State Listen -ErrorAction SilentlyContinue
    if ($viteListener) {
        Write-Host "[2/3] 端口 $vitePort 已被占用，复用已有前端..." -ForegroundColor Yellow
    } else {
        Write-Host "[2/3] 启动前端 Vite (port $vitePort)..." -ForegroundColor Yellow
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
            $viteReady = Get-NetTCPConnection -LocalPort $vitePort -State Listen -ErrorAction SilentlyContinue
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

    Write-Host "  检查 Vite 页面可用性..." -ForegroundColor DarkGray
    $viteWarmed = Wait-ViteWarmed -port $vitePort -timeoutSeconds 180
    if (-not $viteWarmed) {
        Show-LogTail $viteLog
        Show-LogTail $viteErrorLog
        throw "Vite 页面可用性检查超时。"
    }
    Write-Host "  Vite 页面可用 ✅" -ForegroundColor Green

    Write-Host "[3/3] 启动 Tauri App..." -ForegroundColor Yellow
    Clear-StaleTauriTarget
    Push-Location (Join-Path $root "frontend")
    try {
        npm.cmd run tauri:dev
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
    foreach ($name in $previousViteEnvironment.Keys) {
        $previous = $previousViteEnvironment[$name]
        if ($previous.Exists) {
            Set-Item -Path "Env:$name" -Value $previous.Value
        } else {
            Remove-Item -Path "Env:$name" -ErrorAction SilentlyContinue
        }
    }
    Set-Location $root
}

Write-Host "已停止本次启动的服务。" -ForegroundColor Green
