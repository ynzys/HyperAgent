"""Measure locally available release artifacts and runtime dependency metadata."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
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

def dependency_metadata() -> list[dict[str, Any]]:
    packages = []
    for distribution in sorted(metadata.distributions(), key=lambda item: item.metadata.get("Name", "").casefold()):
        name = distribution.metadata.get("Name")
        if name:
            packages.append({"name": name, "version": distribution.version, "license": distribution.metadata.get("License") or None, "requires": distribution.metadata.get_all("Requires-Dist") or []})
    return packages

def git_commit() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None

def build_report(target: str, version: str, runtime_path: Path | None) -> dict[str, Any]:
    target_root = ROOT / "frontend" / "src-tauri" / "target" / target / "release"
    sidecar_name = "hydroagent-runtime-" + target + (".exe" if target.endswith("-windows-msvc") else "")
    bundle = target_root / "bundle"
    files = sorted(
        path for path in bundle.rglob("*")
        if path.is_file() and version in path.name and not path.name.endswith(".sig")
    ) if bundle.exists() else []
    paths = [ROOT / "frontend" / "dist", ROOT / "frontend" / "src-tauri" / "binaries" / sidecar_name]
    artifact_items = [file_measurement(path) for path in paths]
    artifact_items.extend(file_measurement(path) for path in files)
    runtime = json.loads(runtime_path.read_text(encoding="utf-8-sig")) if runtime_path else None
    return {
        "schema": "hydroagent.release_measurement.v1",
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": git_commit(),
        "version": version,
        "target": target,
        "platform": platform.platform(),
        "artifacts": artifact_items,
        "python": {
            "version": sys.version,
            "executable": sys.executable,
            "distributions": dependency_metadata(),
        },
        "runtime_observations": runtime or {
            "cold_start_ms": None,
            "first_channel_connection_ms": None,
            "idle_memory_bytes": None,
            "multi_channel_memory_bytes": None,
            "attachment_temp_growth_bytes": None,
            "log_growth_bytes": None,
            "note": "Run scripts/measure-release-runtime.ps1 against the packaged app to collect runtime values.",
        },
    }

def markdown(report: dict[str, Any]) -> str:
    lines = ["# S6-3 发行测量基线", "", f"- 测量时间：`{report['measured_at']}`", f"- commit：`{report['commit'] or 'unknown'}`", f"- 版本 / target：`{report.get('version', 'unknown')} / {report.get('target', 'unknown')}`", f"- 平台：`{report['platform']}`", "", "## 产物大小", "", "| 路径 | 文件数 | 大小 | SHA-256 |", "|---|---:|---:|---|"]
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
    lines.extend(["", "目录大小是测量期间的净变化；负值表示启动清理了已有运行时数据。", "", f"Python 环境发现 `{len(report['python']['distributions'])}` 个发行包；完整许可证字段保存在 JSON 报告中。"])
    return "\n".join(lines) + "\n"

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path, default=ROOT / "docs" / "s6-3-release-measurement.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "docs" / "s6-3-release-measurement.md")
    parser.add_argument("--target", default="x86_64-pc-windows-msvc")
    parser.add_argument("--version", default="0.2.46")
    parser.add_argument("--runtime-json", type=Path)
    args = parser.parse_args()
    report = build_report(args.target, args.version, args.runtime_json)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(markdown(report), encoding="utf-8")
    print(f"wrote {args.json}")
    print(f"wrote {args.markdown}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
