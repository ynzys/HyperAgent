"""Create Android app release metadata and a stable download page."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import shutil
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    if args.tag != f"android-v{args.version}":
        parser.error("tag must match android-v<version>")
    try:
        version_code = _version_code(args.version)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.apk.is_file():
        parser.error(f"APK does not exist: {args.apk}")

    output = args.out_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    apk = args.apk.resolve()
    filename = f"HydroAgent-Android-{args.version}.apk"
    release_path = output / filename
    shutil.copy2(apk, release_path)
    stable_apk = "HydroAgentApp.apk"
    shutil.copy2(release_path, output / stable_apk)

    digest = hashlib.sha256(release_path.read_bytes()).hexdigest()
    artifact = {
        "platform": "android",
        "package": "com.hydroagent.mobile",
        "version": args.version,
        "versionCode": version_code,
        "artifact": filename,
        "url": f"releases/{args.tag}/{filename}",
        "downloadUrl": stable_apk,
        "sha256": digest,
        "size": release_path.stat().st_size,
    }
    (output / "latest.json").write_text(
        json.dumps({"channel": "android", "tag": args.tag, "artifact": artifact}, indent=2) + "\n",
        encoding="utf-8",
    )
    shutil.copy2(release_path, output / "latest.apk")

    safe_version = html.escape(args.version)
    safe_digest = html.escape(digest)
    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>HydroAgent Android</title>
  <style>
    :root {{ font-family: Roboto, "Noto Sans SC", "Microsoft YaHei UI", sans-serif; color: #202522; background: #f5f7f5; }}
    body {{ margin: 0; padding: 24px 16px; }}
    main {{ max-width: 560px; margin: 0 auto; }}
    h1 {{ margin: 0; font-size: 26px; }}
    .version {{ margin: 8px 0 24px; color: #5b655e; }}
    .download {{ display: block; padding: 14px 18px; border-radius: 6px; background: #176b4d; color: white; text-align: center; text-decoration: none; font-weight: 600; }}
    h2 {{ margin: 24px 0 8px; font-size: 17px; }}
    p, li {{ font-size: 15px; line-height: 1.6; }}
    code {{ font-family: "Roboto Mono", "Cascadia Code", Consolas, monospace; font-variant-ligatures: none; overflow-wrap: anywhere; font-size: 13px; }}
  </style>
</head>
<body>
  <main>
    <h1>HydroAgent Android</h1>
    <p class="version">版本 {safe_version}</p>
    <a class="download" href="HydroAgentApp.apk" download>下载 Android 安装包</a>
    <h2>安装</h2>
    <ol>
      <li>请在手机浏览器打开本页并点击下载。下载完成后，点浏览器下载通知里的 APK；也可以到“文件管理 → 下载”中打开。</li>
      <li>系统提示风险或来源限制时，进入“设置”，允许当前浏览器或文件管理器安装应用，再返回安装界面点击“安装”。这是 Android 的系统确认，网页不能静默安装。</li>
      <li>如果手机上装的是 USB 调试版，首次安装正式版前需先卸载旧版。卸载会清除本机登录状态和设置，服务器上的项目与消息不受影响。</li>
      <li>之后从本页下载同一正式签名的新版，确认“更新/安装”即可覆盖升级并保留本机数据。</li>
    </ol>
    <h2>SHA-256</h2>
    <p><code>{safe_digest}</code></p>
  </main>
</body>
</html>
"""
    (output / "download.html").write_text(page, encoding="utf-8")
    return 0


def _version_code(version: str) -> int:
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError("version must use MAJOR.MINOR.PATCH numeric format")
    major, minor, patch = (int(part) for part in parts)
    if major > 20 or minor > 99 or patch > 9999:
        raise ValueError("version exceeds the supported Android versionCode range")
    return major * 1_000_000 + minor * 10_000 + patch


if __name__ == "__main__":
    raise SystemExit(main())
