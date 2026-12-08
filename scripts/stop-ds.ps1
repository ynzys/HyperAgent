# 一键停止：后端 + Tauri App + 前端
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "product.ps1")
$ErrorActionPreference = "SilentlyContinue"

$root = Split-Path -Parent $PSScriptRoot
$runtimePort = [int]$Product.ports.developmentRuntime
$vitePort = [int]$Product.ports.viteDevelopment
$rootPrefix = [IO.Path]::GetFullPath($root).TrimEnd("\") + "\"

Write-Host "=== $($Product.productName) 停止 ===" -ForegroundColor Cyan
$stopFailed = $false

function Test-CurrentRepoApp([System.Diagnostics.Process]$process) {
    if (-not $process.Path) { return $false }
    return $process.Path.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)
}

function Test-PortFree([int]$port) {
    return -not (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

# 1. 停止后端 uvicorn (port $runtimePort)
Write-Host "[1/3] 停止后端 (port $runtimePort)..." -ForegroundColor Yellow
$uvicornProcs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "uvicorn.*$runtimePort" }
if ($uvicornProcs) {
    $uvicornProcs | ForEach-Object {
        Write-Host "  停止 PID $($_.ProcessId) (uvicorn reloader)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force
    }
    # uvicorn reloader 的子进程（multiprocessing worker）继承 socket，
    # 需要一并清理，否则端口会被残留 worker 占用
    $workerProcs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object {
            $_.ParentProcessId -in $uvicornProcs.ProcessId -and
            $_.CommandLine -notmatch '(--publisher\b|publisher-[a-f0-9]+\.py)'
        }
    $workerProcs | ForEach-Object {
        Write-Host "  停止 PID $($_.ProcessId) (uvicorn worker)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force
    }
    Start-Sleep -Seconds 1
    if (Test-PortFree $runtimePort) {
        Write-Host "  后端已停止 ✅" -ForegroundColor Green
    } else {
        Write-Host "  后端端口 $runtimePort 仍被占用" -ForegroundColor Red
        $stopFailed = $true
    }
} else {
    Write-Host "  后端未在运行" -ForegroundColor DarkGray
}

# 2. 停止 Tauri hyperagent.exe + tauri dev 进程链
Write-Host "[2/3] 停止 Tauri App..." -ForegroundColor Yellow
$tauriProcs = Get-Process -Name "hyperagent" -ErrorAction SilentlyContinue |
    Where-Object { Test-CurrentRepoApp $_ }
if ($tauriProcs) {
    $tauriProcs | ForEach-Object {
        Write-Host "  停止 PID $($_.Id) (Tauri App)" -ForegroundColor Gray
        Stop-Process -Id $_.Id -Force
    }
    Start-Sleep -Milliseconds 500
    $remainingApp = Get-Process -Name "hyperagent" -ErrorAction SilentlyContinue |
        Where-Object { Test-CurrentRepoApp $_ }
    if ($remainingApp) {
        Write-Host "  Tauri App 仍有进程残留" -ForegroundColor Red
        $stopFailed = $true
    } else {
        Write-Host "  Tauri App 已停止 ✅" -ForegroundColor Green
    }
} else {
    Write-Host "  Tauri App 未在运行" -ForegroundColor DarkGray
}

# 停止 tauri dev 的 node/npm/cmd 链（防止残留）
$tauriDevProcs = Get-CimInstance Win32_Process |
    Where-Object { $_.Name -match "node|cmd|npm" -and $_.CommandLine -match "tauri dev" }
if ($tauriDevProcs) {
    $tauriDevProcs | ForEach-Object {
        Write-Host "  停止 PID $($_.ProcessId) ($($_.Name) tauri dev)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

# 3. 停止 Vite dev server (port $vitePort)
Write-Host "[3/3] 停止前端 Vite (port $vitePort)..." -ForegroundColor Yellow
$viteProcessIds = @(Get-NetTCPConnection -LocalPort $vitePort -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique)
$viteProcs = Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
    Where-Object { $_.ProcessId -in $viteProcessIds -and $_.CommandLine -match "vite" }
if ($viteProcs) {
    $viteProcs | ForEach-Object {
        Write-Host "  停止 PID $($_.ProcessId) (Vite)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force
    }
    Start-Sleep -Milliseconds 500
    if (Test-PortFree $vitePort) {
        Write-Host "  前端已停止 ✅" -ForegroundColor Green
    } else {
        Write-Host "  前端端口 $vitePort 仍被占用" -ForegroundColor Red
        $stopFailed = $true
    }
} else {
    Write-Host "  前端未在运行" -ForegroundColor DarkGray
}

# 4. 清理残留的 PowerShell job 宿主
$jobHosts = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match "uvicorn" }
if ($jobHosts) {
    $jobHosts | ForEach-Object {
        Write-Host "  清理 job 宿主 PID $($_.ProcessId)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force
    }
}

if ($stopFailed) {
    Write-Host "`n=== 停止未完全成功，请检查占用进程 ===" -ForegroundColor Red
    exit 1
}

Write-Host "`n=== 桌面开发服务已停止，独立网页发布服务保持运行 ===" -ForegroundColor Green
