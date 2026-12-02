"""Build a local Tauri release bundle with cross-platform Python entrypoint."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PRODUCT = json.loads((ROOT / "product.config.json").read_text(encoding="utf-8"))
PRODUCT_NAME = PRODUCT["productName"]
ENV_FILE = ROOT / ".env.release.local"
TAURI_CONFIG = ROOT / "frontend" / "src-tauri" / "tauri.conf.json"
REQUIRED_ENV_VARS = (
    "TAURI_SIGNING_PRIVATE_KEY",
    "TAURI_UPDATER_PUBLIC_KEY",
    "TAURI_UPDATER_ENDPOINT",
)


def import_local_env(path: Path) -> None:
    for line in path.read_text(encoding="utf-8").splitlines():
        trimmed = line.strip()
        if not trimmed or trimmed.startswith("#"):
            continue
        separator = trimmed.find("=")
        if separator < 1:
            raise SystemExit(f"Invalid release env line: {trimmed}")
        name = trimmed[:separator].strip()
        value = trimmed[separator + 1 :].strip()
        if value.startswith(("'", '"')) and value.endswith(value[:1]) and len(value) >= 2:
            value = value[1:-1]
        os.environ[name] = value


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is empty in .env.release.local")
    return value


def resolve_private_key(private_key: str) -> None:
    if "\n" in private_key or "\r" in private_key:
        return
    candidate = Path(private_key).expanduser()
    if candidate.exists():
        os.environ["TAURI_SIGNING_PRIVATE_KEY"] = str(candidate.resolve())


def run_command(command: list[str], cwd: Path | None = None) -> None:
    completed = subprocess.run(command, cwd=cwd)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def current_version() -> str:
    document = json.loads(TAURI_CONFIG.read_text(encoding="utf-8"))
    version = document.get("version")
    if not isinstance(version, str) or not version:
        raise SystemExit("tauri.conf.json is missing a string version")
    return version


def release_bundle_dir(target: str) -> Path:
    return ROOT / "frontend" / "src-tauri" / "target" / target / "release" / "bundle"


def normalize_macos_updater_artifact(target: str) -> None:
    bundle_dir = release_bundle_dir(target) / "macos"
    updater = next(iter(sorted(bundle_dir.glob("*.app.tar.gz"))), None)
    if updater is None:
        raise SystemExit(f"No macOS updater bundle found in {bundle_dir}")
    signature = updater.with_name(f"{updater.name}.sig")
    if not signature.is_file():
        raise SystemExit(f"No signature found for macOS updater bundle {updater}")

    destination = bundle_dir / f"{PRODUCT_NAME}_{target}.app.tar.gz"
    destination_signature = destination.with_name(f"{destination.name}.sig")
    if updater == destination:
        return
    destination.unlink(missing_ok=True)
    destination_signature.unlink(missing_ok=True)
    shutil.move(str(updater), str(destination))
    shutil.move(str(signature), str(destination_signature))


def verify_release_artifacts(target: str, platform: str) -> None:
    bundle_dir = release_bundle_dir(target)
    run_command(
        [sys.executable, "scripts/verify-release-artifacts.py", str(bundle_dir), "--platform", platform],
        cwd=ROOT,
    )
    updater = next(
        iter(sorted(path for path in bundle_dir.rglob("*") if path.is_file() and (
            path.name.endswith(".app.tar.gz") or path.suffix.lower() in {".exe", ".msi"}
        ))),
        None,
    )
    if updater is None or not updater.with_name(f"{updater.name}.sig").is_file():
        raise SystemExit(f"No signed updater bundle found in {bundle_dir}")


def build_release(target: str, skip_sidecar: bool, version: str) -> None:
    if not ENV_FILE.is_file():
        raise SystemExit("Missing .env.release.local. Copy .env.release.local.example and fill in the release values.")

    import_local_env(ENV_FILE)
    for name in REQUIRED_ENV_VARS:
        require_env(name)
    os.environ.setdefault("TAURI_SIGNING_PRIVATE_KEY_PASSWORD", "")
    resolve_private_key(require_env("TAURI_SIGNING_PRIVATE_KEY"))

    backup_dir = Path(tempfile.gettempdir())
    backup_path = backup_dir / f"{PRODUCT['slug']}-tauri.conf.{uuid.uuid4().hex}.json"
    shutil.copy2(TAURI_CONFIG, backup_path)

    try:
        config_command = [sys.executable, "scripts/prepare-tauri-release-config.py", "--version", version]
        if target.endswith("-apple-darwin"):
            clamav_dir = ROOT / ".build" / "clamav" / target
            run_command([sys.executable, "scripts/prepare-clamav.py", "--target", target, "--output", str(clamav_dir)], cwd=ROOT)
            config_command.extend(["--clamav-dir", str(clamav_dir)])
        run_command(config_command, cwd=ROOT)
        if not skip_sidecar:
            run_command([sys.executable, "scripts/build-sidecar.py", "--target", target], cwd=ROOT)

        npm_command = "npm.cmd" if os.name == "nt" else "npm"
        tauri_args = [npm_command, "run", "tauri", "build", "--", "--target", target]
        if target.endswith("-apple-darwin"):
            tauri_args.extend(["--bundles", "app,dmg"])
        run_command(tauri_args, cwd=ROOT / "frontend")
        if target.endswith("-apple-darwin"):
            normalize_macos_updater_artifact(target)
            verify_release_artifacts(target, "macos")
        elif target.endswith("-windows-msvc"):
            verify_release_artifacts(target, "windows")
        else:
            raise SystemExit(f"Unsupported release target: {target}")
    finally:
        if backup_path.is_file():
            shutil.move(str(backup_path), str(TAURI_CONFIG))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default="x86_64-pc-windows-msvc", help="Rust target triple used by Tauri")
    parser.add_argument("--skip-sidecar", action="store_true", help="Skip rebuilding the Runtime sidecar")
    parser.add_argument("--version", default="", help="Release version; defaults to the version in tauri.conf.json")
    args = parser.parse_args()
    version = args.version or current_version()
    build_release(args.target, args.skip_sidecar, version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
