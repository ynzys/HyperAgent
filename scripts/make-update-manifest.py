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

DESKTOP_TAG_PREFIX = {
    "windows-x86_64": "v",
    "darwin-aarch64": "macos-aarch64-v",
    "darwin-x86_64": "macos-x86_64-v",
}


def desktop_notes(changelog: Path, channel: str, version: str) -> str:
    """Match the actual desktop tag, even when a release includes different versions."""
    tag = DESKTOP_TAG_PREFIX[channel] + version
    sections: list[str] = []
    versioned = False
    for section in re.split(r"(?m)(?=^#{1,6} )", changelog.read_text(encoding="utf-8")):
        title, _, body = section.partition("\n")
        if title.startswith("## "):
            versioned = bool(re.match(r"^## \[[^\]]*\d+\.\d+\.\d+\]", title))
        if versioned and title.startswith("### 桌面更新概要 "):
            tags = title.removeprefix("### 桌面更新概要 ").split()
            sections.extend(body for candidate in tags if candidate == tag)
    if len(sections) > 1:
        raise SystemExit(f"Duplicate desktop update summaries for {tag} in {changelog}")
    if not sections:
        return ""
    bullets = [line.rstrip() for line in sections[0].splitlines() if line.startswith("- ") and line[2:].strip()]
    if not bullets:
        raise SystemExit(f"Empty desktop update summary for {tag} in {changelog}")
    return "\n".join(bullets)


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


def find_artifact(dist: Path, suffix: str, name_hint: str, version: str = "") -> Path | None:
    """Return the artifact matching suffix and name_hint.

    Prefer a file whose name carries the requested version. The distribution
    directory can still hold output from an earlier build - the Tauri bundle
    directory is part of the cached Rust target tree - and taking the first
    lexicographic match used to select that stale file. Artifacts that do not
    embed a version, such as the macOS updater archive, fall through to the
    first match.
    """
    matches = [
        candidate
        for candidate in sorted(dist.rglob("*"))
        if candidate.is_file()
        and not candidate.name.endswith(".sig")
        and candidate.name.endswith(suffix)
        and name_hint in candidate.name
    ]
    if not matches:
        return None
    if version:
        for candidate in matches:
            if version in candidate.name:
                return candidate
    return matches[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", default="")
    parser.add_argument("--repo", default="")
    parser.add_argument("--base-url", default="", help="Public base URL for artifacts (e.g. OSS CDN). Falls back to GitHub Releases when omitted.")
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--notes", default="")
    parser.add_argument("--changelog", type=Path, help="Read update notes from CHANGELOG.md.")
    parser.add_argument("--check-notes", action="store_true", help="Validate the desktop summary without building a manifest.")
    parser.add_argument("--notes-out", type=Path, help="Require the desktop summary and export it for the GitHub Release.")
    parser.add_argument("--channel", choices=tuple(dict.fromkeys(item[0] for item in SEARCH_ORDER)), help="Emit only one platform channel")
    args = parser.parse_args()

    strict = args.check_notes or args.notes_out is not None
    if strict and (not args.channel or not args.changelog or args.notes):
        parser.error("Desktop releases require --channel and --changelog without a --notes override")
    notes = args.notes.strip()
    if not notes and args.changelog:
        if args.channel:
            notes = desktop_notes(args.changelog, args.channel, args.version)
        if strict and not notes:
            tag = DESKTOP_TAG_PREFIX[args.channel] + args.version
            parser.error(f"Missing desktop update summary for {tag} in {args.changelog}. See docs/VERSIONING.md")
        if not notes:
            # Older releases synced to OSS may predate the per-tag summaries.
            notes = changelog_notes(args.changelog, args.version)
    if args.check_notes:
        return 0
    if not args.dist or not args.out:
        parser.error("--dist and --out are required for manifest generation")
    if not args.tag:
        raise SystemExit("--tag is required")
    if not args.base_url and not args.repo:
        raise SystemExit("Provide --base-url, or --repo for the GitHub Releases fallback")

    platforms: dict[str, dict[str, str]] = {}
    for platform, suffix, name_hint in SEARCH_ORDER:
        if args.channel and platform != args.channel:
            continue
        if platform in platforms:
            continue
        artifact = find_artifact(args.dist, suffix, name_hint, args.version)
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
    if args.notes_out:
        args.notes_out.write_text(notes + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
