from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make-android-release-index.py"


def test_android_release_index_copies_apk_and_records_hash(tmp_path: Path) -> None:
    apk = tmp_path / "source.apk"
    apk.write_bytes(b"signed-apk-fixture")
    output = tmp_path / "release"

    subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--apk",
            str(apk),
            "--version",
            "0.2.71",
            "--tag",
            "android-v0.2.71",
            "--out-dir",
            str(output),
        ],
        check=True,
    )

    manifest = json.loads((output / "latest.json").read_text(encoding="utf-8"))
    artifact = manifest["artifact"]
    assert artifact["versionCode"] == 20071
    assert artifact["downloadUrl"] == artifact["url"] == "releases/android-v0.2.71/HydroAgent-Android-0.2.71.apk"
    assert artifact["sha256"] == hashlib.sha256((output / artifact["artifact"]).read_bytes()).hexdigest()
    assert (output / "latest.apk").read_bytes() == apk.read_bytes()
    assert (output / "HydroAgentApp.apk").read_bytes() == apk.read_bytes()
    page = (output / "download.html").read_text(encoding="utf-8")
    assert 'href="HydroAgentApp.apk"' in page
    assert '"DM Mono"' in page
    assert "Noto Sans SC" in page
    assert "网页不能静默安装" in page
    assert "USB 调试版" in page
    assert "#10191f" in page
    assert "#43d4cb" in page
    assert 'class="download-cta"' in page


def test_android_release_index_rejects_mismatched_tag(tmp_path: Path) -> None:
    apk = tmp_path / "source.apk"
    apk.write_bytes(b"apk")
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--apk",
            str(apk),
            "--version",
            "0.2.71",
            "--tag",
            "android-v0.2.70",
            "--out-dir",
            str(tmp_path / "release"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "tag must match" in result.stderr
