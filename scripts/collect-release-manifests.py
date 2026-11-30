"""Download updater manifests for the newest retained OSS releases."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path
import json

VERSION_DIR_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
CHANNELS = ("windows-x86_64", "darwin-aarch64", "darwin-x86_64")


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} environment variable is required")
    return value


def run(command: list[str]) -> str:
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        raise SystemExit(f"Command failed: {' '.join(command)}\n{completed.stderr}")
    return completed.stdout


def version_key(version: tuple[int, int, int]) -> tuple[int, int, int]:
    return version


def retain_current_manifest(destination: Path, channel: str, version: str, retained: set[tuple[int, int, int]]) -> bool:
    version_parts = tuple(int(part) for part in version.split("."))
    retained_manifest = destination.with_name(f"v{version}-{channel}.json")
    if version_parts in retained and retained_manifest.is_file():
        destination.unlink()
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ossutil", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--keep", type=int, default=3)
    args = parser.parse_args()

    endpoint = require_env("OSS_ENDPOINT")
    region = require_env("OSS_REGION")
    access_key_id = require_env("OSS_ACCESS_KEY_ID")
    access_key_secret = require_env("OSS_ACCESS_KEY_SECRET")
    bucket = require_env("OSS_BUCKET")
    oss_prefix = json.loads((Path(__file__).resolve().parents[1] / "product.config.json").read_text(encoding="utf-8"))["update"]["ossPrefix"]
    base = f"oss://{bucket}/{oss_prefix}/releases"
    common = [
        str(args.ossutil), "-e", endpoint, "-i", access_key_id, "-k", access_key_secret,
        "--sign-version", "v4", "--region", region,
    ]

    versions: set[tuple[int, int, int]] = set()
    for line in run(common + ["ls", f"{base}/"]).splitlines():
        for match in VERSION_DIR_RE.finditer(line):
            versions.add(tuple(int(part) for part in match.groups()))

    newest = sorted(versions, key=version_key, reverse=True)[:args.keep]
    if not newest:
        raise SystemExit("No retained release directories found")
    args.out.mkdir(parents=True, exist_ok=True)
    for version in newest:
        tag = f"v{version[0]}.{version[1]}.{version[2]}"
        downloaded = 0
        for channel in CHANNELS:
            destination = args.out / f"{tag}-{channel}.json"
            result = subprocess.run(
                common + ["cp", f"{base}/{tag}/latest-{channel}.json", str(destination)],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                downloaded += 1
                print(f"downloaded {tag} {channel} manifest")
            else:
                destination.unlink(missing_ok=True)

        if downloaded == 0:
            destination = args.out / f"{tag}-legacy.json"
            run(common + ["cp", f"{base}/{tag}/latest.json", str(destination)])
            print(f"downloaded legacy {tag} manifest")

    retained = set(newest)
    for channel in CHANNELS:
        destination = args.out / f"current-{channel}.json"
        result = subprocess.run(
            common + ["cp", f"oss://{bucket}/{oss_prefix}/latest-{channel}.json", str(destination)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            destination.unlink(missing_ok=True)
            continue
        manifest = json.loads(destination.read_text(encoding="utf-8"))
        version = manifest.get("version") if isinstance(manifest, dict) else None
        if not isinstance(version, str):
            raise SystemExit(f"Platform manifest has no version: {destination}")
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
        if match is None:
            raise SystemExit(f"Invalid platform manifest version: {version}")
        if retain_current_manifest(destination, channel, version, retained):
            print(f"downloaded current {channel} manifest from retained history")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
