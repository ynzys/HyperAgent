from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import PermissionDecision, PermissionPolicy


WORKSPACE_READ_TOOL_ID = "workspace.read"
_MAX_DIRECTORY_ENTRIES = 200
_MAX_TEXT_BYTES = 256 * 1024
_MAX_SEARCH_RESULTS = 100
_MAX_SEARCH_FILE_BYTES = 512 * 1024


class ToolResolutionError(ValueError):
    """A requested product-level tool cannot be attached to the Run."""


@dataclass(frozen=True)
class ToolResolution:
    requested_ids: tuple[str, ...]
    resolved_ids: tuple[str, ...]
    approval_required_ids: tuple[str, ...]

    @property
    def requires_approval(self) -> bool:
        return bool(self.approval_required_ids)


class ToolRegistry:
    """The server-owned catalog of attachable tools for the current product slice."""

    def resolve(self, tool_ids: Iterable[str] | None, policy: PermissionPolicy) -> ToolResolution:
        requested = self._normalize(tool_ids)
        unknown = set(requested) - {WORKSPACE_READ_TOOL_ID}
        if unknown:
            raise ToolResolutionError(f"Unknown tool requested: {', '.join(sorted(unknown))}")

        resolved: list[str] = []
        approval_required: list[str] = []
        if WORKSPACE_READ_TOOL_ID in requested:
            if policy.workspace_read is PermissionDecision.DENY:
                raise ToolResolutionError("This project's permission policy denies workspace read access")
            if policy.workspace_read is PermissionDecision.APPROVAL:
                approval_required.append(WORKSPACE_READ_TOOL_ID)
            else:
                resolved.append(WORKSPACE_READ_TOOL_ID)

        return ToolResolution(tuple(requested), tuple(resolved), tuple(approval_required))

    @staticmethod
    def resolved_ids_from_snapshot(snapshot: dict[str, Any]) -> tuple[str, ...]:
        raw = snapshot.get("resolved_tools")
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            return ()
        return tuple(item for item in raw if item == WORKSPACE_READ_TOOL_ID)

    @staticmethod
    def _normalize(tool_ids: Iterable[str] | None) -> tuple[str, ...]:
        if tool_ids is None:
            return ()
        normalized: list[str] = []
        for tool_id in tool_ids:
            if not isinstance(tool_id, str) or not tool_id:
                raise ToolResolutionError("Tool IDs must be non-empty strings")
            if tool_id not in normalized:
                normalized.append(tool_id)
        return tuple(normalized)


class WorkspaceReadTools:
    """Read-only project tools with a real-path boundary at the project root."""

    def __init__(self, project_root: Path, emit: Callable[[str, dict[str, Any]], None]) -> None:
        self._root = project_root.resolve()
        self._emit = emit

    def as_langchain_tools(self) -> list[Any]:
        # Keep the optional LangChain import inside the execution path. Normal
        # BaseChat startup and static API use do not need tool dependencies.
        from langchain_core.tools import tool

        @tool("workspace_list")
        def workspace_list(path: str = "") -> str:
            """List files and directories below the current project. Paths are project-relative."""
            return self._invoke("workspace_list", path, self.list_directory)

        @tool("workspace_read_file")
        def workspace_read_file(path: str) -> str:
            """Read one UTF-8 text file below the current project. Paths are project-relative."""
            return self._invoke("workspace_read_file", path, self.read_file)

        @tool("workspace_search")
        def workspace_search(query: str, path: str = "") -> str:
            """Find literal text in UTF-8 files below the current project. Paths are project-relative."""
            return self._invoke("workspace_search", path, lambda requested_path: self.search(query, requested_path), query=query)

        return [workspace_list, workspace_read_file, workspace_search]

    def list_directory(self, path: str = "") -> dict[str, Any]:
        target, relative = self._resolve(path)
        if not target.exists():
            raise ValueError(f"Path does not exist: {relative or '.'}")
        if not target.is_dir():
            raise ValueError(f"Path is not a directory: {relative or '.'}")

        entries = sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower(), item.name))
        return {
            "path": relative,
            "entries": [
                {
                    "name": entry.name,
                    "path": self._relative(entry),
                    "kind": "directory" if entry.is_dir() else "file",
                }
                for entry in entries[:_MAX_DIRECTORY_ENTRIES]
            ],
            "truncated": len(entries) > _MAX_DIRECTORY_ENTRIES,
        }

    def read_file(self, path: str) -> dict[str, Any]:
        target, relative = self._resolve(path)
        if not target.exists() or not target.is_file():
            raise ValueError(f"File does not exist: {relative or '.'}")
        data = target.read_bytes()
        if len(data) > _MAX_TEXT_BYTES:
            raise ValueError(f"File is too large to read ({len(data)} bytes; limit is {_MAX_TEXT_BYTES})")
        if b"\0" in data:
            raise ValueError("Binary files cannot be read by workspace.read")
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Only UTF-8 text files can be read by workspace.read") from exc
        return {"path": relative, "content": content, "bytes": len(data)}

    def search(self, query: str, path: str = "") -> dict[str, Any]:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("Search query cannot be empty")
        target, relative = self._resolve(path)
        if not target.exists():
            raise ValueError(f"Path does not exist: {relative or '.'}")
        candidates = [target] if target.is_file() else target.rglob("*")
        matches: list[dict[str, Any]] = []
        for candidate in candidates:
            if not candidate.is_file() or candidate.is_symlink():
                continue
            try:
                if candidate.stat().st_size > _MAX_SEARCH_FILE_BYTES:
                    continue
                data = candidate.read_bytes()
                if b"\0" in data:
                    continue
                content = data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for line_number, line in enumerate(content.splitlines(), start=1):
                if normalized_query.casefold() in line.casefold():
                    matches.append({"path": self._relative(candidate), "line": line_number, "text": line[:500]})
                    if len(matches) >= _MAX_SEARCH_RESULTS:
                        return {"path": relative, "query": normalized_query, "matches": matches, "truncated": True}
        return {"path": relative, "query": normalized_query, "matches": matches, "truncated": False}

    def _invoke(self, tool_name: str, path: str, action: Callable[[str], dict[str, Any]], **extra: Any) -> str:
        display_path = path or "."
        payload = {"tool_id": WORKSPACE_READ_TOOL_ID, "tool_name": tool_name, "path": display_path, **extra}
        self._emit("tool.started", payload)
        try:
            result = action(path)
        except Exception as exc:
            self._emit("tool.failed", {**payload, "message": str(exc)})
            raise
        self._emit("tool.completed", {**payload, "result": self._result_summary(result)})
        return json.dumps(result, ensure_ascii=False)

    def _resolve(self, path: str) -> tuple[Path, str]:
        if not isinstance(path, str):
            raise ValueError("Workspace path must be a string")
        candidate = Path(path)
        if candidate.is_absolute():
            raise ValueError("Workspace paths must be relative to the current project")
        resolved = (self._root / candidate).resolve()
        try:
            relative = resolved.relative_to(self._root).as_posix()
        except ValueError as exc:
            raise ValueError("Workspace path escapes the current project") from exc
        if relative == ".":
            relative = ""
        return resolved, relative

    def _relative(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self._root).as_posix()
        except ValueError as exc:
            raise ValueError("Workspace path escapes the current project") from exc

    @staticmethod
    def _result_summary(result: dict[str, Any]) -> dict[str, Any]:
        if "entries" in result:
            return {"entry_count": len(result["entries"]), "truncated": result["truncated"]}
        if "matches" in result:
            return {"match_count": len(result["matches"]), "truncated": result["truncated"]}
        return {"bytes": result.get("bytes", 0)}


def runtime_tools_for_ids(
    tool_ids: Iterable[str],
    project_root: Path,
    emit: Callable[[str, dict[str, Any]], None],
) -> list[Any]:
    """Build only the model tools captured by one server-authorized Run."""

    selected = set(tool_ids)
    if selected - {WORKSPACE_READ_TOOL_ID}:
        raise ToolResolutionError("Run contains an unknown tool snapshot")
    if WORKSPACE_READ_TOOL_ID not in selected:
        return []
    return WorkspaceReadTools(project_root, emit).as_langchain_tools()
