from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make-web-release-index.py"


def test_web_release_index_generates_styled_download_and_install_page(tmp_path: Path) -> None:
    x64 = tmp_path / "hyperagent-web-0.4.2-linux-x86_64.tar.gz"
    arm = tmp_path / "hyperagent-web-0.4.2-linux-aarch64.tar.gz"
    x64.write_bytes(b"x64-package")
    arm.write_bytes(b"arm-package")
    output = tmp_path / "release"

    subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version",
            "0.4.2",
            "--tag",
            "web-v0.4.2",
            "--archive",
            str(x64),
            "--archive",
            str(arm),
            "--out-dir",
            str(output),
        ],
        check=True,
    )

    manifest = json.loads((output / "latest.json").read_text(encoding="utf-8"))
    page = (output / "download.html").read_text(encoding="utf-8")
    assert [item["platform"] for item in manifest["artifacts"]] == ["linux-x86_64", "linux-aarch64"]
    assert manifest["artifacts"][0]["sha256"] == hashlib.sha256(x64.read_bytes()).hexdigest()
    assert "Linux Web 发行包" in page
    assert "hyperagent-web-0.4.2-linux-x86_64.tar.gz" in page
    assert "hyperagent-web-0.4.2-linux-aarch64.tar.gz" in page
    assert "./check-server.sh" in page
    assert "./install.sh" in page
    assert "latest.json" in page
    assert "#10191f" in page
    assert "#43d4cb" in page
