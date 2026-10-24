"""Canonical product identity shared by the HydroAgent Runtime."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping


def _config_path() -> Path:
    bundled_root = getattr(sys, "_MEIPASS", None)
    if bundled_root:
        candidate = Path(bundled_root) / "product.config.json"
        if candidate.is_file():
            return candidate
    return Path(__file__).resolve().parents[2] / "product.config.json"


def _load() -> dict[str, Any]:
    with _config_path().open(encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise RuntimeError("product.config.json must contain an object")
    return value


PRODUCT = _load()
PRODUCT_NAME = str(PRODUCT["productName"])
DISPLAY_NAME = str(PRODUCT.get("displayName") or PRODUCT["productName"])
PRODUCT_SLUG = str(PRODUCT["slug"])
TECHNICAL_PREFIX = str(PRODUCT["technicalPrefix"])
APP_IDENTIFIER = str(PRODUCT["appIdentifier"])
LOGGER_NAME = str(PRODUCT["loggerName"])
DATA_DIR_NAME = str(PRODUCT["paths"]["dataDirName"])
PROJECT_DIR_NAME = str(PRODUCT["paths"]["projectDirName"])
PROVENANCE_FILE = str(PRODUCT["paths"]["provenanceFile"])
SIDECAR_NAME = str(PRODUCT["runtime"]["sidecarName"])
RUNTIME_WRITE_TOKEN_HEADER = str(PRODUCT["runtime"]["writeTokenHeader"])
ATTACHMENT_MARKER_PREFIX = str(PRODUCT["runtime"]["attachmentMarkerPrefix"])
TEMP_ATTACHMENT_PREFIX = str(PRODUCT["runtime"]["tempAttachmentPrefix"])
USER_AGENT = str(PRODUCT["web"]["userAgent"])
DEFAULT_UPDATE_URL = str(PRODUCT["update"]["defaultUrl"])
OSS_PREFIX = str(PRODUCT["update"]["ossPrefix"])
PORTS = PRODUCT["ports"]
LEGACY_PRODUCT_NAME = str(PRODUCT["migration"]["legacyProductName"])
LEGACY_TECHNICAL_PREFIX = str(PRODUCT["migration"]["legacyTechnicalPrefix"])
LEGACY_DATA_DIR_NAME = str(PRODUCT["migration"]["legacyDataDirName"])
LEGACY_PROJECT_DIR_NAME = str(PRODUCT["migration"]["legacyProjectDirName"])
LEGACY_PROVENANCE_FILE = str(PRODUCT["migration"]["legacyProvenanceFile"])
LEGACY_ATTACHMENT_MARKER_PREFIX = str(PRODUCT["migration"]["legacyAttachmentMarkerPrefix"])


def env_name(suffix: str) -> str:
    return f"{TECHNICAL_PREFIX}_{suffix}"


def env(suffix: str, default: str | None = None) -> str | None:
    value = os.environ.get(env_name(suffix))
    if value is None:
        value = os.environ.get(f"{LEGACY_TECHNICAL_PREFIX}_{suffix}")
    if value is None:
        return default
    return value


def rename_legacy_env_name(name: str) -> str:
    prefix = f"{LEGACY_TECHNICAL_PREFIX}_"
    if name.startswith(prefix) and not name.startswith(f"{TECHNICAL_PREFIX}_"):
        return TECHNICAL_PREFIX + name[len(LEGACY_TECHNICAL_PREFIX):]
    return name


def lookup_env_value(name: str, context: Mapping[str, str] | None = None) -> str | None:
    source = os.environ if context is None else context
    value = source.get(name)
    if value:
        return value
    renamed = rename_legacy_env_name(name)
    if renamed != name:
        value = source.get(renamed)
        if value:
            return value
    return source.get(name)


def adopt_legacy_process_env() -> None:
    prefix = f"{LEGACY_TECHNICAL_PREFIX}_"
    current_prefix = f"{TECHNICAL_PREFIX}_"
    updates: dict[str, str] = {}
    for name, value in os.environ.items():
        if name.startswith(prefix) and not name.startswith(current_prefix):
            renamed = TECHNICAL_PREFIX + name[len(LEGACY_TECHNICAL_PREFIX):]
            if renamed not in os.environ:
                updates[renamed] = value
    os.environ.update(updates)


def _same_path(left: Path, right: Path) -> bool:
    try:
        return left.resolve() == right.resolve()
    except OSError:
        return os.path.normcase(str(left)) == os.path.normcase(str(right))


def _has_state(path: Path) -> bool:
    return (path / "foundation.sqlite3").is_file() or (path / ".env").is_file()


def _is_stub_state_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    try:
        names = {entry.name for entry in path.iterdir()}
    except OSError:
        return False
    if names - {"logs"}:
        return False
    return not _has_state(path)


def _adopt_path(legacy: Path, current: Path) -> Path:
    if current.exists() and not (_is_stub_state_dir(current) and _has_state(legacy)):
        return current
    if not legacy.exists():
        return current
    try:
        if current.exists() and _is_stub_state_dir(current):
            shutil.rmtree(current)
        current.parent.mkdir(parents=True, exist_ok=True)
        legacy.rename(current)
        return current
    except OSError:
        return current if current.exists() else legacy


def resolve_state_root() -> Path:
    explicit = env("DATA_DIR")
    default_current = Path.home() / DATA_DIR_NAME
    default_legacy = Path.home() / LEGACY_DATA_DIR_NAME
    if explicit:
        path = Path(explicit)
        if _same_path(path, default_current) or _same_path(path, default_legacy):
            return _adopt_path(default_legacy, default_current)
        return path
    return _adopt_path(default_legacy, default_current)


def resolve_log_root(state_root: Path) -> Path:
    explicit = env("LOG_DIR")
    if explicit:
        return Path(explicit)
    return state_root / "logs"


def project_state_dir(project_path: str | Path) -> Path:
    root = Path(project_path)
    return _adopt_path(root / LEGACY_PROJECT_DIR_NAME, root / PROJECT_DIR_NAME)


def provenance_path(root: Path, *, for_write: bool = False) -> Path:
    current = root / PROVENANCE_FILE
    legacy = root / LEGACY_PROVENANCE_FILE
    if for_write:
        if current.exists() or not legacy.exists():
            return current
        try:
            legacy.rename(current)
            return current
        except OSError:
            return legacy
    if current.is_file():
        return current
    if legacy.is_file():
        return legacy
    return current
