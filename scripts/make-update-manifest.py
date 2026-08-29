"""Compose the Tauri updater manifest (latest.json) from staged release artifacts."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path


SEARCH_ORDER = (
    ("darwin-aarch64", "aarch64-apple-darwin", "macos", ".app.tar.gz"),
    ("darwin-x86_64", "x86_64-apple-darwin", "macos", ".app.tar.gz"),
    ("windows-x86_64", "x86_64-pc-windows-msvc", "nsis", ".exe"),
    ("windows-x86_64", "x86_64-pc-windows-msvc", "msi", ".msi"),
)


def find_artifact(dist: Path, target: str, bundle_name: str, suffix: str) -> Path | None:
    for candidate in sorted(dist.rglob("*")):
        if not candidate.is_file():
            continue
        parts = {part.lower() for part in candidate.parts}
        if target not in candidate.as_posix():
            continue
        if bundle_name.lower() not in parts:
            continue
        if candidate.name.endswith(".sig"):
            continue
        if not candidate.name.endswith(suffix):
            continue
        return candidate
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--dist", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--notes", default="")
    args = parser.parse_args()

    platforms: dict[str, dict[str, str]] = {}
    for platform, target, bundle_name, suffix in SEARCH_ORDER:
        artifact = find_artifact(args.dist, target, bundle_name, suffix)
        if artifact is None:
            continue
        signature = artifact.with_name(f"{artifact.name}.sig")
        if not signature.is_file():
            continue
        platforms[platform] = {
            "url": f"https://github.com/{args.repo}/releases/download/{args.tag}/{artifact.name}",
            "signature": signature.read_text(encoding="utf-8").strip(),
        }

    if not platforms:
        raise SystemExit("No signed updater artifacts found")

    manifest = {
        "version": args.version,
        "notes": args.notes,
        "pub_date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "platforms": platforms,
    }
    args.out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
