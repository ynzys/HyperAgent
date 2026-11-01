"""Build a self-contained Linux Web deployment archive.

The archive contains the Web backend source, the production React bundle, and
the native Linux systemd installer. Python dependencies are installed into a
target-side virtual environment by install.sh so the artifact stays portable
across Linux distributions and CPU-independent Python wheels.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND = ROOT / "backend"
STAGING_ROOT = ROOT / ".build" / "web-release"


def product_version() -> str:
    with (FRONTEND / "package.json").open(encoding="utf-8") as stream:
        value = json.load(stream).get("version")
    if not isinstance(value, str) or not value.strip():
        raise SystemExit("frontend/package.json is missing a version")
    return value.strip()


def run(command: list[str], *, cwd: Path) -> None:
    completed = subprocess.run(command, cwd=cwd)
    if completed.returncode:
        raise SystemExit(completed.returncode)


def npm_command() -> str:
    return "npm.cmd" if os.name == "nt" else "npm"


def build_frontend() -> None:
    run([npm_command(), "run", "build:web"], cwd=FRONTEND)


def copy_tree(source: Path, destination: Path) -> None:
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", ".pytest_cache", ".venv", "*.egg-info",
    ))


def stage(version: str, *, architecture: str, skip_frontend_build: bool) -> Path:
    if not skip_frontend_build:
        build_frontend()
    dist = FRONTEND / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("frontend/dist/index.html is missing; run npm run build:web first")

    package_name = f"hydroagent-web-{version}-linux-{architecture}"
    package_root = STAGING_ROOT / package_name
    if package_root.exists():
        shutil.rmtree(package_root)
    package_root.mkdir(parents=True)
    copy_tree(BACKEND, package_root / "backend")
    copy_tree(dist, package_root / "frontend" / "dist")
    copy_tree(ROOT / "packages" / "hydroagent-runtime", package_root / "packages" / "hydroagent-runtime")
    shutil.copy2(ROOT / "product.config.json", package_root / "product.config.json")
    copy_tree(ROOT / "deploy" / "linux" / "bin", package_root / "bin")
    copy_tree(ROOT / "deploy" / "linux" / "systemd", package_root / "systemd")
    copy_tree(ROOT / "deploy" / "linux" / "config", package_root / "config")
    for name in ("install.sh", "uninstall.sh"):
        shutil.copy2(ROOT / "deploy" / "linux" / name, package_root / name)
    shutil.copy2(ROOT / "scripts" / "check-web-linux.sh", package_root / "check-server.sh")
    (package_root / "VERSION").write_text(version + "\n", encoding="utf-8")
    readme = package_root / "README.txt"
    readme.write_text(
        "HydroAgent Web\n\n"
        "Run ./check-server.sh before installation, then sudo ./install.sh.\n"
        "The service is managed by systemd as hydroagent-web.service.\n"
        "Configuration: /etc/hydroagent-web/web.env\n"
        "Persistent data: /var/lib/hydroagent-web\n",
        encoding="utf-8",
    )
    for path in (package_root / "bin" / "hydroagent-web", package_root / "bin" / "hydroagent-publisher", package_root / "install.sh",
                 package_root / "uninstall.sh", package_root / "check-server.sh"):
        path.chmod(0o755)
    return package_root


def archive(package_root: Path, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    with tarfile.open(output, "w:gz") as tar:
        tar.add(package_root, arcname=package_root.name)
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="", help="Archive version; defaults to frontend/package.json")
    parser.add_argument(
        "--architecture",
        choices=("x86_64", "aarch64"),
        default="x86_64",
        help="Target Linux architecture label for the deployment archive",
    )
    parser.add_argument("--output", type=Path, default=None, help="Output .tar.gz path")
    parser.add_argument("--skip-frontend-build", action="store_true")
    args = parser.parse_args()
    version = args.version.strip() or product_version()
    if not version:
        raise SystemExit("Version must not be empty")
    package_root = stage(version, architecture=args.architecture, skip_frontend_build=args.skip_frontend_build)
    output = args.output or (STAGING_ROOT / f"{package_root.name}.tar.gz")
    result = archive(package_root, output.resolve())
    print(f"Built {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
