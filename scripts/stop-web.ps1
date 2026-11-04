# 停止实验 Web API 与 Web UI
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "product.ps1")
try { $Host.UI.RawUI.WindowTitle = "stop hydroweb" } catch { }
$dataRoot = Join-Path (Join-Path $env:USERPROFILE "$($Product.paths.dataDirName)-web-dev") "data"
$backendPort = [int]$Product.ports.webDevelopmentRuntime
$vitePort = [int]$Product.ports.webViteDevelopment
$configuredPorts = @($backendPort, $vitePort)
$trackedRootIds = [System.Collections.Generic.HashSet[int]]::new()

function Get-DescendantProcessIds([int[]]$RootIds, [object[]]$Processes) {
    $result = [System.Collections.Generic.HashSet[int]]::new()
    foreach ($rootId in $RootIds) { [void]$result.Add($rootId) }
    do {
        $changed = $false
        foreach ($process in $Processes) {
            if ($result.Contains([int]$process.ParentProcessId) -and $result.Add([int]$process.ProcessId)) {
                $changed = $true
            }
        }
    } while ($changed)
    return ,$result
}

function Get-ProcessDepth([int]$ProcessId, [object[]]$Processes, [System.Collections.Generic.HashSet[int]]$TreeIds) {
    $depth = 0
    $current = $Processes | Where-Object { $_.ProcessId -eq $ProcessId } | Select-Object -First 1
    while ($current -and $TreeIds.Contains([int]$current.ParentProcessId) -and $depth -lt $TreeIds.Count) {
        $depth++
        $current = $Processes | Where-Object { $_.ProcessId -eq $current.ParentProcessId } | Select-Object -First 1
    }
    return $depth
}

# Trust PID files only when they still point at the expected service command.
foreach ($name in @("web-backend.pid", "web-vite.pid")) {
    $pidPath = Join-Path $dataRoot $name
    if (-not (Test-Path -LiteralPath $pidPath)) { continue }
    $pidValue = (Get-Content -LiteralPath $pidPath -Raw).Trim()
    $processId = 0
    if ([int]::TryParse($pidValue, [ref]$processId)) {
        $trackedProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$processId" -ErrorAction SilentlyContinue
        $trackedCommand = [string]$trackedProcess.CommandLine
        $isExpectedBackend = $name -eq "web-backend.pid" -and $trackedCommand -match "uvicorn\s+app\.main:app" -and $trackedCommand -match "--port\s+$backendPort\b"
        $isExpectedVite = $name -eq "web-vite.pid" -and $trackedCommand -match "vite\.js.*--port\s+$vitePort\b"
        if ($trackedProcess -and ($isExpectedBackend -or $isExpectedVite)) {
            [void]$trackedRootIds.Add($processId)
        }
    }
}

# Uvicorn --reload and Vite can leave child workers holding the listener.
# Capture trusted process trees before stopping their launchers.
$processes = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
$treeIds = Get-DescendantProcessIds -RootIds @($trackedRootIds) -Processes $processes
$listenerOwners = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object LocalPort -in $configuredPorts |
    Select-Object LocalPort, OwningProcess -Unique)
foreach ($listener in $listenerOwners) {
    $ownerId = [int]$listener.OwningProcess
    $remainingPort = [int]$listener.LocalPort
    $ownerProcess = $processes | Where-Object { $_.ProcessId -eq $ownerId } | Select-Object -First 1
    $ownerCommand = [string]$ownerProcess.CommandLine
    $isExpectedListener = ($ownerCommand -match "uvicorn\s+app\.main:app.*--port\s+$backendPort\b") -or
        ($ownerCommand -match "vite\.js.*--port\s+$vitePort\b")
    if (-not $ownerCommand -and $ownerProcess) {
        $isExpectedListener = ($ownerProcess.Name -in @("python.exe", "pythonw.exe") -and $remainingPort -eq $backendPort) -or
            ($ownerProcess.Name -eq "node.exe" -and $remainingPort -eq $vitePort)
    }
    if ($treeIds.Contains([int]$ownerId) -or $isExpectedListener) {
        [void]$trackedRootIds.Add([int]$ownerId)
        if ($remainingPort -eq $backendPort -and $ownerProcess.Name -in @("python.exe", "pythonw.exe")) {
            $ancestorId = [int]$ownerProcess.ParentProcessId
            $depth = 0
            while ($ancestorId -gt 0 -and $depth -lt 8) {
                $ancestor = $processes | Where-Object { $_.ProcessId -eq $ancestorId } | Select-Object -First 1
                if (-not $ancestor -or $ancestor.Name -notin @("python.exe", "pythonw.exe")) { break }
                [void]$trackedRootIds.Add($ancestorId)
                $ancestorId = [int]$ancestor.ParentProcessId
                $depth++
            }
        }
    }
    if (-not $ownerProcess) {
        # A killed reload parent can leave a Python spawn worker with the
        # listener inherited. Only adopt workers explicitly naming this dead
        # listener PID as their multiprocessing parent.
        $orphanWorkers = @($processes | Where-Object {
            $_.ParentProcessId -eq $ownerId -and
            $_.Name -eq "python.exe" -and
            $_.CommandLine -match "multiprocessing\.spawn.*spawn_main\(parent_pid=$ownerId,"
        })
        foreach ($worker in $orphanWorkers) { [void]$trackedRootIds.Add([int]$worker.ProcessId) }
    }
}
$treeIds = Get-DescendantProcessIds -RootIds @($trackedRootIds) -Processes $processes
$stopIds = @($treeIds | Where-Object { $_ -gt 0 } | Sort-Object { Get-ProcessDepth -ProcessId $_ -Processes $processes -TreeIds $treeIds } -Descending)
$stopFailures = @()
foreach ($processId in $stopIds) {
    try {
        Stop-Process -Id $processId -Force -ErrorAction Stop
    } catch {
        $stopFailures += "PID ${processId}: $($_.Exception.Message)"
    }
}
foreach ($processId in $stopIds) {
    try { Wait-Process -Id $processId -Timeout 5 -ErrorAction Stop } catch { }
}

# Wait for Windows to release inherited sockets before the final check.
$deadline = (Get-Date).AddSeconds(5)
do {
    $remaining = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -in $configuredPorts)
    if ($remaining.Count -eq 0) { break }
    Start-Sleep -Milliseconds 250
} while ((Get-Date) -lt $deadline)

if ($remaining.Count -gt 0) {
    $owners = foreach ($ownerId in ($remaining | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction SilentlyContinue
        if ($owner) { "PID $ownerId ($($owner.Name)): $($owner.CommandLine)" } else { "PID $ownerId (进程信息不可读)" }
    }
    $failureDetails = if ($stopFailures.Count -gt 0) { "; 停止错误: $($stopFailures -join '; ')" } else { "" }
    throw "实验 Web 服务未能完全停止，以下进程仍占用端口 $($remaining.LocalPort -join ', '): $($owners -join '; ')$failureDetails"
}

foreach ($name in @("web-backend.pid", "web-vite.pid")) {
    $pidPath = Join-Path $dataRoot $name
    if (Test-Path -LiteralPath $pidPath) { Remove-Item -LiteralPath $pidPath -Force }
}

Write-Host "实验 Web 服务已停止。" -ForegroundColor Green
