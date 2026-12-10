from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
import zipfile
import atexit
from contextlib import nullcontext
from pathlib import Path
from threading import RLock
from xml.etree import ElementTree

from ..catalog_archive import MAX_CATALOG_ARCHIVE_BYTES, MAX_CATALOG_ARCHIVE_FILES


MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_VIDEO_FILE_BYTES = 500 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
MAX_MESSAGE_ATTACHMENT_BYTES = 500 * 1024 * 1024
MAX_CONVERSATION_ATTACHMENT_BYTES = 2 * 1024 * 1024 * 1024
MAX_GLOBAL_ATTACHMENT_BYTES = 10 * 1024 * 1024 * 1024
SCAN_TIMEOUT_SECONDS = 180
CLAMAV_UPDATE_TIMEOUT_SECONDS = 300
CLAMAV_UPDATE_INTERVAL_SECONDS = 24 * 60 * 60
CLAMAV_DIR_ENV = "HYPERAGENT_CLAMAV_DIR"
CLAMAV_DB_DIR_ENV = "HYPERAGENT_CLAMAV_DB_DIR"
CLAMAV_CONFIG_ENV = "HYPERAGENT_CLAMAV_CONFIG"
CLAMAV_SOCKET_ENV = "HYPERAGENT_CLAMAV_SOCKET"
logger = logging.getLogger(__name__)
_clamav_database_lock = RLock()
_clamd_process: subprocess.Popen[bytes] | None = None

SUPPORTED_FILE_TYPES: dict[str, tuple[str, str]] = {
    ".txt": ("text/plain", "Text"),
    ".md": ("text/markdown", "Markdown"),
    ".csv": ("text/csv", "CSV"),
    ".json": ("application/json", "JSON"),
    ".html": ("text/html", "HTML"),
    ".htm": ("text/html", "HTML"),
    ".pdf": ("application/pdf", "PDF"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "Word"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "Excel"),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "PowerPoint"),
    ".zip": ("application/zip", "ZIP archive"),
}
VIDEO_EXTENSIONS = {".avi", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm"}
_OFFICE_MAIN_PARTS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}
_OFFICE_CONTENT_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
}


class InvalidFile(ValueError):
    """File is unsupported, malformed, or unsafe to accept."""


def validate_file(path: Path, original_name: str) -> tuple[str, int]:
    suffix = Path(original_name.replace("\\", "/")).suffix.lower()
    media_type = SUPPORTED_FILE_TYPES.get(suffix, (None, ""))[0]
    if media_type is None:
        raise InvalidFile("Supported files: TXT, Markdown, CSV, JSON, HTML, PDF, DOCX, XLSX, PPTX, ZIP")
    size = path.stat().st_size
    if size <= 0:
        raise InvalidFile("Select a non-empty file")
    maximum_size = MAX_CATALOG_ARCHIVE_BYTES if suffix == ".zip" else MAX_FILE_BYTES
    if size > maximum_size:
        raise InvalidFile("ZIP archives must be 20 MiB or smaller" if suffix == ".zip" else "Files must be 100 MiB or smaller")
    if suffix in _OFFICE_MAIN_PARTS:
        _validate_office_package(path, suffix)
    elif suffix == ".zip":
        _validate_zip_archive(path)
    elif suffix == ".pdf":
        with path.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                raise InvalidFile("The file content does not match a PDF")
            handle.seek(max(0, size - 1024))
            if b"%%EOF" not in handle.read():
                raise InvalidFile("The PDF trailer is missing")
    else:
        _validate_text(path)
    return media_type, size


def max_file_bytes_for_name(original_name: str) -> int:
    suffix = Path(original_name.replace("\\", "/")).suffix.casefold()
    if suffix == ".zip":
        return MAX_CATALOG_ARCHIVE_BYTES
    return MAX_VIDEO_FILE_BYTES if suffix in VIDEO_EXTENSIONS else MAX_FILE_BYTES


def _validate_zip_archive(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_CATALOG_ARCHIVE_FILES:
                raise InvalidFile("ZIP archive contains too many entries")
            total_size = 0
            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise InvalidFile("Encrypted ZIP archives are not supported")
                total_size += entry.file_size
                if total_size > MAX_CATALOG_ARCHIVE_BYTES:
                    raise InvalidFile("Expanded ZIP archive exceeds 20 MiB")
    except (OSError, zipfile.BadZipFile) as exc:
        raise InvalidFile("The file is not a readable ZIP archive") from exc


def _validate_text(path: Path) -> None:
    try:
        with path.open("r", encoding="utf-8-sig", errors="strict") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), ""):
                if "\x00" in chunk:
                    raise InvalidFile("Text attachments must be UTF-8 text")
    except UnicodeDecodeError as exc:
        raise InvalidFile("Text attachments must be valid UTF-8") from exc


def _validate_office_package(path: Path, suffix: str) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise InvalidFile("Office document contains too many archive entries")
            total_size = 0
            names: set[str] = set()
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                parts = name.split("/")
                if name.startswith("/") or ".." in parts or entry.flag_bits & 0x1:
                    raise InvalidFile("Office document contains an unsafe archive entry")
                if name in names:
                    raise InvalidFile("Office document contains duplicate archive entries")
                names.add(name)
                total_size += entry.file_size
                if total_size > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise InvalidFile("Expanded Office document exceeds 500 MiB")
                if entry.file_size > 1024 * 1024 and entry.compress_size == 0:
                    raise InvalidFile("Office document has an invalid compression ratio")
                if entry.compress_size and entry.file_size / entry.compress_size > 200:
                    raise InvalidFile("Office document has an unsafe compression ratio")
            if "[Content_Types].xml" not in names or _OFFICE_MAIN_PARTS[suffix] not in names:
                raise InvalidFile("The file is not a valid supported Office document")
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise InvalidFile("Macro-enabled Office documents are not supported")
            content_types_info = archive.getinfo("[Content_Types].xml")
            if content_types_info.file_size > 1024 * 1024:
                raise InvalidFile("Office document metadata is unexpectedly large")
            content_types = ElementTree.fromstring(archive.read(content_types_info))
            main_type = _OFFICE_CONTENT_TYPES[suffix]
            if not any(element.attrib.get("PartName", "").lstrip("/") == _OFFICE_MAIN_PARTS[suffix]
                       and element.attrib.get("ContentType") == main_type for element in content_types):
                raise InvalidFile("The Office document type does not match its extension")
    except (OSError, zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise InvalidFile("The file is not a readable Office document") from exc


def _clamav_resource_root() -> Path | None:
    configured = os.environ.get(CLAMAV_DIR_ENV, "").strip()
    if not configured:
        return None
    root = Path(configured)
    return root if root.is_dir() else None


def _clamav_executable(name: str) -> Path | None:
    resource_root = _clamav_resource_root()
    candidates: list[Path] = []
    if resource_root is not None:
        candidates.extend((resource_root / "bin" / name, resource_root / name))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if resource_root is not None:
        return None
    resolved = shutil.which(name)
    return Path(resolved) if resolved else None


def _clamav_config_file() -> Path | None:
    configured = os.environ.get(CLAMAV_CONFIG_ENV, "").strip()
    if not configured:
        return None
    config = Path(configured)
    return config if config.is_file() else None


def _clamav_socket() -> Path | None:
    configured = os.environ.get(CLAMAV_SOCKET_ENV, "").strip()
    if not configured:
        return None
    socket = Path(configured)
    return socket if socket.exists() else None


def _ensure_clamd() -> None:
    """Start the packaged daemon once, leaving explicit development startup intact."""
    global _clamd_process
    if os.name == "nt" or _clamav_socket() is not None:
        return
    resource_root = _clamav_resource_root()
    database_dir = _clamav_database_dir(initialize=True)
    if resource_root is None or database_dir is None:
        return
    clamd = _clamav_executable("clamd")
    clamdscan = _clamav_executable("clamdscan")
    if clamd is None or clamdscan is None:
        return
    config_root = database_dir.parent / "clamav"
    config_root.mkdir(parents=True, exist_ok=True)
    config = config_root / "clamd.conf"
    socket = config_root / "clamd.sock"
    config.write_text(
        f"DatabaseDirectory {database_dir}\n"
        f"LocalSocket {socket}\n"
        f"PidFile {config_root / 'clamd.pid'}\n"
        f"LogFile {config_root / 'clamd.log'}\n"
        "Foreground yes\n",
        encoding="utf-8",
    )
    os.environ[CLAMAV_CONFIG_ENV] = str(config)
    os.environ[CLAMAV_SOCKET_ENV] = str(socket)
    if _clamd_process is None or _clamd_process.poll() is not None:
        try:
            _clamd_process = subprocess.Popen(
                [str(clamd), f"--config-file={config}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            _clamd_process = None
            return
    for _ in range(60):
        if socket.exists():
            return
        if _clamd_process.poll() is not None:
            return
        time.sleep(0.1)


def _stop_clamd() -> None:
    if _clamd_process is not None and _clamd_process.poll() is None:
        _clamd_process.terminate()


atexit.register(_stop_clamd)


def _clamav_database_files(root: Path) -> list[Path]:
    return sorted(
        path for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in {".cvd", ".cld", ".db", ".inc"}
    ) if root.is_dir() else []


def _clamav_database_dir(*, initialize: bool) -> Path | None:
    resource_root = _clamav_resource_root()
    configured = os.environ.get(CLAMAV_DB_DIR_ENV, "").strip()
    database_dir = Path(configured) if configured else None
    bundled_dir = None
    if resource_root is not None:
        for candidate in (resource_root / "db", resource_root / "share" / "clamav"):
            if _clamav_database_files(candidate):
                bundled_dir = candidate
                break
    if database_dir is None:
        return bundled_dir
    if bundled_dir is not None and initialize:
        with _clamav_database_lock:
            database_dir.mkdir(parents=True, exist_ok=True)
            if not _clamav_database_files(database_dir):
                for source in _clamav_database_files(bundled_dir):
                    temporary = database_dir / f".{source.name}.incoming"
                    shutil.copy2(source, temporary)
                    temporary.replace(database_dir / source.name)
    return database_dir if _clamav_database_files(database_dir) else bundled_dir


def update_clamav_database() -> bool:
    """Copy bundled signatures and refresh them in the background when due."""

    with _clamav_database_lock:
        freshclam = _clamav_executable("freshclam")
        resource_root = _clamav_resource_root()
        configured_db = os.environ.get(CLAMAV_DB_DIR_ENV, "").strip()
        if freshclam is None or resource_root is None or not configured_db:
            return False
        database_dir = Path(configured_db)
        database_dir.mkdir(parents=True, exist_ok=True)
        _clamav_database_dir(initialize=True)
        marker = database_dir / ".last-update"
        if marker.is_file() and time.time() - marker.stat().st_mtime < CLAMAV_UPDATE_INTERVAL_SECONDS:
            return True
        config = database_dir / "freshclam.conf"
        certs_file = resource_root / "etc" / "certs" / "clamav.crt"
        if not config.exists():
            config_lines = [
                f"DatabaseDirectory {database_dir}",
                "DatabaseMirror database.clamav.net",
                "Checks 24",
                "Foreground yes",
            ]
            if certs_file.is_file():
                config_lines.insert(1, f"CVDCertsDirectory {resource_root / 'etc' / 'certs'}")
            config.write_text(
                "\n".join(config_lines) + "\n",
                encoding="utf-8",
            )
        try:
            command = [str(freshclam), f"--config-file={config}", f"--datadir={database_dir}"]
            environment = os.environ.copy()
            if certs_file.is_file():
                command.append(f"--cvdcertsdir={resource_root / 'etc' / 'certs'}")
                environment["CVD_CERTS_DIR"] = str(resource_root / "etc" / "certs")
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=CLAMAV_UPDATE_TIMEOUT_SECONDS,
                check=False,
                env=environment,
            )
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("ClamAV signature update failed", exc_info=True)
            return False
        if result.returncode != 0:
            logger.warning("ClamAV signature update returned %s: %s", result.returncode, result.stderr[-500:])
            return False
        marker.touch()
        return True


def scan_file(path: Path) -> None:
    """Scan an attachment and fail closed when ClamAV or its database is unavailable."""
    commands: list[list[str]] = []
    if os.name == "nt":
        defender = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
        if defender.is_file():
            commands.append([str(defender), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"])
    else:
        resource_root = _clamav_resource_root()
        if resource_root is not None and (resource_root / "etc" / "certs" / "clamav.crt").is_file():
            os.environ["CVD_CERTS_DIR"] = str(resource_root / "etc" / "certs")
        _ensure_clamd()
        clamdscan = _clamav_executable("clamdscan")
        config_file = _clamav_config_file()
        socket = _clamav_socket()
        if clamdscan and config_file and socket:
            commands.append([
                str(clamdscan),
                "--no-summary",
                "--fdpass",
                f"--config-file={config_file}",
                str(path),
            ])
        else:
            clamscan = _clamav_executable("clamscan")
        if not commands and clamscan:
            database_dir = _clamav_database_dir(initialize=True)
            if _clamav_resource_root() is not None and database_dir is None:
                raise InvalidFile("ClamAV virus database is unavailable; the file was not added")
            command = [str(clamscan), "--no-summary"]
            if database_dir is not None:
                command.extend([f"--database={database_dir}"])
            commands.append([*command, str(path)])
    if not commands:
        raise InvalidFile("No supported malware scanner is available; the file was not added")
    try:
        # clamd keeps the signature database resident and handles its own request
        # concurrency. The lock remains for direct clamscan and database setup.
        lock = nullcontext() if commands[0][0].endswith("clamdscan") else _clamav_database_lock
        with lock:
            result = subprocess.run(
                commands[0], capture_output=True, text=True,
                timeout=SCAN_TIMEOUT_SECONDS, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InvalidFile("Malware scan failed or timed out; the file was not added") from exc
    if result.returncode != 0:
        raise InvalidFile("Malware scanner rejected the file; it was not added")
