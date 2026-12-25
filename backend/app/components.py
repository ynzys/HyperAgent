"""Versioned storage for Runtime-owned components."""
from __future__ import annotations

import platform
import shutil
import tempfile
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .component_download import DownloadCancelled

ACTIVE_INSTALL_STATES = frozenset({"preparing", "downloading", "verifying", "extracting", "probing"})
TERMINAL_INSTALL_STATES = frozenset({"done", "failed", "cancelled"})


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ComponentLocation:
    path: Path
    version: str
    source: str


@dataclass(frozen=True)
class Component:
    name: str
    version: str
    entry: str
    install: Callable[[Path], None]
    requires: tuple[str, ...] = ()
    detect_external: Callable[[], ComponentLocation | None] | None = None

    @property
    def key(self) -> str:
        return f"{self.name}@{self.version}"


class ComponentManager:
    def __init__(self, root: Path):
        self.root = root.resolve()
        machine = platform.machine().lower()
        arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine)
        self.target = f"{platform.system().lower()}-{arch}"
        self.specs: dict[str, Component] = {}
        self.consumers: dict[str, set[str]] = {}
        self.active: Counter[str] = Counter()
        self.lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._operation_depth = 0
        self.installing = ""
        self._installation: dict | None = None
        self._installation_listener: Callable[[dict], None] | None = None
        self._job_id = ""
        self._cancel_event = threading.Event()
        self._cancel_pending = False
        self._install_thread: threading.Thread | None = None
        self._download_cache: dict[str, set[Path]] = {}
        self._sizes: dict[str, tuple[float, int]] = {}

    def register(self, consumer: str, *components: Component):
        for spec in components:
            existing = self.specs.setdefault(spec.key, spec)
            if (existing.entry, existing.requires) != (spec.entry, spec.requires):
                raise ValueError("Conflicting component definition")
            self.consumers.setdefault(spec.key, set()).add(consumer)

    def path(self, key: str) -> Path:
        spec = self.specs[key]
        path = self.root / spec.name / spec.version / self.target
        if path.resolve() != path or not path.is_relative_to(self.root):
            raise ValueError("Invalid managed path")
        return path

    def owned(self, key: str) -> bool:
        try:
            return (self.path(key) / ".component").read_text("utf-8") == key
        except (OSError, UnicodeError):
            return False

    def installed(self, key: str) -> bool:
        return self.owned(key) and (self.path(key) / self.specs[key].entry).is_file()

    def resolve(self, key: str) -> ComponentLocation | None:
        spec = self.specs[key]
        if spec.detect_external:
            try:
                location = spec.detect_external()
                if location and location.path.is_file():
                    return location
            except (OSError, ValueError, RuntimeError):
                pass
        if self.installed(key):
            return ComponentLocation(self.path(key) / spec.entry, spec.version, "managed")
        return None

    def available(self, key: str) -> bool:
        return self.resolve(key) is not None

    def _size(self, key: str, path: Path) -> int:
        now = time.monotonic()
        cached = self._sizes.get(key)
        if cached and now < cached[0]:
            return cached[1]
        try:
            size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        except OSError:
            return 0
        self._sizes[key] = (now + 60, size)
        return size

    def describe(self, key: str) -> dict:
        spec, path = self.specs[key], self.path(key)
        installed = self.installed(key)
        location = self.resolve(key)
        required_by = [s.key for s in self.specs.values()
                       if key in s.requires and self.installed(s.key) and location and location.source == "managed"]
        return dict(id=key, name=spec.name, version=spec.version, path=str(path), installed=installed,
                    consumers=sorted(self.consumers[key]), active=self.active[key], owned=self.owned(key),
                    required_by=required_by,
                    size=self._size(key, path) if installed else 0,
                    available=location is not None, source=location.source if location else None,
                    resolved_version=location.version if location else None,
                    resolved_path=str(location.path) if location else None)

    def set_installation_listener(self, listener: Callable[[dict], None] | None) -> None:
        with self.lock:
            self._installation_listener = listener

    @property
    def cancel_event(self) -> threading.Event:
        with self.lock:
            return self._cancel_event

    def installation_snapshot(self) -> dict | None:
        with self.lock:
            return dict(self._installation) if self._installation else None

    def _emit_installation(self, snapshot: dict) -> None:
        with self.lock:
            listener = self._installation_listener
        if listener is None:
            return
        try:
            listener({"kind": "components.installation", "installation": snapshot})
        except Exception:
            # A UI notification failure must never abort component installation.
            pass

    def _update_installation(self, **fields) -> dict:
        with self.lock:
            current = dict(self._installation) if self._installation else {
                "id": self._job_id,
                "component": self.installing or "",
                "name": "",
                "version": "",
                "state": "preparing",
                "downloaded_bytes": 0,
                "total_bytes": None,
                "percent": None,
                "bytes_per_second": None,
                "eta_seconds": None,
                "mirror": None,
                "attempt": None,
                "mirrors_total": None,
                "error": None,
                "started_at": _timestamp(),
                "updated_at": _timestamp(),
                "finished_at": None,
                "can_cancel": True,
            }
            state = fields.get("state", current.get("state", "preparing"))
            current.update(fields)
            current["state"] = state
            current["updated_at"] = _timestamp()
            if state in TERMINAL_INSTALL_STATES:
                current["finished_at"] = current["updated_at"]
            else:
                current["finished_at"] = None
            current["can_cancel"] = state in ACTIVE_INSTALL_STATES
            if state == "done":
                current["percent"] = 100.0
                current["bytes_per_second"] = None
                current["eta_seconds"] = 0.0
            elif state in ("failed", "cancelled"):
                current["bytes_per_second"] = None
                current["eta_seconds"] = None
            else:
                total = current.get("total_bytes")
                downloaded = current.get("downloaded_bytes") or 0
                if isinstance(total, (int, float)) and total > 0:
                    current["percent"] = max(0.0, min(100.0, downloaded * 100.0 / total))
                elif "percent" not in fields:
                    current["percent"] = None
            self._installation = current
            snapshot = dict(current)
        self._emit_installation(snapshot)
        return snapshot

    def _start_progress(self, key: str) -> None:
        spec = self.specs[key]
        with self.lock:
            self.installing = key
            self._installation = {
                "id": self._job_id,
                "state": "preparing",
                "component": key,
                "name": spec.name,
                "version": spec.version,
                "downloaded_bytes": 0,
                "total_bytes": None,
                "percent": None,
                "bytes_per_second": None,
                "eta_seconds": None,
                "mirror": None,
                "attempt": None,
                "mirrors_total": None,
                "error": None,
                "started_at": _timestamp(),
                "updated_at": _timestamp(),
                "finished_at": None,
                "can_cancel": True,
            }
            snapshot = dict(self._installation)
        self._emit_installation(snapshot)

    def _finish_progress(self, key: str, state: str, *, error: str | None = None) -> None:
        self._update_installation(state=state, error=error)
        with self.lock:
            if self.installing == key:
                self.installing = ""

    @contextmanager
    def operation(self):
        """Serialize installations while keeping status reads non-blocking."""
        with self._operation_lock:
            with self.lock:
                top_level = self._operation_depth == 0
                self._operation_depth += 1
                if top_level:
                    self._cancel_event = threading.Event()
                    if self._cancel_pending:
                        self._cancel_event.set()
                        self._cancel_pending = False
                    self._job_id = uuid.uuid4().hex
                    self._installation = None
            try:
                yield
            finally:
                with self.lock:
                    self._operation_depth -= 1

    def _download_path(self, key: str, filename: str) -> Path:
        safe_key = key.replace("@", "-").replace("/", "-").replace("\\", "-")
        safe_name = filename.replace("/", "-").replace("\\", "-")
        cache_dir = self.root / ".downloads"
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{safe_key}-{self.target}-{safe_name}.part"
        with self.lock:
            self._download_cache.setdefault(key, set()).add(path)
        return path

    def _clear_download_cache(self, key: str) -> None:
        with self.lock:
            paths = self._download_cache.pop(key, set())
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _install_one(self, key: str) -> None:
        spec = self.specs[key]
        dest = self.path(key)
        self._start_progress(key)
        try:
            if self._cancel_event.is_set():
                raise DownloadCancelled()
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as work:
                stage = Path(work) / "stage"
                stage.mkdir()
                spec.install(stage)
                if self._cancel_event.is_set():
                    raise DownloadCancelled()
                if not (stage / spec.entry).is_file():
                    raise RuntimeError(f"{key} installation incomplete")
                (stage / ".component").write_text(key, "utf-8")
                backup = Path(work) / "old"
                with self.lock:
                    if dest.exists():
                        if self.active[key] or not self.owned(key):
                            raise RuntimeError("Cannot replace busy or unowned directory")
                        dest.rename(backup)
                    try:
                        for attempt in range(6):
                            try:
                                stage.rename(dest)
                                break
                            except PermissionError:
                                if attempt == 5:
                                    raise
                                time.sleep(0.1 * (attempt + 1))
                    except OSError:
                        if backup.exists():
                            backup.rename(dest)
                        raise
            self._clear_download_cache(key)
            self._finish_progress(key, "done")
        except DownloadCancelled:
            self._finish_progress(key, "cancelled")
            raise
        except Exception as exc:
            self._finish_progress(key, "failed", error=(str(exc).strip() or type(exc).__name__)[:500])
            raise

    def ensure(self, key: str, *, repair=False, _parents=()):
        if key in _parents:
            raise ValueError("Circular component dependency")
        with self.operation():
            spec = self.specs[key]
            for dep in spec.requires:
                self.ensure(dep, _parents=(*_parents, key))
            if not repair and self.resolve(key):
                return
            self._sizes.pop(key, None)
            self._install_one(key)

    def remove(self, key: str):
        if not self._operation_lock.acquire(blocking=False):
            raise RuntimeError("Component installation is in progress")
        try:
            with self.lock:
                state = self.describe(key)
                if state["active"]:
                    raise RuntimeError("Component is in use by an active Run")
                if state["required_by"]:
                    raise RuntimeError("Component is required by another component")
                if not state["owned"]:
                    raise ValueError("Unknown or unmanaged component")
            self._sizes.pop(key, None)
            shutil.rmtree(self.path(key))
        finally:
            self._operation_lock.release()
