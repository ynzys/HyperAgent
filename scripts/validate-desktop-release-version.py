"""Validate a desktop platform tag against the latest published channels."""

from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.request


CHANNELS = ("windows-x86_64", "darwin-aarch64", "darwin-x86_64")
TAG_PATTERNS = {
    "windows-x86_64": re.compile(r"^v(\d+\.\d+\.\d+)$"),
    "darwin-aarch64": re.compile(r"^macos-aarch64-v(\d+\.\d+\.\d+)$"),
    "darwin-x86_64": re.compile(r"^macos-x86_64-v(\d+\.\d+\.\d+)$"),
}


def version_key(version: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if match is None:
        raise ValueError(f"Invalid semantic version: {version}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def load_version(url: str) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            document = json.load(response)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    version = document.get("version") if isinstance(document, dict) else None
    if not isinstance(version, str):
        return None
    version_key(version)
    return version


def load_channel_version(url: str, channel: str, fallback: str | None = None) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            document = json.load(response)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return fallback
    platforms = document.get("platforms") if isinstance(document, dict) else None
    entry = platforms.get(channel) if isinstance(platforms, dict) else None
    if not isinstance(entry, dict):
        return fallback
    artifact_url = entry.get("url") if isinstance(entry, dict) else None
    if isinstance(artifact_url, str):
        match = re.search(r"/v(\d+\.\d+\.\d+)/", artifact_url)
        if match:
            return match.group(1)
    manifest_version = document.get("version") if isinstance(document, dict) else None
    if isinstance(manifest_version, str):
        version_key(manifest_version)
        return manifest_version
    return fallback


def expected_release_version(channel_versions: dict[str, str], channel: str) -> str:
    newest_version = max(channel_versions.values(), key=version_key)
    target_version = channel_versions[channel]
    if version_key(target_version) < version_key(newest_version):
        return newest_version
    major, minor, patch = version_key(newest_version)
    return f"{major}.{minor}.{patch + 1}"


def release_version_is_allowed(tagged_version: str, minimum_version: str) -> bool:
    return version_key(tagged_version) >= version_key(minimum_version)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=CHANNELS, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--endpoint", required=True, help="Public URL ending in latest.json")
    parser.add_argument(
        "--initial-version",
        help="Version already present in the source when this product's updater channel has not been published",
    )
    args = parser.parse_args()

    tag_match = TAG_PATTERNS[args.channel].fullmatch(args.tag)
    if tag_match is None:
        raise SystemExit(f"Tag {args.tag!r} does not belong to channel {args.channel}")
    tagged_version = tag_match.group(1)

    endpoint_root, endpoint_name = args.endpoint.rsplit("/", 1)
    if endpoint_name != "latest.json":
        raise SystemExit("The updater endpoint must end with latest.json")

    legacy_version = load_version(args.endpoint)
    if legacy_version is None:
        if not args.initial_version:
            raise SystemExit(f"Could not read the existing updater manifest at {args.endpoint}")
        version_key(args.initial_version)
        legacy_version = args.initial_version

    published = {}
    for channel in CHANNELS:
        channel_url = f"{endpoint_root}/latest-{channel}.json"
        channel_version = load_channel_version(channel_url, channel)
        if channel_version is None:
            channel_version = load_channel_version(args.endpoint, channel, legacy_version)
        published[channel] = channel_version

    expected_version = expected_release_version(published, args.channel)

    if not release_version_is_allowed(tagged_version, expected_version):
        current = ", ".join(f"{channel}={version}" for channel, version in published.items())
        raise SystemExit(
            f"Tag version {tagged_version} is too old for {args.channel}. "
            f"Published channels: {current}. Minimum allowed version is {expected_version}."
        )

    print(f"Validated {args.tag} for {args.channel}; latest channel versions: {published}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
