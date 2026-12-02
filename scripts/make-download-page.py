"""Generate a download index from updater manifests and installer artifacts."""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_page import render_release_page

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
    platform: str = "all",
) -> str:
    cards: list[str] = []
    for key in sorted(platforms):
        if platform == "macos" and not key.startswith("darwin-"):
            continue
        if platform == "windows" and key != "windows-x86_64":
            continue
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
    parser.add_argument("--platform", choices=("all", "macos", "windows"), default="all")
    parser.add_argument("--brand-href", help="Optional destination for the HyperAgent header link")
    args = parser.parse_args()

    manifests = [load_manifest(path) for path in args.manifest]
    by_version: dict[str, dict[str, object]] = {}
    for document in manifests:
        version = str(document["version"])
        previous = by_version.get(version)
        if previous is None:
            by_version[version] = document
            continue
        previous_platforms = previous["platforms"]
        document_platforms = document["platforms"]
        assert isinstance(previous_platforms, dict)
        assert isinstance(document_platforms, dict)
        duplicate_platforms = previous_platforms.keys() & document_platforms.keys()
        if duplicate_platforms:
            raise ValueError(
                f"Duplicate platforms for version {version}: {', '.join(sorted(duplicate_platforms))}"
            )
        previous_platforms.update(document_platforms)
    releases = sorted(by_version.values(), key=lambda document: version_key(str(document["version"])), reverse=True)
    sections = []
    for document in releases:
        version = str(document["version"])
        platforms = document["platforms"]
        assert isinstance(platforms, dict)
        cards = platform_cards(platforms, version, args.dist, args.base_url, UPDATER_NOTE, args.platform)
        if not cards:
            continue
        latest = " <span class=\"latest\">最新版本</span>" if not sections else ""
        sections.append(
            f'''    <section class="release">
      <h2>Version {html.escape(version)}{latest}</h2>
      <div class="cards">
{cards}
      </div>
    </section>'''
        )

    help_links = {
        "macos": '''        <a class="help" href="macos-install.html">
          <span class="help-title">macOS 安装帮助</span>
          <span class="help-text">首次启动、架构选择和“已损坏”提示的处理方法</span>
        </a>''',
        "windows": '''        <a class="help" href="windows-install.html">
          <span class="help-title">Windows 安装帮助</span>
          <span class="help-text">浏览器下载确认、SmartScreen 和安装问题的处理方法</span>
        </a>''',
        "all": '''        <a class="help" href="macos-install.html">
          <span class="help-title">macOS 安装帮助</span>
          <span class="help-text">首次启动、架构选择和“已损坏”提示的处理方法</span>
        </a>
        <a class="help" href="windows-install.html">
          <span class="help-title">Windows 安装帮助</span>
          <span class="help-text">浏览器下载确认、SmartScreen 和安装问题的处理方法</span>
        </a>''',
    }[args.platform]
    heading = {"all": "桌面版下载", "macos": "macOS 下载", "windows": "Windows 下载"}[args.platform]
    description = {
        "all": "选择适合你设备的安装包。页面列出当前与保留版本，macOS 同时提供独立安装包与应用内更新包。",
        "macos": "选择适合 Mac 芯片的安装包。页面列出 Apple Silicon 与 Intel 可用版本及安装帮助。",
        "windows": "下载 Windows x64 安装程序，并查看浏览器下载与系统安全提示的处理方法。",
    }[args.platform]
    content = f'''    <section class="section">
      <div class="help-links">
{help_links}
      </div>
    </section>
{chr(10).join(sections)}'''
    page = render_release_page(
        title=f"{PRODUCT_NAME} {heading}",
        eyebrow="DESKTOP RELEASES",
        heading=heading,
        description=description,
        content=content,
        footer=f"{PRODUCT_NAME} · signed releases · updater-managed",
        brand_href=args.brand_href,
    )
    args.out.write_text(page, encoding="utf-8")
    print(f"wrote {args.out} for {len(releases)} retained release(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
