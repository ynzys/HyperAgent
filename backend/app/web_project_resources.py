"""Account-scoped, read-only project file access for the Web profile."""

from __future__ import annotations

import mimetypes
import os
import shutil
import stat
import tempfile
import threading
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException

from .web_authorization import WebAuthorizationService
from .web_identity import IdentityError
from .canvas_resources import canvas_resource_path, ensure_canvas_directory
from .message_exports import write_message_export
from .resource_deletion import remove_readonly
from .workspace_uploads import write_workspace_upload


_MAX_INLINE_BYTES = 2 * 1024 * 1024
_TREE_PAGE_SIZE = 250
_RESOURCE_WRITE_LOCK = threading.Lock()
_TEXT_SUFFIXES = {
    ".md", ".mdx", ".txt", ".rst", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".css", ".scss", ".html", ".htm", ".xml", ".csv", ".sql", ".sh",
    ".ps1", ".rs", ".go", ".java", ".c", ".h", ".cpp", ".hpp", ".log", ".env", ".gitignore",
    ".excalidraw", ".svg",
}


class WebProjectResourceAccess:
    """Resolve only owned projects beneath the configured Web project root."""

    def __init__(self, identity_store, runtime_store, web_project_root: Path | None,
                 authorization: WebAuthorizationService | None = None) -> None:
        self._identity_store = identity_store
        self._runtime_store = runtime_store
        self._web_project_root = web_project_root
        self._authorization = authorization or WebAuthorizationService(identity_store, runtime_store)

    def _project_root(self, account_id: str, project_id: str) -> Path:
        if self._runtime_store is None or self._web_project_root is None:
            raise HTTPException(503, "Project resource access is unavailable")
        try:
            project = self._authorization.project(account_id, project_id)
            if project is None:
                raise KeyError(project_id)
            root = Path(project.canonical_path).resolve(strict=True)
            web_root = Path(self._web_project_root).resolve(strict=True)
            root.relative_to(web_root)
            if root == web_root or not root.is_dir():
                raise ValueError("Project root is outside the Web project directory")
        except (KeyError, OSError, ValueError) as exc:
            raise HTTPException(404, "Project not found") from exc
        return root

    @staticmethod
    def _relative_target(root: Path, relative_path: str, *, allow_root: bool = False) -> Path:
        if len(relative_path) > 2_000 or "\x00" in relative_path or "\\" in relative_path:
            raise HTTPException(404, "Project resource not found")
        if not relative_path and not allow_root:
            raise HTTPException(404, "Project resource not found")
        try:
            target = (root / relative_path).resolve(strict=True)
            target.relative_to(root)
        except (OSError, ValueError) as exc:
            raise HTTPException(404, "Project resource not found") from exc
        return target

    def _mutable_target(self, account_id: str, project_id: str, relative_path: str) -> tuple[Path, Path]:
        root = self._project_root(account_id, project_id)
        if not relative_path or "\\" in relative_path or "\x00" in relative_path:
            raise HTTPException(404, "Project resource not found")
        parts = Path(relative_path).parts
        if any(part in {".", ".."} for part in parts):
            raise HTTPException(404, "Project resource not found")
        candidate = root.joinpath(*parts)
        current = root
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise HTTPException(404, "Project resource not found")
        target = self._relative_target(root, relative_path)
        if target != candidate.resolve(strict=True):
            raise HTTPException(404, "Project resource not found")
        return root, target

    @staticmethod
    def _decode_text(data: bytes) -> tuple[str, str]:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16"), "utf-16"
        if b"\x00" in data:
            raise UnicodeDecodeError("utf-8", data, 0, 1, "NUL bytes in text resource")
        try:
            return data.decode("utf-8-sig"), "utf-8"
        except UnicodeDecodeError:
            try:
                return data.decode("gbk"), "gbk"
            except UnicodeDecodeError:
                return data.decode("gb18030"), "gb18030"

    @staticmethod
    def _encode_text(content: str, encoding: str, newline: str) -> bytes:
        normalized = content.replace("\r\n", "\n").replace("\r", "\n")
        if newline != "\n":
            normalized = normalized.replace("\n", newline)
        return normalized.encode(encoding)

    @staticmethod
    def _revision(target: Path) -> str:
        info = target.stat()
        return f"{info.st_mtime_ns}:{info.st_size}"

    def save_text_content(
        self,
        account_id: str,
        project_id: str,
        relative_path: str,
        content: str,
        expected_revision: str | None,
    ) -> dict[str, str]:
        root, target = self._mutable_target(account_id, project_id, relative_path)
        if not target.is_file():
            raise HTTPException(400, "Path is not a file")
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix.lower() not in _TEXT_SUFFIXES and not (
            media_type.startswith("text/")
            or media_type in {"application/json", "application/xml", "application/javascript"}
        ):
            raise HTTPException(415, "This resource is not a supported text file")
        if len(content.encode("utf-8")) > _MAX_INLINE_BYTES:
            raise HTTPException(413, "Text content must not exceed 2 MB when encoded as UTF-8")

        with _RESOURCE_WRITE_LOCK:
            try:
                info = target.stat()
                if info.st_size > _MAX_INLINE_BYTES:
                    raise HTTPException(413, "Text files larger than 2 MB cannot be opened inline")
                revision = f"{info.st_mtime_ns}:{info.st_size}"
                if expected_revision and expected_revision != revision:
                    raise HTTPException(409, "The file changed outside HyperAgent. Reload it before saving.")
                current_bytes = target.read_bytes()
                _, encoding = self._decode_text(current_bytes)
                newline = "\r\n" if b"\r\n" in current_bytes else "\r" if b"\r" in current_bytes else "\n"
                payload = self._encode_text(content, encoding, newline)
                if len(payload) > _MAX_INLINE_BYTES:
                    raise HTTPException(413, "Text files larger than 2 MB cannot be opened inline")
                descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
                temporary_path = Path(temporary_name)
                try:
                    with os.fdopen(descriptor, "wb") as temporary_file:
                        temporary_file.write(payload)
                        temporary_file.flush()
                        os.fsync(temporary_file.fileno())
                    if self._revision(target) != revision:
                        raise HTTPException(409, "The file changed while it was being saved. Reload it before saving.")
                    os.chmod(temporary_path, stat.S_IMODE(info.st_mode))
                    os.replace(temporary_path, target)
                finally:
                    temporary_path.unlink(missing_ok=True)
            except UnicodeDecodeError as exc:
                raise HTTPException(415, "This text resource could not be decoded") from exc
            except UnicodeEncodeError as exc:
                raise HTTPException(415, f"This file is {encoding}-encoded and cannot store some edited characters") from exc
            except OSError as exc:
                raise HTTPException(503, "Unable to save the resource") from exc
        return {"path": target.relative_to(root).as_posix(), "revision": self._revision(target)}

    def create_canvas_resource(self, account_id: str, project_id: str, name: str, content: str) -> dict[str, str]:
        try:
            directory_name, filename = canvas_resource_path(name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if len(content.encode("utf-8")) > _MAX_INLINE_BYTES:
            raise HTTPException(413, "Text content must not exceed 2 MB when encoded as UTF-8")
        root = self._project_root(account_id, project_id)
        with _RESOURCE_WRITE_LOCK:
            try:
                target = ensure_canvas_directory(root, directory_name) / filename
                with target.open("x", encoding="utf-8", newline="") as resource_file:
                    resource_file.write(content)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            except FileExistsError as exc:
                raise HTTPException(409, "A resource with that name already exists") from exc
            except OSError as exc:
                raise HTTPException(400, "Unable to create the resource") from exc
        return {"path": target.relative_to(root).as_posix(), "revision": self._revision(target)}

    def upload_file(
        self,
        account_id: str,
        project_id: str,
        directory: str,
        name: str,
        source: BinaryIO,
    ) -> dict[str, str]:
        root = self._project_root(account_id, project_id)
        if directory:
            _, parent = self._mutable_target(account_id, project_id, directory)
            if not parent.is_dir():
                raise HTTPException(400, "Upload destination is not a directory")
        else:
            parent = root
        with _RESOURCE_WRITE_LOCK:
            destination = write_workspace_upload(parent, name, source)
        return {"path": destination.relative_to(root).as_posix(), "revision": self._revision(destination)}

    def copy_attachment(
        self,
        account_id: str,
        project_id: str,
        attachment_id: str,
        conversation_id: str,
        attachment_service,
        directory: str = "",
    ) -> dict[str, str]:
        """Copy an owned conversation attachment into its project's workspace."""
        root = self._project_root(account_id, project_id)
        if directory:
            _, parent = self._mutable_target(account_id, project_id, directory)
            if not parent.is_dir():
                raise HTTPException(400, "Copy destination is not a directory")
        else:
            parent = root

        try:
            attachment = self._runtime_store.attachment(attachment_id)
        except KeyError as exc:
            raise HTTPException(404, "Attachment not found") from exc
        try:
            conversation = self._runtime_store.conversation_summary(conversation_id)
        except KeyError as exc:
            raise HTTPException(404, "Attachment not found") from exc
        if attachment.conversation_id != conversation_id or conversation.project_id != project_id:
            raise HTTPException(404, "Attachment not found")
        try:
            source = attachment_service.storage.path_for(attachment.storage_key)
            if not source.is_file() or source.stat().st_size != attachment.byte_size:
                raise OSError("Attachment data is unavailable")
            with source.open("rb") as attachment_file, _RESOURCE_WRITE_LOCK:
                destination = write_workspace_upload(parent, attachment.original_name, attachment_file)
        except (ValueError, OSError) as exc:
            raise HTTPException(404, "Attachment data is unavailable") from exc
        return {"path": destination.relative_to(root).as_posix(), "revision": self._revision(destination)}

    def save_message_export(
        self,
        account_id: str,
        project_id: str,
        message_id: str,
        file_kind: str,
        content: bytes,
    ) -> dict[str, str]:
        root = self._project_root(account_id, project_id)
        return write_message_export(root, message_id, file_kind, content)

    def rename(self, account_id: str, project_id: str, relative_path: str, new_name: str) -> dict[str, str]:
        root, target = self._mutable_target(account_id, project_id, relative_path)
        if target == root:
            raise HTTPException(400, "The project root cannot be renamed as a resource")
        destination = target.with_name(new_name)
        if destination == target:
            return {"name": target.name, "path": target.relative_to(root).as_posix(), "kind": "directory" if target.is_dir() else "file"}
        if destination.exists():
            raise HTTPException(409, "A resource with that name already exists")
        try:
            destination.parent.resolve(strict=True).relative_to(root)
            target.rename(destination)
        except (OSError, ValueError) as exc:
            raise HTTPException(503, "Unable to rename the resource") from exc
        return {"name": destination.name, "path": destination.relative_to(root).as_posix(), "kind": "directory" if destination.is_dir() else "file"}

    def delete(self, account_id: str, project_id: str, relative_path: str) -> None:
        root, target = self._mutable_target(account_id, project_id, relative_path)
        if target == root:
            raise HTTPException(400, "The project root cannot be deleted as a resource")
        deletion_claimed = False
        try:
            if target.is_dir():
                self._identity_store.begin_project_deletion(account_id, project_id)
                deletion_claimed = True
                shutil.rmtree(target, onerror=remove_readonly)
            else:
                target.unlink()
        except IdentityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, "Unable to delete the resource") from exc
        finally:
            if deletion_claimed:
                self._identity_store.release_project_deletion(project_id)

    def tree(self, account_id: str, project_id: str, path: str, offset: int) -> dict[str, object]:
        root = self._project_root(account_id, project_id)
        target = self._relative_target(root, path, allow_root=True)
        if not target.is_dir():
            raise HTTPException(400, "Path is not a directory")
        try:
            entries = []
            for entry in target.iterdir():
                try:
                    entry.resolve(strict=True).relative_to(root)
                except (OSError, ValueError):
                    # Broken links and links to content outside the owned project are not listed.
                    continue
                entries.append(entry)
        except OSError as exc:
            raise HTTPException(404, "Project resource not found") from exc
        entries.sort(key=lambda item: (not item.is_dir(), item.name.casefold()))
        page = entries[offset:offset + _TREE_PAGE_SIZE]
        items = [{
            "name": entry.name,
            "path": entry.relative_to(root).as_posix(),
            "kind": "directory" if entry.is_dir() else "file",
        } for entry in page]
        next_offset = offset + len(page)
        return {
            "path": target.relative_to(root).as_posix() if target != root else "",
            "items": items,
            "next_offset": next_offset if next_offset < len(entries) else None,
        }

    def metadata(self, account_id: str, project_id: str, path: str) -> dict[str, str]:
        root = self._project_root(account_id, project_id)
        target = self._relative_target(root, path)
        return {
            "name": target.name,
            "path": target.relative_to(root).as_posix(),
            "kind": "directory" if target.is_dir() else "file",
        }

    def file_path(self, account_id: str, project_id: str, path: str) -> Path:
        root = self._project_root(account_id, project_id)
        target = self._relative_target(root, path)
        if not target.is_file():
            raise HTTPException(400, "Path is not a file")
        return target

    def text_content(self, account_id: str, project_id: str, path: str) -> dict[str, str]:
        root = self._project_root(account_id, project_id)
        target = self._relative_target(root, path)
        if not target.is_file():
            raise HTTPException(400, "Path is not a file")
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix.lower() not in _TEXT_SUFFIXES and not (
            media_type.startswith("text/")
            or media_type in {"application/json", "application/xml", "application/javascript"}
        ):
            raise HTTPException(415, "This resource is not a supported text file")
        try:
            stat = target.stat()
            if stat.st_size > _MAX_INLINE_BYTES:
                raise HTTPException(413, "Text files larger than 2 MB cannot be opened inline")
            data = target.read_bytes()
            if data.startswith((b"\xff\xfe", b"\xfe\xff")):
                content, encoding = data.decode("utf-16"), "utf-16"
            elif b"\x00" in data:
                raise UnicodeDecodeError("utf-8", data, 0, 1, "NUL bytes in text resource")
            else:
                try:
                    content, encoding = data.decode("utf-8-sig"), "utf-8"
                except UnicodeDecodeError:
                    try:
                        content, encoding = data.decode("gbk"), "gbk"
                    except UnicodeDecodeError:
                        content, encoding = data.decode("gb18030"), "gb18030"
        except UnicodeDecodeError as exc:
            raise HTTPException(415, "This text resource could not be decoded") from exc
        except OSError as exc:
            raise HTTPException(404, "Project resource not found") from exc
        return {
            "path": target.relative_to(root).as_posix(),
            "name": target.name,
            "media_type": media_type,
            "content": content,
            "encoding": encoding,
            "revision": f"{stat.st_mtime_ns}:{stat.st_size}",
        }
