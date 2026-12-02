"""Shared standalone HyperAgent release-page shell."""

from __future__ import annotations

import html
import base64
from pathlib import Path


STYLES = """
:root { color-scheme: light; --ink:#17242c; --muted:#62717a; --soft:#85929a; --paper:#f2f5f6; --surface:#fff; --line:#dce5e9; --dark:#10191f; --dark-raised:#1a262e; --accent:#43d4cb; --accent-strong:#168b9c; --blue:#45b5f5; font-family:Manrope,"Noto Sans SC","Microsoft YaHei UI",ui-sans-serif,system-ui,sans-serif; }
* { box-sizing:border-box; }
html { min-height:100%; background:var(--paper); }
body { min-height:100vh; margin:0; color:var(--ink); background:var(--paper); font-size:16px; line-height:1.65; -webkit-font-smoothing:antialiased; }
a { color:var(--accent-strong); text-underline-offset:3px; }
a:focus-visible { outline:3px solid var(--blue); outline-offset:4px; }
.topbar { min-height:68px; display:flex; align-items:center; justify-content:space-between; gap:20px; padding:0 max(24px,calc((100vw - 1040px)/2)); border-bottom:1px solid rgba(255,255,255,.1); background:var(--dark); color:#f4f7f8; }
.brand { display:flex; align-items:center; gap:11px; color:inherit; font-size:16px; font-weight:800; text-decoration:none; }
.brand-mark { width:32px; height:32px; display:grid; place-items:center; border:1px solid rgba(67,212,203,.6); border-radius:7px; color:var(--accent); font-size:16px; font-weight:800; }
.channel { color:#9aa9b0; font-size:13px; }
.hero { position:relative; overflow:hidden; padding:54px 24px 50px; background:var(--dark); color:#f4f7f8; }
.hero::after { position:absolute; right:0; bottom:0; left:0; height:1px; background:linear-gradient(90deg,transparent,rgba(69,181,245,.62),rgba(67,212,203,.58),transparent); content:""; }
.hero-inner { max-width:920px; margin:0 auto; }
.eyebrow { margin:0 0 14px; color:#8fd9e8; font:500 12px/1.5 "DM Mono","Cascadia Code",monospace; letter-spacing:1px; }
h1 { margin:0; font-size:clamp(36px,6vw,54px); font-weight:700; line-height:1.14; }
.hero p:last-child { max-width:690px; margin:17px 0 0; color:#a8b5ba; font-size:17px; line-height:1.75; }
main { max-width:968px; margin:0 auto; padding:34px 24px 60px; }
h2 { margin:0 0 14px; color:var(--ink); font-size:22px; line-height:1.35; }
h3 { margin:0; font-size:17px; line-height:1.4; }
p { margin:10px 0; }
.section { padding:23px 0 28px; border-bottom:1px solid var(--line); }
.section:last-child { border-bottom:0; }
.section-heading { display:flex; align-items:baseline; justify-content:space-between; gap:16px; margin-bottom:13px; }
.section-heading p { margin:0; color:var(--muted); font-size:14px; }
.release { padding:25px 0 28px; border-bottom:1px solid var(--line); }
.release h2 { display:flex; align-items:center; gap:11px; margin-bottom:15px; }
.latest { padding:3px 8px; border:1px solid #a4dcd8; border-radius:4px; color:#176f76; font-size:12px; font-weight:700; }
.cards { display:grid; gap:9px; }
.dl-card { min-width:0; display:flex; align-items:center; gap:15px; padding:13px 15px; border:1px solid var(--line); border-radius:6px; background:var(--surface); color:inherit; text-decoration:none; transition:border-color .16s ease,transform .16s ease; }
.dl-card:hover { transform:translateY(-1px); border-color:#79c5c8; }
.dl-badge { flex:0 0 auto; min-width:54px; height:42px; display:grid; place-items:center; padding:0 8px; border:1px solid #cbe6e9; border-radius:5px; background:#eff8f8; color:#287f8b; font-size:12px; font-weight:700; white-space:nowrap; }
.dl-body { min-width:0; display:grid; gap:2px; }
.dl-title { font-size:16px; font-weight:700; }
.dl-file,.dl-note { overflow-wrap:anywhere; color:var(--muted); font-size:13px; }
.dl-action { flex:0 0 auto; margin-left:auto; color:#167e89; font-size:14px; font-weight:700; }
.help-links { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:18px; padding:3px 0 25px; }
.help { display:block; padding:0 0 0 13px; border-left:2px solid #65c9c7; color:inherit; text-decoration:none; }
.help:hover .help-title { color:var(--accent-strong); }
.help-title { font-size:16px; font-weight:700; }
.help-text { display:block; margin-top:4px; color:var(--muted); font-size:14px; line-height:1.6; }
.download-cta { min-height:54px; display:flex; align-items:center; justify-content:center; gap:12px; padding:13px 18px; border-radius:5px; background:linear-gradient(105deg,#39baf5,#43d9c7); color:#10232b; font-size:16px; font-weight:800; text-align:center; text-decoration:none; }
.download-cta:hover { filter:brightness(1.04); }
.steps { margin:10px 0 0; padding-left:25px; }
.steps li { margin:9px 0; padding-left:5px; }
.steps li::marker { color:#168b9c; font-weight:700; }
.artifact-list { display:grid; }
.artifact { display:grid; grid-template-columns:minmax(130px,190px) minmax(0,1fr) auto; align-items:center; gap:14px; padding:15px 0; border-top:1px solid var(--line); }
.artifact-name { min-width:0; overflow-wrap:anywhere; font-size:15px; font-weight:700; }
.artifact-meta { color:var(--muted); font-size:13px; }
.artifact-meta code { display:block; overflow-wrap:anywhere; }
.artifact-link { font-weight:700; white-space:nowrap; }
.manifest-link { display:inline-block; margin-top:13px; font-size:14px; font-weight:700; }
pre { overflow:auto; margin:12px 0 0; padding:17px 19px; border:1px solid #dce5e9; border-radius:6px; background:#e9eff1; color:#24343d; font:13px/1.8 "DM Mono","Cascadia Code",Consolas,monospace; tab-size:2; }
code { font-family:"DM Mono","Cascadia Code",Consolas,monospace; font-size:13px; font-variant-ligatures:none; }
.requirements { color:var(--muted); font-size:14px; }
.install-guide { max-width:900px; margin:0 auto; }
.guide-back { display:inline-block; margin:0 0 14px; font-size:14px; font-weight:700; }
.install-guide h2 { margin-top:30px; }
.install-guide h3 { margin:18px 0 6px; }
.install-guide ol,.install-guide ul { margin:8px 0; padding-left:25px; }
.install-guide li { margin:8px 0; padding-left:4px; }
.install-guide li::marker { color:var(--accent-strong); font-weight:700; }
.install-guide .notice { margin:22px 0; padding:16px 18px; border:1px solid #e8d29b; border-radius:6px; background:#fff8e9; color:#72500e; }
.install-guide .panel { margin:14px 0; padding:15px 18px; border:1px solid var(--line); border-radius:6px; background:var(--surface); }
.install-guide code { padding:2px 5px; border-radius:4px; background:#e9eff1; }
.install-guide pre { margin:12px 0; padding:15px 18px; border-color:#263740; background:#17242c; color:#f1f6f7; }
footer { max-width:968px; margin:0 auto; padding:18px 24px 24px; border-top:1px solid var(--line); color:var(--soft); font-size:13px; }
@media (max-width:620px) { .topbar { min-height:60px; padding:0 18px; } .channel { font-size:12px; text-align:right; } .hero { padding:40px 19px 38px; } .hero p:last-child { font-size:16px; } main { padding:24px 19px 42px; } h2 { font-size:20px; } .help-links { grid-template-columns:1fr; gap:15px; } .dl-card { gap:11px; padding:12px; } .dl-action { font-size:13px; } .artifact { grid-template-columns:1fr auto; gap:3px 12px; } .artifact-meta { grid-column:1; } .artifact-link { grid-column:2; grid-row:1 / span 2; } pre { margin-right:-3px; margin-left:-3px; padding:13px; font-size:12px; } footer { padding-right:19px; padding-left:19px; } }
@media (prefers-reduced-motion:reduce) { *,*::before,*::after { scroll-behavior:auto!important; transition:none!important; } }
"""

ICON_PATH = Path(__file__).resolve().parents[1] / "website" / "assets" / "hyperagent-app-icon.svg"
FAVICON_DATA_URI = "data:image/svg+xml;base64," + base64.b64encode(ICON_PATH.read_bytes()).decode("ascii")


def render_release_page(
    *,
    title: str,
    eyebrow: str,
    heading: str,
    description: str,
    content: str,
    lang: str = "zh-CN",
    footer: str = "HyperAgent · 官方发行渠道",
    brand_href: str | None = None,
) -> str:
    safe_title = html.escape(title)
    safe_lang = html.escape(lang, quote=True)
    safe_eyebrow = html.escape(eyebrow)
    safe_heading = html.escape(heading)
    safe_description = html.escape(description)
    safe_footer = html.escape(footer)
    brand = (
        f'<a class="brand" href="{html.escape(brand_href, quote=True)}" aria-label="HyperAgent 首页"><span class="brand-mark" aria-hidden="true">H</span><span>HyperAgent</span></a>'
        if brand_href is not None
        else '<div class="brand"><span class="brand-mark" aria-hidden="true">H</span><span>HyperAgent</span></div>'
    )
    return f"""<!doctype html>
<html lang="{safe_lang}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#10191f">
  <meta name="color-scheme" content="light">
  <link rel="icon" href="{FAVICON_DATA_URI}" type="image/svg+xml">
  <title>{safe_title}</title>
  <style>{STYLES}</style>
</head>
<body>
  <header class="topbar">{brand}<span class="channel">OFFICIAL RELEASES</span></header>
  <section class="hero"><div class="hero-inner"><p class="eyebrow">{safe_eyebrow}</p><h1>{safe_heading}</h1><p>{safe_description}</p></div></section>
  <main>
{content}
  </main>
  <footer>{safe_footer}</footer>
</body>
</html>
"""
