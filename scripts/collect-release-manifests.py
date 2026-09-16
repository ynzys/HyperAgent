"""Download updater manifests for the newest retained OSS releases."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path
import json

VERSION_DIR_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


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
        destination = args.out / f"{tag}.json"
        run(common + ["cp", f"{base}/{tag}/latest.json", str(destination)])
        print(f"downloaded {tag} manifest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())