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

def build_report() -> dict[str, Any]:
    paths = [ROOT / "frontend" / "dist", ROOT / "frontend" / "src-tauri" / "binaries", ROOT / "frontend" / "src-tauri" / "target" / "x86_64-pc-windows-msvc" / "release" / "bundle", ROOT / "frontend" / "src-tauri" / "target" / "release" / "bundle"]
    return {"schema": "hydroagent.release_measurement.v1", "measured_at": datetime.now(UTC).isoformat(), "commit": git_commit(), "platform": platform.platform(), "artifacts": [file_measurement(path) for path in paths], "python": {"version": sys.version, "executable": sys.executable, "distributions": dependency_metadata()}, "runtime_observations": {"cold_start_ms": None, "first_channel_connection_ms": None, "idle_memory_bytes": None, "multi_channel_memory_bytes": None, "attachment_temp_growth_bytes": None, "log_growth_bytes": None, "note": "Requires a running packaged application and configured channel; no static value is fabricated."}}

def markdown(report: dict[str, Any]) -> str:
    lines = ["# S6-3 发行测量基线", "", f"- 测量时间：`{report['measured_at']}`", f"- commit：`{report['commit'] or 'unknown'}`", f"- 平台：`{report['platform']}`", "", "## 产物大小", "", "| 路径 | 文件数 | 大小 | SHA-256 |", "|---|---:|---:|---|"]
    for item in report["artifacts"]:
        lines.append(f"| `{item['path']}` | {item['file_count']} | {item['mib']} MiB | `{item['sha256'] or '目录汇总'}` |")
    lines.extend(["", "## 运行时测量", "", "当前报告不填充冷启动、首次连接、内存和临时目录增长数值；这些指标需要启动发行包并配置真实 channel 后采集。", "", f"Python 环境发现 `{len(report['python']['distributions'])}` 个发行包；完整许可证字段保存在 JSON 报告中。"])
    return "\n".join(lines) + "\n"

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path, default=ROOT / "docs" / "s6-3-release-measurement.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "docs" / "s6-3-release-measurement.md")
    args = parser.parse_args()
    report = build_report()
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(markdown(report), encoding="utf-8")
    print(f"wrote {args.json}")
    print(f"wrote {args.markdown}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
