import json
import plistlib
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit


def configure(
    app_root: Path,
    source: Path,
    version: str,
    local_hostname: str,
    api_origin: str,
    team_id: str,
    profile_name: str,
) -> None:
    app = app_root / "App"
    info_path = app / "Info.plist"
    with info_path.open("rb") as handle:
        info = plistlib.load(handle)
    api_host = urlsplit(api_origin).hostname
    if not api_host:
        raise SystemExit("IOS_API_URL must include a valid hostname.")
    info.update(
        NSMicrophoneUsageDescription="HyperAgent uses the microphone when you record a voice message or video.",
        NSCameraUsageDescription="HyperAgent uses the camera when you add a photo to a chat.",
        NSPhotoLibraryUsageDescription="HyperAgent lets you choose photos and videos to attach to a chat.",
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

    app_release_pattern = re.compile(
        r"(?ms)^\s+[A-F0-9]+ /\* Release \*/ = \{\n"
        r"(?P<configuration>.*?^\s+\};\n\s+name = Release;\n\s+\};)"
    )
    app_release_matches = [
        match
        for match in app_release_pattern.finditer(settings)
        if "PRODUCT_BUNDLE_IDENTIFIER = com.hyperagent.mobile;" in match.group("configuration")
    ]
    if len(app_release_matches) != 1:
        raise SystemExit("Could not find the generated iOS App Release build settings.")

    app_release = app_release_matches[0].group(0)
    signing_settings = {
        "CODE_SIGN_IDENTITY": '"Apple Distribution"',
        "CODE_SIGN_STYLE": "Manual",
        "DEVELOPMENT_TEAM": team_id,
        "PROVISIONING_PROFILE_SPECIFIER": json.dumps(profile_name),
    }
    for key, value in signing_settings.items():
        setting_pattern = rf"(?m)^(\s*){key} = [^;]+;"
        app_release, setting_count = re.subn(
            setting_pattern,
            rf"\g<1>{key} = {value};",
            app_release,
            count=1,
        )
        if not setting_count:
            insertion = f"\t\t\t\t{key} = {value};\n"
            app_release = app_release.replace("buildSettings = {\n", "buildSettings = {\n" + insertion, 1)
    settings = (
        settings[: app_release_matches[0].start()]
        + app_release
        + settings[app_release_matches[0].end() :]
    )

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
