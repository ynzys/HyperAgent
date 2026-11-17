from __future__ import annotations

import pytest

from app.attachments import video


def test_video_time_ranges_are_bounded_and_normalized():
    assert video.validate_video_time_range(1, 3) == (1.0, 3.0)
    with pytest.raises(ValueError, match="video_time_range_too_large"):
        video.validate_video_time_range(0, video.MAX_VIDEO_TIME_RANGE_SECONDS + 1)
    with pytest.raises(ValueError, match="invalid_time_range"):
        video.validate_video_time_range(4, 3)


def test_video_audio_extraction_passes_ffmpeg_output_limit(monkeypatch):
    commands: list[list[str]] = []

    class Completed:
        returncode = 0
        stdout = b"RIFF audio"
        stderr = b""

    monkeypatch.setattr(video.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(video.subprocess, "run", lambda command, **_kwargs: (commands.append(command) or Completed()))

    assert video.extract_video_audio(b"video", "clip.mp4", start_seconds=0, end_seconds=1) == b"RIFF audio"
    assert "-fs" in commands[0]
    assert str(video.MAX_VIDEO_AUDIO_BYTES) in commands[0]


class _StreamResponse:
    def __init__(self, *, content_type: str, lines: list[str] | None = None, payload: dict | None = None, status_code: int = 200):
        self.headers = {"content-type": content_type}
        self.status_code = status_code
        self._lines = lines or []
        self._payload = payload or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def iter_lines(self):
        return iter(self._lines)

    def read(self):
        return None

    def json(self):
        return self._payload


def test_video_provider_accepts_multiple_sse_chunks(monkeypatch):
    response = _StreamResponse(
        content_type="text/event-stream",
        lines=[
            'data: {"choices":[{"delta":{"content":"first "}}]}',
            'data: {"choices":[{"delta":{"content":"second"}}]}',
            'data: {"choices":[],"usage":{"prompt_tokens":900,"completion_tokens":100}}',
            "data: [DONE]",
        ],
    )
    monkeypatch.setattr(video.httpx, "stream", lambda *_args, **_kwargs: response)

    result = video._request_video_completion("https://video.example/chat/completions", "secret", {"model": "m"})

    assert result == ("first second", (900, 100))


def test_video_provider_accepts_regular_json_response(monkeypatch):
    response = _StreamResponse(
        content_type="application/json",
        payload={"choices": [{"message": {"content": "json result"}}]},
    )
    monkeypatch.setattr(video.httpx, "stream", lambda *_args, **_kwargs: response)

    assert video._request_video_completion("https://video.example/chat/completions", "secret", {}) == ("json result", None)


def test_video_provider_reports_error_status_and_invalid_sse(monkeypatch):
    error = _StreamResponse(content_type="application/json", payload={"error": {"code": "quota_exceeded"}}, status_code=429)
    monkeypatch.setattr(video.httpx, "stream", lambda *_args, **_kwargs: error)
    with pytest.raises(RuntimeError, match="provider_http_error:quota_exceeded"):
        video._request_video_completion("https://video.example/chat/completions", "secret", {})

    invalid = _StreamResponse(content_type="text/event-stream", lines=["data: not-json"])
    monkeypatch.setattr(video.httpx, "stream", lambda *_args, **_kwargs: invalid)
    with pytest.raises(RuntimeError, match="provider_invalid_response"):
        video._request_video_completion("https://video.example/chat/completions", "secret", {})
