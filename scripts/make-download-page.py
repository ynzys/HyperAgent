"""Generate a download index from updater manifests and installer artifacts."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = json.loads((ROOT / "product.config.json").read_text(encoding="utf-8"))
PRODUCT_NAME = PRODUCT["productName"]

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

UPDATER_NOTE = "Updater package (used by in-app auto-upgrade, not for manual install)"


def version_key(version: str) -> tuple[int, int, int]:
    parts = version.split(".")
    if len(parts) != 3 or any(not part.isdigit() for part in parts):
        raise ValueError(f"Invalid SemVer version: {version}")
    return tuple(int(part) for part in parts)  # type: ignore[return-value]


def load_manifest(path: Path) -> dict[str, object]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"Manifest must be an object: {path}")
    version = document.get("version")
    platforms = document.get("platforms")
    if not isinstance(version, str) or not isinstance(platforms, dict):
        raise ValueError(f"Manifest is missing version or platforms: {path}")
    version_key(version)
    return document


def installer_presentation(platform: str, url: str) -> tuple[str, str]:
    label = PLATFORM_LABELS.get(platform, platform)
    badge = PLATFORM_ICONS.get(platform, platform)
    if platform != "windows-x86_64":
        return label, badge
    if url.lower().endswith(".msi"):
        return f"{label} - MSI", "MSI"
    if url.lower().endswith(".exe"):
        return f"{label} - NSIS EXE", "EXE"
    return label, badge


def find_macos_installer(dist: Path, platform: str, version: str) -> Path | None:
    architecture_hints = {
        "darwin-aarch64": ("aarch64", "arm64"),
        "darwin-x86_64": ("x64", "x86_64"),
    }
    candidates = [
        candidate
        for candidate in sorted(dist.rglob("*.dmg"))
        if any(hint in candidate.name.lower() for hint in architecture_hints[platform])
    ]
    for candidate in candidates:
        if version in candidate.name.lower():
            return candidate
    return None


def card(url: str, label: str, badge: str, note: str = "") -> str:
    name = url.rsplit("/", 1)[-1]
    note_html = f'\n          <span class="dl-note">{html.escape(note)}</span>' if note else ""
    return f'''      <a class="dl-card" href="{html.escape(url, quote=True)}">
        <span class="dl-badge">{html.escape(badge)}</span>
        <span class="dl-body">
          <span class="dl-title">{html.escape(label)}</span>
          <span class="dl-file">{html.escape(name)}</span>{note_html}
        </span>
        <span class="dl-action">Download</span>
      </a>'''


def platform_cards(
    platforms: dict[str, object],
    version: str,
    dist: Path,
    base_url: str,
    updater_note: str,
) -> str:
    cards: list[str] = []
    for key in sorted(platforms):
        entry = platforms[key]
        if not isinstance(entry, dict):
            continue
        updater_url = entry.get("url")
        if not isinstance(updater_url, str) or not updater_url:
            continue
        if not key.startswith("darwin-"):
            label, badge = installer_presentation(key, updater_url)
            cards.append(card(updater_url, label, badge))
            continue
        label = PLATFORM_LABELS.get(key, key)
        installer = find_macos_installer(dist, key, version)
        if installer is not None:
            dmg_url = f"{base_url.rstrip('/')}/v{version}/{installer.name}"
            cards.append(card(dmg_url, label, "DMG", "Install package (drag to Applications)"))
        cards.append(card(updater_url, label, "UPDATER", updater_note))
    return "\n".join(cards)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path, action="append", help="Updater manifest; repeat for retained releases")
    parser.add_argument("--dist", required=True, type=Path, help="Directory containing manual installer artifacts")
    parser.add_argument("--base-url", required=True, help="Public base URL for installer artifacts")
    parser.add_argument("--out", required=True, type=Path, help="Output download.html path")
    args = parser.parse_args()

    manifests = [load_manifest(path) for path in args.manifest]
    by_version = {str(document["version"]): document for document in manifests}
    releases = sorted(by_version.values(), key=lambda document: version_key(str(document["version"])), reverse=True)
    sections = []
    for index, document in enumerate(releases):
        version = str(document["version"])
        platforms = document["platforms"]
        assert isinstance(platforms, dict)
        latest = " <span class=\"latest\">Latest</span>" if index == 0 else ""
        sections.append(
            f'''    <section class="release">
      <h2>Version {html.escape(version)}{latest}</h2>
      <div class="cards">
{platform_cards(platforms, version, args.dist, args.base_url, UPDATER_NOTE)}
      </div>
    </section>'''
        )

    page = f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(PRODUCT_NAME)} - Download</title>
  <style>
    :root {{ --bg:#0f120f; --surface:#171b17; --border:#2a302a; --text:#e6ebe6; --muted:#94a394; --accent:#b6e85b; }}
    @media (prefers-color-scheme: light) {{ :root {{ --bg:#f6f8f5; --surface:#fff; --border:#dbe3d8; --text:#1f2320; --muted:#667066; --accent:#466f25; }} }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; min-height:100vh; padding:40px 16px; background:var(--bg); color:var(--text); font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }}
    .wrap {{ width:100%; max-width:560px; margin:0 auto; }}
    .brand {{ display:flex; align-items:center; gap:12px; }}
    .logo {{ width:40px; height:40px; display:grid; place-items:center; border-radius:12px; background:var(--accent); color:#131712; font-size:20px; font-weight:800; }}
    h1 {{ margin:0; font-size:24px; letter-spacing:-.02em; }}
    .sub {{ margin:8px 0 28px; color:var(--muted); font-size:14px; }}
    .release {{ margin-top:24px; }}
    h2 {{ margin:0 0 10px; font-size:16px; font-weight:650; }}
    .latest {{ margin-left:8px; padding:2px 7px; border-radius:var(--radius-pill,999px); background:color-mix(in srgb,var(--accent) 18%,transparent); color:var(--accent); font-size:12px; font-weight:700; vertical-align:middle; }}
    .cards {{ display:grid; gap:10px; }}
    .dl-card {{ display:flex; align-items:center; gap:14px; padding:13px 15px; border:1px solid var(--border); border-radius:12px; background:var(--surface); color:inherit; text-decoration:none; }}
    .dl-card:hover {{ border-color:var(--accent); }}
    .dl-badge {{ flex:0 0 auto; box-sizing:border-box; min-width:42px; height:42px; padding:0 8px; display:grid; place-items:center; border-radius:10px; background:color-mix(in srgb,var(--accent) 14%,transparent); color:var(--accent); font-size:12px; font-weight:700; letter-spacing:.02em; line-height:1; white-space:nowrap; }}
    .dl-body {{ min-width:0; display:grid; gap:2px; }}
    .dl-title {{ font-size:15px; font-weight:600; }}
    .dl-file {{ overflow:hidden; color:var(--muted); font-size:12px; text-overflow:ellipsis; white-space:nowrap; }}
    .dl-note {{ display:block; color:var(--muted); font-size:11px; }}
    .dl-action {{ margin-left:auto; color:var(--accent); font-size:13px; font-weight:600; }}
    .help-links {{ display:grid; gap:10px; margin:0 0 28px; }}
    .help {{ padding:14px 16px; border:1px solid var(--border); border-radius:12px; background:var(--surface); color:inherit; text-decoration:none; display:block; }}
    .help:hover {{ border-color:var(--accent); }}
    .help-title {{ font-size:15px; font-weight:600; }}
    .help-text {{ display:block; margin-top:3px; color:var(--muted); font-size:12px; }}
    footer {{ margin-top:28px; color:var(--muted); font-size:12px; text-align:center; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="brand"><span class="logo">H</span><h1>{html.escape(PRODUCT_NAME)}</h1></div>
    <p class="sub">Installers for the latest three retained releases.</p>
    <div class="help-links">
      <a class="help" href="macos-install.html">
        <span class="help-title">macOS 安装帮助</span>
        <span class="help-text">首次启动被拦截、架构选择和“已损坏”提示的处理方法</span>
      </a>
      <a class="help" href="windows-install.html">
        <span class="help-title">Windows 安装帮助</span>
        <span class="help-text">浏览器“保留/删除”、SmartScreen 和安装问题的处理方法</span>
      </a>
    </div>
{chr(10).join(sections)}
    <footer>{html.escape(PRODUCT_NAME)} - signed releases - updater-managed</footer>
  </div>
</body>
</html>
'''
    args.out.write_text(page, encoding="utf-8")
    print(f"wrote {args.out} for {len(releases)} retained release(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())