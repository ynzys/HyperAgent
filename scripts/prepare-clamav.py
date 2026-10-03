"""Prepare a relocatable ClamAV bundle for a native macOS release build."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import stat
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_TARGETS = {"aarch64-apple-darwin": "arm64", "x86_64-apple-darwin": "x86_64"}
SYSTEM_LIBRARY_PREFIXES = ("/usr/lib/", "/System/Library/", "/usr/libexec/")


def run(command: list[str], *, capture: bool = False) -> str:
    result = subprocess.run(command, check=True, text=True, capture_output=capture)
    return result.stdout.strip() if capture else ""


def copy_executable(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    destination.chmod(destination.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def rpath_directories(path: Path) -> list[Path]:
    output = run(["otool", "-l", str(path)], capture=True)
    directories: list[Path] = []
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == "cmd LC_RPATH" and index + 2 < len(lines):
            value = lines[index + 2].strip().split(" ", 1)[-1]
            candidate = Path(value)
            if candidate.is_dir():
                directories.append(candidate)
    return directories


def linked_libraries(path: Path) -> list[tuple[str, Path]]:
    output = run(["otool", "-L", str(path)], capture=True)
    libraries: list[tuple[str, Path]] = []
    rpaths = rpath_directories(path)
    for line in output.splitlines()[1:]:
        value = line.strip().split(" (", 1)[0]
        if not value or value.startswith(SYSTEM_LIBRARY_PREFIXES):
            continue
        if value.startswith("@rpath/"):
            candidates = [directory / value.removeprefix("@rpath/") for directory in rpaths]
            candidate = next((item for item in candidates if item.is_file()), None)
            if candidate is None:
                continue
        elif value.startswith("@"):
            continue
        else:
            candidate = Path(value)
        if candidate.is_file():
            libraries.append((value, candidate))
    return libraries


def bundle_linked_libraries(root: Path, binaries: list[Path]) -> None:
    lib_dir = root / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    pending = list(binaries)
    seen: set[Path] = set()
    while pending:
        current = pending.pop()
        resolved = current.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        for _original, dependency in linked_libraries(current):
            destination = lib_dir / dependency.name
            if os.path.realpath(dependency.parent) == os.path.realpath(lib_dir):
                if destination.is_file():
                    pending.append(destination)
                continue
            if os.path.commonpath((os.path.realpath(dependency), os.path.realpath(root))) == os.path.realpath(root):
                if destination.is_file():
                    pending.append(destination)
                continue
            if not dependency.is_file() or not dependency.resolve().is_file():
                continue
            if destination.exists():
                pending.append(destination)
                continue
            try:
                shutil.copy2(dependency, destination)
            except FileNotFoundError:
                # Homebrew can expose a dangling versioned symlink while resolving
                # @rpath dependencies; it is not a distributable library source.
                continue
            pending.append(destination)

    for file in [*binaries, *sorted(lib_dir.glob("*.dylib"))]:
        for original, dependency in linked_libraries(file):
            replacement = f"@loader_path/{dependency.name}"
            if file.parent.name == "bin":
                replacement = f"@loader_path/../lib/{dependency.name}"
            run(["install_name_tool", "-change", original, replacement, str(file)])
        if file.parent.name == "lib":
            run(["install_name_tool", "-id", f"@loader_path/{file.name}", str(file)])


def prepare_database(prefix: Path, output: Path) -> None:
    database = output / "db"
    database.mkdir(parents=True, exist_ok=True)
    config = output / "freshclam.conf"
    config.write_text(
        f"DatabaseDirectory {database}\nDatabaseMirror database.clamav.net\nChecks 24\nForeground yes\n",
        encoding="utf-8",
    )
    run([str(prefix / "bin" / "freshclam"), f"--config-file={config}", f"--datadir={database}"])
    if not list(database.glob("*.cvd")) and not list(database.glob("*.cld")):
        raise RuntimeError("freshclam did not produce a ClamAV signature database")


def copy_license(prefix: Path, output: Path) -> None:
    candidates = (
        prefix / "COPYING",
        prefix / "COPYING.txt",
        prefix / "share" / "doc" / "clamav" / "COPYING",
        prefix / "share" / "licenses" / "clamav" / "COPYING",
    )
    source = next((candidate for candidate in candidates if candidate.is_file()), None)
    if source is None:
        raise RuntimeError(f"ClamAV license file was not found under {prefix}")
    shutil.copy2(source, output / "COPYING")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, choices=sorted(SUPPORTED_TARGETS))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if platform.system() != "Darwin":
        raise SystemExit("ClamAV bundle preparation must run on macOS")
    expected_arch = SUPPORTED_TARGETS[args.target]
    if platform.machine() != expected_arch:
        raise SystemExit(f"Runner architecture {platform.machine()} does not match {args.target}")
    brew = shutil.which("brew")
    if not brew:
        raise SystemExit("Homebrew is required to prepare the macOS ClamAV bundle")

    run([brew, "install", "clamav"])
    prefix = Path(run([brew, "--prefix", "clamav"], capture=True))
    output = (args.output or ROOT / ".build" / "clamav" / args.target).resolve()
    if output.exists():
        shutil.rmtree(output)
    (output / "bin").mkdir(parents=True)
    copy_executable(prefix / "bin" / "clamscan", output / "bin" / "clamscan")
    copy_executable(prefix / "bin" / "clamdscan", output / "bin" / "clamdscan")
    copy_executable(prefix / "sbin" / "clamd", output / "bin" / "clamd")
    copy_executable(prefix / "bin" / "freshclam", output / "bin" / "freshclam")
    bundle_linked_libraries(
        output,
        [
            output / "bin" / "clamscan",
            output / "bin" / "clamdscan",
            output / "bin" / "clamd",
            output / "bin" / "freshclam",
        ],
    )
    prepare_database(prefix, output)
    copy_license(prefix, output)
    manifest = {
        "target": args.target,
        "architecture": expected_arch,
        "source": str(prefix),
        "files": sorted(str(path.relative_to(output)).replace("\\", "/") for path in output.rglob("*") if path.is_file()),
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared ClamAV bundle at {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
