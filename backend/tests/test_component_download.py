from __future__ import annotations

import hashlib
import threading
import urllib.error
from pathlib import Path

import pytest

from app import component_download
from app.component_download import DownloadCancelled, DownloadFailed, download_with_mirrors


class FakeResponse:
    def __init__(
        self,
        body: bytes,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        chunk_size: int | None = None,
    ):
        self._body = body
        self._offset = 0
        self._chunk_size = chunk_size
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def read(self, size: int = -1) -> bytes:
        if self._offset >= len(self._body):
            return b""
        if size < 0:
            size = len(self._body) - self._offset
        if self._chunk_size is not None:
            size = min(size, self._chunk_size)
        chunk = self._body[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk

    def close(self) -> None:
        pass


def digest_of(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def test_falls_back_to_second_mirror_and_verifies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"archive-bytes"
    destination = tmp_path / "archive.part"
    requested: list[tuple[str, str | None]] = []

    def fake_probe(url: str, cancel_event, **kwargs) -> float:
        return 10.0 if "a.test" in url else 5.0

    def fake_urlopen(request, timeout):
        requested.append((request.full_url, request.get_header("Range")))
        if "a.test" in request.full_url:
            raise urllib.error.URLError("offline")
        return FakeResponse(payload)

    monkeypatch.setattr(component_download, "_probe_speed", fake_probe)
    monkeypatch.setattr(component_download, "_urlopen", fake_urlopen)

    progress: list[dict] = []
    selected = download_with_mirrors(
        ["https://a.test/archive", "https://b.test/archive"],
        destination,
        digest_of(payload),
        progress=progress.append,
        probe_timeout=1.0,
    )

    assert selected == "https://b.test/archive"
    assert destination.read_bytes() == payload
    assert requested == [
        ("https://a.test/archive", None),
        ("https://b.test/archive", None),
    ]
    assert any(update.get("state") == "verifying" for update in progress)
    assert progress[-1]["percent"] == 100.0


def test_resumes_existing_partial_with_range(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"0123456789"
    destination = tmp_path / "archive.part"
    destination.write_bytes(payload[:4])
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, request.get_header("Range")))
        assert request.get_header("Range") == "bytes=4-"
        return FakeResponse(
            payload[4:],
            status=206,
            headers={"Content-Range": f"bytes 4-{len(payload) - 1}/{len(payload)}"},
        )

    monkeypatch.setattr(component_download, "_urlopen", fake_urlopen)

    selected = download_with_mirrors(
        ["https://a.test/archive"],
        destination,
        digest_of(payload),
    )

    assert selected == "https://a.test/archive"
    assert destination.read_bytes() == payload
    assert len(requests) == 1


def test_cancel_preserves_partial_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"0123456789"
    destination = tmp_path / "archive.part"
    cancel_event = threading.Event()

    monkeypatch.setattr(
        component_download,
        "_urlopen",
        lambda request, timeout: FakeResponse(
            payload,
            headers={"Content-Length": str(len(payload))},
            chunk_size=4,
        ),
    )

    def on_progress(update: dict) -> None:
        if update.get("downloaded_bytes", 0) > 0:
            cancel_event.set()

    with pytest.raises(DownloadCancelled):
        download_with_mirrors(
            ["https://a.test/archive"],
            destination,
            digest_of(payload),
            progress=on_progress,
            cancel_event=cancel_event,
        )

    assert destination.read_bytes() == payload[:4]


def test_switches_away_from_slow_mirror_and_resumes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"0123456789"
    destination = tmp_path / "archive.part"
    ranges: list[str | None] = []

    def fake_probe(url: str, cancel_event, **kwargs) -> float:
        return 10**12 if "slow.test" in url else 1.0

    def fake_urlopen(request, timeout):
        ranges.append(request.get_header("Range"))
        if "slow.test" in request.full_url:
            return FakeResponse(payload[:4], headers={"Content-Length": str(len(payload))})
        assert request.get_header("Range") == "bytes=4-"
        return FakeResponse(
            payload[4:],
            status=206,
            headers={"Content-Range": f"bytes 4-{len(payload) - 1}/{len(payload)}"},
        )

    monkeypatch.setattr(component_download, "_probe_speed", fake_probe)
    monkeypatch.setattr(component_download, "_urlopen", fake_urlopen)

    selected = download_with_mirrors(
        ["https://slow.test/archive", "https://fast.test/archive"],
        destination,
        digest_of(payload),
        slow_grace=0.0,
        min_speed=10**9,
        slow_switch_min_remaining=0,
    )

    assert selected == "https://fast.test/archive"
    assert destination.read_bytes() == payload
    assert ranges == [None, "bytes=4-"]


def test_keeps_best_mirror_when_all_probed_speeds_are_slow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"0123456789abcdefghij"
    destination = tmp_path / "archive.part"

    def fake_probe(url: str, cancel_event, **kwargs) -> float:
        return 1.0 if "slow.test" in url else 0.5

    def fake_urlopen(request, timeout):
        assert "slow.test" in request.full_url
        return FakeResponse(
            payload,
            headers={"Content-Length": str(len(payload))},
            chunk_size=4,
        )

    monkeypatch.setattr(component_download, "_probe_speed", fake_probe)
    monkeypatch.setattr(component_download, "_urlopen", fake_urlopen)

    selected = download_with_mirrors(
        ["https://slow.test/archive", "https://fast.test/archive"],
        destination,
        digest_of(payload),
        slow_grace=0.0,
        min_speed=10**9,
        slow_switch_min_remaining=0,
    )

    assert selected == "https://slow.test/archive"
    assert destination.read_bytes() == payload


def test_checksum_mismatch_fails_and_removes_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    destination = tmp_path / "archive.part"
    monkeypatch.setattr(
        component_download,
        "_urlopen",
        lambda request, timeout: FakeResponse(b"wrong"),
    )

    with pytest.raises(DownloadFailed):
        download_with_mirrors(
            ["https://a.test/archive"],
            destination,
            digest_of(b"expected"),
        )

    assert not destination.exists()


def test_existing_complete_download_skips_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"already-downloaded"
    destination = tmp_path / "archive.part"
    destination.write_bytes(payload)

    def fail_urlopen(request, timeout):
        raise AssertionError("network should not be used")

    monkeypatch.setattr(component_download, "_urlopen", fail_urlopen)
    progress: list[dict] = []

    selected = download_with_mirrors(
        ["https://a.test/archive"],
        destination,
        digest_of(payload),
        progress=progress.append,
    )

    assert selected is None
    assert progress[-1]["percent"] == 100.0
