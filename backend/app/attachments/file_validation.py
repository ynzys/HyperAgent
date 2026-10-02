from __future__ import annotations

import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree


MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_VIDEO_FILE_BYTES = 500 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
MAX_MESSAGE_ATTACHMENT_BYTES = 500 * 1024 * 1024
MAX_CONVERSATION_ATTACHMENT_BYTES = 2 * 1024 * 1024 * 1024
MAX_GLOBAL_ATTACHMENT_BYTES = 10 * 1024 * 1024 * 1024
SCAN_TIMEOUT_SECONDS = 180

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
        raise InvalidFile("Supported files: TXT, Markdown, CSV, JSON, HTML, PDF, DOCX, XLSX, PPTX")
    size = path.stat().st_size
    if size <= 0:
        raise InvalidFile("Select a non-empty file")
    if size > MAX_FILE_BYTES:
        raise InvalidFile("Files must be 100 MiB or smaller")
    if suffix in _OFFICE_MAIN_PARTS:
        _validate_office_package(path, suffix)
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
    return MAX_VIDEO_FILE_BYTES if suffix in VIDEO_EXTENSIONS else MAX_FILE_BYTES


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


def scan_file(path: Path) -> None:
    """Fail closed unless an installed platform scanner reports a clean file."""
    commands: list[list[str]] = []
    if os.name == "nt":
        defender = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
        if defender.is_file():
            commands.append([str(defender), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"])
    else:
        clamscan = shutil.which("clamscan")
        if clamscan:
            commands.append([clamscan, "--no-summary", str(path)])
    if not commands:
        raise InvalidFile("No supported malware scanner is available; the file was not added")
    try:
        result = subprocess.run(commands[0], capture_output=True, text=True, timeout=SCAN_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InvalidFile("Malware scan failed or timed out; the file was not added") from exc
    if result.returncode != 0:
        raise InvalidFile("Malware scanner rejected the file; it was not added")
