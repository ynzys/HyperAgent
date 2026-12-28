"""Plan release retention. Only a successful tag-push publish job can apply it."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

GITHUB_KEEP = 5
OSS_KEEP = 3
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
PREFIXES = {
    "windows-x86_64": "v",
    "darwin-aarch64": "macos-aarch64-v",
    "darwin-x86_64": "macos-x86_64-v",
    "web": "web-v",
    "android": "android-v",
    "ios": "ios-v",
    "website": "website-v",
}
DESKTOP = ("windows-x86_64", "darwin-aarch64", "darwin-x86_64")
OSS_PATHS = {"web": "/web", "android": "/app/android", "website": "/website"}
PRODUCT = json.loads((Path(__file__).resolve().parents[1] / "product.config.json").read_text(encoding="utf-8"))


def ordered_tags(tags, prefix: str) -> list[str]:
    """Only canonical release tags in this channel, newest numeric version first."""
    pattern = re.compile(re.escape(prefix) + VERSION)
    valid = {tag for tag in tags if pattern.fullmatch(tag)}
    return sorted(valid, key=lambda tag: tuple(map(int, tag[len(prefix):].split("."))), reverse=True)


def required_assets(channel: str, version: str) -> set[str]:
    """Files mirrored to OSS for this release, or the signed iOS package."""
    name = PRODUCT["productName"]
    if channel == "windows-x86_64":
        installer = f"{name}_{version}_x64-setup.exe"
        return {installer, installer + ".sig", f"latest-{channel}.json"}
    if channel in DESKTOP:
        arch = channel.removeprefix("darwin-")
        dmg = f"{name}_{version}_{'x64' if arch == 'x86_64' else arch}.dmg"
        updater = f"{name}_{arch}-apple-darwin.app.tar.gz"
        return {dmg, updater, updater + ".sig", f"latest-{channel}.json"}
    if channel == "web":
        return {f"{PRODUCT['slug']}-web-{version}-{suffix}" for suffix in (
            "linux-x86_64.tar.gz", "linux-aarch64.tar.gz", "docker-amd64.zip", "docker-arm64.zip",
        )}
    if channel == "android":
        return {f"{name}-Android-{version}.apk"}
    if channel == "ios":
        return {f"{name}-iOS-{version}.ipa"}
    if channel == "website":
        return {f"{name}-website-{version}.zip"}
    raise ValueError(f"Unknown channel: {channel}")


def github_candidates(releases: list[dict], channel: str, tag: str) -> list[dict]:
    prefix = PREFIXES[channel]
    official = {r["tag_name"]: r for r in releases if not r["draft"] and not r["prerelease"]}
    tags = ordered_tags(official, prefix)
    if tag not in tags:
        raise ValueError(f"Missing official release for {channel}: {tag}")
    if tag != tags[0]:
        raise ValueError(f"Refusing to prune from an older release: {tag}")
    expected = required_assets(channel, tag[len(prefix):])
    if channel in OSS_PATHS:
        expected.add("latest.json")
    uploaded = {a["name"] for a in official[tag]["assets"] if a["state"] == "uploaded" and a["size"] > 0}
    if missing := expected - uploaded:
        raise ValueError(f"Incomplete GitHub release {tag}: {sorted(missing)}")
    return [official[t] for t in tags[GITHUB_KEEP:] if not official[t].get("immutable")]


def oss_objects(listing: str, base: str) -> dict[str, set[str]]:
    """Use only the first directory below this product's exact release prefix."""
    result: dict[str, set[str]] = {}
    for line in listing.splitlines():
        fields = line.split()
        if not fields or not fields[-1].startswith(base + "/releases/"):
            continue
        tag, _, filename = fields[-1].removeprefix(base + "/releases/").partition("/")
        if filename:
            result.setdefault(tag, set()).add(filename)
    return result


def protected_tags(manifest: dict, desktop: bool) -> set[str]:
    if desktop:
        version = manifest["version"]
        if not re.fullmatch(VERSION, version) or not manifest["platforms"]:
            raise ValueError("Invalid desktop update manifest")
        protected = {"v" + version}
        urls = [entry["url"] for entry in manifest["platforms"].values()]
    else:
        protected = {manifest["tag"]}
        if "artifacts" in manifest:
            urls = [entry["url"] for entry in manifest["artifacts"]]
        elif isinstance(manifest["artifact"], dict):
            artifact = manifest["artifact"]
            urls = [artifact["url"], artifact.get("downloadUrl", artifact["url"])]
        else:
            urls = [manifest["url"]]
    if not urls:
        raise ValueError("Missing download URLs")
    for url in urls:
        match = re.search(r"(?:^|/)releases/([^/]+)/[^/]+$", urlsplit(url).path)
        if not match:
            raise ValueError("Unrecognized release URL in current manifest")
        protected.add(match[1])
    return protected


def oss(*args: str) -> str:
    # Never include the command line (which contains credentials) in CI errors.
    cmd = ["/tmp/ossutil", *args, "-e", os.environ["OSS_ENDPOINT"],
           "-i", os.environ["OSS_ACCESS_KEY_ID"], "-k", os.environ["OSS_ACCESS_KEY_SECRET"],
           "--sign-version", "v4", "--region", os.environ["OSS_REGION"]]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"ossutil {args[0]} failed (exit {result.returncode})")
    return result.stdout


def oss_candidates(channel: str, tag: str) -> list[str]:
    if channel == "ios":
        return []
    desktop = channel in DESKTOP
    base = f"oss://{os.environ['OSS_BUCKET']}/{PRODUCT['update']['ossPrefix']}{OSS_PATHS.get(channel, '')}"
    objects = oss_objects(oss("ls", f"{base}/releases/"), base)
    version = tag[len(PREFIXES[channel]):]
    directory = "v" + version if desktop else tag
    if missing := required_assets(channel, version) - objects.get(directory, set()):
        raise ValueError(f"Incomplete OSS release {directory}: {sorted(missing)}")

    manifests = ["latest.json"]
    if desktop:
        manifests.extend(f"latest-{target}.json" for target in DESKTOP)
    protected = {directory}
    with tempfile.TemporaryDirectory() as tmp:
        for name in manifests:
            path = Path(tmp) / name
            oss("cp", "-f", f"{base}/{name}", str(path))
            data = json.loads(path.read_text(encoding="utf-8"))
            protected.update(protected_tags(data, desktop))
    if not protected.issubset(objects):
        raise ValueError("Current update manifests refer to missing OSS release directories")
    prefix = "v" if desktop else PREFIXES[channel]
    older = ordered_tags(objects, prefix)[OSS_KEEP:]
    return [f"{base}/releases/{t}/" for t in older if t not in protected]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=PREFIXES, required=True)
    parser.add_argument("--tag", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--github-only", action="store_true", help="Preview GitHub retention without OSS access")
    mode.add_argument("--apply", action="store_true", help="Apply the plan after publishing the triggering tag")
    args = parser.parse_args()
    repository = os.getenv("GITHUB_REPOSITORY")
    if args.apply and (
        not repository or os.getenv("GITHUB_EVENT_NAME") != "push"
        or os.getenv("GITHUB_REF") != f"refs/tags/{args.tag}"
    ):
        parser.error("Retention requires a matching repository tag push")
    endpoint = f"repos/{repository or '{owner}/{repo}'}/releases"
    pages = json.loads(subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", endpoint + "?per_page=100"], encoding="utf-8",
    ))
    releases = github_candidates([r for page in pages for r in page], args.channel, args.tag)
    directories = [] if args.github_only else oss_candidates(args.channel, args.tag)
    print(f"{args.channel} after {args.tag} (apply={args.apply}): {len(releases)} GitHub releases to remove")
    if not args.github_only and args.channel != "ios":
        print(f"{len(directories)} OSS directories to remove")
    for release in releases:
        print(f"GitHub release: {release['tag_name']}")
        if args.apply:
            # Delete only the release object. The git tag and its history stay intact.
            subprocess.run(["gh", "api", "--method", "DELETE", f"{endpoint}/{int(release['id'])}"], check=True)
    for directory in directories:
        print(f"OSS: {directory}")
        if args.apply:
            oss("rm", "-r", "-f", directory)


if __name__ == "__main__":
    main()
