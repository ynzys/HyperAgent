"""Measure locally available release artifacts and runtime dependency metadata."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import ast
import subprocess
import sys
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

def file_measurement(path: Path) -> dict[str, Any]:
    files = [path] if path.is_file() else [item for item in path.rglob("*") if item.is_file()]
    total = sum(item.stat().st_size for item in files)
    digest = hashlib.sha256()
    if path.is_file():
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return {"path": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path), "exists": path.exists(), "file_count": len(files), "bytes": total, "mib": round(total / 1024 / 1024, 2), "sha256": digest.hexdigest() if path.is_file() else None}

def dependency_metadata(venv: Path | None = None) -> list[dict[str, Any]]:
    search_path = None
    if venv is not None:
        candidate = venv / ("Lib" if platform.system() == "Windows" else "lib") / "site-packages"
        if candidate.exists():
            search_path = [str(candidate)]
    packages = []
    distributions = metadata.distributions(path=search_path) if search_path else metadata.distributions()
    for distribution in sorted(distributions, key=lambda item: item.metadata.get("Name", "").casefold()):
        name = distribution.metadata.get("Name")
        if name:
            packages.append({"name": name, "version": distribution.version, "license": distribution.metadata.get("License") or None, "requires": distribution.metadata.get_all("Requires-Dist") or []})
    return packages


def _normal_path(value: str | Path) -> str:
    return str(value).replace("/", "\\").rstrip("\\").casefold()


def pyinstaller_bundle_metadata(toc_path: Path | None, venv: Path | None) -> dict[str, Any]:
    """Summarize files recorded by PyInstaller without walking 16k paths on disk."""
    empty = {
        "analysis_path": str(toc_path) if toc_path else None,
        "included_file_count": 0,
        "bundled_distributions": [],
        "bundled_distribution_count": 0,
        "license_evidence": [],
        "note": "PyInstaller Analysis-00.toc was not available.",
    }
    if toc_path is None or not toc_path.exists():
        return empty
    try:
        analysis = ast.literal_eval(toc_path.read_text(encoding="utf-8"))
        datas = analysis[11]
        py_modules = analysis[14]
        binaries = analysis[15]
    except (OSError, SyntaxError, ValueError, IndexError, TypeError) as exc:
        empty["note"] = f"Unable to parse PyInstaller Analysis-00.toc: {exc}"
        return empty
    included: list[tuple[str, str]] = []
    for row in (*datas, *py_modules, *binaries):
        if isinstance(row, (tuple, list)) and len(row) >= 2:
            included.append((str(row[0]), str(row[1])))
    file_owners: dict[str, str] = {}
    if venv is not None:
        site_packages = venv / ("Lib" if platform.system() == "Windows" else "lib") / "site-packages"
        for distribution in metadata.distributions(path=[str(site_packages)] if site_packages.exists() else None):
            name = distribution.metadata.get("Name")
            if not name:
                continue
            for file_name in distribution.files or ():
                try:
                    file_owners[_normal_path(distribution.locate_file(file_name))] = name
                except (OSError, ValueError):
                    continue
    bundled: set[str] = set()
    license_evidence: set[str] = set()
    license_names = ("license", "copying", "notice", "copyright")
    for archive_name, source_name in included:
        normalized = _normal_path(source_name)
        owner = file_owners.get(normalized)
        if owner:
            bundled.add(owner)
        base = archive_name.replace("\\", "/").rsplit("/", 1)[-1].casefold()
        if any(token in base for token in license_names):
            license_evidence.add(archive_name.replace("\\", "/"))
    return {
        "analysis_path": str(toc_path),
        "included_file_count": len(included),
        "bundled_distributions": sorted(bundled, key=str.casefold),
        "bundled_distribution_count": len(bundled),
        "license_evidence": sorted(license_evidence, key=str.casefold),
        "note": "Distribution membership is inferred from source paths in Analysis-00.toc; license evidence lists files actually recorded in the archive analysis.",
    }

def git_commit() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None

def build_report(
    target: str,
    version: str,
    runtime_path: Path | None,
    *,
    venv: Path | None = None,
    build_commit: str | None = None,
    toc_path: Path | None = None,
    runtime_scenarios: dict[str, Path] | None = None,
) -> dict[str, Any]:
    target_root = ROOT / "frontend" / "src-tauri" / "target" / target / "release"
    sidecar_name = "hyperagent-runtime-" + target + (".exe" if target.endswith("-windows-msvc") else "")
    bundle = target_root / "bundle"
    files = sorted(
        path for path in bundle.rglob("*")
        if path.is_file() and version in path.name and not path.name.endswith(".sig")
    ) if bundle.exists() else []
    paths = [ROOT / "frontend" / "dist", ROOT / "frontend" / "src-tauri" / "binaries" / sidecar_name]
    artifact_items = [file_measurement(path) for path in paths]
    artifact_items.extend(file_measurement(path) for path in files)
    runtime = json.loads(runtime_path.read_text(encoding="utf-8-sig")) if runtime_path else None
    scenarios: dict[str, Any] = {}
    if runtime is not None:
        scenarios["configured"] = runtime
    for name, path in (runtime_scenarios or {}).items():
        scenarios[name] = json.loads(path.read_text(encoding="utf-8-sig"))
    return {
        "schema": "hyperagent.release_measurement.v2",
        "measured_at": datetime.now(UTC).isoformat(),
        "measurement_commit": git_commit(),
        "build_commit": build_commit,
        "version": version,
        "target": target,
        "platform": platform.platform(),
        "artifacts": artifact_items,
        "python": {
            "version": sys.version,
            "executable": str((venv / "Scripts" / "python.exe") if venv and platform.system() == "Windows" else (venv / "bin" / "python") if venv else Path(sys.executable)),
            "distributions": dependency_metadata(venv),
        },
        "pyinstaller": pyinstaller_bundle_metadata(toc_path, venv),
        "runtime_observations": runtime or {
            "cold_start_ms": None,
            "first_channel_connection_ms": None,
            "idle_memory_bytes": None,
            "multi_channel_memory_bytes": None,
            "attachment_temp_growth_bytes": None,
            "log_growth_bytes": None,
            "note": "Run scripts/measure-release-runtime.ps1 against the packaged app to collect runtime values.",
        },
        "runtime_scenarios": scenarios,
    }

def markdown(report: dict[str, Any]) -> str:
    lines = ["# S6-3 发行测量基线", "", f"- 测量时间：`{report['measured_at']}`", f"- 测量工具 commit：`{report.get('measurement_commit') or 'unknown'}`", f"- 构建 commit：`{report.get('build_commit') or '未指定'}`", f"- 版本 / target：`{report.get('version', 'unknown')} / {report.get('target', 'unknown')}`", f"- 平台：`{report['platform']}`", "", "## 产物大小", "", "| 路径 | 文件数 | 大小 | SHA-256 |", "|---|---:|---:|---|"]
    for item in report["artifacts"]:
        lines.append(f"| `{item['path']}` | {item['file_count']} | {item['mib']} MiB | `{item['sha256'] or '目录汇总'}` |")
    runtime = report["runtime_observations"]
    lines.extend(["", "## 运行时测量", ""])
    for label, key, unit in (
        ("首次健康就绪", "cold_start_ms", "ms"),
        ("channel 首次连接", "first_channel_connection_ms", "ms"),
        ("采样进程工作集", "total_working_set_bytes", "bytes"),
        ("运行数据目录增长", "data_dir_growth_bytes", "bytes"),
        ("日志目录增长", "log_dir_growth_bytes", "bytes"),
    ):
        value = runtime.get(key)
        lines.append(f"- {label}：`{value} {unit}`" if value is not None else f"- {label}：未采集")
    channels = runtime.get("channels", [])
    if channels:
        lines.extend(["", "Channel 状态："])
        lines.extend(f"- `{channel['channel_id']}`：{channel['status']}" for channel in channels)
    pyinstaller = report.get("pyinstaller", {})
    lines.extend([
        "", "## 依赖与许可证证据", "",
        f"- 构建虚拟环境发行包：`{len(report['python']['distributions'])}` 个（用于说明构建环境）。",
        f"- PyInstaller 分析中记录的归档文件：`{pyinstaller.get('included_file_count', 0)}` 个。",
        f"- 从归档源路径推断的 bundled distributions：`{pyinstaller.get('bundled_distribution_count', 0)}` 个。",
        f"- 归档中实际记录的许可证/版权/NOTICE 文件：`{len(pyinstaller.get('license_evidence', []))}` 个。",
        "- 归档文件证据和构建环境元数据只说明当前构建内容，发布前仍需按各依赖许可证完成审阅。",
        "", "目录大小是测量期间的净变化；负值表示启动清理了已有运行时数据。",
    ])
    scenarios = report.get("runtime_scenarios", {})
    if scenarios:
        lines.extend(["", "## 运行场景矩阵", "", "| 场景 | 健康 | 冷启动 | 首个 channel | channel 数 | 工作集 | 清理 |", "|---|---|---:|---:|---:|---:|---|"])
        for name, item in scenarios.items():
            cold_start = item.get("cold_start_ms")
            first_channel = item.get("first_channel_connection_ms")
            working_set = item.get("total_working_set_bytes")
            lines.append(
                f"| `{name}` | {'通过' if item.get('health_ok') else '未通过'} | "
                f"{cold_start if cold_start is not None else '—'} ms | {first_channel if first_channel is not None else '—'} ms | "
                f"{len(item.get('channels', []))} | {working_set if working_set is not None else '—'} bytes | "
                f"{'通过' if item.get('process_cleanup_verified') else '未通过'} |"
            )
    return "\n".join(lines) + "\n"

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path, default=ROOT / "docs" / "s6-3-release-measurement.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "docs" / "s6-3-release-measurement.md")
    parser.add_argument("--target", default="x86_64-pc-windows-msvc")
    parser.add_argument("--version", default="0.2.48")
    parser.add_argument("--runtime-json", type=Path)
    parser.add_argument("--venv", type=Path, default=ROOT / "backend" / ".venv")
    parser.add_argument("--build-commit")
    parser.add_argument("--pyinstaller-toc", type=Path, default=ROOT / ".build" / "pyinstaller" / "hyperagent-runtime" / "Analysis-00.toc")
    parser.add_argument("--runtime-scenario", action="append", default=[], metavar="NAME=JSON", help="Add a named runtime observation JSON")
    args = parser.parse_args()
    extra_scenarios: dict[str, Path] = {}
    for value in args.runtime_scenario:
        name, separator, path = value.partition("=")
        if not separator or not name or not path:
            parser.error(f"--runtime-scenario must be NAME=JSON, got {value!r}")
        extra_scenarios[name] = Path(path)
    report = build_report(
        args.target, args.version, args.runtime_json,
        venv=args.venv if args.venv.exists() else None,
        build_commit=args.build_commit,
        toc_path=args.pyinstaller_toc if args.pyinstaller_toc.exists() else None,
        runtime_scenarios=extra_scenarios,
    )
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(markdown(report), encoding="utf-8")
    print(f"wrote {args.json}")
    print(f"wrote {args.markdown}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
