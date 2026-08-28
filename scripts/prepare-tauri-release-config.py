"""Inject protected updater configuration into a temporary Tauri config."""

from __future__ import annotations

import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "frontend" / "src-tauri" / "tauri.conf.json"


def main() -> None:
    public_key = os.environ.get("TAURI_UPDATER_PUBLIC_KEY", "").strip()
    endpoint = os.environ.get("TAURI_UPDATER_ENDPOINT", "").strip()
    if not public_key or not endpoint:
        raise SystemExit("TAURI_UPDATER_PUBLIC_KEY and TAURI_UPDATER_ENDPOINT are required")

    document = json.loads(CONFIG.read_text(encoding="utf-8"))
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
