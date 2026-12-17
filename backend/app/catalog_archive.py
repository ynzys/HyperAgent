"""Shared installation flow for catalog ZIP archives."""

from __future__ import annotations

import io
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
from typing import TYPE_CHECKING, Literal
import zipfile

if TYPE_CHECKING:
    from .agents import AgentManager
    from .models import Project
    from .skills import SkillManager
    from .tool_packages import ToolManager


MAX_CATALOG_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_CATALOG_ARCHIVE_FILES = 1_000
_WINDOWS_RESERVED_PATH_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{index}" for index in range(1, 10)), *(f"LPT{index}" for index in range(1, 10))}


def extract_catalog_archive(data: bytes, root: Path, manifest_name: str) -> Path:
    if len(data) > MAX_CATALOG_ARCHIVE_BYTES:
        raise ValueError("Archive exceeds the 20 MiB upload limit")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("Upload must be a valid ZIP archive") from exc
    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_CATALOG_ARCHIVE_FILES:
            raise ValueError("Archive contains too many files")
        total_size = 0
        seen_paths: set[tuple[str, ...]] = set()
        file_paths: set[tuple[str, ...]] = set()
        manifest_paths: list[PurePosixPath] = []
        safe_entries: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        root_resolved = root.resolve()
        for entry in entries:
            raw_name = entry.filename
            if not raw_name or "\\" in raw_name:
                raise ValueError("Archive contains an invalid path")
            relative = PurePosixPath(raw_name)
            if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts) or (relative.parts and ":" in relative.parts[0]):
                raise ValueError("Archive contains an unsafe path")
            if any(
                ":" in part
                or part.endswith((".", " "))
                or part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_PATH_NAMES
                for part in relative.parts
            ):
                raise ValueError("Archive contains a path that is not portable to Windows")
            normalized_parts = tuple(part.casefold() for part in relative.parts)
            if normalized_parts in seen_paths:
                raise ValueError("Archive contains duplicate paths")
            seen_paths.add(normalized_parts)
            mode = entry.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or (file_type and file_type not in {stat.S_IFREG, stat.S_IFDIR}):
                raise ValueError("Archive cannot contain links or special files")
            if entry.is_dir():
                if entry.file_size:
                    raise ValueError("Archive directory entries cannot contain data")
            else:
                total_size += entry.file_size
                if total_size > MAX_CATALOG_ARCHIVE_BYTES:
                    raise ValueError("Archive expands beyond the 20 MiB limit")
                file_paths.add(normalized_parts)
            if not entry.is_dir() and relative.name == manifest_name:
                manifest_paths.append(relative)
            destination = root.joinpath(*relative.parts)
            resolved = destination.resolve()
            if resolved != root_resolved and root_resolved not in resolved.parents:
                raise ValueError("Archive contains an unsafe path")
            safe_entries.append((entry, relative))

        for file_path in file_paths:
            if any(file_path[:depth] in file_paths for depth in range(1, len(file_path))):
                raise ValueError("Archive contains a file-directory path conflict")
        if len(manifest_paths) != 1:
            raise ValueError(f"Archive must contain exactly one {manifest_name}")

        for entry, relative in safe_entries:
            if entry.is_dir():
                continue
            destination = root.joinpath(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(entry) as source, destination.open("xb") as target:
                    remaining = entry.file_size
                    while remaining:
                        chunk = source.read(min(64 * 1024, remaining))
                        if not chunk:
                            raise ValueError("Archive entry ended unexpectedly")
                        target.write(chunk)
                        remaining -= len(chunk)
                    if source.read(1):
                        raise ValueError("Archive entry exceeds its declared size")
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
                raise ValueError("Archive contains an unreadable or encrypted entry") from exc
        return root.joinpath(*manifest_paths[0].parts[:-1])


def install_catalog_archive(
    manager: SkillManager | AgentManager | ToolManager,
    scope: Literal["global", "project"],
    data: bytes,
    manifest_name: str,
    project: Project | None,
    replace: bool,
    *,
    require_existing: bool = False,
    expected_resource_id: str | None = None,
    allowed_mcp_install_scopes: set[Literal["global", "project"]] | None = None,
):
    with tempfile.TemporaryDirectory(prefix="hyperagent-catalog-upload-") as temporary:
        staging = Path(temporary)
        source = extract_catalog_archive(data, staging / "extracted", manifest_name)
        descriptor = manager._parse_directory(source, scope, require_directory_name_match=False)
        resource_id = getattr(descriptor, "id", getattr(descriptor, "name", None))
        if expected_resource_id is not None and resource_id != expected_resource_id:
            raise ValueError("Package manifest ID must match the installed resource ID")
        resource_name = getattr(descriptor, "name", getattr(descriptor, "id", None))
        if not isinstance(resource_name, str):
            raise ValueError("Package manager returned a descriptor without a resource ID")
        normalized_source = staging / "normalized" / resource_name
        normalized_source.parent.mkdir()
        shutil.copytree(source, normalized_source)
        install_options = {"require_existing": True} if require_existing else {}
        if allowed_mcp_install_scopes is not None:
            install_options["allowed_mcp_install_scopes"] = allowed_mcp_install_scopes
        return manager.install_local(scope, str(normalized_source), project=project, replace=replace, **install_options)
