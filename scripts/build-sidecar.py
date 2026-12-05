from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "backend" / "runtime_entry.py"
OUTPUT_DIR = ROOT / "frontend" / "src-tauri" / "binaries"
PRODUCT = json.loads((ROOT / "product.config.json").read_text(encoding="utf-8"))
SIDECAR_NAME = PRODUCT["runtime"]["sidecarName"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, help="Rust target triple used by Tauri")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    work_dir = ROOT / ".build" / "pyinstaller"
    dist_dir = ROOT / ".build" / "sidecar-dist"
    work_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--onefile",
        "--name",
        SIDECAR_NAME,
        "--hidden-import",
        "app.main",
        # `zoneinfo` looks the IANA database up at runtime, so PyInstaller cannot see
        # the import; without these the packaged Runtime cannot resolve any task time zone.
        "--hidden-import",
        "tzdata",
        "--collect-submodules",
        "truststore",
        "--collect-data",
        "tzdata",
        "--collect-binaries",
        "imageio_ffmpeg",
        "--collect-data",
        "imageio_ffmpeg",
        "--paths",
        str(ROOT / "backend"),
        "--add-data",
        f"{ROOT / 'backend' / 'app' / 'agents'}{os.pathsep}app/agents",
        "--add-data",
        f"{ROOT / 'backend' / 'app' / 'data' / 'reasoning_templates.json'}{os.pathsep}app/data",
        "--add-data",
        f"{ROOT / 'backend' / 'app' / 'data' / 'model_configuration_templates.json'}{os.pathsep}app/data",
        "--add-data",
        f"{ROOT / 'backend' / 'app' / 'data' / 'fonts'}{os.pathsep}app/data/fonts",
        "--add-data",
        f"{ROOT / 'product.config.json'}{os.pathsep}.",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(work_dir),
        str(ENTRYPOINT),
    ]
    completed = subprocess.run(command, cwd=ROOT)
    if completed.returncode != 0:
        return completed.returncode

    suffix = ".exe" if args.target.endswith("-windows-msvc") else ""
    built = dist_dir / f"{SIDECAR_NAME}{suffix}"
    if not built.is_file():
        print(f"PyInstaller did not produce {built}", file=sys.stderr)
        return 1

    destination = OUTPUT_DIR / f"{SIDECAR_NAME}-{args.target}{suffix}"
    shutil.copy2(built, destination)
    print(f"Built {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
