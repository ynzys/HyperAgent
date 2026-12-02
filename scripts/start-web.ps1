# HyperAgent 实验 Web 启动：Python HTTP 服务 + 同一套 React/Vite 前端
# 默认本机开发；-ListenOnLan 同时允许手机通过局域网访问 API。
param(
    [string]$BootstrapAdminLogin = "admin",
    [string]$BootstrapAdminEmail = "admin@localhost.test",
    [string]$BootstrapAdminDisplayName = "系统管理员",
    [string]$BootstrapAdminPassword = "",
    [bool]$Reload = $true,
    [ValidateSet("web", "app")]
    [string]$Client = "web",
    [switch]$ListenOnLan,
    [string]$LanAddress = ""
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
$backendHost = "127.0.0.1"
if ($ListenOnLan) {
    $lanCandidates = @(Get-NetIPConfiguration | Where-Object IPv4DefaultGateway |
        ForEach-Object { $_.IPv4Address.IPAddress } | Where-Object { $_ -like '192.168.*' })
    if (-not $LanAddress -and $lanCandidates.Count -eq 1) { $LanAddress = $lanCandidates[0] }
    if (-not $LanAddress -or $LanAddress -notin $lanCandidates) {
        throw "请通过 -LanAddress 指定有默认网关的本机 192.168.x.x 地址。候选: $($lanCandidates -join ', ')"
    }
    $backendHost = "0.0.0.0"
} elseif ($LanAddress) { throw "-LanAddress 需要同时指定 -ListenOnLan。" }
$venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) { throw "缺少工程虚拟环境: $venvPython" }
$python = $venvPython
$pythonWindowless = Join-Path $root "backend\.venv\Scripts\pythonw.exe"
if (-not (Test-Path -LiteralPath $pythonWindowless)) { throw "缺少无控制台 Python: $pythonWindowless" }
$processLauncher = Join-Path $root "scripts\start-web-process.py"
if (-not (Test-Path -LiteralPath $processLauncher)) { throw "Missing Web process launcher: $processLauncher" }
$nodeCommand = Get-Command "node.exe" -ErrorAction Stop
$npmCommand = Get-Command "npm.cmd" -ErrorAction Stop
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
$env:HYPERAGENT_MODE = "web"
$env:HYPERAGENT_ENVIRONMENT = "web-development"
$env:HYPERAGENT_DATA_DIR = $dataRoot
$env:HYPERAGENT_WEB_DATA_DIR = $dataRoot
$env:HYPERAGENT_WEB_PROJECT_ROOT = $projectRoot
$env:HYPERAGENT_WEB_HOST = $backendHost
$env:HYPERAGENT_WEB_PORT = "$backendPort"
$env:HYPERAGENT_RUNTIME_PORT = "$backendPort"
$env:HYPERAGENT_WEB_ORIGIN = "http://127.0.0.1:$vitePort"
$env:HYPERAGENT_WEB_CSRF_ORIGINS = "http://10.0.2.2,http://127.0.0.1"
if ($ListenOnLan) { $env:HYPERAGENT_WEB_CSRF_ORIGINS += ",http://$LanAddress,http://${LanAddress}:$backendPort" }
Remove-Item Env:HYPERAGENT_WEB_SECURE_COOKIES -ErrorAction SilentlyContinue
$env:HYPERAGENT_LOG_DIR = $logRoot
Set-ProductEnvValue "DATA_DIR" $dataRoot
Set-ProductEnvValue "LOG_DIR" $logRoot
Set-ProductEnvValue "RUNTIME_PORT" "$backendPort"
$allowedHosts = "10.0.2.2:$backendPort"
if ($ListenOnLan) { $allowedHosts += ",${LanAddress}:$backendPort" }
Set-ProductEnvValue "ALLOWED_HOSTS" $allowedHosts
$viteEnvPrefix = "VITE_$($Product.technicalPrefix)_"
Set-Item -Path "Env:${viteEnvPrefix}MOBILE_APP" -Value $(if ($Client -eq "app") { "true" } else { "false" })
Remove-Item -Path "Env:${viteEnvPrefix}API_URL" -ErrorAction SilentlyContinue
Push-Location (Join-Path $root "frontend")
try {
    & $npmCommand.Source run build:web
    if ($LASTEXITCODE -ne 0) { throw "Web 前端构建失败，退出码: $LASTEXITCODE" }
} finally {
    Pop-Location
}
$env:HYPERAGENT_WEB_STATIC_DIR = Join-Path $root "frontend\dist"
Set-Item -Path "Env:${viteEnvPrefix}API_URL" -Value "http://127.0.0.1:$backendPort"
Set-Item -Path "Env:${viteEnvPrefix}MODE" -Value "web"
if ($BootstrapAdminPassword) {
    $env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_LOGIN = $BootstrapAdminLogin
    $env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_EMAIL = $BootstrapAdminEmail
    $env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_DISPLAY_NAME = $BootstrapAdminDisplayName
    $env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_PASSWORD = $BootstrapAdminPassword
} else {
    Remove-Item Env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_LOGIN, Env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_EMAIL, Env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_DISPLAY_NAME, Env:HYPERAGENT_WEB_BOOTSTRAP_ADMIN_PASSWORD -ErrorAction SilentlyContinue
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
    $script:lastHttpCheckError = $null
    do {
        try {
            $response = Invoke-WebRequest -Uri $url -TimeoutSec 2 -UseBasicParsing
            if ($response.StatusCode -eq 200 -and (-not $requireOk -or ($response.Content | ConvertFrom-Json).ok -eq $true)) { return $true }
        } catch { $script:lastHttpCheckError = $_.Exception.Message }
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
Write-Host "客户端模式: $(if ($Client -eq 'app') { 'App' } else { 'Web' })" -ForegroundColor DarkGray
Write-Host "Web API: http://127.0.0.1:$backendPort" -ForegroundColor DarkGray
if ($ListenOnLan) { Write-Host "手机 API: http://${LanAddress}:$backendPort" -ForegroundColor Cyan }
Write-Host "Web UI:  http://127.0.0.1:$vitePort" -ForegroundColor DarkGray
if ($ListenOnLan) { Write-Host "手机界面: http://${LanAddress}:$backendPort" -ForegroundColor Cyan }
Write-Host "数据目录: $dataRoot" -ForegroundColor DarkGray
Write-Host "后端热重载: $(if ($Reload) { "已开启" } else { "已关闭" })" -ForegroundColor DarkGray
Write-Host "项目根目录: $projectRoot" -ForegroundColor DarkGray
if ($BootstrapAdminPassword) {
    Write-Host "已提供显式管理员引导配置；若数据目录已有活动管理员，本次启动不会修改其密码。" -ForegroundColor DarkYellow
} else {
    Write-Host "若尚无活动管理员，首次初始化凭据将写入: $(Join-Path $dataRoot 'initial-admin-credentials.json')" -ForegroundColor Yellow
    Write-Host "若数据目录已有活动管理员，本次启动不会修改其密码。" -ForegroundColor DarkYellow
}

$backendArguments = @("-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", $backendHost, "--port", "$backendPort", "--timeout-graceful-shutdown", "10")
$backendPython = $pythonWindowless
if ($Reload) {
    # Uvicorn's Windows reload worker does not start reliably from pythonw.exe.
    # The process launcher already uses CREATE_NO_WINDOW, so python.exe stays hidden.
    $backendPython = $python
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
    $backend = Start-WebProcess -FilePath $backendPython -ArgumentList $backendArguments -WorkingDirectory $root -RedirectStandardOutput $backendLog -RedirectStandardError $backendErrorLog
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
    if (-not (Wait-Http "http://127.0.0.1:$vitePort/" 120 $false)) {
        if ($script:lastHttpCheckError) { Write-Host "最后一次 Web UI 健康检查异常: $script:lastHttpCheckError" -ForegroundColor DarkYellow }
        Get-Content -LiteralPath $viteLog -Tail 40 -ErrorAction SilentlyContinue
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
Write-Host "当前为本机开发服务；使用 -ListenOnLan 可通过局域网访问。" -ForegroundColor DarkYellow
$webUrl = "http://127.0.0.1:$vitePort/"
try {
    Start-Process -FilePath $webUrl
    Write-Host "已在默认浏览器中打开: $webUrl" -ForegroundColor Green
} catch {
    Write-Warning "服务已启动，但无法自动打开默认浏览器。请访问: $webUrl"
}
