import json
import plistlib
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit


def configure(app_root: Path, source: Path, version: str, local_hostname: str, api_origin: str) -> None:
    app = app_root / "App"
    info_path = app / "Info.plist"
    with info_path.open("rb") as handle:
        info = plistlib.load(handle)
    api_host = urlsplit(api_origin).hostname
    if not api_host:
        raise SystemExit("IOS_API_URL must include a valid hostname.")
    info.update(
        NSMicrophoneUsageDescription="HyperAgent uses the microphone when you record a voice message.",
        NSCameraUsageDescription="HyperAgent uses the camera when you add a photo to a chat.",
        NSPhotoLibraryUsageDescription="HyperAgent lets you choose photos to attach to a chat.",
        CFBundleShortVersionString=version,
        ITSAppUsesNonExemptEncryption=False,
        WKAppBoundDomains=list(dict.fromkeys([local_hostname, api_host])),
        HyperAgentAPIOrigin=api_origin,
    )
    with info_path.open("wb") as handle:
        plistlib.dump(info, handle)

    capacitor_config = app / "capacitor.config.json"
    with capacitor_config.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    package_classes = config.setdefault("packageClassList", [])
    if "HyperAgentTransfers" not in package_classes:
        package_classes.append("HyperAgentTransfers")
    with capacitor_config.open("w", encoding="utf-8") as handle:
        json.dump(config, handle, indent="\t")
        handle.write("\n")

    project = app_root / "App.xcodeproj" / "project.pbxproj"
    settings = project.read_text(encoding="utf-8")
    settings, count = re.subn(r"IPHONEOS_DEPLOYMENT_TARGET = [\d.]+;", "IPHONEOS_DEPLOYMENT_TARGET = 16.4;", settings)
    if not count:
        raise SystemExit("Could not find the generated iOS deployment targets.")

    for name, kind, phase, reference, build_file, anchor in (
        ("HyperAgentTransfers.swift", "sourcecode.swift", "Sources", "F13500010000000000000001", "F13500010000000000000002", "AppDelegate.swift"),
        ("PrivacyInfo.xcprivacy", "text.xml", "Resources", "F13500010000000000000003", "F13500010000000000000004", "capacitor.config.json"),
    ):
        shutil.copyfile(source / name, app / name)
        if reference in settings:
            continue
        group_pattern = rf"(?m)^(\t{{4}}[A-F0-9]+ /\* {re.escape(anchor)} \*/,\n)"
        phase_pattern = rf"(?m)^(\t{{4}}[A-F0-9]+ /\* {re.escape(anchor)} in {phase} \*/,\n)"
        settings, group_count = re.subn(group_pattern, rf"\1				{reference} /* {name} */,\n", settings)
        settings, phase_count = re.subn(phase_pattern, rf"\1				{build_file} /* {name} in {phase} */,\n", settings)
        if group_count != 1 or phase_count != 1:
            raise SystemExit(f"Could not add {name} to the generated iOS target.")
        settings = settings.replace(
            "/* End PBXFileReference section */",
            f'\t\t{reference} /* {name} */ = {{isa = PBXFileReference; lastKnownFileType = {kind}; path = {name}; sourceTree = "<group>"; }};\n'
            "/* End PBXFileReference section */",
        )
        settings = settings.replace(
            "/* End PBXBuildFile section */",
            f"\t\t{build_file} /* {name} in {phase} */ = {{isa = PBXBuildFile; fileRef = {reference} /* {name} */; }};\n"
            "/* End PBXBuildFile section */",
        )
    project.write_text(settings, encoding="utf-8")


if __name__ == "__main__":
    configure(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
