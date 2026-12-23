"""Build a native Linux image and export a single-architecture offline kit."""
import argparse
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy" / "docker"


def package(version, arch, output):
    image = f"hyperagent-web:{version}-{arch}"
    actual = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image], text=True
    ).strip()
    if actual != f"linux/{arch}":
        raise RuntimeError(f"Unexpected image platform: {actual}")
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"hyperagent-web-{version}-docker-{arch}.zip"
    temp = target.with_suffix(".partial")
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as bundle:
            for name in ("compose.yaml", ".env.example", "README.md", "start.cmd", "start.sh",
                         "stop.cmd", "stop.sh", "upgrade.cmd", "upgrade.sh",
                         "migrate-linux.sh", "migrate_linux.py", "migrate_databases.py"):
                content = (DEPLOY / name).read_text(encoding="utf-8")
                content = content.replace("@VERSION@", version).replace("@ARCH@", arch)
                bundle.writestr(name, content.replace("\n", "\r\n") if name.endswith(".cmd") else content)
            with bundle.open("image.tar", "w", force_zip64=True) as stream:
                with subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE) as proc:
                    with proc.stdout:
                        shutil.copyfileobj(proc.stdout, stream, 1024 * 1024)
                    if proc.wait():
                        raise RuntimeError("Docker image export failed")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=("amd64", "arm64"), required=True)
    parser.add_argument("--version")
    args = parser.parse_args()
    version = args.version or json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+([.-][0-9A-Za-z.-]+)?", version):
        parser.error("Invalid version")
    subprocess.run(["docker", "build", "--platform", f"linux/{args.arch}", "-f", "deploy/docker/Dockerfile",
                    "-t", f"hyperagent-web:{version}-{args.arch}", "."], cwd=ROOT, check=True)
    print(package(version, args.arch, ROOT / ".build/web-release"))
