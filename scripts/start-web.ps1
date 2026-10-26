# HydroAgent 实验 Web 启动：Python HTTP 服务 + 同一套 React/Vite 前端
# 当前仅用于本机开发验证，固定绑定 127.0.0.1。
param(
    [string]$BootstrapAdminLogin = "admin",
    [string]$BootstrapAdminEmail = "admin@localhost.test",
    [string]$BootstrapAdminDisplayName = "系统管理员",
    [string]$BootstrapAdminPassword = "",
    [bool]$Reload = $true
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "product.ps1")

$webRoot = Join-Path $env:USERPROFILE "$($Product.paths.dataDirName)-web-dev"
$dataRoot = Join-Path $webRoot "data"
$projectRoot = Join-Path $webRoot "projects"
$logRoot = Join-Path $webRoot "logs"
$backendPort = [int]$Product.ports.webDevelopmentRuntime
$vitePort = [int]$Product.ports.webViteDevelopment
$venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { "python" }
$backendLog = Join-Path $logRoot "backend.log"
$backendErrorLog = Join-Path $logRoot "backend.error.log"
$viteLog = Join-Path $logRoot "vite.log"
$viteErrorLog = Join-Path $logRoot "vite.error.log"

New-Item -ItemType Directory -Force -Path $projectRoot, $logRoot | Out-Null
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
if (-not $BootstrapAdminPassword) {
    $BootstrapAdminPassword = "Ha-" + [Guid]::NewGuid().ToString("N") + "-Aa9!"
}
$env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_LOGIN = $BootstrapAdminLogin
$env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_EMAIL = $BootstrapAdminEmail
$env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_DISPLAY_NAME = $BootstrapAdminDisplayName
$env:HYDROAGENT_WEB_BOOTSTRAP_ADMIN_PASSWORD = $BootstrapAdminPassword

function Wait-Http([string]$url, [int]$timeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri $url -TimeoutSec 2
            if ($response.ok -eq $true) { return $true }
        } catch {}
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $false
}

Write-Host "=== $($Product.productName) 实验 Web 启动 ===" -ForegroundColor Cyan
Write-Host "Web API: http://127.0.0.1:$backendPort" -ForegroundColor DarkGray
Write-Host "Web UI:  http://127.0.0.1:$vitePort" -ForegroundColor DarkGray
Write-Host "数据目录: $dataRoot" -ForegroundColor DarkGray
Write-Host "后端热重载: $(if ($Reload) { "已开启" } else { "已关闭" })" -ForegroundColor DarkGray
Write-Host "项目根目录: $projectRoot" -ForegroundColor DarkGray
Write-Host "首次初始化管理员: $BootstrapAdminLogin / $BootstrapAdminPassword" -ForegroundColor Yellow
Write-Host "若数据目录已有活动管理员，本次启动不会修改其密码。" -ForegroundColor DarkYellow

$backendArguments = @("-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "$backendPort")
if ($Reload) {
    $backendArguments += @("--reload", "--reload-dir", (Join-Path $root "backend\app"))
}

$backend = Start-Process -FilePath $python -ArgumentList $backendArguments -WorkingDirectory $root -RedirectStandardOutput $backendLog -RedirectStandardError $backendErrorLog -WindowStyle Hidden -PassThru
if (-not (Wait-Http "http://127.0.0.1:$backendPort/health" 60)) {
    Get-Content -LiteralPath $backendErrorLog -Tail 40 -ErrorAction SilentlyContinue
    Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    throw "Web API 启动失败或健康检查超时。"
}

$nodeCommand = Get-Command "node.exe" -ErrorAction Stop
$viteCli = Join-Path $root "frontend\node_modules\vite\bin\vite.js"
$vite = Start-Process -FilePath $nodeCommand.Source -ArgumentList @($viteCli, "--host", "127.0.0.1", "--port", "$vitePort", "--strictPort") -WorkingDirectory (Join-Path $root "frontend") -RedirectStandardOutput $viteLog -RedirectStandardError $viteErrorLog -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 2
if ($vite.HasExited) {
    Get-Content -LiteralPath $viteErrorLog -Tail 40 -ErrorAction SilentlyContinue
    Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    throw "Web UI 启动失败。"
}

Set-Content -LiteralPath (Join-Path $dataRoot "web-backend.pid") -Value $backend.Id -Encoding ASCII
Set-Content -LiteralPath (Join-Path $dataRoot "web-vite.pid") -Value $vite.Id -Encoding ASCII
Write-Host "Web API 和 Web UI 已在后台启动。" -ForegroundColor Green
Write-Host "当前仅限本机实验，认证和多用户归属校验完成前不要暴露到公网。" -ForegroundColor Yellow
