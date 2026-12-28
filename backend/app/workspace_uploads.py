import os
import tempfile
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException

MAX_WORKSPACE_UPLOAD_BYTES = 500 * 1024 * 1024


def write_workspace_upload(parent: Path, name: str, source: BinaryIO) -> Path:
    if (
        not name
        or name in {".", ".."}
        or Path(name).name != name
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or len(name) > 255
    ):
        raise HTTPException(400, "File name must be a single safe path segment")

    destination = parent / name
    temporary_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".workspace-upload.",
            suffix=".tmp",
            dir=parent,
        )
        temporary_path = Path(temporary_name)
        total = 0
        with os.fdopen(descriptor, "wb") as output:
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_WORKSPACE_UPLOAD_BYTES:
                    raise HTTPException(413, "Workspace files must be 500 MiB or smaller")
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary_path, destination)
    except FileExistsError as exc:
        raise HTTPException(409, "A file with that name already exists") from exc
    except OSError as exc:
        raise HTTPException(503, "Unable to upload the file") from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return destination
