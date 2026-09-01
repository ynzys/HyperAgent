"""Verify a Tauri release artifact directory contains the expected outputs."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--platform", required=True, choices=("windows", "macos"))
    args = parser.parse_args()

    files = [path for path in args.directory.rglob("*") if path.is_file()]
    if args.platform == "windows":
        expected = [path for path in files if path.suffix.lower() in {".msi", ".exe"}]
        if not expected:
            raise SystemExit(f"No Windows release artifact found in {args.directory}")
    else:
        dmg_artifacts = [path for path in files if path.suffix.lower() == ".dmg"]
        updater_artifacts = [path for path in files if path.name.endswith(".app.tar.gz")]
        if not dmg_artifacts:
            raise SystemExit(f"No macOS DMG installer found in {args.directory}")
        if not updater_artifacts:
            raise SystemExit(f"No macOS updater artifact found in {args.directory}")
        expected = [*dmg_artifacts, *updater_artifacts]

    for path in sorted(expected):
        print(f"{sha256(path)}  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
