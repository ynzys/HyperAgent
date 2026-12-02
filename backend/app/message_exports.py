"""Safe project-local storage for generated assistant message exports."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from fastapi import HTTPException
from starlette.requests import Request


MESSAGE_EXPORT_DIRECTORY = "hydrogen-expert"
MAX_MESSAGE_EXPORT_BYTES = 20 * 1024 * 1024
_MESSAGE_ID_PATTERN = re.compile(r"[^A-Za-z0-9_-]+")


async def read_message_export_body(request: Request, file_kind: str) -> bytes:
    expected_media_type = {"png": "image/png", "md": "text/markdown"}.get(file_kind)
    actual_media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if expected_media_type is None or actual_media_type != expected_media_type:
        raise HTTPException(415, "Unsupported message export format")
    try:
        content_length = int(request.headers.get("content-length", "0"))
    except ValueError as exc:
        raise HTTPException(400, "Invalid message export size") from exc
    if content_length > MAX_MESSAGE_EXPORT_BYTES:
        raise HTTPException(413, "Message exports must not exceed 20 MB")

    chunks: list[bytes] = []
    total_size = 0
    async for chunk in request.stream():
        total_size += len(chunk)
        if total_size > MAX_MESSAGE_EXPORT_BYTES:
            raise HTTPException(413, "Message exports must not exceed 20 MB")
        chunks.append(chunk)
    return b"".join(chunks)


def write_message_export(project_root: Path, message_id: str, file_kind: str, content: bytes) -> dict[str, str]:
    extensions = {"png": ".png", "md": ".md"}
    extension = extensions.get(file_kind)
    if extension is None:
        raise HTTPException(415, "Unsupported message export format")
    if not content or len(content) > MAX_MESSAGE_EXPORT_BYTES:
        raise HTTPException(413, "Message exports must be between 1 byte and 20 MB")
    if file_kind == "png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(415, "The exported image is not a PNG file")
    if file_kind == "md":
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(415, "Markdown exports must use UTF-8 encoding") from exc

    safe_message_id = _MESSAGE_ID_PATTERN.sub("_", message_id).strip("_-_")[:96]
    if not safe_message_id:
        raise HTTPException(400, "Invalid message identifier")

    try:
        root = project_root.resolve(strict=True)
        if not root.is_dir():
            raise HTTPException(404, "Project not found")
        export_dir = root / MESSAGE_EXPORT_DIRECTORY
        if export_dir.is_symlink():
            raise HTTPException(404, "Project export directory is not a regular directory")
        export_dir.mkdir(exist_ok=True)
        export_dir = export_dir.resolve(strict=True)
        if export_dir.parent != root or not export_dir.is_dir():
            raise HTTPException(404, "Project export directory is outside the project")

        file_name = f"hyperagent-message-{safe_message_id}{extension}"
        destination = export_dir / file_name
        if destination.is_symlink():
            raise HTTPException(404, "Message export destination is not a regular file")
        descriptor, temporary_name = tempfile.mkstemp(prefix=".message-export-", suffix=".tmp", dir=export_dir)
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as temporary_file:
                temporary_file.write(content)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, destination)
        finally:
            temporary_path.unlink(missing_ok=True)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(503, "Unable to save the message export") from exc

    return {
        "path": destination.relative_to(root).as_posix(),
        "name": destination.name,
    }
