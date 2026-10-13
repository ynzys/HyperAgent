"""Create the Web channel manifest and standalone Linux download page."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path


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

    escaped_version = html.escape(args.version)
    download_rows = []
    for item in archives:
        platform = html.escape(item["platform"])
        filename = html.escape(item["artifact"])
        url = html.escape(item["url"], quote=True)
        digest = html.escape(item["sha256"])
        download_rows.append(
            f'<li><h3>{platform}</h3><p><a href="{url}">{filename}</a></p>'
            f'<p>SHA256: <code>{digest}</code></p></li>'
        )
    downloads_html = "\n".join(download_rows)
    install_commands = "\n".join(
        f"tar -xzf {item['artifact']}\ncd hydroagent-web-{args.version}-linux-{item['platform'].removeprefix('linux-')}\n./check-server.sh\nsudo ./install.sh\nsystemctl status hydroagent-web"
        for item in archives
    )
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>HydroAgent Web - Linux download</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
    body {{ margin: 0; padding: 40px 16px; background: Canvas; color: CanvasText; }}
    main {{ max-width: 720px; margin: 0 auto; }}
    h1 {{ margin-bottom: 8px; }}
    .muted {{ opacity: .72; }}
    section {{ margin-top: 24px; padding: 20px; border: 1px solid color-mix(in srgb, CanvasText 18%, transparent); border-radius: 10px; }}
    a {{ color: LinkText; }}
    code {{ overflow-wrap: anywhere; }}
    pre {{ overflow-x: auto; padding: 14px; border-radius: 8px; background: color-mix(in srgb, CanvasText 7%, Canvas); }}
  </style>
</head>
<body>
  <main>
    <h1>HydroAgent Web</h1>
    <p class="muted">Linux x86_64 server package · Version {escaped_version}</p>
    <section>
      <h2>Download</h2>
      <ul>{downloads_html}</ul>
      <p><a href="latest.json">Release manifest (latest.json)</a></p>
    </section>
    <section>
      <h2>Install</h2>
      <pre><code>{html.escape(install_commands)}</code></pre>
      <p class="muted">Requires Linux x86_64, Python 3.11+, SQLite 3.35+, Python venv, and systemd.</p>
    </section>
  </main>
</body>
</html>
"""
    (output / "download.html").write_text(page, encoding="utf-8")
    print(f"Wrote {output / 'latest.json'} and {output / 'download.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
