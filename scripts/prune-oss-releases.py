"""Prune old version directories from the OSS update mirror, keeping the newest N."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

VERSION_DIR_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def require_env(name: str) -> str:
    value = __import__("os").environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} environment variable is required")
    return value


def run(cmd: list[str]) -> str:
    completed = subprocess.run(cmd, capture_output=True, text=True)
    if completed.returncode != 0:
        raise SystemExit(f"Command failed: {' '.join(cmd)}\n{completed.stderr}")
    return completed.stdout


def version_key(name: str) -> tuple[int, int, int]:
    match = VERSION_DIR_RE.search(name)
    if not match:
        raise SystemExit(f"Cannot parse version from directory name: {name}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=int, default=3, help="Number of newest versions to keep")
    parser.add_argument("--dry-run", action="store_true", help="List what would be removed without deleting")
    args = parser.parse_args()

    endpoint = require_env("OSS_ENDPOINT")
    region = require_env("OSS_REGION")
    access_key_id = require_env("OSS_ACCESS_KEY_ID")
    access_key_secret = require_env("OSS_ACCESS_KEY_SECRET")
    bucket = require_env("OSS_BUCKET")
    base = f"oss://{bucket}/hyperagent/releases"

    ossutil = Path("/tmp/ossutil")
    if not ossutil.is_file():
        raise SystemExit("/tmp/ossutil not found; install ossutil before running prune")

    common = [
        str(ossutil),
        "-e", endpoint,
        "-i", access_key_id,
        "-k", access_key_secret,
        "--sign-version", "v4",
        "--region", region,
    ]

    listing = run(common + ["ls", f"{base}/"])
    dirs = sorted(
        {line.split()[0] for line in listing.splitlines() if "oss://" in line},
        key=version_key,
    )
    if len(dirs) <= args.keep:
        print(f"Keeping all {len(dirs)} version(s); nothing to prune")
        return 0

    to_remove = dirs[:-args.keep]
    print(f"Found {len(dirs)} version dirs; keeping newest {args.keep}, removing {len(to_remove)}:")
    for directory in to_remove:
        print(f"  {directory}")
        if args.dry_run:
            continue
        run(common + ["rm", "-r", "-f", f"{directory}"])
        print(f"  -> removed {directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
