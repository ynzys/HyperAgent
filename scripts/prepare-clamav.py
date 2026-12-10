"""Prepare a relocatable ClamAV bundle for a native macOS release build."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import tempfile
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_TARGETS = {"aarch64-apple-darwin": "arm64", "x86_64-apple-darwin": "x86_64"}
SYSTEM_LIBRARY_PREFIXES = ("/usr/lib/", "/System/Library/", "/usr/libexec/")
CLAMAV_VERSION = "1.5.5"
CLAMAV_PACKAGE_URL = (
    "https://github.com/Cisco-Talos/clamav/releases/download/"
    f"clamav-{CLAMAV_VERSION}/clamav-{CLAMAV_VERSION}.macos.universal.pkg"
)
CLAMAV_PACKAGE_SHA256 = "b69eecbfc4eba394d7ee44b07abe9d0215801c14819465876b6e5c739205fb51"
CLAMAV_INSTALL_PREFIX = Path("/usr/local/clamav")


def run(
    command: list[str],
    *,
    capture: bool = False,
    env: dict[str, str] | None = None,
) -> str:
    result = subprocess.run(command, check=True, text=True, capture_output=capture, env=env)
    return result.stdout.strip() if capture else ""


def copy_executable(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    destination.chmod(destination.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def rpath_directories(path: Path, package_prefix: Path) -> list[Path]:
    output = run(["otool", "-l", str(path)], capture=True)
    directories: list[Path] = []
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == "cmd LC_RPATH" and index + 2 < len(lines):
            value = lines[index + 2].strip().split(maxsplit=1)[1].split(" (offset", 1)[0]
            candidate = Path(value)
            if candidate.is_absolute():
                try:
                    candidate = package_prefix / candidate.relative_to(CLAMAV_INSTALL_PREFIX)
                except ValueError:
                    pass
            if candidate.is_dir():
                directories.append(candidate)
    return directories


def linked_libraries(path: Path, package_prefix: Path) -> list[tuple[str, Path]]:
    output = run(["otool", "-L", str(path)], capture=True)
    libraries: list[tuple[str, Path]] = []
    rpaths = rpath_directories(path, package_prefix)
    for line in output.splitlines()[1:]:
        value = line.strip().split(" (", 1)[0]
        if not value or value.startswith(SYSTEM_LIBRARY_PREFIXES):
            continue
        if value.startswith("@rpath/"):
            candidates = [directory / value.removeprefix("@rpath/") for directory in rpaths]
            candidate = next((item for item in candidates if item.is_file()), None)
            if candidate is None:
                raise RuntimeError(f"Unable to resolve {value} referenced by {path}")
        elif value.startswith("@"):
            continue
        else:
            candidate = Path(value)
        if candidate.is_file():
            libraries.append((value, candidate))
    return libraries


def bundle_linked_libraries(root: Path, binaries: list[Path], package_prefix: Path) -> None:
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
        for _original, dependency in linked_libraries(current, package_prefix):
            dependency = dependency.resolve()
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
        for original, dependency in linked_libraries(file, package_prefix):
            dependency = dependency.resolve()
            replacement = f"@loader_path/{dependency.name}"
            if file.parent.name == "bin":
                replacement = f"@loader_path/../lib/{dependency.name}"
            run(["install_name_tool", "-change", original, replacement, str(file)])
        if file.parent.name == "lib":
            run(["install_name_tool", "-id", f"@loader_path/{file.name}", str(file)])


def prepare_database(output: Path) -> None:
    database = output / "db"
    database.mkdir(parents=True, exist_ok=True)
    config = output / "freshclam.conf"
    config.write_text(
        f"DatabaseDirectory {database}\n"
        f"CVDCertsDirectory {output / 'etc' / 'certs'}\n"
        "DatabaseMirror database.clamav.net\nChecks 24\nForeground yes\n",
        encoding="utf-8",
    )
    run([
        str(output / "bin" / "freshclam"),
        f"--config-file={config}",
        f"--datadir={database}",
        f"--cvdcertsdir={output / 'etc' / 'certs'}",
    ], env=os.environ | {"CVD_CERTS_DIR": str(output / "etc" / "certs")})
    if not list(database.glob("*.cvd")) and not list(database.glob("*.cld")):
        raise RuntimeError("freshclam did not produce a ClamAV signature database")


def download_package(destination: Path) -> Path:
    request = urllib.request.Request(
        CLAMAV_PACKAGE_URL,
        headers={"User-Agent": "HyperAgent release build"},
    )
    digest = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=60) as response, destination.open("wb") as package:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            package.write(chunk)
    if digest.hexdigest() != CLAMAV_PACKAGE_SHA256:
        raise RuntimeError("Downloaded ClamAV package SHA-256 does not match the pinned release")
    return destination


def verify_package(package: Path) -> None:
    digest = hashlib.sha256()
    with package.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != CLAMAV_PACKAGE_SHA256:
        raise RuntimeError("ClamAV package SHA-256 does not match the pinned release")
    run(["pkgutil", "--check-signature", str(package)])


def extract_package(package: Path, destination: Path) -> tuple[Path, Path, Path]:
    run(["pkgutil", "--expand-full", str(package), str(destination)])
    programs = list(destination.glob("clamav-*.macos.universal-programs.pkg/Payload/usr/local/clamav"))
    libraries = list(destination.glob("clamav-*.macos.universal-libraries.pkg/Payload/usr/local/clamav"))
    licenses = list(destination.glob("Resources/License.txt"))
    if len(programs) != 1 or len(libraries) != 1 or len(licenses) != 1:
        raise RuntimeError("Official ClamAV package is missing its programs, libraries, or license payload")
    return programs[0], libraries[0], licenses[0]


def verify_architecture(binary: Path, expected_arch: str) -> None:
    architectures = set(run(["lipo", "-archs", str(binary)], capture=True).split())
    if expected_arch not in architectures:
        raise RuntimeError(f"{binary.name} does not contain the required {expected_arch} architecture")


def sign_for_build(paths: list[Path]) -> None:
    for path in paths:
        run(["codesign", "--force", "--sign", "-", str(path)])


def verify_scanner(output: Path) -> None:
    test_file = output / ".eicar-test.txt"
    test_file.write_text(
        "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*",
        encoding="ascii",
    )
    try:
        result = subprocess.run(
            [
                str(output / "bin" / "clamscan"),
                f"--database={output / 'db'}",
                "--no-summary",
                str(test_file),
            ],
            check=False,
            text=True,
            capture_output=True,
            env=os.environ | {"CVD_CERTS_DIR": str(output / "etc" / "certs")},
        )
        if result.returncode != 1 or "Eicar-Test-Signature FOUND" not in result.stdout:
            raise RuntimeError(f"ClamAV scanner self-test failed: {result.stdout}{result.stderr}")
    finally:
        test_file.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, choices=sorted(SUPPORTED_TARGETS))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--package", type=Path, help="Use a previously downloaded official ClamAV package")
    args = parser.parse_args()

    if platform.system() != "Darwin":
        raise SystemExit("ClamAV bundle preparation must run on macOS")
    expected_arch = SUPPORTED_TARGETS[args.target]
    if platform.machine() != expected_arch:
        raise SystemExit(f"Runner architecture {platform.machine()} does not match {args.target}")
    output = (args.output or ROOT / ".build" / "clamav" / args.target).resolve()
    if output.exists():
        shutil.rmtree(output)
    (output / "bin").mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="hyperagent-clamav-") as temporary:
        temporary_root = Path(temporary)
        package = args.package.resolve() if args.package else download_package(temporary_root / "clamav.pkg")
        if not package.is_file():
            raise SystemExit(f"ClamAV package does not exist: {package}")
        verify_package(package)
        programs_prefix, libraries_prefix, license_file = extract_package(
            package,
            temporary_root / "expanded",
        )
        for name, source in (
            ("clamscan", programs_prefix / "bin" / "clamscan"),
            ("clamdscan", programs_prefix / "bin" / "clamdscan"),
            ("clamd", programs_prefix / "sbin" / "clamd"),
            ("freshclam", programs_prefix / "bin" / "freshclam"),
        ):
            if not source.is_file():
                raise RuntimeError(f"Official ClamAV package is missing {source}")
            verify_architecture(source, expected_arch)
            copy_executable(source, output / "bin" / name)

        bundle_linked_libraries(
            output,
            [output / "bin" / name for name in ("clamscan", "clamdscan", "clamd", "freshclam")],
            libraries_prefix,
        )
        (output / "etc" / "certs").mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            programs_prefix / "etc" / "certs" / "clamav.crt",
            output / "etc" / "certs" / "clamav.crt",
        )
        shutil.copy2(license_file, output / "COPYING")
        bundle_paths = [
            *[output / "bin" / name for name in ("clamscan", "clamdscan", "clamd", "freshclam")],
            *sorted((output / "lib").glob("*.dylib")),
        ]
        sign_for_build(bundle_paths)
        prepare_database(output)
        verify_scanner(output)
        manifest = {
            "target": args.target,
            "architecture": expected_arch,
            "source": f"Cisco-Talos ClamAV {CLAMAV_VERSION} macOS universal package",
            "package_sha256": CLAMAV_PACKAGE_SHA256,
            "files": sorted(str(path.relative_to(output)).replace("\\", "/") for path in output.rglob("*") if path.is_file()),
        }
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared ClamAV bundle at {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
