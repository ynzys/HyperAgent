# Isolated fault injection: never starts HyperAgent or binds its service ports.
$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('hyperagent-launch-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
$original = Get-Content -LiteralPath (Join-Path $repository 'scripts/start-web.ps1') -Raw
$launchedIds = [System.Collections.Generic.List[int]]::new()
try {
    foreach ($scenario in @('launch-failure', 'health-failure', 'orphan-root')) {
        $scenarioRoot = Join-Path $testRoot $scenario
        New-Item -ItemType Directory -Path $scenarioRoot | Out-Null
        $childFile = Join-Path $scenarioRoot 'child.ps1'
        $parentFile = Join-Path $scenarioRoot 'parent.ps1'
        $childPidFile = Join-Path $scenarioRoot 'child.pid'
        Set-Content -LiteralPath $childFile -Value 'Start-Sleep -Seconds 60'
        $parentSource = @"
`$child = Start-Process powershell.exe -ArgumentList @('-NoProfile','-File','`"$childFile`"') -WindowStyle Hidden -PassThru
Set-Content -LiteralPath '$childPidFile' -Value `$child.Id
$(if ($scenario -ne 'orphan-root') { 'Start-Sleep -Seconds 60' })
"@
        Set-Content -LiteralPath $parentFile -Value $parentSource
        $source = $original.Replace('$root = Split-Path -Parent $PSScriptRoot', "`$root = '$repository'")
        $source = $source.Replace('. (Join-Path $PSScriptRoot "product.ps1")', ". '$repository\scripts\product.ps1'")
        $source = $source.Replace('$webRoot = Join-Path $env:USERPROFILE "$($Product.paths.dataDirName)-web-dev"', "`$webRoot = '$scenarioRoot'")
        $injection = @'
function Get-NetTCPConnection { return $null }
function Write-Host {}
function Start-WebProcess {
    param($FilePath, $ArgumentList, $WorkingDirectory, $RedirectStandardOutput, $RedirectStandardError)
    return Start-Process @PSBoundParameters
}
function Wait-Http([string]$url, [int]$timeoutSeconds, [bool]$requireOk = $true) {
    if ($requireOk) {
        $deadline = (Get-Date).AddSeconds(10)
        while (-not (Test-Path -LiteralPath $childPidFile)) {
            if ((Get-Date) -gt $deadline) { throw 'Test child failed to start' }
            Start-Sleep -Milliseconds 50
        }
        $launchedIds.Add([int](Get-Content -LiteralPath $childPidFile))
        if ($scenario -eq 'orphan-root') { Start-Sleep -Milliseconds 500 }
        return $true
    }
    return $false
}
function Start-Process {
    param($FilePath, $ArgumentList, $WorkingDirectory, $RedirectStandardOutput, $RedirectStandardError, $WindowStyle, [switch]$PassThru, [switch]$Wait, $ErrorAction)
    if ($FilePath -like '*taskkill.exe') {
        Microsoft.PowerShell.Management\Start-Process @PSBoundParameters
        return
    }
    if ($FilePath -like '*node.exe' -and $scenario -ne 'health-failure') { throw 'Injected UI launch failure' }
    $process = Microsoft.PowerShell.Management\Start-Process powershell.exe -ArgumentList @('-NoProfile','-File', "`"$parentFile`"") -WindowStyle Hidden -PassThru
    $launchedIds.Add($process.Id)
    return $process
}
'@
        $source = $source.Replace('$ErrorActionPreference = "Stop"', ('$ErrorActionPreference = "Stop"' + "`nfunction Get-NetTCPConnection { return `$null }"))
        $source = $source.Replace('Write-Host "===', ($injection + "`n" + 'Write-Host "==='))
        $failed = $false
        try { & ([scriptblock]::Create($source)) } catch { $failed = $true }
        if (-not $failed) { throw "Expected failure: $scenario" }
        Start-Sleep -Milliseconds 250
        foreach ($id in $launchedIds) {
            if (Get-Process -Id $id -ErrorAction SilentlyContinue) { throw "Process survived rollback: $id ($scenario)" }
        }
        if (Test-Path -LiteralPath (Join-Path $scenarioRoot 'data/web-backend.pid')) { throw 'Backend PID file survived' }
        if (Test-Path -LiteralPath (Join-Path $scenarioRoot 'data/web-vite.pid')) { throw 'Vite PID file survived' }
        Write-Output "PASS: $scenario"
    }
} finally {
    foreach ($id in $launchedIds) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
    if ((Resolve-Path -LiteralPath $testRoot).Path.StartsWith([System.IO.Path]::GetTempPath(), [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
