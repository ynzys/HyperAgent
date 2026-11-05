# HydroAgent 实验 Web 启动：Python HTTP 服务 + 同一套 React/Vite 前端
# 当前仅用于本机开发验证，固定绑定 127.0.0.1。
param(
    [string]$BootstrapAdminLogin = "admin",
    [string]$BootstrapAdminEmail = "admin@localhost.test",
    [string]$BootstrapAdminDisplayName = "系统管理员",
    [string]$BootstrapAdminPassword = "",
    [bool]$Reload = $false
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "product.ps1")
try { $Host.UI.RawUI.WindowTitle = "$($Product.productName) Web" } catch { }

$webRoot = Join-Path $env:USERPROFILE "$($Product.paths.dataDirName)-web-dev"
$dataRoot = Join-Path $webRoot "data"
$projectRoot = Join-Path $webRoot "projects"
$logRoot = Join-Path $webRoot "logs"
$backendPort = [int]$Product.ports.webDevelopmentRuntime
$vitePort = [int]$Product.ports.webViteDevelopment
$venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) { throw "缺少工程虚拟环境: $venvPython" }
$python = $venvPython
$pythonWindowless = Join-Path $root "backend\.venv\Scripts\pythonw.exe"
if (-not (Test-Path -LiteralPath $pythonWindowless)) { throw "缺少无控制台 Python: $pythonWindowless" }
$processLauncher = Join-Path $root "scripts\start-web-process.py"
if (-not (Test-Path -LiteralPath $processLauncher)) { throw "Missing Web process launcher: $processLauncher" }
$nodeCommand = Get-Command "node.exe" -ErrorAction Stop
$viteCli = Join-Path $root "frontend\node_modules\vite\bin\vite.js"
if (-not (Test-Path -LiteralPath $viteCli)) { throw "缺少 Vite，请先安装前端依赖。" }
foreach ($port in @($backendPort, $vitePort)) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "端口 $port 已被占用；本次启动未创建服务。"
    }
}
$backendLog = Join-Path $logRoot "backend.log"
$backendErrorLog = Join-Path $logRoot "backend.error.log"
$viteLog = Join-Path $logRoot "vite.log"
$viteErrorLog = Join-Path $logRoot "vite.error.log"

New-Item -ItemType Directory -Force -Path $dataRoot, $projectRoot, $logRoot | Out-Null
$env:HYDROAGENT_MODE = "web"
$env:HYDROAGENT_ENVIRONMENT = "web-development"
$env:HYDROAGENT_DATA_DIR = $dataRoot
$env:HYDROAGENT_WEB_DATA_DIR = $dataRoot
$env:HYDROAGENT_WEB_PROJECT_ROOT = $projectRoot
$env:HYDROAGENT_WEB_HOST = "127.0.0.1"
$env:HYDROAGENT_WEB_PORT = "$backendPort"
$env:HYDROAGENT_RUNTIME_PORT = "$backendPort"
$env:HYDROAGENT_WEB_ORIGIN = "http://127.0.0.1:$vitePort"
$env:HYDROAGENT_LOG_DIR = $logRoot
$env:VITE_HYDROAGENT_API_URL = "http://127.0.0.1:$backendPort"
$env:VITE_HYDROAGENT_MODE = "web"
if ($BootstrapAdminPassword) {
    $env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_LOGIN = $BootstrapAdminLogin
    $env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_EMAIL = $BootstrapAdminEmail
    $env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_DISPLAY_NAME = $BootstrapAdminDisplayName
    $env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_PASSWORD = $BootstrapAdminPassword
} else {
    Remove-Item Env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_LOGIN, Env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_EMAIL, Env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_DISPLAY_NAME, Env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_PASSWORD -ErrorAction SilentlyContinue
}

function Start-WebProcess {
    param([string]$FilePath, [string[]]$ArgumentList, [string]$WorkingDirectory,
          [string]$RedirectStandardOutput, [string]$RedirectStandardError)
    # Invoke the short-lived launcher in this terminal; only the service is
    # detached, with no console and with log handles independent of PowerShell.
    $result = & $python $processLauncher --working-directory $WorkingDirectory --stdout $RedirectStandardOutput --stderr $RedirectStandardError -- $FilePath @ArgumentList
    if ($LASTEXITCODE -ne 0) { throw "Failed to launch Web process: $FilePath" }
    $launch = $result | ConvertFrom-Json
    return [pscustomobject]@{ Id = [int]$launch.id; StartTime = [datetime]$launch.started_at }
}

function Wait-Http([string]$url, [int]$timeoutSeconds, [bool]$requireOk = $true) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    do {
        try {
            $response = Invoke-WebRequest -Uri $url -TimeoutSec 2 -UseBasicParsing
            if ($response.StatusCode -eq 200 -and (-not $requireOk -or ($response.Content | ConvertFrom-Json).ok -eq $true)) { return $true }
        } catch {}
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $false
}

function Stop-LaunchedTree($launch) {
    $snapshot = @(Get-CimInstance Win32_Process)
    $rootProcess = $snapshot | Where-Object { $_.ProcessId -eq $launch.Id }
    if ($rootProcess -and [Math]::Abs(($rootProcess.CreationDate - $launch.StartTime).TotalSeconds) -gt 1) { return }
    $ids = [System.Collections.Generic.HashSet[int]]::new()
    [void]$ids.Add([int]$launch.Id)
    do {
        $added = $false
        foreach ($process in $snapshot) {
            if ($ids.Contains([int]$process.ParentProcessId) -and $process.CreationDate -ge $launch.StartTime.AddSeconds(-1)) {
                if ($ids.Add([int]$process.ProcessId)) { $added = $true }
            }
        }
    } while ($added)
    # The root may already have exited; its orphaned reload worker still has
    # the original ParentProcessId and must be included in rollback.
    foreach ($process in $snapshot) {
        if ($ids.Contains([int]$process.ProcessId)) {
            Start-Process -FilePath "$env:SystemRoot\System32\taskkill.exe" -ArgumentList @('/PID', "$($process.ProcessId)", '/T', '/F') -WindowStyle Hidden -Wait -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "=== $($Product.productName) 实验 Web 启动 ===" -ForegroundColor Cyan
Write-Host "Web API: http://127.0.0.1:$backendPort" -ForegroundColor DarkGray
Write-Host "Web UI:  http://127.0.0.1:$vitePort" -ForegroundColor DarkGray
Write-Host "数据目录: $dataRoot" -ForegroundColor DarkGray
Write-Host "后端热重载: $(if ($Reload) { "已开启" } else { "已关闭" })" -ForegroundColor DarkGray
Write-Host "项目根目录: $projectRoot" -ForegroundColor DarkGray
if ($BootstrapAdminPassword) {
    Write-Host "已提供显式管理员引导配置；若数据目录已有活动管理员，本次启动不会修改其密码。" -ForegroundColor DarkYellow
} else {
    Write-Host "若尚无活动管理员，首次初始化凭据将写入: $(Join-Path $dataRoot 'initial-admin-credentials.json')" -ForegroundColor Yellow
    Write-Host "若数据目录已有活动管理员，本次启动不会修改其密码。" -ForegroundColor DarkYellow
}

$backendArguments = @("-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "$backendPort", "--timeout-graceful-shutdown", "10")
if ($Reload) {
    $backendArguments += @("--reload", "--reload-dir", (Join-Path $root "backend\app"))
}

# Keep ownership from creation, including failure between the two services.
$started = @()
$pidFiles = @()
$startupLock = $null
try {
    $startupLock = [System.IO.File]::Open((Join-Path $dataRoot "web-start.lock"), 'OpenOrCreate', 'ReadWrite', 'None')
    foreach ($port in @($backendPort, $vitePort)) {
        if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) { throw "端口 $port 已被占用。" }
    }
    $backend = Start-WebProcess -FilePath $pythonWindowless -ArgumentList $backendArguments -WorkingDirectory $root -RedirectStandardOutput $backendLog -RedirectStandardError $backendErrorLog
    $started += @{ Id = $backend.Id; StartTime = $backend.StartTime }
    $pidFiles += (Join-Path $dataRoot "web-backend.pid")
    Set-Content -LiteralPath $pidFiles[-1] -Value $backend.Id -Encoding ASCII
    if (-not (Wait-Http "http://127.0.0.1:$backendPort/health" 60)) {
        Get-Content -LiteralPath $backendErrorLog -Tail 40 -ErrorAction SilentlyContinue
        throw "Web API 启动失败或健康检查超时。"
    }
    $vite = Start-WebProcess -FilePath $nodeCommand.Source -ArgumentList @($viteCli, "--host", "127.0.0.1", "--port", "$vitePort", "--strictPort") -WorkingDirectory (Join-Path $root "frontend") -RedirectStandardOutput $viteLog -RedirectStandardError $viteErrorLog
    $started += @{ Id = $vite.Id; StartTime = $vite.StartTime }
    $pidFiles += (Join-Path $dataRoot "web-vite.pid")
    Set-Content -LiteralPath $pidFiles[-1] -Value $vite.Id -Encoding ASCII
    if (-not (Wait-Http "http://127.0.0.1:$vitePort/" 30 $false)) {
        Get-Content -LiteralPath $viteErrorLog -Tail 40 -ErrorAction SilentlyContinue
        throw "Web UI 启动失败或健康检查超时。"
    }
} catch {
    foreach ($child in $started) {
        Stop-LaunchedTree $child
    }
    foreach ($pidFile in $pidFiles) { Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue }
    throw
} finally {
    if ($null -ne $startupLock) { $startupLock.Dispose() }
}
Write-Host "Web API 和 Web UI 已在后台启动。" -ForegroundColor Green
Write-Host "当前仅限本机实验，认证和多用户归属校验完成前不要暴露到公网。" -ForegroundColor Yellow
