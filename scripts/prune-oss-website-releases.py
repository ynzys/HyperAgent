"""Prune old website release directories from OSS, keeping the newest N."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path


WEBSITE_TAG_RE = re.compile(r"(?:^|/)website-v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)/")


def release_versions(listing: str) -> list[tuple[tuple[int, int, int], str]]:
    versions: dict[tuple[int, int, int], str] = {}
    for line in listing.splitlines():
        for match in WEBSITE_TAG_RE.finditer(line.strip()):
            version = tuple(int(part) for part in match.groups())
            tag = f"website-v{'.'.join(str(part) for part in version)}"
            versions[version] = tag
    return sorted(versions.items())


def prune_candidates(listing: str, keep: int = 3) -> list[str]:
    if keep < 1:
        raise ValueError("keep must be at least 1")
    versions = release_versions(listing)
    return [tag for _, tag in versions[:-keep]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=int, default=3, help="Number of newest versions to keep")
    parser.add_argument("--dry-run", action="store_true", help="List what would be removed without deleting")
    args = parser.parse_args()
    if args.keep < 1:
        parser.error("--keep must be at least 1")

    required = ("OSS_ENDPOINT", "OSS_REGION", "OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET", "OSS_BUCKET")
    missing = [name for name in required if not os.environ.get(name, "").strip()]
    if missing:
        raise SystemExit(f"Missing required environment variables: {', '.join(missing)}")

    root = Path(__file__).resolve().parents[1]
    oss_prefix = json.loads((root / "product.config.json").read_text(encoding="utf-8"))["update"]["ossPrefix"]
    base = f"oss://{os.environ['OSS_BUCKET']}/{oss_prefix}/website/releases"
    ossutil = Path("/tmp/ossutil")
    if not ossutil.is_file():
        raise SystemExit("/tmp/ossutil not found; install ossutil before pruning")

    common = [
        str(ossutil),
        "-e", os.environ["OSS_ENDPOINT"],
        "-i", os.environ["OSS_ACCESS_KEY_ID"],
        "-k", os.environ["OSS_ACCESS_KEY_SECRET"],
        "--sign-version", "v4",
        "--region", os.environ["OSS_REGION"],
    ]
    listing = subprocess.run(common + ["ls", f"{base}/"], check=True, capture_output=True, text=True).stdout
    versions = release_versions(listing)
    print(f"Discovered {len(versions)} website release(s) under {base}/")
    for _, tag in versions:
        print(f"  {tag}")
    candidates = prune_candidates(listing, args.keep)
    if not candidates:
        print(f"Keeping all releases; retention limit is {args.keep}")
        return 0

    for tag in candidates:
        prefix = f"{base}/{tag}/"
        if args.dry_run:
            print(f"Would remove {prefix}")
            continue
        subprocess.run(common + ["rm", "-r", "-f", prefix], check=True)
        print(f"Removed {prefix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
