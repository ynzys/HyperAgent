"""Resumable, multi-source downloads for Runtime-owned components."""
from __future__ import annotations

import hashlib
import http.client
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

USER_AGENT = "HyperAgent/component-download"
CHUNK_SIZE = 256 * 1024
PROGRESS_INTERVAL_SECONDS = 0.25
PROBE_BYTES = 128 * 1024
PROBE_TIMEOUT_SECONDS = 4.0
STALL_TIMEOUT_SECONDS = 20.0
SLOW_MIRROR_GRACE_SECONDS = 12.0
MIN_DOWNLOAD_SPEED = 512 * 1024
SLOW_SWITCH_MIN_REMAINING = 4 * 1024 * 1024

ProgressCallback = Callable[[dict[str, Any]], None]


class DownloadCancelled(Exception):
    """Raised when the current component installation is cancelled."""


class DownloadFailed(RuntimeError):
    """Raised when every configured download source failed."""


class _RetryMirror(Exception):
    pass


def _urlopen(request: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(request, timeout=timeout)


def _request(url: str, *, start: int | None = None, end: int | None = None) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    if start is not None:
        headers["Range"] = f"bytes={start}-{end}" if end is not None else f"bytes={start}-"
    return urllib.request.Request(url, headers=headers, method="GET")


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled()


def _hasher(digest: str):
    return hashlib.sha256() if len(digest) == 64 else hashlib.sha512()


def _matches_digest(path: Path, digest: str, cancel_event: threading.Event | None) -> bool:
    if not path.is_file():
        return False
    hasher = _hasher(digest)
    try:
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                _check_cancel(cancel_event)
                hasher.update(chunk)
    except OSError:
        return False
    return hasher.hexdigest() == digest


def _host(url: str) -> str:
    match = re.match(r"https?://([^/]+)", url)
    return match.group(1) if match else url


def _error_text(error: BaseException) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, urllib.error.URLError):
        reason = error.reason
        if isinstance(reason, BaseException):
            return str(reason) or type(reason).__name__
        return str(reason) or "connection failed"
    text = str(error).strip()
    return text or type(error).__name__


def _probe_speed(
    url: str,
    cancel_event: threading.Event | None,
    *,
    timeout: float = PROBE_TIMEOUT_SECONDS,
    sample_bytes: int = PROBE_BYTES,
) -> float | None:
    _check_cancel(cancel_event)
    request = _request(url, start=0, end=sample_bytes - 1)
    started = time.monotonic()
    read = 0
    try:
        with _urlopen(request, timeout) as response:
            status = getattr(response, "status", None) or response.getcode()
            if status not in (200, 206):
                return None
            while read < sample_bytes:
                _check_cancel(cancel_event)
                chunk = response.read(min(64 * 1024, sample_bytes - read))
                if not chunk:
                    break
                read += len(chunk)
    except urllib.error.HTTPError as error:
        error.close()
        return None
    except DownloadCancelled:
        raise
    except Exception:
        return None
    if read <= 0:
        return None
    elapsed = max(time.monotonic() - started, 0.001)
    return read / elapsed


def _rank_mirrors(
    mirrors: Sequence[str],
    cancel_event: threading.Event | None,
    *,
    probe_timeout: float,
) -> list[tuple[str, float | None]]:
    if len(mirrors) <= 1:
        return [(mirror, None) for mirror in mirrors]
    scored: list[tuple[float, int, str, float | None]] = []
    for index, mirror in enumerate(mirrors):
        _check_cancel(cancel_event)
        speed = _probe_speed(mirror, cancel_event, timeout=probe_timeout)
        scored.append((speed if speed is not None else -1.0, index, mirror, speed))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(mirror, speed) for _, _, mirror, speed in scored]


def _content_range(value: str | None) -> tuple[int, int | None] | None:
    if not value:
        return None
    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", value.strip())
    if not match:
        return None
    start = int(match.group(1))
    total = None if match.group(3) == "*" else int(match.group(3))
    return start, total


def _download_attempt(
    mirror: str,
    destination: Path,
    digest: str,
    report: ProgressCallback,
    cancel_event: threading.Event | None,
    *,
    attempt: int,
    mirrors_total: int,
    allow_slow_switch: bool,
    stall_timeout: float,
    slow_grace: float,
    min_speed: float,
    slow_switch_min_remaining: int,
    probe_speed: float | None = None,
) -> None:
    offset = destination.stat().st_size if destination.is_file() else 0
    while True:
        _check_cancel(cancel_event)
        request = _request(mirror, start=offset if offset > 0 else None)
        try:
            response_context = _urlopen(request, stall_timeout)
        except urllib.error.HTTPError as error:
            if error.code == 416 and offset > 0:
                error.close()
                if _matches_digest(destination, digest, cancel_event):
                    size = destination.stat().st_size
                    report({
                        "state": "downloading",
                        "mirror": mirror,
                        "attempt": attempt,
                        "mirrors_total": mirrors_total,
                        "downloaded_bytes": size,
                        "total_bytes": size,
                        "percent": 100.0,
                        "bytes_per_second": None,
                        "eta_seconds": 0.0,
                    })
                    return
                destination.unlink(missing_ok=True)
                offset = 0
                continue
            error.close()
            raise _RetryMirror(f"HTTP {error.code}") from error
        except DownloadCancelled:
            raise
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise _RetryMirror(_error_text(error)) from error

        with response_context as response:
            status = getattr(response, "status", None) or response.getcode()
            if status == 206:
                parsed_range = _content_range(response.headers.get("Content-Range"))
                if parsed_range is None or parsed_range[0] != offset:
                    raise _RetryMirror("unexpected range response")
                total = parsed_range[1]
                mode = "ab"
            elif status == 200:
                length = response.headers.get("Content-Length")
                total = int(length) if length and length.isdigit() else None
                mode = "wb"
                offset = 0
            else:
                raise _RetryMirror(f"HTTP {status}")

            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open(mode, buffering=0) as output:
                downloaded = offset
                attempt_started = time.monotonic()
                attempt_bytes = 0
                last_report = attempt_started - PROGRESS_INTERVAL_SECONDS
                report({
                    "state": "downloading",
                    "mirror": mirror,
                    "attempt": attempt,
                    "mirrors_total": mirrors_total,
                    "downloaded_bytes": downloaded,
                    "total_bytes": total,
                    "bytes_per_second": None,
                    "eta_seconds": None,
                })
                while True:
                    _check_cancel(cancel_event)
                    try:
                        chunk = response.read(CHUNK_SIZE)
                    except DownloadCancelled:
                        raise
                    except (OSError, http.client.HTTPException, ValueError) as error:
                        raise _RetryMirror("download stalled") from error
                    if not chunk:
                        break
                    output.write(chunk)
                    downloaded += len(chunk)
                    attempt_bytes += len(chunk)
                    now = time.monotonic()
                    elapsed = now - attempt_started
                    speed = attempt_bytes / elapsed if elapsed > 0.001 else 0.0
                    complete = total is not None and downloaded >= total
                    if now - last_report >= PROGRESS_INTERVAL_SECONDS or complete:
                        remaining = max(0, total - downloaded) if total is not None else None
                        report({
                            "state": "downloading",
                            "mirror": mirror,
                            "attempt": attempt,
                            "mirrors_total": mirrors_total,
                            "downloaded_bytes": downloaded,
                            "total_bytes": total,
                            "percent": (min(100.0, downloaded * 100.0 / total) if total else None),
                            "bytes_per_second": speed if speed > 0 else None,
                            "eta_seconds": (remaining / speed if remaining is not None and speed > 0 else None),
                        })
                        last_report = now
                    if allow_slow_switch and elapsed >= slow_grace:
                        remaining = (total - downloaded) if total is not None else None
                        degraded = speed > 0 and (
                            speed < min_speed if probe_speed is None
                            else speed < probe_speed * 0.25
                        )
                        if (remaining is None or remaining > slow_switch_min_remaining) and degraded:
                            raise _RetryMirror("download source is too slow")

                if total is not None and downloaded < total:
                    raise _RetryMirror("connection ended before download completed")
                report({
                    "state": "downloading",
                    "mirror": mirror,
                    "attempt": attempt,
                    "mirrors_total": mirrors_total,
                    "downloaded_bytes": downloaded,
                    "total_bytes": total if total is not None else downloaded,
                    "percent": 100.0 if total is not None or downloaded else None,
                    "bytes_per_second": None,
                    "eta_seconds": 0.0,
                })
        break

    _check_cancel(cancel_event)
    report({"state": "verifying", "mirror": mirror, "attempt": attempt, "mirrors_total": mirrors_total,
            "bytes_per_second": None, "eta_seconds": None})
    if not _matches_digest(destination, digest, cancel_event):
        destination.unlink(missing_ok=True)
        raise _RetryMirror("checksum verification failed")
    size = destination.stat().st_size
    report({
        "state": "downloading",
        "mirror": mirror,
        "attempt": attempt,
        "mirrors_total": mirrors_total,
        "downloaded_bytes": size,
        "total_bytes": size,
        "percent": 100.0,
        "bytes_per_second": None,
        "eta_seconds": 0.0,
    })


def download_with_mirrors(
    mirrors: Sequence[str],
    destination: Path,
    digest: str,
    *,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    probe_timeout: float = PROBE_TIMEOUT_SECONDS,
    stall_timeout: float = STALL_TIMEOUT_SECONDS,
    slow_grace: float = SLOW_MIRROR_GRACE_SECONDS,
    min_speed: float = MIN_DOWNLOAD_SPEED,
    slow_switch_min_remaining: int = SLOW_SWITCH_MIN_REMAINING,
) -> str | None:
    """Download one verified file, resuming partial files and failing over between mirrors."""

    sources = [source for source in mirrors if source]
    if not sources:
        raise DownloadFailed("No download source is configured")
    if not digest or len(digest) not in (64, 128):
        raise DownloadFailed("A valid SHA-256 or SHA-512 checksum is required")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    report: ProgressCallback = progress or (lambda _update: None)

    _check_cancel(cancel_event)
    if destination.is_file() and destination.stat().st_size > 0:
        if _matches_digest(destination, digest, cancel_event):
            size = destination.stat().st_size
            report({
                "state": "downloading",
                "downloaded_bytes": size,
                "total_bytes": size,
                "percent": 100.0,
                "bytes_per_second": None,
                "eta_seconds": 0.0,
                "mirror": None,
                "attempt": None,
                "mirrors_total": len(sources),
            })
            return None

    ranked = _rank_mirrors(sources, cancel_event, probe_timeout=probe_timeout)
    failures: list[str] = []
    for index, (mirror, probe_speed) in enumerate(ranked):
        _check_cancel(cancel_event)
        try:
            _download_attempt(
                mirror,
                destination,
                digest,
                report,
                cancel_event,
                attempt=index + 1,
                mirrors_total=len(ranked),
                allow_slow_switch=index + 1 < len(ranked),
                stall_timeout=stall_timeout,
                slow_grace=slow_grace,
                min_speed=min_speed,
                slow_switch_min_remaining=slow_switch_min_remaining,
                probe_speed=probe_speed,
            )
            return mirror
        except DownloadCancelled:
            raise
        except _RetryMirror as error:
            failures.append(f"{_host(mirror)}: {error}")
            continue
    detail = failures[-1] if failures else "all sources failed"
    raise DownloadFailed(f"Download failed after {len(ranked)} source(s): {detail}")
