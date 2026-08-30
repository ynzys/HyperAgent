"""Generate a download index page (download.html) from an updater manifest."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

PLATFORM_LABELS = {
    "darwin-aarch64": "macOS (Apple Silicon)",
    "darwin-x86_64": "macOS (Intel)",
    "windows-x86_64": "Windows x64",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path, help="Path to latest.json")
    parser.add_argument("--out", required=True, type=Path, help="Output download.html path")
    args = parser.parse_args()

    document = json.loads(args.manifest.read_text(encoding="utf-8"))
    version = document.get("version", "")
    platforms = document.get("platforms", {})

    items = []
    for key, entry in platforms.items():
        label = PLATFORM_LABELS.get(key, key)
        url = entry.get("url", "")
        name = url.rsplit("/", 1)[-1] if url else key
        items.append(
            f'      <li><a href="{html.escape(url, quote=True)}">'
            f"{html.escape(label)} &mdash; {html.escape(name)}</a></li>"
        )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>HyperAgent Downloads</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 640px; margin: 40px auto; padding: 0 16px; color: #1f2328; }}
    h1 {{ font-size: 24px; }}
    .version {{ color: #57606a; margin-bottom: 24px; }}
    ul {{ list-style: none; padding: 0; }}
    li {{ padding: 8px 0; border-bottom: 1px solid #d0d7de; }}
    a {{ color: #0969da; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <h1>HyperAgent</h1>
  <p class="version">Latest version: {html.escape(str(version))}</p>
  <ul>
{chr(10).join(items)}
  </ul>
</body>
</html>
"""
    args.out.write_text(page, encoding="utf-8")
    print(f"wrote {args.out} for version {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
