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
    # The heading still leads the page, so the help block sits between it and the cards.
    assert page.index('<p class="sub">') < page.index('href="macos-install.html"')
    # The block now separates itself from the cards below instead of the page above.
    help_css = page.split(".help-links", 1)[1].split(".help {", 1)[0]
    assert "margin:0 0 28px" in help_css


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
    assert "min-width:42px" in badge_css
    assert "white-space:nowrap" in badge_css
    assert " width:42px" not in badge_css
    assert ">UPDATER<" in html
