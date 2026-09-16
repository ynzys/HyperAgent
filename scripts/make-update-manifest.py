"""Compose the Tauri updater manifest (latest.json) from staged release artifacts."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path


SEARCH_ORDER = (
    ("darwin-aarch64", ".app.tar.gz", "aarch64"),
    ("darwin-x86_64", ".app.tar.gz", "x86_64"),
    ("windows-x86_64", "-setup.exe", "x64"),
    ("windows-x86_64", ".msi", "x64"),
)


def changelog_notes(changelog: Path, version: str) -> str:
    """Extract the bullet list of one version section from CHANGELOG.md."""
    text = changelog.read_text(encoding="utf-8")
    match = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if match is None:
        return ""
    bullets = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("- ")]
    return "\n".join(bullets)


def find_artifact(dist: Path, suffix: str, name_hint: str) -> Path | None:
    for candidate in sorted(dist.rglob("*")):
        if not candidate.is_file():
            continue
        if candidate.name.endswith(".sig"):
            continue
        if not candidate.name.endswith(suffix):
            continue
        if name_hint not in candidate.name:
            continue
        return candidate
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", default="")
    parser.add_argument("--repo", default="")
    parser.add_argument("--base-url", default="", help="Public base URL for artifacts (e.g. OSS CDN). Falls back to GitHub Releases when omitted.")
    parser.add_argument("--dist", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--notes", default="")
    parser.add_argument("--changelog", default="", type=Path, help="CHANGELOG.md path; the section for --version fills empty --notes.")
    args = parser.parse_args()

    if not args.tag:
        raise SystemExit("--tag is required")
    if not args.base_url and not args.repo:
        raise SystemExit("Provide --base-url, or --repo for the GitHub Releases fallback")

    notes = args.notes
    if not notes and args.changelog and args.changelog.is_file():
        notes = changelog_notes(args.changelog, args.version)

    platforms: dict[str, dict[str, str]] = {}
    for platform, suffix, name_hint in SEARCH_ORDER:
        if platform in platforms:
            continue
        artifact = find_artifact(args.dist, suffix, name_hint)
        if artifact is None:
            continue
        signature = artifact.with_name(f"{artifact.name}.sig")
        if not signature.is_file():
            continue
        if args.base_url:
            url = f"{args.base_url.rstrip('/')}/{args.tag}/{artifact.name}"
        else:
            url = f"https://github.com/{args.repo}/releases/download/{args.tag}/{artifact.name}"
        platforms[platform] = {
            "url": url,
            "signature": signature.read_text(encoding="utf-8").strip(),
        }

    if not platforms:
        raise SystemExit("No signed updater artifacts found")

    manifest = {
        "version": args.version,
        "notes": notes,
        "pub_date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "platforms": platforms,
    }
    args.out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
