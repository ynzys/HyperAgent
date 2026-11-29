"""Merge per-platform updater manifests when all platform versions match."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def version_key(version: str) -> tuple[int, int, int]:
    parts = version.split(".")
    if len(parts) != 3 or any(not part.isdigit() for part in parts):
        raise SystemExit(f"Invalid semantic version in updater manifest: {version}")
    return tuple(int(part) for part in parts)  # type: ignore[return-value]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", action="append", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    manifests = [json.loads(path.read_text(encoding="utf-8")) for path in args.manifest if path.is_file()]
    if not manifests:
        print("No platform updater manifests are available")
        return 2

    for manifest in manifests:
        if not isinstance(manifest, dict) or not isinstance(manifest.get("version"), str):
            raise SystemExit("Updater manifest must contain a semantic version")
        version_key(manifest["version"])
    newest_version = max((manifest["version"] for manifest in manifests), key=version_key)
    newest_manifests = [manifest for manifest in manifests if manifest["version"] == newest_version]

    platforms: dict[str, object] = {}
    notes: list[str] = []
    pub_dates: list[str] = []
    for manifest in newest_manifests:
        channel_platforms = manifest.get("platforms")
        if not isinstance(channel_platforms, dict) or len(channel_platforms) != 1:
            raise SystemExit("Each channel manifest must contain exactly one platform")
        overlap = platforms.keys() & channel_platforms.keys()
        if overlap:
            raise SystemExit(f"Duplicate platform entries: {', '.join(sorted(overlap))}")
        platforms.update(channel_platforms)
        note = manifest.get("notes")
        if isinstance(note, str) and note and note not in notes:
            notes.append(note)
        pub_date = manifest.get("pub_date")
        if isinstance(pub_date, str):
            pub_dates.append(pub_date)

    merged = {
        "version": newest_version,
        "notes": "\n".join(notes),
        "pub_date": max(pub_dates) if pub_dates else "",
        "platforms": platforms,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    print(f"Merged updater manifests for version {merged['version']} ({', '.join(sorted(platforms))})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
