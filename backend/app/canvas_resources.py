"""Project paths for editable canvases and their SVG exports."""

from pathlib import Path, PurePosixPath


def canvas_resource_path(path: str) -> tuple[str, str]:
    directory, _, filename = path.rpartition("/")
    suffix = PurePosixPath(filename).suffix.lower()
    expected_directory = {".excalidraw": "excalidraw", ".svg": "excalidraw/output-svg"}.get(suffix)
    if directory != expected_directory or any(char in filename for char in ("\\", ":", "\x00")):
        raise ValueError("Save .excalidraw files in excalidraw/ and .svg files in excalidraw/output-svg/")
    return directory, filename


def ensure_canvas_directory(root: Path, directory_name: str) -> Path:
    """Create a validated canvas directory beneath the resolved project root."""
    directory = root
    for component in directory_name.split("/"):
        directory = directory / component
        if directory.is_symlink():
            raise ValueError("Canvas directory must not be a symbolic link")
        directory.mkdir(exist_ok=True)
        if directory.resolve(strict=True) != directory:
            raise ValueError("Canvas directory must remain inside the project")
    return directory
