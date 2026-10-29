"""Account-scoped, read-only project file access for the Web profile."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import HTTPException

from .web_authorization import WebAuthorizationService


_MAX_INLINE_BYTES = 2 * 1024 * 1024
_TREE_PAGE_SIZE = 250
_TEXT_SUFFIXES = {
    ".md", ".mdx", ".txt", ".rst", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".css", ".scss", ".html", ".htm", ".xml", ".csv", ".sql", ".sh",
    ".ps1", ".rs", ".go", ".java", ".c", ".h", ".cpp", ".hpp", ".log", ".env", ".gitignore",
}


class WebProjectResourceAccess:
    """Resolve only owned projects beneath the configured Web project root."""

    def __init__(self, identity_store, runtime_store, web_project_root: Path | None,
                 authorization: WebAuthorizationService | None = None) -> None:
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
