"""Create the Web channel manifest and standalone Linux download page."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_page import render_release_page


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--archive", required=True, type=Path, action="append")
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    output = args.out_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    archives = []
    for archive_arg in args.archive:
        archive = archive_arg.resolve()
        if "docker-arm64" in archive.name:
            platform = "docker-arm64"
        elif "docker-amd64" in archive.name:
            platform = "docker-amd64"
        elif "aarch64" in archive.name:
            platform = "linux-aarch64"
        else:
            platform = "linux-x86_64"
        filename = archive.name
        relative_url = f"releases/{args.tag}/{filename}"
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archives.append({
            "platform": platform,
            "artifact": filename,
            "url": relative_url,
            "sha256": digest,
            "size": archive.stat().st_size,
        })
    manifest = {
        "channel": "web",
        "version": args.version,
        "tag": args.tag,
        "artifacts": archives,
    }
    (output / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    download_rows = []
    for item in archives:
        platform = html.escape(item["platform"])
        filename = html.escape(item["artifact"])
        url = html.escape(item["url"], quote=True)
        digest = html.escape(item["sha256"])
        download_rows.append(
            f'<div class="artifact"><div class="artifact-name">{platform}</div>'
            f'<div class="artifact-meta">{filename}<code>SHA-256: {digest}</code></div>'
            f'<a class="artifact-link" href="{url}" download>下载 ↓</a></div>'
        )
    downloads_html = "\n".join(download_rows)
    install_commands = "\n".join(
        f"# {item['platform']}\nunzip {item['artifact']}\ncd hyperagent-web-{args.version}-docker-{item['platform'].removeprefix('docker-')}\n# Windows: start.cmd | Linux/macOS: sh start.sh"
        if item["platform"].startswith("docker-") else
        f"# {item['platform']}\ntar -xzf {item['artifact']}\ncd hyperagent-web-{args.version}-linux-{item['platform'].removeprefix('linux-')}\n./check-server.sh\nsudo ./install.sh\nsystemctl status hyperagent-web"
        for item in archives
    )
    escaped_version = html.escape(args.version)
    page_content = f"""    <section class="section">
      <div class="section-heading"><h2>Web {escaped_version}</h2><p>Linux 原生与 Docker 离线发行包</p></div>
      <div class="artifact-list">
{downloads_html}
      </div>
      <a class="manifest-link" href="latest.json">查看发行清单 latest.json ↗</a>
    </section>
    <section class="section">
      <h2>安装</h2>
      <pre><code>{html.escape(install_commands)}</code></pre>
      <p class="requirements">Linux 原生包要求 Python 3.11+、SQLite 3.35+、Python venv 与 systemd。Docker 包支持 Windows Docker Desktop、Linux Docker Engine 和 macOS Docker Desktop。</p>
    </section>"""
    page = render_release_page(
        title="HyperAgent Web 下载",
        eyebrow="WEB RELEASE",
        heading="Web 发行包",
        description="Linux 原生包和跨平台 Docker 离线包。按 CPU 架构选择下载。",
        content=page_content,
    )
    (output / "download.html").write_text(page, encoding="utf-8")
    print(f"Wrote {output / 'latest.json'} and {output / 'download.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
