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
        architecture = "aarch64" if "aarch64" in archive.name else "x86_64"
        filename = archive.name
        relative_url = f"releases/{args.tag}/{filename}"
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archives.append({
            "platform": f"linux-{architecture}",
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
        f"tar -xzf {item['artifact']}\ncd hyperagent-web-{args.version}-linux-{item['platform'].removeprefix('linux-')}\n./check-server.sh\nsudo ./install.sh\nsystemctl status hyperagent-web"
        for item in archives
    )
    escaped_version = html.escape(args.version)
    page_content = f"""    <section class="section">
      <div class="section-heading"><h2>Linux Web {escaped_version}</h2><p>自托管发行包</p></div>
      <div class="artifact-list">
{downloads_html}
      </div>
      <a class="manifest-link" href="latest.json">查看发行清单 latest.json ↗</a>
    </section>
    <section class="section">
      <h2>安装</h2>
      <pre><code>{html.escape(install_commands)}</code></pre>
      <p class="requirements">系统要求：Linux x86_64、Python 3.11+、SQLite 3.35+、Python venv 与 systemd。</p>
    </section>"""
    page = render_release_page(
        title="HyperAgent Linux Web 下载",
        eyebrow="LINUX WEB RELEASE",
        heading="Linux Web 发行包",
        description="在自己的 Linux 服务器部署 HyperAgent。选择与你的服务器架构匹配的发行包，并按页面命令完成安装。",
        content=page_content,
    )
    (output / "download.html").write_text(page, encoding="utf-8")
    print(f"Wrote {output / 'latest.json'} and {output / 'download.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
