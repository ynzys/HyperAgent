from __future__ import annotations

import io
import json
import os
import shutil
import stat
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.browser_components import (
    CHROMIUM,
    CORE,
    NODE,
    NODE_VERSION,
    BrowserComponentManager,
    _CFT_TARGETS,
    _CHROMIUM_HASHES,
    _NODE_HASHES,
)


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        ("arm64", "darwin-arm64"),
        ("x86_64", "darwin-x64"),
    ],
)
def test_macos_component_targets_use_expected_platform_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: str, expected: str
) -> None:
    import app.components as components

    monkeypatch.setattr(components.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(components.platform, "machine", lambda: machine)

    manager = BrowserComponentManager(tmp_path / "components")

    assert manager.target == expected
    assert manager.path(NODE) == manager.root / "node" / NODE_VERSION / expected
    assert manager.path(CORE).name == expected
    assert manager.path(CHROMIUM).name == expected


def test_macos_node_hashes_are_pinned_for_both_architectures() -> None:
    for target in ("darwin-arm64", "darwin-x64"):
        digest = _NODE_HASHES[target]
        assert len(digest) == 64
        assert all(character in "0123456789abcdef" for character in digest)


@pytest.mark.parametrize("target", ["windows-x64", "windows-arm64"])
def test_windows_chromium_reuses_win64_archive_and_hash(target: str) -> None:
    platform_name, archive = _CFT_TARGETS[target]
    assert (platform_name, archive) == ("win64", "chrome-win64.zip")
    digest = _CHROMIUM_HASHES.get(("161.0.8219.4", platform_name))
    assert digest is not None and len(digest) == 64
    assert _NODE_HASHES[target]


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("darwin-x64", ("mac-x64", "chrome-mac-x64.zip")),
        ("darwin-arm64", ("mac-arm64", "chrome-mac-arm64.zip")),
    ],
)
def test_macos_chromium_targets_have_archive_and_hash(target: str, expected: tuple[str, str]) -> None:
    platform_name, archive = _CFT_TARGETS[target]
    assert (platform_name, archive) == expected
    digest = _CHROMIUM_HASHES.get(("161.0.8219.4", platform_name))
    assert digest is not None and len(digest) == 64
    assert _NODE_HASHES[target]


def test_macos_daily_browser_names_select_chrome_and_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.browser_components as browser_components

    chrome = tmp_path / "Google Chrome"
    edge = tmp_path / "Microsoft Edge"
    chrome.touch()
    edge.touch()
    monkeypatch.setattr(
        browser_components,
        "system_browsers",
        lambda: iter((edge, chrome)),
    )

    manager = BrowserComponentManager(tmp_path / "components")

    assert manager.daily_executable("chrome") == chrome
    assert manager.daily_executable("msedge") == edge


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires macOS system browser layout")
def test_macos_system_browser_candidates_use_app_bundle_paths() -> None:
    import app.browser_components as browser_components

    candidates = list(browser_components.system_browsers())

    assert Path(
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    ) in candidates
    assert Path(
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    ) in candidates


@pytest.mark.skipif(sys.platform != "darwin", reason="Exercises macOS archive extraction")
@pytest.mark.parametrize("target", ["darwin-arm64", "darwin-x64"])
def test_macos_node_archive_extracts_executable_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    import app.browser_components as browser_components

    manager = BrowserComponentManager(tmp_path / "components")
    manager.target = target
    fixture = tmp_path / "node-fixture.tar.gz"
    member_name = f"node-v{NODE_VERSION}-{target}/bin/node"
    payload = b"#!/bin/sh\nexit 0\n"
    with tarfile.open(fixture, "w:gz") as archive:
        info = tarfile.TarInfo(member_name)
        info.mode = 0o644
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))

    downloads: list[tuple[list[str], str]] = []
    runs: list[tuple[list[Path], dict]] = []

    def fake_download(urls: list[str], file: Path, digest: str, **kwargs) -> str:
        downloads.append((list(urls), digest))
        shutil.copyfile(fixture, file)
        return urls[0]

    def fake_run(args: list[Path], **kwargs) -> SimpleNamespace:
        runs.append((args, kwargs))
        return SimpleNamespace(stdout=f"v{NODE_VERSION}\n")

    monkeypatch.setattr(browser_components, "download_with_mirrors", fake_download)
    monkeypatch.setattr(browser_components.subprocess, "run", fake_run)
    stage = tmp_path / "stage"
    stage.mkdir()

    manager._node(stage)

    node = stage / "node"
    expected_path = (
        f"node-v{NODE_VERSION}-{target}.tar.gz"
    )
    assert len(downloads) == 1
    urls, digest = downloads[0]
    assert urls[0] == f"https://nodejs.org/dist/v{NODE_VERSION}/{expected_path}"
    assert urls[1] == f"https://cdn.npmmirror.com/binaries/node/v{NODE_VERSION}/{expected_path}"
    assert digest == _NODE_HASHES[target]
    assert node.read_bytes() == payload
    assert os.access(node, os.X_OK)
    assert runs and runs[0][0] == [node, "--version"]
    assert runs[0][1]["check"] is True
    assert runs[0][1]["timeout"] == 15


def test_chromium_descriptor_uses_playwright_browser_metadata(tmp_path: Path) -> None:
    manager = BrowserComponentManager(tmp_path / "components")
    metadata = manager.path(CORE) / "package" / "browsers.json"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(
        json.dumps({"browsers": [{"name": "chromium", "revision": "1260", "browserVersion": "161.0.8219.4"}]}),
        "utf-8",
    )

    assert manager._chromium_descriptor() == ("1260", "161.0.8219.4")


@pytest.mark.skipif(os.name == "nt", reason="Symlink extraction is POSIX-specific")
def test_chromium_zip_extraction_preserves_modes_and_rejects_traversal(tmp_path: Path) -> None:
    import app.browser_components as browser_components

    destination = tmp_path / "chromium"
    archive = tmp_path / "chrome.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        executable = zipfile.ZipInfo("chrome-mac/Chrome")
        executable.external_attr = (stat.S_IFREG | 0o755) << 16
        bundle.writestr(executable, b"#!/bin/sh\nexit 0\n")
        link = zipfile.ZipInfo("chrome-mac/latest")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        bundle.writestr(link, "Chrome")

    browser_components._extract_zip(archive, destination, None)

    extracted = destination / "chrome-mac" / "Chrome"
    assert os.access(extracted, os.X_OK)
    assert (destination / "chrome-mac" / "latest").is_symlink()
    assert os.readlink(destination / "chrome-mac" / "latest") == "Chrome"

    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as bundle:
        bundle.writestr("../escaped", b"unsafe")
    with pytest.raises(RuntimeError, match="unsafe file"):
        browser_components._extract_zip(unsafe, tmp_path / "unsafe", None)
