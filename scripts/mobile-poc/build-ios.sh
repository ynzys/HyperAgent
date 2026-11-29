#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
poc_root="${POC_ROOT:-$repo_root/.build/mobile-master}"
api_url="${IOS_API_URL:-https://ha.myseek.fun}"
version="${IOS_APP_VERSION:-$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["version"])' "$repo_root/frontend/package.json")}" 

if [[ ! "$api_url" =~ ^https://[^/]+(/.*)?$ ]]; then
  echo "IOS_API_URL must be an HTTPS URL." >&2
  exit 1
fi
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "IOS_APP_VERSION must be MAJOR.MINOR.PATCH." >&2
  exit 1
fi

api_origin="$(python3 -c 'import sys, urllib.parse; parsed = urllib.parse.urlparse(sys.argv[1]); print(f"{parsed.scheme}://{parsed.netloc}")' "$api_url")"
mkdir -p "$repo_root/.build" "$poc_root"
poc_root="$(cd "$poc_root" && pwd)"
build_root="$(cd "$repo_root/.build" && pwd)"
case "$poc_root" in
  "$build_root"/*) ;;
  *) echo "POC_ROOT must be a child of $build_root." >&2; exit 1 ;;
esac

npm ci --prefix "$repo_root/frontend" --include=optional
cp "$repo_root/scripts/mobile-poc/package.json" "$poc_root/package.json"
cp "$repo_root/scripts/mobile-poc/package-lock.json" "$poc_root/package-lock.json"
cp "$repo_root/scripts/mobile-poc/capacitor.config.json" "$poc_root/capacitor.config.json"
npm ci --prefix "$poc_root"

ios_hostname="localhost"
node --input-type=module - "$repo_root" "$poc_root" "$ios_hostname" <<'NODE'
import fs from 'node:fs';
import path from 'node:path';

const [repoRoot, pocRoot, iosHostname] = process.argv.slice(2);
const product = JSON.parse(fs.readFileSync(path.join(repoRoot, 'product.config.json'), 'utf8'));
const configPath = path.join(pocRoot, 'capacitor.config.json');
const config = JSON.parse(fs.readFileSync(configPath, 'utf8'));
config.appName = product.productName;
config.server.hostname = iosHostname;
config.server.cleartext = false;
config.ios = { ...config.ios, contentInset: 'automatic', limitsNavigationsToAppBoundDomains: true };
config.plugins = {
  ...config.plugins,
  CapacitorHttp: { ...config.plugins?.CapacitorHttp, enabled: true },
};
fs.writeFileSync(configPath, `${JSON.stringify(config, null, 2)}\n`);
NODE

capacitor_cli="$poc_root/node_modules/@capacitor/cli/bin/capacitor"
if [[ ! -d "$poc_root/ios/App" ]]; then
  (cd "$poc_root" && node "$capacitor_cli" add ios)
fi

vite_prefix="VITE_$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["technicalPrefix"])' "$repo_root/product.config.json")_"
(cd "$repo_root/frontend" && env \
  "${vite_prefix}API_URL=$api_origin" \
  "${vite_prefix}MODE=web" \
  "${vite_prefix}MOBILE_APP=true" \
  "${vite_prefix}IOS_APP=true" \
  "$repo_root/frontend/node_modules/.bin/vite" build \
  --config "$repo_root/scripts/mobile-poc/vite.ios.config.ts" \
  --mode web --outDir "$poc_root/www" --emptyOutDir)

(cd "$poc_root" && node "$capacitor_cli" sync ios)

app_icon_dir="$poc_root/ios/App/App/Assets.xcassets/AppIcon.appiconset"
cp "$repo_root/scripts/mobile-poc/ios-app-icon.png" "$app_icon_dir/AppIcon-512@2x.png"

python3 - "$poc_root/ios/App/App/Info.plist" "$version" "$ios_hostname" "$api_origin" <<'PY'
import plistlib
import sys
from urllib.parse import urlsplit

path, version, local_hostname, api_origin = sys.argv[1:]
api_hostname = urlsplit(api_origin).hostname
if not api_hostname:
    raise SystemExit("IOS_API_URL must include a valid hostname.")

with open(path, "rb") as source:
    info = plistlib.load(source)
info["NSMicrophoneUsageDescription"] = "HydroAgent uses the microphone when you record a voice message."
info["CFBundleShortVersionString"] = version
info["ITSAppUsesNonExemptEncryption"] = False
app_bound_domains = info.get("WKAppBoundDomains", [])
if not isinstance(app_bound_domains, list):
    raise SystemExit("WKAppBoundDomains must be an array.")
for hostname in (local_hostname, api_hostname):
    if hostname not in app_bound_domains:
        app_bound_domains.append(hostname)
info["WKAppBoundDomains"] = app_bound_domains
with open(path, "wb") as destination:
    plistlib.dump(info, destination)
PY

archive_path="$poc_root/build/HydroAgent.xcarchive"
export_path="$poc_root/build/export"
export_options_path="${RUNNER_TEMP:-$poc_root/build}/HydroAgent-ExportOptions.plist"
rm -rf "$archive_path" "$export_path"
python3 - "$export_options_path" <<'PY'
import os
import plistlib
import sys

options = {
    "destination": "export",
    "method": "app-store-connect",
    "signingStyle": "manual",
    "stripSwiftSymbols": True,
    "teamID": os.environ["APPLE_TEAM_ID"],
    "uploadSymbols": True,
    "provisioningProfiles": {
        "com.hydroagent.mobile": os.environ["IOS_PROFILE_NAME"],
    },
}
with open(sys.argv[1], "wb") as destination:
    plistlib.dump(options, destination)
PY
xcodebuild\
  -project "$poc_root/ios/App/App.xcodeproj"\
  -scheme App\
  -configuration Release\
  -destination 'generic/platform=iOS'\
  -archivePath "$archive_path"\
  -derivedDataPath "$poc_root/build/DerivedData"\
  -allowProvisioningUpdates\
  CODE_SIGN_STYLE=Manual\
  CODE_SIGN_IDENTITY="Apple Distribution"\
  DEVELOPMENT_TEAM="$APPLE_TEAM_ID"\
  PROVISIONING_PROFILE_SPECIFIER="$IOS_PROFILE_NAME"\
  MARKETING_VERSION="$version"\
  CURRENT_PROJECT_VERSION="${GITHUB_RUN_ID:-1}"\
  archive

xcodebuild -exportArchive\
  -archivePath "$archive_path"\
  -exportPath "$export_path"\
  -exportOptionsPlist "$export_options_path"

mkdir -p "$repo_root/.build/ios-release"
cp "$export_path/App.ipa" "$repo_root/.build/ios-release/HydroAgent-iOS-$version.ipa"
shasum -a 256 "$repo_root/.build/ios-release/HydroAgent-iOS-$version.ipa"
