from __future__ import annotations

from pathlib import Path

import pytest

from app.attachments.audio_video_validation import validate_audio_video
from app.attachments.file_validation import InvalidFile


def test_audio_validation_needs_no_external_media_probe(tmp_path: Path, monkeypatch):
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"media")

    assert validate_audio_video(source, source.name) == ("audio/mpeg", 5)


def test_video_validation_uses_supported_extension_and_size(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")

    assert validate_audio_video(source, source.name) == ("video/mp4", 5)


def test_audio_validation_rejects_empty_or_oversized_files(tmp_path: Path):
    empty = tmp_path / "empty.mp3"
    empty.write_bytes(b"")
    oversized = tmp_path / "oversized.mp4"
    oversized.write_bytes(b"x")
    oversized.open("r+b").truncate(100 * 1024 * 1024 + 1)

    with pytest.raises(InvalidFile, match="non-empty"):
        validate_audio_video(empty, empty.name)
    with pytest.raises(InvalidFile, match="100 MiB"):
        validate_audio_video(oversized, oversized.name)


def test_audio_validation_rejects_unsupported_extensions(tmp_path: Path):
    source = tmp_path / "voice.aiff"
    source.write_bytes(b"media")

    with pytest.raises(InvalidFile, match="Supported audio/video formats"):
        validate_audio_video(source, source.name)
