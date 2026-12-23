"""Versioned storage for Runtime-owned components."""
from __future__ import annotations

import platform
import shutil
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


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
        self.installing = ""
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
            return (self.path(key) / '.component').read_text('utf-8') == key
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
            size = sum(f.stat().st_size for f in path.rglob('*') if f.is_file())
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

    def ensure(self, key: str, *, repair=False, _parents=()):
        with self.lock:
            if key in _parents:
                raise ValueError('Circular component dependency')
            spec = self.specs[key]
            for dep in spec.requires:
                self.ensure(dep, _parents=(*_parents, key))
            if not repair and self.resolve(key):
                return
            self._sizes.pop(key, None)
            dest = self.path(key)
            dest.parent.mkdir(parents=True, exist_ok=True)
            self.installing = key
            try:
                with tempfile.TemporaryDirectory(dir=dest.parent) as work:
                    stage = Path(work) / 'stage'
                    stage.mkdir()
                    spec.install(stage)
                    if not (stage / spec.entry).is_file():
                        raise RuntimeError(f'{key} installation incomplete')
                    (stage / '.component').write_text(key, 'utf-8')
                    backup = Path(work) / 'old'
                    if dest.exists():
                        if self.active[key] or not self.owned(key):
                            raise RuntimeError('Cannot replace busy or unowned directory')
                        dest.rename(backup)
                    try:
                        stage.rename(dest)
                    except OSError:
                        if backup.exists():
                            backup.rename(dest)
                        raise
            finally:
                self.installing = ''

    def remove(self, key: str):
        with self.lock:
            state = self.describe(key)
            if state['active']:
                raise RuntimeError('Component is in use by an active Run')
            if state['required_by']:
                raise RuntimeError('Component is required by another installed component')
            if not state['owned']:
                raise ValueError('Unknown or unmanaged component')
            self._sizes.pop(key, None)
            shutil.rmtree(self.path(key))
