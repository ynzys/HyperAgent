"""Inject the release version, product identity, and protected updater configuration into the release Tauri config."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "frontend" / "src-tauri" / "tauri.conf.json"
PRODUCT_CONFIG = ROOT / "product.config.json"


def apply_product_identity(document: dict, *, clamav_dir: Path | None = None) -> None:
    product = json.loads(PRODUCT_CONFIG.read_text(encoding="utf-8"))
    document["productName"] = product["productName"]
    document["identifier"] = product["appIdentifier"]
    windows = document.setdefault("app", {}).setdefault("windows", [])
    if windows:
        windows[0]["title"] = product["productName"]
    document.setdefault("bundle", {})["externalBin"] = [f"binaries/{product['runtime']['sidecarName']}"]
    bundle = document.setdefault("bundle", {})
    resources = bundle.get("resources", {})
    if clamav_dir is not None:
        if not clamav_dir.is_dir():
            raise SystemExit(f"ClamAV bundle does not exist: {clamav_dir}")
        if isinstance(resources, list):
            resources = {item: item for item in resources}
        resources[str(clamav_dir.resolve())] = "clamav"
    bundle["resources"] = resources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Release version to write into tauri.conf.json")
    parser.add_argument("--clamav-dir", type=Path, help="Prepared macOS ClamAV resource directory")
    parser.add_argument(
        "--channel",
        choices=("windows-x86_64", "darwin-aarch64", "darwin-x86_64"),
        help="Updater target channel for this build",
    )
    args = parser.parse_args()

    document = json.loads(CONFIG.read_text(encoding="utf-8"))
    configured_updater = document.get("plugins", {}).get("updater", {})
    configured_endpoints = configured_updater.get("endpoints", [])
    public_key = os.environ.get("TAURI_UPDATER_PUBLIC_KEY", "").strip() or str(configured_updater.get("pubkey", "")).strip()
    endpoint = os.environ.get("TAURI_UPDATER_ENDPOINT", "").strip()
    if not endpoint and configured_endpoints:
        endpoint = str(configured_endpoints[0]).strip()
    if not public_key or not endpoint:
        raise SystemExit("The updater public key and endpoint must be configured in tauri.conf.json or the release environment")

    apply_product_identity(document, clamav_dir=args.clamav_dir)
    document["version"] = args.version
    plugins = document.setdefault("plugins", {})
    channel_endpoint = endpoint
    if args.channel:
        endpoint_root, endpoint_name = endpoint.rsplit("/", 1)
        if endpoint_name != "latest.json":
            raise SystemExit("TAURI_UPDATER_ENDPOINT must end with latest.json")
        channel_endpoint = f"{endpoint_root}/latest-{args.channel}.json"
    plugins["updater"] = {
        "pubkey": public_key,
        "endpoints": [channel_endpoint],
        "dangerousInsecureTransportProtocol": False,
    }
    document.setdefault("bundle", {})["createUpdaterArtifacts"] = True
    CONFIG.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
