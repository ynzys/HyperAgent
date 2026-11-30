from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_macos_installer_must_match_its_release_version(tmp_path: Path) -> None:
    download_page = load_script("make-download-page.py")
    current = tmp_path / "HydroAgent_0.2.31_aarch64.dmg"
    current.touch()

    assert download_page.find_macos_installer(tmp_path, "darwin-aarch64", "0.2.30") is None
    assert download_page.find_macos_installer(tmp_path, "darwin-aarch64", "0.2.31") == current


def test_retained_release_omits_unavailable_macos_installer(tmp_path: Path) -> None:
    download_page = load_script("make-download-page.py")
    (tmp_path / "HydroAgent_0.2.31_aarch64.dmg").touch()
    updater_url = "https://updates.example.test/hydroagent/releases/v0.2.30/HydroAgent_aarch64.app.tar.gz"

    cards = download_page.platform_cards(
        {"darwin-aarch64": {"url": updater_url, "signature": "signature"}},
        "0.2.30",
        tmp_path,
        "https://updates.example.test/hydroagent/releases",
        "Updater package",
    )

    assert updater_url in cards
    assert ".dmg" not in cards


def test_download_pages_filter_installers_by_platform(tmp_path: Path) -> None:
    download_page = load_script("make-download-page.py")
    platforms = {
        "darwin-aarch64": {"url": "https://updates.example.test/HydroAgent_aarch64.app.tar.gz"},
        "darwin-x86_64": {"url": "https://updates.example.test/HydroAgent_x64.app.tar.gz"},
        "windows-x86_64": {"url": "https://updates.example.test/HydroAgent_x64-setup.exe"},
    }

    macos = download_page.platform_cards(platforms, "0.2.80", tmp_path, "https://updates.example.test/releases", "Updater", "macos")
    windows = download_page.platform_cards(platforms, "0.2.80", tmp_path, "https://updates.example.test/releases", "Updater", "windows")

    assert "macOS (Apple Silicon)" in macos
    assert "macOS (Intel)" in macos
    assert "Windows x64" not in macos
    assert "Windows x64" in windows
    assert "macOS" not in windows


def test_current_channel_manifest_fills_a_missing_retained_version_manifest(tmp_path: Path) -> None:
    collector = load_script("collect-release-manifests.py")
    retained = {(0, 2, 100), (0, 2, 98), (0, 2, 84)}
    apple_silicon = tmp_path / "current-darwin-aarch64.json"
    intel = tmp_path / "current-darwin-x86_64.json"
    apple_silicon.write_text('{"version":"0.2.84"}\n', encoding="utf-8")
    intel.write_text('{"version":"0.2.100"}\n', encoding="utf-8")
    (tmp_path / "v0.2.100-darwin-x86_64.json").write_text('{"version":"0.2.100"}\n', encoding="utf-8")

    assert collector.retain_current_manifest(apple_silicon, "darwin-aarch64", "0.2.84", retained)
    assert apple_silicon.is_file()
    assert not collector.retain_current_manifest(intel, "darwin-x86_64", "0.2.100", retained)
    assert not intel.exists()


def test_macos_download_page_keeps_latest_links_for_both_architectures(tmp_path: Path, monkeypatch) -> None:
    download_page = load_script("make-download-page.py")
    manifests = []
    for filename, version, platform, artifact in (
        ("apple-silicon.json", "0.2.84", "darwin-aarch64", "HydroAgent_aarch64.app.tar.gz"),
        ("intel.json", "0.2.100", "darwin-x86_64", "HydroAgent_x86_64-apple-darwin.app.tar.gz"),
    ):
        manifest = tmp_path / filename
        manifest.write_text(
            json.dumps({"version": version, "platforms": {platform: {"url": f"https://updates.example.test/releases/v{version}/{artifact}", "signature": "signature"}}}),
            encoding="utf-8",
        )
        manifests.append(manifest)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "HydroAgent_0.2.84_aarch64.dmg").touch()
    (dist / "HydroAgent_0.2.100_x64.dmg").touch()
    output = tmp_path / "macos-download.html"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "make-download-page.py",
            "--manifest", str(manifests[0]),
            "--manifest", str(manifests[1]),
            "--dist", str(dist),
            "--base-url", "https://updates.example.test/releases",
            "--platform", "macos",
            "--out", str(output),
        ],
    )

    assert download_page.main() == 0
    page = output.read_text(encoding="utf-8")
    assert "macOS (Apple Silicon)" in page
    assert "macOS (Intel)" in page
    assert "HydroAgent_0.2.84_aarch64.dmg" in page
    assert "HydroAgent_0.2.100_x64.dmg" in page


def test_install_help_uses_shared_release_page_design(tmp_path: Path) -> None:
    install_help = load_script("make-install-help.py")
    source = ROOT / "scripts" / "macos-install.html"
    output = tmp_path / "macos-install.html"
    old = sys.argv
    sys.argv = [
        "make-install-help.py",
        "--source",
        str(source),
        "--platform",
        "macos",
        "--brand-href",
        "../index.html",
        "--out",
        str(output),
    ]
    try:
        assert install_help.main() == 0
    finally:
        sys.argv = old

    page = output.read_text(encoding="utf-8")
    assert '<header class="topbar">' in page
    assert 'class="install-guide"' in page
    assert "当前 macOS 发行包已完成 Apple Developer ID 签名" in page
    assert 'href="macos-download.html"' in page
    assert ":root { color-scheme: light; --ink:#17242c" in page
    assert 'type="image/svg+xml"' in page
    assert "data:image/svg+xml;base64," in page
    assert '<a class="brand" href="../index.html" aria-label="HydroAgent 首页">' in page


def test_website_release_generates_and_packages_desktop_pages() -> None:
    workflow = (ROOT / ".github" / "workflows" / "website-release.yml").read_text(encoding="utf-8")
    refresh_workflow = (ROOT / ".github" / "workflows" / "website-desktop-pages.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "website" / "Dockerfile").read_text(encoding="utf-8")
    download_page = (ROOT / "website" / "download.html").read_text(encoding="utf-8")

    generation = workflow.index("Generate desktop pages for the website package")
    packaging = workflow.index("zip -qr \"release-artifacts/${package}\" website")
    docker_build = workflow.index("docker build --pull --tag")
    assert generation < packaging < docker_build
    assert "gh release download \"$tag\"" in workflow
    assert "gh release view \"$tag\" --repo \"$GITHUB_REPOSITORY\" --json assets" in workflow
    assert "grep -q" in workflow and ".dmg$" in workflow
    assert "--platform \"$platform\"" in workflow
    assert "--brand-href ../index.html" in workflow
    assert "desktop/ /usr/share/nginx/html/desktop/" in dockerfile
    assert "back-to-top.js /usr/share/nginx/html/back-to-top.js" in dockerfile
    assert "Publish stable website files to Aliyun OSS" in workflow
    assert 'href="https://hdupdate.myseek.fun/hydroagent/website/desktop/windows-download.html"' in download_page
    assert 'href="https://hdupdate.myseek.fun/hydroagent/website/desktop/macos-download.html"' in download_page
    assert "Windows desktop release" in refresh_workflow
    assert "macOS Apple Silicon release" in refresh_workflow
    assert "macOS Intel release" in refresh_workflow
    assert "workflow_dispatch:" in refresh_workflow
    assert "collect-release-manifests.py" in refresh_workflow
    assert "--keep 3" in refresh_workflow
    assert "Publish stable desktop pages to Aliyun OSS" in refresh_workflow


def test_release_sync_uploads_download_page_to_its_oss_version_directory() -> None:
    workflow = (ROOT / ".github" / "workflows" / "sync-release-to-oss.yml").read_text(encoding="utf-8")

    assert 'find release-artifacts -type f -print0' in workflow
    assert 'releases/${{ steps.resolve.outputs.tag }}/${NAME}' in workflow
    assert '! -name "download.html"' not in workflow


def test_macos_updater_artifact_is_normalized_for_its_target(tmp_path: Path, monkeypatch) -> None:
    build_release = load_script("build-release.py")
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    target = "aarch64-apple-darwin"
    bundle_dir = build_release.release_bundle_dir(target) / "macos"
    bundle_dir.mkdir(parents=True)
    updater = bundle_dir / "HydroAgent.app.tar.gz"
    signature = bundle_dir / "HydroAgent.app.tar.gz.sig"
    updater.write_bytes(b"updater")
    signature.write_text("signature", encoding="utf-8")

    build_release.normalize_macos_updater_artifact(target)

    normalized = bundle_dir / f"HydroAgent_{target}.app.tar.gz"
    assert normalized.read_bytes() == b"updater"
    assert normalized.with_name(f"{normalized.name}.sig").read_text(encoding="utf-8") == "signature"
    assert not updater.exists()
    assert not signature.exists()


def test_local_macos_release_builds_installer_and_updater(tmp_path: Path, monkeypatch) -> None:
    build_release = load_script("build-release.py")
    config = tmp_path / "tauri.conf.json"
    config.write_text('{"version":"0.2.30"}', encoding="utf-8")
    monkeypatch.setattr(build_release, "ENV_FILE", tmp_path / ".env.release.local")
    monkeypatch.setattr(build_release, "TAURI_CONFIG", config)
    (tmp_path / ".env.release.local").write_text("", encoding="utf-8")
    commands: list[list[str]] = []
    monkeypatch.setattr(build_release, "import_local_env", lambda _path: None)
    monkeypatch.setattr(build_release, "require_env", lambda _name: "value")
    monkeypatch.setattr(build_release, "resolve_private_key", lambda _key: None)
    monkeypatch.setattr(build_release, "run_command", lambda command, cwd=None: commands.append(command))
    monkeypatch.setattr(build_release, "normalize_macos_updater_artifact", lambda _target: None)
    monkeypatch.setattr(build_release, "verify_release_artifacts", lambda _target, _platform: None)

    build_release.build_release("aarch64-apple-darwin", skip_sidecar=True, version="0.2.31")

    tauri_command = next(command for command in commands if "tauri" in command)
    assert tauri_command[-2:] == ["--bundles", "app,dmg"]


def test_update_manifest_notes_come_from_changelog_section(tmp_path: Path) -> None:
    manifest_tool = load_script("make-update-manifest.py")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "## [0.2.38] - 2026-09-16\n\n"
        "- Fix Run cancellation recovery.\n"
        "- Preview GBK text files.\n\n"
        "## [0.2.37] - 2026-09-16\n\n"
        "- Older entry.\n",
        encoding="utf-8",
    )

    notes = manifest_tool.changelog_notes(changelog, "0.2.38")

    assert notes == "- Fix Run cancellation recovery.\n- Preview GBK text files."
    assert manifest_tool.changelog_notes(changelog, "0.2.99") == ""


def test_update_manifest_prefers_the_requested_version(tmp_path: Path) -> None:
    """A stale artifact from an earlier version must not win the search.

    The Tauri bundle directory is part of the cached Rust target tree, so an
    older installer can still be present when the new one is built. 0.2.43 sorts
    before 0.2.44, so taking the first match selected the stale file and pointed
    the Windows updater at the previous release.
    """
    manifest_tool = load_script("make-update-manifest.py")
    stale = tmp_path / "HydroAgent_0.2.43_x64-setup.exe"
    current = tmp_path / "HydroAgent_0.2.44_x64-setup.exe"
    stale.touch()
    current.touch()

    assert manifest_tool.find_artifact(tmp_path, "-setup.exe", "x64", "0.2.44") == current
    assert manifest_tool.find_artifact(tmp_path, "-setup.exe", "x64", "0.2.43") == stale


def test_update_manifest_resolves_artifacts_without_a_version_in_the_name(
    tmp_path: Path,
) -> None:
    """macOS updater archives embed no version, so they must still resolve."""
    manifest_tool = load_script("make-update-manifest.py")
    archive = tmp_path / "HydroAgent_aarch64.app.tar.gz"
    archive.touch()

    assert manifest_tool.find_artifact(tmp_path, ".app.tar.gz", "aarch64", "0.2.44") == archive


def test_download_page_offers_install_help_above_the_installers(tmp_path: Path) -> None:
    """The install notes are a shortcut past a blocked first launch, not a footer."""

    download_page = load_script("make-download-page.py")
    manifest = tmp_path / "latest.json"
    payload = {
        "version": "0.2.43",
        "platforms": {
            "darwin-aarch64": {
                "url": "https://updates.example.test/hydroagent/releases/v0.2.43/HydroAgent_aarch64.app.tar.gz",
                "signature": "signature",
            },
            "windows-x86_64": {
                "url": "https://updates.example.test/hydroagent/releases/v0.2.43/HydroAgent_x64-setup.exe",
                "signature": "signature",
            },
        },
    }
    manifest.write_text(json.dumps(payload) + chr(10), encoding="utf-8")
    out = tmp_path / "download.html"
    old = sys.argv
    sys.argv = [
        "make-download-page.py",
        "--manifest",
        str(manifest),
        "--dist",
        str(tmp_path),
        "--base-url",
        "https://updates.example.test/hydroagent/releases",
        "--brand-href",
        "../index.html",
        "--out",
        str(out),
    ]
    try:
        assert download_page.main() == 0
    finally:
        sys.argv = old
    page = out.read_text(encoding="utf-8")

    releases = page.index('<section class="release">')
    assert page.index('href="macos-install.html"') < releases
    assert page.index('href="windows-install.html"') < releases
    assert page.index("桌面版下载") < page.index('href="macos-install.html"')
    assert '<a class="brand" href="../index.html" aria-label="HydroAgent 首页">' in page


def test_download_page_keeps_long_badge_labels_on_one_line(tmp_path: Path) -> None:
    download_page = load_script("make-download-page.py")
    manifest = tmp_path / "latest.json"
    payload = {
        "version": "0.2.37",
        "platforms": {
            "darwin-aarch64": {
                "url": "https://updates.example.test/hydroagent/releases/v0.2.37/HydroAgent_aarch64-apple-darwin.app.tar.gz",
                "signature": "signature",
            }
        },
    }
    manifest.write_text(json.dumps(payload) + chr(10), encoding="utf-8")
    out = tmp_path / "download.html"
    old = sys.argv
    sys.argv = [
        "make-download-page.py",
        "--manifest",
        str(manifest),
        "--dist",
        str(tmp_path),
        "--base-url",
        "https://updates.example.test/hydroagent/releases",
        "--out",
        str(out),
    ]
    try:
        assert download_page.main() == 0
    finally:
        sys.argv = old
    html = out.read_text(encoding="utf-8")
    badge_css = html.split(".dl-badge", 1)[1].split(".dl-body", 1)[0]
    assert "min-width:54px" in badge_css
    assert "white-space:nowrap" in badge_css
    assert " width:54px" not in badge_css
    assert ">UPDATER<" in html
