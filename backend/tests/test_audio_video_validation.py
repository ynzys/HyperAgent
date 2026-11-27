from __future__ import annotations

from pathlib import Path

import pytest

from app.attachments import audio_video_validation
from app.attachments.audio_video_validation import validate_audio_video
from app.attachments.file_validation import max_file_bytes_for_name
from app.attachments.file_validation import InvalidFile


def test_audio_validation_uses_bundled_media_probe(tmp_path: Path, monkeypatch):
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"media")
    monkeypatch.setattr(audio_video_validation, "_probe_media", lambda _path, _kind: None)

    assert validate_audio_video(source, source.name) == ("audio/mpeg", 5)


def test_video_validation_uses_supported_extension_and_size(tmp_path: Path, monkeypatch):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")
    # The file is intentionally synthetic; the media probe is tested below.
    monkeypatch.setattr(audio_video_validation, "_probe_media", lambda _path, _kind: None)

    assert validate_audio_video(source, source.name) == ("video/mp4", 5)


def test_audio_validation_rejects_empty_or_oversized_files(tmp_path: Path):
    empty = tmp_path / "empty.mp3"
    empty.write_bytes(b"")
    oversized = tmp_path / "oversized.mp4"
    oversized.write_bytes(b"x")
    oversized.open("r+b").truncate(500 * 1024 * 1024 + 1)

    with pytest.raises(InvalidFile, match="non-empty"):
        validate_audio_video(empty, empty.name)
    with pytest.raises(InvalidFile, match="500 MiB"):
        validate_audio_video(oversized, oversized.name)


def test_audio_validation_rejects_unsupported_extensions(tmp_path: Path):
    source = tmp_path / "voice.aiff"
    source.write_bytes(b"media")

    with pytest.raises(InvalidFile, match="Supported audio/video formats"):
        validate_audio_video(source, source.name)


def test_attachment_limits_are_type_specific():
    assert max_file_bytes_for_name("notes.pdf") == 100 * 1024 * 1024
    assert max_file_bytes_for_name("voice.mp3") == 100 * 1024 * 1024
    assert max_file_bytes_for_name("clip.mp4") == 500 * 1024 * 1024


def test_media_probe_accepts_matching_stream_and_decodes(tmp_path: Path, monkeypatch):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")
    calls: list[list[str]] = []

    class Completed:
        returncode = 0
        stderr = b"Duration: 00:03:12.50, start: 0.000000, bitrate: 100 kb/s\nStream #0:0: Video: h264"

    def fake_run(command, **_kwargs):
        calls.append(command)
        return Completed()

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "run", fake_run)
    audio_video_validation._probe_media(source, "video")

    assert len(calls) == 2
    assert "0:v:0" in calls[1]


def test_media_probe_measures_audio_duration_when_container_metadata_is_missing(tmp_path: Path, monkeypatch):
    source = tmp_path / "voice.m4a"
    source.write_bytes(b"media")
    calls: list[list[str]] = []

    class ProbeCompleted:
        returncode = 0
        stderr = b"Duration: N/A, start: 0.000000, bitrate: N/A\nStream #0:0: Audio: aac"

    class DecodeCompleted:
        returncode = 0
        stdout = "out_time_us=3250000\nprogress=end\n"

    def fake_run(command, **_kwargs):
        calls.append(command)
        return DecodeCompleted() if "-progress" in command else ProbeCompleted()

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "run", fake_run)

    audio_video_validation._probe_media(source, "audio")

    assert len(calls) == 2
    assert "0:a:0" in calls[1]


def test_audio_billing_duration_falls_back_to_decoded_progress(tmp_path: Path, monkeypatch):
    source = tmp_path / "voice.m4a"
    source.write_bytes(b"media")
    calls: list[list[str]] = []

    class ProbeCompleted:
        returncode = 0
        stderr = "Duration: N/A, start: 0.000000, bitrate: N/A"

    class DecodeCompleted:
        returncode = 0
        stdout = "out_time_us=3250000\nprogress=end\n"

    def fake_run(command, **_kwargs):
        calls.append(command)
        return DecodeCompleted() if "-progress" in command else ProbeCompleted()

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.shutil, "which", lambda _name: None)
    monkeypatch.setattr(audio_video_validation.subprocess, "run", fake_run)

    assert audio_video_validation.media_duration_milliseconds(source) == 3250
    assert len(calls) == 2


def test_media_probe_enforces_duration_limit_for_audio_without_container_metadata(tmp_path: Path, monkeypatch):
    source = tmp_path / "voice.m4a"
    source.write_bytes(b"media")

    class ProbeCompleted:
        returncode = 0
        stderr = b"Duration: N/A, start: 0.000000, bitrate: N/A\nStream #0:0: Audio: aac"

    class DecodeCompleted:
        returncode = 0
        stdout = "out_time_us=7201000000\nprogress=end\n"

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        audio_video_validation.subprocess,
        "run",
        lambda command, **_kwargs: DecodeCompleted() if "-progress" in command else ProbeCompleted(),
    )

    with pytest.raises(InvalidFile, match="2 hours"):
        audio_video_validation._probe_media(source, "audio")


def test_media_probe_still_rejects_video_without_container_duration(tmp_path: Path, monkeypatch):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")

    class ProbeCompleted:
        returncode = 0
        stderr = b"Duration: N/A, start: 0.000000, bitrate: N/A\nStream #0:0: Video: h264"

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "run", lambda *_args, **_kwargs: ProbeCompleted())

    with pytest.raises(InvalidFile, match="duration could not be determined"):
        audio_video_validation._probe_media(source, "video")


def test_media_probe_rejects_missing_expected_stream(tmp_path: Path, monkeypatch):
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"media")

    class Completed:
        returncode = 0
        stderr = b"Duration: 00:00:03.00, start: 0.000000, bitrate: 100 kb/s\nStream #0:0: Video: h264"

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "run", lambda *_args, **_kwargs: Completed())

    with pytest.raises(InvalidFile, match="does not contain a readable|does not match"):
        audio_video_validation._probe_media(source, "audio")


def test_media_probe_rejects_too_many_streams(tmp_path: Path, monkeypatch):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")

    class Completed:
        returncode = 0
        stderr = (
            b"Duration: 00:00:03.00, start: 0.000000, bitrate: 100 kb/s\n"
            + b"\n".join(f"Stream #0:{index}: Video: h264".encode() for index in range(9))
        )

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "run", lambda *_args, **_kwargs: Completed())

    with pytest.raises(InvalidFile, match="too many"):
        audio_video_validation._probe_media(source, "video")


def test_media_probe_rejects_long_duration(tmp_path: Path, monkeypatch):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")

    class Completed:
        returncode = 0
        stderr = b"Duration: 02:00:01.00, start: 0.000000, bitrate: 100 kb/s\nStream #0:0: Video: h264"

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "run", lambda *_args, **_kwargs: Completed())

    with pytest.raises(InvalidFile, match="2 hours"):
        audio_video_validation._probe_media(source, "video")


def test_media_probe_rejects_decode_failure(tmp_path: Path, monkeypatch):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"media")

    class ProbeCompleted:
        returncode = 0
        stderr = b"Duration: 00:00:03.00, start: 0.000000, bitrate: 100 kb/s\nStream #0:0: Video: h264"

    class DecodeCompleted:
        returncode = 1
        stderr = b"invalid data"

    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        audio_video_validation.subprocess,
        "run",
        lambda command, **_kwargs: ProbeCompleted() if "-i" in command and "-map" not in command else DecodeCompleted(),
    )

    with pytest.raises(InvalidFile, match="could not be decoded"):
        audio_video_validation._probe_media(source, "video")


@pytest.mark.parametrize("platform, expected_flags", [("nt", 0x08000000), ("posix", 0)])
def test_media_validation_runs_without_a_windows_console(tmp_path, monkeypatch, platform, expected_flags):
    from types import SimpleNamespace

    flags = []
    monkeypatch.setattr(audio_video_validation, "os", SimpleNamespace(name=platform))
    monkeypatch.setattr(audio_video_validation, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_video_validation.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    def run(command, **kwargs):
        flags.append(kwargs["creationflags"])
        return SimpleNamespace(returncode=0, stderr=b"Duration: 00:00:03.00\nStream #0:0: Audio: aac")

    monkeypatch.setattr(audio_video_validation.subprocess, "run", run)
    audio_video_validation._probe_media(tmp_path / "voice.m4a", "audio")
    assert flags == [expected_flags, expected_flags]
