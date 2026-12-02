from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "prune-oss-website-releases.py"
SPEC = importlib.util.spec_from_file_location("prune_oss_website_releases", SCRIPT)
assert SPEC and SPEC.loader
pruner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pruner)


def test_prune_candidates_keeps_newest_three_semver_tags() -> None:
    listing = "\n".join(
        [
            "oss://bucket/hyperagent/website/releases/website-v0.1.0/HyperAgent-website-0.1.0.zip",
            "oss://bucket/hyperagent/website/releases/website-v0.2.0/HyperAgent-website-0.2.0.zip",
            "oss://bucket/hyperagent/website/releases/website-v0.10.0/HyperAgent-website-0.10.0.zip",
            "oss://bucket/hyperagent/website/releases/website-v1.0.0/HyperAgent-website-1.0.0.zip",
            "oss://bucket/hyperagent/releases/v0.2.99/HyperAgent-0.2.99-x64-setup.exe",
        ]
    )

    assert pruner.prune_candidates(listing, keep=3) == ["website-v0.1.0"]


def test_prune_candidates_deduplicates_objects_from_same_release() -> None:
    listing = "\n".join(
        [
            "oss://bucket/hyperagent/website/releases/website-v0.1.0/HyperAgent-website-0.1.0.zip",
            "oss://bucket/hyperagent/website/releases/website-v0.1.0/latest.json",
        ]
    )

    assert pruner.prune_candidates(listing, keep=3) == []
