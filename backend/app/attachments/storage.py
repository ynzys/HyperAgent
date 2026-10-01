from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


class AttachmentStorage:
    """Atomic filesystem storage for attachment bytes outside project workspaces."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def write(self, attachment_id: str, extension: str, content: bytes) -> str:
        storage_key = f"{attachment_id}{extension}"
        destination = self.root / storage_key
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{attachment_id}.", suffix=".tmp", dir=self.root)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return storage_key

    def write_key(self, storage_key: str, content: bytes) -> str:
        """Atomically write a caller-provided relative storage key."""

        destination = self.path_for(storage_key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".extraction.", suffix=".tmp", dir=destination.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return storage_key

    def write_file(self, attachment_id: str, extension: str, source: Path) -> str:
        storage_key = f"{attachment_id}{extension}"
        destination = self.root / storage_key
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{attachment_id}.", suffix=".tmp", dir=self.root)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle, source.open("rb") as input_file:
                shutil.copyfileobj(input_file, handle, length=1024 * 1024)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return storage_key

    def path_for(self, storage_key: str) -> Path:
        candidate = (self.root / storage_key).resolve()
        try:
            candidate.relative_to(self.root.resolve())
        except ValueError as exc:
            raise ValueError("Invalid attachment storage key") from exc
        return candidate

    def read(self, storage_key: str) -> bytes:
        return self.path_for(storage_key).read_bytes()

    def delete(self, storage_key: str) -> None:
        self.path_for(storage_key).unlink(missing_ok=True)
