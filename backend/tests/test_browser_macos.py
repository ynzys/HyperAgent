from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.browser_components import (
    CHROMIUM,
    CORE,
    NODE,
    NODE_VERSION,
    BrowserComponentManager,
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

    downloads: list[tuple[str, str]] = []
    runs: list[tuple[list[Path], dict]] = []

    def fake_download(url: str, file: Path, digest: str) -> None:
        downloads.append((url, digest))
        shutil.copyfile(fixture, file)

    def fake_run(args: list[Path], **kwargs) -> SimpleNamespace:
        runs.append((args, kwargs))
        return SimpleNamespace(stdout=f"v{NODE_VERSION}\n")

    monkeypatch.setattr(browser_components, "_download", fake_download)
    monkeypatch.setattr(browser_components.subprocess, "run", fake_run)
    stage = tmp_path / "stage"
    stage.mkdir()

    manager._node(stage)

    node = stage / "node"
    expected_url = (
        f"https://nodejs.org/dist/v{NODE_VERSION}/"
        f"node-v{NODE_VERSION}-{target}.tar.gz"
    )
    assert downloads == [(expected_url, _NODE_HASHES[target])]
    assert node.read_bytes() == payload
    assert os.access(node, os.X_OK)
    assert runs and runs[0][0] == [node]
    assert runs[0][1]["check"] is True
    assert runs[0][1]["timeout"] == 15
