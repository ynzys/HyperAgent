from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from app.browser_use import BrowserSessions, create_browser_use_bundle


pytestmark = [
    pytest.mark.skipif(sys.platform != "darwin", reason="Requires a macOS runner"),
    pytest.mark.skipif(
        os.environ.get("HYPERAGENT_MACOS_BROWSER_INTEGRATION") != "1",
        reason="Set HYPERAGENT_MACOS_BROWSER_INTEGRATION=1 to run the macOS download test",
    ),
]


def test_macos_managed_components_launch_headless_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.browser_components as browser_components

    manager = browser_components.BrowserComponentManager(tmp_path / "components")
    # Force the same managed fallback a clean Mac uses when no compatible
    # Node.js, Playwright Core or system browser is already installed.
    monkeypatch.setattr(browser_components.shutil, "which", lambda _: None)
    monkeypatch.setattr(browser_components, "system_browsers", lambda: iter(()))

    installed = manager.install(mode="headless")

    assert installed["ready"], installed
    assert manager.target in {"darwin-arm64", "darwin-x64"}
    assert manager.resolve(browser_components.NODE).source == "managed"
    assert manager.resolve(browser_components.CORE).source == "managed"
    assert manager._managed_browser() is not None

    manager.set_window_visible(False)
    sessions = BrowserSessions(manager)
    bundle = create_browser_use_bundle(
        run_id="macos-ci",
        session_id="macos-ci",
        sessions=sessions,
        project_root=tmp_path,
    )
    try:
        tools = {binding.name: binding.tool for binding in bundle.bindings}
        # Use the project's public repository. The document title and the
        # rendered body are independent, and the page copy can change.
        url = "https://github.com/ynzys/HyperAgent"
        opened = tools["browser_open"].invoke({"url": url})
        assert opened["ok"], opened
        assert opened["url"] == url
        assert "HyperAgent" in opened["title"]
        body = opened["text"].strip()
        assert body and body != opened["title"].strip()

        screenshot = tools["browser_screenshot"].invoke({})
        assert screenshot["ok"], screenshot
        assert screenshot.get("capture_id")
        assert Path(screenshot["saved_path"]).stat().st_size > 0
        assert tools["browser_finish"].invoke({})["ok"] is True
    finally:
        bundle.close()
        sessions.shutdown()
