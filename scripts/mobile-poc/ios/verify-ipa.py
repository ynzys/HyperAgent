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
        "CFBundleIdentifier": "com.hyperagent.mobile",
        "CFBundleShortVersionString": version,
        "MinimumOSVersion": "16.4",
        "HyperAgentAPIOrigin": api_origin,
        "WKAppBoundDomains": ["localhost", urlsplit(api_origin).hostname],
    }
    for key, value in expected.items():
        if info.get(key) != value:
            raise SystemExit(f"Invalid {key} in IPA: expected {value!r}, got {info.get(key)!r}")
    for key in ("NSCameraUsageDescription", "NSMicrophoneUsageDescription", "NSPhotoLibraryUsageDescription"):
        if not isinstance(info.get(key), str) or not info[key].strip():
            raise SystemExit(f"The IPA is missing {key} for mobile media capture and attachments.")
    if config.get("plugins", {}).get("CapacitorHttp", {}).get("enabled") is not True:
        raise SystemExit("Capacitor HTTP is required by the iOS app.")
    if "HyperAgentTransfers" not in config.get("packageClassList", []):
        raise SystemExit("HyperAgentTransfers is missing from the native plugin registration list.")
    if b"HyperAgentTransfers" not in executable:
        raise SystemExit("Native file transfers are missing from the IPA.")
    if not any(
        entry.get("NSPrivacyAccessedAPIType") == "NSPrivacyAccessedAPICategoryFileTimestamp"
        and "C617.1" in entry.get("NSPrivacyAccessedAPITypeReasons", [])
        for entry in privacy.get("NSPrivacyAccessedAPITypes", [])
    ):
        raise SystemExit("The IPA is missing the Filesystem privacy declaration.")
    print(f"Verified HyperAgent iOS {version} IPA configuration and privacy manifest.")


if __name__ == "__main__":
    verify(*sys.argv[1:])
