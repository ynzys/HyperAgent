from __future__ import annotations

import threading
import time
from pathlib import Path

from app.browser_components import BrowserComponentManager
from app.component_download import DownloadCancelled
from app.components import Component, ComponentManager


def wait_for(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met before timeout")


def test_installation_progress_is_visible_while_install_is_running(tmp_path: Path) -> None:
    manager = ComponentManager(tmp_path / "components")
    entered = threading.Event()
    release = threading.Event()
    events: list[dict] = []
    manager.set_installation_listener(events.append)

    def install(stage: Path) -> None:
        entered.set()
        manager._update_installation(
            state="downloading",
            downloaded_bytes=50,
            total_bytes=100,
            bytes_per_second=1024,
            mirror="https://mirror.test/archive",
            attempt=1,
            mirrors_total=2,
        )
        assert release.wait(2)
        (stage / "payload.txt").write_text("ready", "utf-8")

    manager.register("test", Component("demo", "1.0", "payload.txt", install))
    worker = threading.Thread(target=lambda: manager.ensure("demo@1.0"))
    worker.start()
    assert entered.wait(2)

    snapshot = manager.installation_snapshot()
    assert snapshot is not None
    assert snapshot["state"] == "downloading"
    assert snapshot["percent"] == 50.0
    assert snapshot["can_cancel"] is True
    assert any(event["installation"]["state"] == "downloading" for event in events)

    release.set()
    worker.join(2)
    assert not worker.is_alive()

    finished = manager.installation_snapshot()
    assert finished is not None
    assert finished["state"] == "done"
    assert finished["percent"] == 100.0
    assert finished["can_cancel"] is False
    assert finished["finished_at"] is not None
    assert manager.installed("demo@1.0")
    assert any(event["installation"]["state"] == "done" for event in events)


def test_failed_install_exposes_error_and_clears_staging(tmp_path: Path) -> None:
    manager = ComponentManager(tmp_path / "components")

    def install(stage: Path) -> None:
        raise RuntimeError("download failed")

    manager.register("test", Component("demo", "1.0", "payload.txt", install))

    try:
        manager.ensure("demo@1.0")
    except RuntimeError as error:
        assert "download failed" in str(error)
    else:
        raise AssertionError("expected installation failure")

    snapshot = manager.installation_snapshot()
    assert snapshot is not None
    assert snapshot["state"] == "failed"
    assert snapshot["error"] == "download failed"
    assert snapshot["can_cancel"] is False
    assert not manager.path("demo@1.0").exists()


def test_cancelled_install_reports_cancelled_state(tmp_path: Path) -> None:
    manager = ComponentManager(tmp_path / "components")
    entered = threading.Event()

    def install(stage: Path) -> None:
        entered.set()
        if not manager.cancel_event.wait(2):
            raise AssertionError("cancellation was not requested")
        raise DownloadCancelled()

    manager.register("test", Component("demo", "1.0", "payload.txt", install))
    result: list[BaseException] = []

    def run() -> None:
        try:
            manager.ensure("demo@1.0")
        except BaseException as error:
            result.append(error)

    worker = threading.Thread(target=run)
    worker.start()
    assert entered.wait(2)
    manager.cancel_event.set()
    worker.join(2)

    assert result and isinstance(result[0], DownloadCancelled)
    snapshot = manager.installation_snapshot()
    assert snapshot is not None
    assert snapshot["state"] == "cancelled"
    assert snapshot["can_cancel"] is False
    assert not manager.installed("demo@1.0")


def test_background_browser_install_can_be_cancelled(tmp_path: Path) -> None:
    manager = BrowserComponentManager(tmp_path / "components")
    entered = threading.Event()

    def install(stage: Path) -> None:
        entered.set()
        if not manager.cancel_event.wait(2):
            raise AssertionError("cancellation was not requested")
        raise DownloadCancelled()

    manager.register("test", Component("demo", "1.0", "payload.txt", install))
    manager.install = lambda mode=None: manager.ensure("demo@1.0")

    result = manager.start_install()
    assert result["installing"] in ("", "demo@1.0")
    assert entered.wait(2)
    wait_for(lambda: manager.installing == "demo@1.0")
    assert manager.installation_snapshot()["id"]
    assert manager.cancel_install() is True
    wait_for(lambda: (manager.installation_snapshot() or {}).get("state") == "cancelled")
    wait_for(lambda: manager.installing == "")
    wait_for(lambda: manager._install_thread is None)
    assert manager.installation_snapshot()["can_cancel"] is False
    assert not manager.installed("demo@1.0")
