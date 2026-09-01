"""Inject the release version and protected updater configuration into the release Tauri config."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "frontend" / "src-tauri" / "tauri.conf.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Release version to write into tauri.conf.json (e.g. 0.2.28)")
    args = parser.parse_args()

    public_key = os.environ.get("TAURI_UPDATER_PUBLIC_KEY", "").strip()
    endpoint = os.environ.get("TAURI_UPDATER_ENDPOINT", "").strip()
    if not public_key or not endpoint:
        raise SystemExit("TAURI_UPDATER_PUBLIC_KEY and TAURI_UPDATER_ENDPOINT are required")

    document = json.loads(CONFIG.read_text(encoding="utf-8"))
    document["version"] = args.version
    plugins = document.setdefault("plugins", {})
    plugins["updater"] = {
        "pubkey": public_key,
        "endpoints": [endpoint],
        "dangerousInsecureTransportProtocol": False,
    }
    document.setdefault("bundle", {})["createUpdaterArtifacts"] = True
    CONFIG.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
