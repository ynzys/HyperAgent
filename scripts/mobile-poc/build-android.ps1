param(
  [string]$PocRoot = "",
  [switch]$Clean,
  [switch]$UsbReverse,
  [string]$LanApiUrl = ""
)
$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $PocRoot) { $PocRoot = Join-Path $repoRoot ".build\mobile-app-poc" }
New-Item -ItemType Directory -Force -Path $PocRoot | Out-Null
$PocRoot = (Resolve-Path $PocRoot).Path
$frontendRoot = Join-Path $repoRoot "frontend"
$productConfig = Get-Content -LiteralPath (Join-Path $repoRoot "product.config.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$apiPort = [int]$productConfig.ports.webDevelopmentRuntime
$node = (Get-Command node.exe -ErrorAction Stop).Source
$vite = Join-Path $frontendRoot "node_modules\vite\bin\vite.js"
$capacitorCli = Join-Path $PocRoot "node_modules\@capacitor\cli\bin\capacitor"
$androidHome = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA "Android\Sdk" }
$javaHome = if ($env:JAVA_HOME) { $env:JAVA_HOME } else { "C:\Program Files\Android\Android Studio\jbr" }
if ($UsbReverse -and $LanApiUrl) { throw "Choose either USB reverse or LAN mode." }
$apiUrl = if ($LanApiUrl) { $LanApiUrl } elseif ($env:HYDROAGENT_POC_API_URL) { $env:HYDROAGENT_POC_API_URL } elseif ($UsbReverse) { "http://127.0.0.1:$apiPort" } else { "http://10.0.2.2:$apiPort" }
$apiUri = $null

if (-not [Uri]::TryCreate($apiUrl, [UriKind]::Absolute, [ref]$apiUri)) {
  throw "Android PoC API URL must be an absolute URL: $apiUrl"
}
$isEmulatorHttpApi = $apiUri.Scheme -eq "http" -and $apiUri.Host -eq "10.0.2.2" -and $apiUri.Port -eq $apiPort -and $apiUri.AbsolutePath -eq "/" -and -not $apiUri.Query -and -not $apiUri.Fragment
$isUsbReverseHttpApi = $apiUri.Scheme -eq "http" -and $apiUri.Host -eq "127.0.0.1" -and $apiUri.Port -eq $apiPort -and $apiUri.AbsolutePath -eq "/" -and -not $apiUri.Query -and -not $apiUri.Fragment
$lanIp = $null
$isLanHttpApi = $LanApiUrl -and $apiUri.Scheme -eq "http" -and [System.Net.IPAddress]::TryParse($apiUri.Host, [ref]$lanIp) -and $apiUri.Host -match '^192\.168\.\d{1,3}\.\d{1,3}$' -and $apiUri.Port -eq $apiPort -and $apiUri.AbsolutePath -eq "/" -and -not $apiUri.Query -and -not $apiUri.Fragment -and -not $apiUri.UserInfo
if ($LanApiUrl -and -not $isLanHttpApi) { throw "LAN debug mode requires http://192.168.x.x:$apiPort without a path or credentials." }
if ($UsbReverse -and -not $isUsbReverseHttpApi) {
  throw "USB reverse mode requires http://127.0.0.1:$apiPort; start adb reverse tcp:$apiPort tcp:$apiPort for the connected device."
}
if ($apiUri.Scheme -ne "https" -and -not $isEmulatorHttpApi -and -not ($UsbReverse -and $isUsbReverseHttpApi) -and -not $isLanHttpApi) {
  throw "Plain HTTP requires emulator, explicit USB reverse, or explicit -LanApiUrl debug mode; other API URLs must use HTTPS."
}
if (-not (Test-Path $androidHome)) { throw "Android SDK not found: $androidHome" }
if (-not (Test-Path (Join-Path $javaHome "bin\java.exe"))) { throw "Java runtime not found: $javaHome" }
if (-not (Test-Path $vite)) { throw "Frontend dependencies not found. Run npm ci in frontend first." }

& (Join-Path $PSScriptRoot "prepare-android.ps1") -PocRoot $PocRoot
$capacitorConfigPath = Join-Path $PocRoot "capacitor.config.json"
$capacitorConfig = Get-Content -LiteralPath $capacitorConfigPath -Raw | ConvertFrom-Json
$capacitorConfig.server.androidScheme = $apiUri.Scheme
$capacitorHostname = $apiUri.Host
if ($apiUri.Scheme -eq "https" -and $apiUri.Port -eq 443) {
  if ([Uri]::CheckHostName($apiUri.Host) -ne [UriHostNameType]::Dns -or $apiUri.Host -eq "localhost") {
    throw "HTTPS API URLs on the default port must use a DNS hostname so the local WebView origin can stay separate from the API origin."
  }
  $capacitorHostname = "mobile.$($apiUri.Host)"
}
$capacitorConfig.server.hostname = $capacitorHostname
$capacitorConfig.server.cleartext = [bool]($isEmulatorHttpApi -or ($UsbReverse -and $isUsbReverseHttpApi) -or $isLanHttpApi)
$capacitorConfig | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $capacitorConfigPath -Encoding utf8
$debugSourceRoot = Join-Path $PocRoot "android\app\src\debug"
$debugXmlRoot = Join-Path $debugSourceRoot "res\xml"
New-Item -ItemType Directory -Force -Path $debugXmlRoot | Out-Null
Copy-Item (Join-Path $PSScriptRoot "android\AndroidManifest.debug.xml") (Join-Path $debugSourceRoot "AndroidManifest.xml") -Force
Copy-Item (Join-Path $PSScriptRoot "android\network_security_config.debug.xml") (Join-Path $debugXmlRoot "network_security_config.xml") -Force
if ($isLanHttpApi) {
  $networkConfigPath = Join-Path $debugXmlRoot "network_security_config.xml"
  [xml]$networkConfig = Get-Content -LiteralPath $networkConfigPath -Raw
  $domainConfig = $networkConfig.CreateElement("domain-config")
  $domainConfig.SetAttribute("cleartextTrafficPermitted", "true")
  $domain = $networkConfig.CreateElement("domain")
  $domain.SetAttribute("includeSubdomains", "false")
  $domain.InnerText = $apiUri.Host
  [void]$domainConfig.AppendChild($domain)
  [void]$networkConfig.DocumentElement.AppendChild($domainConfig)
  $networkConfig.Save($networkConfigPath)
}
$env:ANDROID_HOME = $androidHome
$env:ANDROID_SDK_ROOT = $androidHome
$env:JAVA_HOME = $javaHome
$env:PATH = "$javaHome\bin;$env:PATH"
$vitePrefix = "VITE_$($productConfig.technicalPrefix)_"
Set-Item -Path "Env:${vitePrefix}API_URL" -Value $apiUri.GetLeftPart([System.UriPartial]::Authority)
Set-Item -Path "Env:${vitePrefix}MODE" -Value "web"
Set-Item -Path "Env:${vitePrefix}MOBILE_APP" -Value "true"

Push-Location $frontendRoot
try {
  & $node $vite build --config (Join-Path $PSScriptRoot "vite.mobile.config.ts") --mode web --outDir (Join-Path $PocRoot "www") --emptyOutDir
  if ($LASTEXITCODE -ne 0) { throw "Vite mobile build failed with exit code $LASTEXITCODE" }
} finally {
  Pop-Location
}

Push-Location $PocRoot
try {
  & $node $capacitorCli sync android
  if ($LASTEXITCODE -ne 0) { throw "Capacitor sync failed with exit code $LASTEXITCODE" }
  $gradleTasks = @()
  if ($Clean) { $gradleTasks += "clean" }
  $gradleTasks += "assembleDebug"
  & (Join-Path $PocRoot "android\gradlew.bat") -p (Join-Path $PocRoot "android") --no-daemon @gradleTasks
  if ($LASTEXITCODE -ne 0) { throw "Android debug build failed with exit code $LASTEXITCODE" }
} finally {
  Pop-Location
}

Get-FileHash (Join-Path $PocRoot "android\app\build\outputs\apk\debug\app-debug.apk") -Algorithm SHA256
