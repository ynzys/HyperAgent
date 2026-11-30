import json
import plistlib
import sys
import zipfile
from urllib.parse import urlsplit


def verify(ipa: str, version: str, api_origin: str) -> None:
    app = "Payload/App.app/"
    with zipfile.ZipFile(ipa) as archive:
        info = plistlib.loads(archive.read(app + "Info.plist"))
        privacy = plistlib.loads(archive.read(app + "PrivacyInfo.xcprivacy"))
        config = json.loads(archive.read(app + "capacitor.config.json"))
        executable = archive.read(app + info["CFBundleExecutable"])

    expected = {
        "CFBundleIdentifier": "com.hydroagent.mobile",
        "CFBundleShortVersionString": version,
        "MinimumOSVersion": "16.4",
        "HydroAgentAPIOrigin": api_origin,
        "WKAppBoundDomains": ["localhost", urlsplit(api_origin).hostname],
    }
    for key, value in expected.items():
        if info.get(key) != value:
            raise SystemExit(f"Invalid {key} in IPA: expected {value!r}, got {info.get(key)!r}")
    if config.get("plugins", {}).get("CapacitorHttp", {}).get("enabled") is not True:
        raise SystemExit("Capacitor HTTP is required by the iOS app.")
    if "HydroAgentTransfers" not in config.get("packageClassList", []):
        raise SystemExit("HydroAgentTransfers is missing from the native plugin registration list.")
    if b"HydroAgentTransfers" not in executable:
        raise SystemExit("Native file transfers are missing from the IPA.")
    if not any(
        entry.get("NSPrivacyAccessedAPIType") == "NSPrivacyAccessedAPICategoryFileTimestamp"
        and "C617.1" in entry.get("NSPrivacyAccessedAPITypeReasons", [])
        for entry in privacy.get("NSPrivacyAccessedAPITypes", [])
    ):
        raise SystemExit("The IPA is missing the Filesystem privacy declaration.")
    print(f"Verified HydroAgent iOS {version} IPA configuration and privacy manifest.")


if __name__ == "__main__":
    verify(*sys.argv[1:])
