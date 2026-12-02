param(
  [string]$PocRoot = ""
)
$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $PocRoot) { $PocRoot = Join-Path $repoRoot ".build\mobile-master" }
New-Item -ItemType Directory -Force -Path $PocRoot | Out-Null
$PocRoot = (Resolve-Path $PocRoot).Path
$node = (Get-Command node.exe -ErrorAction Stop).Source
$packageJson = Join-Path $PocRoot "package.json"
$packageLock = Join-Path $PocRoot "package-lock.json"
$capacitorConfig = Join-Path $PocRoot "capacitor.config.json"
$capacitorCli = Join-Path $PocRoot "node_modules\@capacitor\cli\bin\capacitor"
$productConfig = Get-Content -LiteralPath (Join-Path $repoRoot "product.config.json") -Raw -Encoding UTF8 | ConvertFrom-Json

$sourcePackageJson = Join-Path $PSScriptRoot "package.json"
$sourcePackageLock = Join-Path $PSScriptRoot "package-lock.json"
$dependenciesChanged = -not (Test-Path $packageJson) -or -not (Test-Path $packageLock)
if (-not $dependenciesChanged) {
  $dependenciesChanged = (Get-FileHash -LiteralPath $sourcePackageJson).Hash -ne (Get-FileHash -LiteralPath $packageJson).Hash -or
    (Get-FileHash -LiteralPath $sourcePackageLock).Hash -ne (Get-FileHash -LiteralPath $packageLock).Hash
}

Copy-Item $sourcePackageJson $packageJson -Force
Copy-Item $sourcePackageLock $packageLock -Force
Copy-Item (Join-Path $PSScriptRoot "capacitor.config.json") $capacitorConfig -Force
$config = Get-Content -LiteralPath $capacitorConfig -Raw -Encoding UTF8 | ConvertFrom-Json
$config.appName = $productConfig.productName
$config | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $capacitorConfig -Encoding UTF8

if ($dependenciesChanged -or -not (Test-Path $capacitorCli)) {
  & npm.cmd ci --prefix $PocRoot
  if ($LASTEXITCODE -ne 0) { throw "Capacitor dependency install failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path (Join-Path $PocRoot "android\app"))) {
  Push-Location $PocRoot
  try {
    & $node $capacitorCli add android
    if ($LASTEXITCODE -ne 0) { throw "Capacitor Android platform creation failed with exit code $LASTEXITCODE" }
  } finally {
    Pop-Location
  }
}

$javaRoot = Join-Path $PocRoot "android\app\src\main\java\com\hyperagent\mobile"
$nativeBuildFile = Join-Path $PocRoot "android\app\build.gradle"
if ((Get-Content -LiteralPath $nativeBuildFile -Raw) -notmatch 'applicationId\s+"com\.hyperagent\.mobile"') {
  throw "Android applicationId does not match com.hyperagent.mobile. Use .build/mobile-master."
}
New-Item -ItemType Directory -Force -Path $javaRoot | Out-Null
Copy-Item (Join-Path $PSScriptRoot "android\MainActivity.java") (Join-Path $javaRoot "MainActivity.java") -Force
Copy-Item (Join-Path $PSScriptRoot "android\AppUpdaterPlugin.java") (Join-Path $javaRoot "AppUpdaterPlugin.java") -Force
Copy-Item (Join-Path $PSScriptRoot "android\VoiceRecorderPlugin.java") (Join-Path $javaRoot "VoiceRecorderPlugin.java") -Force

$xmlRoot = Join-Path $PocRoot "android\app\src\main\res\xml"
New-Item -ItemType Directory -Force -Path $xmlRoot | Out-Null
Copy-Item (Join-Path $PSScriptRoot "android\AndroidManifest.xml") (Join-Path $PocRoot "android\app\src\main\AndroidManifest.xml") -Force
Copy-Item (Join-Path $PSScriptRoot "android\network_security_config.xml") (Join-Path $xmlRoot "network_security_config.xml") -Force
$valuesRoot = Join-Path $PocRoot "android\app\src\main\res\values"
New-Item -ItemType Directory -Force -Path $valuesRoot | Out-Null
Copy-Item (Join-Path $PSScriptRoot "android\strings.xml") (Join-Path $valuesRoot "strings.xml") -Force
[xml]$strings = Get-Content -LiteralPath (Join-Path $valuesRoot "strings.xml") -Raw -Encoding UTF8
foreach ($item in $strings.resources.string) {
    if ($item.name -in @("app_name", "title_activity_main")) { $item.InnerText = $productConfig.productName }
}
$strings.Save((Join-Path $valuesRoot "strings.xml"))
Copy-Item (Join-Path $PSScriptRoot "android\res\*") (Join-Path $PocRoot "android\app\src\main\res") -Recurse -Force
& (Join-Path $PSScriptRoot "update-icons.ps1") -ResourceRoot (Join-Path $PocRoot "android\app\src\main\res")
Write-Output "Android PoC scaffold ready: $PocRoot"
