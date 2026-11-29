"""Prune old version directories from the OSS update mirror, keeping the newest N."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
import json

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


def release_dirs_to_prune(
    directories: list[str], *, keep: int, protected_versions: set[tuple[int, int, int]]
) -> list[str]:
    newest = directories[-keep:] if keep else []
    keep_versions = {version_key(directory) for directory in newest} | protected_versions
    return [directory for directory in directories if version_key(directory) not in keep_versions]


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
    oss_prefix = json.loads((Path(__file__).resolve().parents[1] / "product.config.json").read_text(encoding="utf-8"))["update"]["ossPrefix"]
    base = f"oss://{bucket}/{oss_prefix}/releases"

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

    # ossutil ls prints object lines whose first field is the key (it may
    # include or omit the oss:// scheme depending on version). Collect the
    # distinct normalized version-directory (vX.Y.Z) from each line. Normalize
    # by forcing a leading "v" so legacy dirs like "0.2.9/" and "v0.2.9/"
    # collapse into one canonical version instead of being treated separately.
    listing = run(common + ["ls", f"{base}/"])
    version_dirs: dict[tuple[int, int, int], str] = {}
    for line in listing.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        tokens = stripped.split()
        key_candidate = next((t for t in tokens if "oss://" in t), tokens[-1] if tokens else "")
        for match in VERSION_DIR_RE.finditer(key_candidate):
            key = tuple(int(part) for part in match.groups())
            canonical = f"v{match.group(0).lstrip('v')}"
            # Keep the canonical "vX.Y.Z/" directory; prefer it if both exist.
            candidate = f"{base}/{canonical}/"
            current = version_dirs.get(key)
            if current is None or candidate.endswith(canonical + "/"):
                version_dirs[key] = candidate

    if not version_dirs:
        print("No version directories found under the releases prefix; nothing to prune")
        return 0

    dirs = sorted(version_dirs.values(), key=version_key)
    print(f"Discovered {len(dirs)} distinct versions:")
    for d in dirs:
        print(f"  {d}")
    if len(dirs) <= args.keep:
        print(f"Keeping all {len(dirs)} version(s); nothing to prune")
        return 0

    protected_versions: set[tuple[int, int, int]] = set()
    manifest_names = (
        "latest.json",
        "latest-windows-x86_64.json",
        "latest-darwin-aarch64.json",
        "latest-darwin-x86_64.json",
    )
    for manifest_name in manifest_names:
        destination = Path(f"/tmp/{manifest_name}")
        completed = subprocess.run(
            common + ["cp", f"oss://{bucket}/{oss_prefix}/{manifest_name}", str(destination)],
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            print("Could not inspect all platform manifests; skipping pruning to preserve referenced artifacts")
            return 0
        try:
            manifest = json.loads(destination.read_text(encoding="utf-8"))
            protected_versions.add(version_key(str(manifest["version"])))
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise SystemExit(f"Could not read platform manifest {destination}: {error}")

    to_remove = release_dirs_to_prune(dirs, keep=args.keep, protected_versions=protected_versions)
    if not to_remove:
        print("All older release directories are referenced by current platform channels")
        return 0
    print(f"Found {len(dirs)} version dirs; keeping newest {args.keep}, removing {len(to_remove)}:")
    for directory in to_remove:
        if args.dry_run:
            continue
        run(common + ["rm", "-r", "-f", f"{directory}"])
        print(f"  -> removed {directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
