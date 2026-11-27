from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from .file_validation import MAX_FILE_BYTES, MAX_VIDEO_FILE_BYTES, InvalidFile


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

# These are product safety limits, rather than user-editable preferences. The
# single media probe is deliberately short and the decode check only reads a
# small prefix of the first matching stream.
MEDIA_PROBE_TIMEOUT_SECONDS = 10
MEDIA_DECODE_TIMEOUT_SECONDS = 20
MAX_MEDIA_DURATION_SECONDS = 2 * 60 * 60
MAX_MEDIA_STREAMS = 8
MAX_MEDIA_DIAGNOSTIC_BYTES = 64 * 1024
_DURATION_PATTERN = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_ANY_STREAM_PATTERN = re.compile(r"^\s*Stream #\d+:\d+(?:\[[^\]]+\])?(?:\([^)]*\))?:", re.MULTILINE)
_STREAM_PATTERN = re.compile(
    r"Stream #\d+:\d+(?:\[[^\]]+\])?(?:\([^)]*\))?:\s*(Video|Audio):"
)


def media_kind_for_name(filename: str) -> str | None:
    suffix = Path(filename.replace("\\", "/")).suffix.casefold()
    if suffix in AUDIO_TYPES:
        return "audio"
    if suffix in VIDEO_TYPES:
        return "video"
    return None


def validate_audio_video(path: Path, original_name: str) -> tuple[str, int]:
    """Validate a media file using the bundled FFmpeg, when available.

    FFmpeg is already included for video audio extraction and frame sampling.
    This validation therefore does not introduce a separate user download or a
    required ffprobe installation.
    """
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
    media_kind = "audio" if suffix in AUDIO_TYPES else "video"
    max_size = MAX_VIDEO_FILE_BYTES if media_kind == "video" else MAX_FILE_BYTES
    if size > max_size:
        limit = "500 MiB" if media_kind == "video" else "100 MiB"
        raise InvalidFile(f"{media_kind.title()} files must be {limit} or smaller")
    _probe_media(path, media_kind)
    return expected, size


def _resolve_ffmpeg() -> str | None:
    configured = os.environ.get("HYDROAGENT_FFMPEG_PATH")
    if configured:
        return configured
    discovered = shutil.which("ffmpeg")
    if discovered:
        return discovered
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, OSError, RuntimeError):
        return None


def media_duration_milliseconds(path: Path) -> int:
    """Return verified media duration using the bundled FFmpeg toolchain."""
    ffmpeg = _resolve_ffmpeg()
    if not ffmpeg:
        raise InvalidFile("Media duration is unavailable because FFmpeg is missing")
    ffprobe = str(Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe"))
    if not Path(ffprobe).is_file():
        ffprobe = shutil.which("ffprobe") or ""
    if ffprobe:
        try:
            result = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                capture_output=True, text=True, timeout=MEDIA_PROBE_TIMEOUT_SECONDS, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            duration = float(result.stdout.strip())
            if result.returncode == 0 and duration > 0:
                return int(duration * 1000 + 0.999)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
            timeout=MEDIA_PROBE_TIMEOUT_SECONDS, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        match = _DURATION_PATTERN.search(result.stderr)
        if match:
            hours, minutes, seconds = match.groups()
            duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
            if duration > 0:
                return int(duration * 1000 + 0.999)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return _decode_audio_duration_milliseconds(ffmpeg, path)


def _decode_audio_duration_milliseconds(ffmpeg: str, path: Path) -> int:
    """Measure audio duration from decoded timestamps when container metadata is absent."""
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-nostats",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-f",
        "null",
        "-",
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=MEDIA_DECODE_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InvalidFile("The media duration could not be determined") from exc

    duration_microseconds = 0
    for line in result.stdout.splitlines():
        if line.startswith("out_time_us="):
            try:
                duration_microseconds = max(duration_microseconds, int(line.partition("=")[2]))
            except ValueError:
                continue
    if result.returncode != 0 or duration_microseconds <= 0:
        raise InvalidFile("The media duration could not be determined")
    return (duration_microseconds + 999) // 1000


def _probe_media(path: Path, expected_kind: str) -> None:
    """Check container metadata and decode a bounded prefix of one stream."""

    ffmpeg = _resolve_ffmpeg()
    if not ffmpeg:
        raise InvalidFile("Media validation is unavailable because FFmpeg is missing")

    try:
        inspected = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-probesize",
                "5M",
                "-analyzeduration",
                "5M",
                "-i",
                str(path),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=MEDIA_PROBE_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InvalidFile("Media validation failed or timed out") from exc

    diagnostic = inspected.stderr[:MAX_MEDIA_DIAGNOSTIC_BYTES].decode("utf-8", errors="replace")
    durations = _DURATION_PATTERN.findall(diagnostic)
    all_streams = _ANY_STREAM_PATTERN.findall(diagnostic)
    media_streams = _STREAM_PATTERN.findall(diagnostic)
    if not media_streams:
        raise InvalidFile("The file does not contain a readable audio or video stream")
    if len(all_streams) > MAX_MEDIA_STREAMS:
        raise InvalidFile("The media file contains too many streams")
    if expected_kind not in {item.casefold() for item in media_streams}:
        raise InvalidFile("The media stream does not match the file extension")
    duration_from_audio_decode = not durations and expected_kind == "audio"
    if not durations and not duration_from_audio_decode:
        raise InvalidFile("The media duration could not be determined")
    if duration_from_audio_decode:
        duration = _decode_audio_duration_milliseconds(ffmpeg, path) / 1000
    else:
        hours, minutes, seconds = durations[0]
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise InvalidFile("The media duration is invalid")
    if duration > MAX_MEDIA_DURATION_SECONDS:
        raise InvalidFile("Audio and video files must be 2 hours or shorter")

    if duration_from_audio_decode:
        return

    stream_selector = "a" if expected_kind == "audio" else "v"
    decode_command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(path),
        "-map",
        f"0:{stream_selector}:0",
        "-t",
        "0.25",
        "-f",
        "null",
        "-",
    ]
    try:
        decoded = subprocess.run(
            decode_command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=MEDIA_DECODE_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InvalidFile("Media decoding failed or timed out") from exc
    if decoded.returncode != 0:
        raise InvalidFile("The media stream could not be decoded")
