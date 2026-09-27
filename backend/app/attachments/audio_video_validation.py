from __future__ import annotations

from pathlib import Path

from .file_validation import MAX_FILE_BYTES, InvalidFile


AUDIO_TYPES: dict[str, str] = {
    ".aac": "audio/aac", ".flac": "audio/flac", ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg", ".oga": "audio/ogg", ".ogg": "audio/ogg",
    ".opus": "audio/opus", ".wav": "audio/wav", ".weba": "audio/webm",
}
VIDEO_TYPES: dict[str, str] = {
    ".avi": "video/x-msvideo", ".mkv": "video/x-matroska", ".mov": "video/quicktime",
    ".mp4": "video/mp4", ".mpeg": "video/mpeg", ".mpg": "video/mpeg",
    ".webm": "video/webm",
}


def media_kind_for_name(filename: str) -> str | None:
    suffix = Path(filename.replace("\\", "/")).suffix.casefold()
    if suffix in AUDIO_TYPES:
        return "audio"
    if suffix in VIDEO_TYPES:
        return "video"
    return None


def validate_audio_video(path: Path, original_name: str) -> tuple[str, int]:
    """Apply basic name and size checks without requiring an external media probe."""
    suffix = Path(original_name.replace("\\", "/")).suffix.casefold()
    expected = AUDIO_TYPES.get(suffix) or VIDEO_TYPES.get(suffix)
    if expected is None:
        raise InvalidFile("Supported audio/video formats: AAC, FLAC, M4A, MP3, OGG, OPUS, WAV, WEBM, AVI, MKV, MOV, MP4, MPEG")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise InvalidFile("The media file is unavailable") from exc
    if size <= 0:
        raise InvalidFile("Select a non-empty audio or video file")
    if size > MAX_FILE_BYTES:
        raise InvalidFile("Files must be 100 MiB or smaller")
    return expected, size
