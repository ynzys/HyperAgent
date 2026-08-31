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

PLATFORM_ICONS = {
    "darwin-aarch64": "M2",
    "darwin-x86_64": "INTEL",
    "windows-x86_64": "WIN",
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
        badge = PLATFORM_ICONS.get(key, key)
        url = entry.get("url", "")
        name = url.rsplit("/", 1)[-1] if url else key
        items.append(
            f"""    <a class="dl-card" href="{html.escape(url, quote=True)}">
      <span class="dl-badge">{html.escape(badge)}</span>
      <span class="dl-body">
        <span class="dl-title">{html.escape(label)}</span>
        <span class="dl-file">{html.escape(name)}</span>
      </span>
      <span class="dl-action">Download</span>
    </a>"""
        )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>HyperAgent — Download</title>
  <style>
    :root {{
      --bg: #0f120f;
      --surface: #171b17;
      --border: #2a302a;
      --text: #e6ebe6;
      --text-muted: #94a394;
      --accent: #b6e85b;
      --accent-hover: #d8f78f;
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: #f6f8f5;
        --surface: #ffffff;
        --border: #dbe3d8;
        --text: #1f2320;
        --text-muted: #667066;
        --accent: #466f25;
        --accent-hover: #31591a;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 40px 16px;
      background: var(--bg);
      color: var(--text);
      font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
    }}
    .wrap {{ width: 100%; max-width: 520px; }}
    .brand {{ display: flex; align-items: center; gap: 12px; margin-bottom: 6px; }}
    .logo {{
      width: 40px; height: 40px; border-radius: 12px;
      background: var(--accent);
      display: grid; place-items: center;
      color: #131712; font-weight: 800; font-size: 20px;
    }}
    h1 {{ margin: 0; font-size: 24px; letter-spacing: -0.02em; }}
    .sub {{ color: var(--text-muted); margin: 4px 0 28px; font-size: 14px; }}
    .version {{
      display: inline-flex; align-items: center; gap: 8px;
      margin-bottom: 22px;
      padding: 6px 12px;
      border: 1px solid var(--border);
      border-radius: 999px;
      font-size: 13px;
      color: var(--text-muted);
      background: var(--surface);
    }}
    .version b {{ color: var(--accent); font-weight: 700; }}
    .cards {{ display: grid; gap: 12px; }}
    a.dl-card {{
      display: flex; align-items: center; gap: 14px;
      padding: 14px 16px;
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--surface);
      text-decoration: none;
      color: inherit;
      transition: border-color .15s ease, transform .15s ease;
    }}
    a.dl-card:hover {{ border-color: var(--accent); transform: translateY(-1px); }}
    .dl-badge {{
      flex: 0 0 auto;
      width: 42px; height: 42px;
      border-radius: 10px;
      display: grid; place-items: center;
      background: color-mix(in srgb, var(--accent) 14%, transparent);
      color: var(--accent);
      font-size: 12px; font-weight: 700; letter-spacing: .03em;
    }}
    .dl-body {{ display: grid; gap: 2px; min-width: 0; }}
    .dl-title {{ font-size: 15px; font-weight: 600; }}
    .dl-file {{ font-size: 12px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .dl-action {{
      margin-left: auto;
      flex: 0 0 auto;
      font-size: 13px; font-weight: 600;
      color: var(--accent);
    }}
    footer {{ margin-top: 28px; text-align: center; color: var(--text-muted); font-size: 12px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="brand">
      <span class="logo">H</span>
      <h1>HyperAgent</h1>
    </div>
    <p class="sub">Local-first agent runtime for your desktop.</p>
    <span class="version">Latest version&nbsp; <b>{html.escape(str(version))}</b></span>
    <div class="cards">
{chr(10).join(items)}
    </div>
    <footer>HyperAgent • signed releases • updater-managed</footer>
  </div>
</body>
</html>
"""
    args.out.write_text(page, encoding="utf-8")
    print(f"wrote {args.out} for version {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
