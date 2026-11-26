"""Render desktop installation help with the shared release-page design."""

from __future__ import annotations

import argparse
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_page import render_release_page


ROOT = Path(__file__).resolve().parents[1]


class GuideContentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.main_depth = 0
        self.skip_depth = 0
        self.content: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "main":
            self.main_depth += 1
            return
        if not self.main_depth:
            return
        classes = dict(attrs).get("class", "") or ""
        if not self.skip_depth and (tag in {"h1", "footer"} or (tag == "p" and "sub" in classes.split()) or "back" in classes.split()):
            self.skip_depth = 1
            return
        if self.skip_depth:
            self.skip_depth += 1
            return
        self.content.append(self.get_starttag_text())

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.main_depth and not self.skip_depth:
            self.content.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        if tag == "main":
            self.main_depth -= 1
            return
        if not self.main_depth:
            return
        if self.skip_depth:
            self.skip_depth -= 1
            return
        self.content.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.main_depth and not self.skip_depth:
            self.content.append(data)

    def handle_entityref(self, name: str) -> None:
        if self.main_depth and not self.skip_depth:
            self.content.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self.main_depth and not self.skip_depth:
            self.content.append(f"&#{name};")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--platform", required=True, choices=("macos", "windows"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--brand-href", help="Optional destination for the HydroAgent header link")
    args = parser.parse_args()

    source = args.source.read_text(encoding="utf-8")
    content_parser = GuideContentParser()
    content_parser.feed(source)
    if not content_parser.content:
        raise ValueError(f"No guide content found in {args.source}")

    platform_name = "macOS" if args.platform == "macos" else "Windows"
    download_page = f"{args.platform}-download.html"
    supported_systems = "Apple Silicon 与 Intel Mac" if args.platform == "macos" else "Windows x64"
    content = f'''    <section class="install-guide">
      <a class="guide-back" href="{download_page}">← 返回{platform_name}下载页</a>
{"".join(content_parser.content)}
    </section>'''
    page = render_release_page(
        title=f"HydroAgent {platform_name} 安装帮助",
        eyebrow=f"{platform_name.upper()} INSTALL GUIDE",
        heading=f"{platform_name} 安装帮助",
        description=f"适用于 {supported_systems}。",
        content=content,
        footer="HydroAgent · 官方发行渠道",
        brand_href=args.brand_href,
    )
    args.out.write_text(page, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
