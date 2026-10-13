"""Explicit, side-effect-free configuration for the future Web deployment profile.

The Web server must be configured independently from the desktop profile. This
module intentionally does not import ``main`` or start a listener: HTTP serving
must remain gated until authentication and user ownership checks are wired.
"""

from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path


class WebConfigurationError(ValueError):
    """Raised when Web mode could overlap desktop or expose an unsafe path."""


_PROJECT_NAME_RE = re.compile(r"[^\w\-. ]+", re.UNICODE)


def _resolved(path: str, *, name: str) -> Path:
    value = path.strip()
    if not value:
        raise WebConfigurationError(f"{name} must be configured for Web mode")
    return Path(value).expanduser().resolve()


def _overlaps(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def normalize_web_project_name(name: str) -> str:
    """Normalize a user-visible project name without accepting path syntax."""

    if any(ord(char) < 32 for char in name):
        raise WebConfigurationError("Project name must not contain control characters")
    normalized = " ".join(name.strip().split())
    if not normalized:
        raise WebConfigurationError("Project name must not be empty")
    if len(normalized) > 120:
        raise WebConfigurationError("Project name must be at most 120 characters")
    if normalized in {".", ".."} or "/" in normalized or "\\" in normalized:
        raise WebConfigurationError("Project name must not contain a path separator")
    return normalized


def create_web_project_directory(config: "WebModeConfig", name: str) -> tuple[Path, str]:
    """Create a fresh project directory below the configured Web project root.

    The caller receives the normalized display name separately because the on-disk
    directory includes an unguessable suffix and is never accepted from a client.
    """

    display_name = normalize_web_project_name(name)
    config.prepare_directories()
    root = config.project_root.resolve()
    slug = _PROJECT_NAME_RE.sub("-", display_name).strip(".- ") or "project"
    slug = slug[:80].rstrip(".- ") or "project"
    for _ in range(10):
        candidate = (root / f"{slug}-{secrets.token_hex(8)}").resolve()
        if candidate.parent != root or root not in candidate.parents:
            raise WebConfigurationError("Generated project path escaped the configured project root")
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        return candidate, display_name
    raise WebConfigurationError("Unable to allocate a unique project directory")


@dataclass(frozen=True)
class WebModeConfig:
    """Isolated filesystem and listener settings for one Web server instance."""

    data_dir: Path
    project_root: Path
    host: str = "127.0.0.1"
    port: int = 8766
    static_dir: Path | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "WebModeConfig":
        values = os.environ if environ is None else environ
        data_dir = _resolved(values.get("HYDROAGENT_WEB_DATA_DIR", ""), name="HYDROAGENT_WEB_DATA_DIR")
        project_root = _resolved(values.get("HYDROAGENT_WEB_PROJECT_ROOT", ""), name="HYDROAGENT_WEB_PROJECT_ROOT")
        if _overlaps(data_dir, project_root):
            raise WebConfigurationError("Web data directory and project root must be separate, non-overlapping directories")

        host = values.get("HYDROAGENT_WEB_HOST", "127.0.0.1").strip()
        if not host:
            raise WebConfigurationError("HYDROAGENT_WEB_HOST must not be empty")
        try:
            port = int(values.get("HYDROAGENT_WEB_PORT", "8766"))
        except ValueError as exc:
            raise WebConfigurationError("HYDROAGENT_WEB_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise WebConfigurationError("HYDROAGENT_WEB_PORT must be between 1 and 65535")
        static_value = values.get("HYDROAGENT_WEB_STATIC_DIR", "").strip()
        static_dir = _resolved(static_value, name="HYDROAGENT_WEB_STATIC_DIR") if static_value else None
        return cls(data_dir=data_dir, project_root=project_root, host=host, port=port, static_dir=static_dir)

    def prepare_directories(self) -> None:
        """Create configured roots without touching the desktop data directory."""

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.project_root.mkdir(parents=True, exist_ok=True)


def web_mode_enabled(environ: dict[str, str] | None = None) -> bool:
    values = os.environ if environ is None else environ
    return values.get("HYDROAGENT_MODE", "desktop").strip().lower() == "web"
