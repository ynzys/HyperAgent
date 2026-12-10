from __future__ import annotations

import base64
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.env_store import LocalEnvStore
from app.agents import AgentManager
from app.service import RuntimeService
from app.store import Store
from app.podcast_generation import (
    PODCAST_GENERATION_API_KEY_ENV,
    PODCAST_GENERATION_CAPABILITY,
    PODCAST_GENERATION_DEFAULT_BASE_URL,
    PODCAST_GENERATION_DEFAULT_MODEL,
    PODCAST_GENERATION_FONT_PATH,
    PODCAST_GENERATION_PROFILE_ID,
    QWEN_TTS_API_KEY_ENV,
    QWEN_TTS_DEFAULT_BASE_URL,
    QWEN_TTS_DEFAULT_MODEL,
    QWEN_TTS_PROFILE_ID,
    VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
    VOLCENGINE_PODCAST_DEFAULT_MODEL,
    VOLCENGINE_PODCAST_PROFILE_ID,
    GeneratedArtifact,
    GeneratedPodcast,
    LocalVideo,
    PodcastGenerationError,
    PodcastGenerationInput,
    Qwen3TTSProvider,
    ReferenceAudio,
    VolcenginePodcastProvider,
    _delete_uploaded_video,
    _read_volcengine_audio_result,
    _resolve_local_video,
    _resolve_reference_audios,
    _resolve_source_audio,
    _estimated_podcast_duration_ms,
    _resolve_font,
    create_podcast_generation_tool_bundle,
    podcast_generation_endpoint,
    podcast_generation_request,
    validate_podcast_generation_base_url,
)
from app import podcast_generation as podcast_generation_module
from app.podcast_generation_settings import PodcastGenerationSettingsRequest, register_local_podcast_generation_routes


AUDIO_BYTES = b"RIFF\x00\x00\x00\x00WAVEaudio-data"
MP3_BYTES = b"ID3podcast-audio-data"


class FakeResponse:
    def __init__(self, payload=None, *, content=None, status_code=200, headers=None):
        self.payload = payload
        self.content = content
        self.status_code = status_code
        self.is_error = status_code >= 400
        self.headers = headers or {}

    def json(self):
        return self.payload

    def iter_bytes(self, chunk_size=65536):
        if self.content is not None:
            yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


class FakeClient:
    def __init__(self, payload=None, *, upload_payload=None, get_payloads=None, audio_bytes=AUDIO_BYTES, response_content=None, response_headers=None):
        self.payload = payload
        self.upload_payload = upload_payload
        self.get_payloads = list(get_payloads or [])
        self.audio_bytes = audio_bytes
        self.response_content = response_content
        self.response_headers = response_headers or {}
        self.post_calls = []
        self.stream_calls = []
        self.delete_calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def post(self, url, **kwargs):
        files = kwargs.get("files")
        if files and hasattr(files["file"][1], "read"):
            filename, file_handle, media_type = files["file"]
            current_position = file_handle.tell()
            file_handle.seek(0)
            content = file_handle.read()
            file_handle.seek(current_position)
            kwargs["files"] = {"file": (filename, content, media_type)}
        self.post_calls.append((url, kwargs))
        payload = self.upload_payload if url.endswith("/files") else self.payload
        return FakeResponse(payload, content=self.response_content, headers=self.response_headers)

    def delete(self, url, **kwargs):
        self.delete_calls.append((url, kwargs))
        return FakeResponse({"deleted": True})

    def get(self, url, **kwargs):
        return FakeResponse(self.get_payloads.pop(0))

    def stream(self, method, url, **kwargs):
        self.stream_calls.append((method, url, kwargs))
        return FakeResponse(content=self.audio_bytes)


@pytest.fixture(autouse=True)
def stub_podcast_media(monkeypatch):
    monkeypatch.setattr("app.podcast_generation.validate_audio_video", lambda *_args, **_kwargs: ("audio/wav", len(AUDIO_BYTES)))
    monkeypatch.setattr(
        "app.podcast_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("93.184.216.34", 443))],
    )


def test_endpoint_and_text_to_audio_request_match_seed_audio_contract():
    assert podcast_generation_endpoint(PODCAST_GENERATION_DEFAULT_BASE_URL) == (
        "https://ark.cn-beijing.volces.com/api/v3/contents/generations"
    )
    assert podcast_generation_endpoint("https://ark.cn-beijing.volces.com/api/v3/contents/generations") == (
        "https://ark.cn-beijing.volces.com/api/v3/contents/generations"
    )
    request = podcast_generation_request(
        model=PODCAST_GENERATION_DEFAULT_MODEL,
        request=PodcastGenerationInput(mode="text_to_audio", prompt="主持人：欢迎收听。"),
    )
    assert request == {
        "model": "doubao-seed-audio-1-5-261128",
        "content": [{"type": "text", "text": "主持人：欢迎收听。"}],
        "output_format": "mp3",
        "audio_config": {"sample_rate": 44_100, "speech_rate": 0, "loudness_rate": 0, "pitch_rate": 0},
        "watermark": True,
        "include": ["subtitles.srt", "subtitles.jsonl"],
    }


@pytest.mark.parametrize(
    ("audio_format", "sample_rate", "expected_rate"),
    [
        ("mp3", None, 44_100),
        ("wav", 48_000, 48_000),
        ("pcm", 24_000, 24_000),
        ("ogg_opus", None, 48_000),
    ],
)
def test_audio_output_format_and_sample_rate_are_configurable(audio_format, sample_rate, expected_rate):
    request = PodcastGenerationInput(
        prompt="主持人：欢迎收听。",
        output_format=audio_format,
        sample_rate=sample_rate,
    )
    body = podcast_generation_request(model=VOLCENGINE_PODCAST_DEFAULT_MODEL, request=request)
    assert body["output_format"] == audio_format
    assert body["audio_config"]["sample_rate"] == expected_rate


def test_ogg_opus_requires_48000_sample_rate():
    with pytest.raises(ValueError, match="requires a 48000 Hz sample rate"):
        PodcastGenerationInput(prompt="台词。", output_format="ogg_opus", sample_rate=44_100)


def test_audio_reference_accepts_attachment_project_relative_and_desktop_absolute_paths(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    (project / "audio").mkdir(parents=True)
    relative_file = project / "audio" / "relative.wav"
    relative_file.write_bytes(b"relative-audio")
    absolute_file = tmp_path / "desktop-reference.mp3"
    absolute_file.write_bytes(b"absolute-audio")
    monkeypatch.setattr("app.podcast_generation.media_duration_milliseconds", lambda _path: 5_000)

    class AttachmentReader:
        def read(self, storage_key):
            assert storage_key == "attached-audio"
            return b"attached-audio-data"

    attachment = SimpleNamespace(
        id="audio-attachment-id",
        media_type="audio/wav",
        original_name="voice.wav",
        storage_key="attached-audio",
    )
    references = _resolve_reference_audios(
        ["audio-attachment-id", "audio/relative.wav", str(absolute_file)],
        project_root=project,
        attachments=[attachment],
        attachment_service=AttachmentReader(),
        allow_external_absolute_paths=True,
    )
    assert [audio.content for audio in references] == [b"attached-audio-data", b"relative-audio", b"absolute-audio"]
    assert [audio.media_type for audio in references] == ["audio/wav", "audio/wav", "audio/mpeg"]


def test_web_audio_reference_paths_must_stay_inside_the_project(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    outside_file = tmp_path / "outside.wav"
    outside_file.write_bytes(b"audio")
    monkeypatch.setattr("app.podcast_generation.media_duration_milliseconds", lambda _path: 5_000)
    with pytest.raises(PodcastGenerationError, match="inside the current project"):
        _resolve_reference_audios(
            [str(outside_file)],
            project_root=project,
            attachments=(),
            attachment_service=None,
            allow_external_absolute_paths=False,
        )


def test_audio_separation_source_accepts_project_relative_and_desktop_absolute_paths(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    (project / "audio").mkdir(parents=True)
    relative_file = project / "audio" / "source.wav"
    relative_file.write_bytes(b"relative-source")
    absolute_file = tmp_path / "desktop-source.mp3"
    absolute_file.write_bytes(b"absolute-source")
    monkeypatch.setattr("app.podcast_generation.media_duration_milliseconds", lambda _path: 12_000)

    arguments = {
        "project_root": project,
        "attachments": (),
        "attachment_service": None,
        "max_bytes": 90 * 1024 * 1024,
        "min_duration_seconds": 2,
        "max_duration_seconds": 360,
    }
    relative_audio, relative_duration = _resolve_source_audio(
        "audio/source.wav", allow_external_absolute_paths=False, **arguments
    )
    absolute_audio, absolute_duration = _resolve_source_audio(
        str(absolute_file), allow_external_absolute_paths=True, **arguments
    )
    assert relative_audio.content == b"relative-source"
    assert absolute_audio.content == b"absolute-source"
    assert relative_duration == absolute_duration == 12_000


def test_local_video_resolver_accepts_attachment_relative_and_desktop_absolute_paths(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    (project / "videos").mkdir(parents=True)
    relative_path = project / "videos" / "project.mp4"
    relative_path.write_bytes(b"project-video")
    absolute_path = tmp_path / "desktop.mp4"
    absolute_path.write_bytes(b"desktop-video")
    monkeypatch.setattr("app.podcast_generation.media_duration_milliseconds", lambda _path: 5_000)

    class AttachmentReader:
        def read(self, storage_key):
            assert storage_key == "video-attachment"
            return b"attachment-video"

    attachment = SimpleNamespace(
        id="video-id",
        media_type="video/mp4",
        original_name="attached.mp4",
        storage_key="video-attachment",
    )
    base = {
        "project_root": project,
        "attachments": [attachment],
        "attachment_service": AttachmentReader(),
        "allow_external_absolute_paths": True,
    }
    attached = _resolve_local_video("video-id", **base)
    relative = _resolve_local_video("videos/project.mp4", **base)
    absolute = _resolve_local_video(str(absolute_path), **base)
    assert [attached.content, relative.content, absolute.content] == [
        b"attachment-video", None, None
    ]
    assert attached.path is None
    assert relative.path == relative_path.resolve()
    assert absolute.path == absolute_path.resolve()
    assert [attached.filename, relative.filename, absolute.filename] == [
        "attached.mp4", "project.mp4", "desktop.mp4"
    ]


def test_web_local_video_path_must_stay_inside_project(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    outside_video = tmp_path / "outside.mp4"
    outside_video.write_bytes(b"video")
    with pytest.raises(PodcastGenerationError, match="inside the current project"):
        _resolve_local_video(
            str(outside_video),
            project_root=project,
            attachments=(),
            attachment_service=None,
            allow_external_absolute_paths=False,
        )


def test_attachment_video_uses_storage_path_without_reading_entire_file(tmp_path: Path, monkeypatch):
    video_path = tmp_path / "stored-attachment.mp4"
    video_path.write_bytes(b"stored-video")
    monkeypatch.setattr("app.podcast_generation.media_duration_milliseconds", lambda _path: 5_000)

    class AttachmentStorage:
        def path_for(self, storage_key):
            assert storage_key == "video-key"
            return video_path

    class AttachmentService:
        storage = AttachmentStorage()

        def read(self, _storage_key):
            raise AssertionError("The attachment should be streamed from its storage path")

    attachment = SimpleNamespace(
        id="video-id",
        media_type="video/mp4",
        original_name="attached.mp4",
        storage_key="video-key",
    )
    resolved = _resolve_local_video(
        "video-id",
        project_root=tmp_path,
        attachments=[attachment],
        attachment_service=AttachmentService(),
        allow_external_absolute_paths=False,
    )
    assert resolved.content is None
    assert resolved.path == video_path


@pytest.mark.parametrize("reference", [
    "speaker://zh_female_vv_uranus_bigtts",
    "file://file-v-20260825114827-123456",
    "https://media.example.test/reference.wav?signature=valid",
])
def test_reference_to_audio_accepts_documented_remote_audio_sources(reference: str):
    assert _resolve_reference_audios(
        [reference],
        project_root=Path("."),
        attachments=(),
        attachment_service=None,
        allow_external_absolute_paths=False,
    )[0].source_url == reference


@pytest.mark.parametrize("reference", [
    "file:///private/local.wav",
    "speaker://",
    "https://user:secret@media.example.test/audio.wav",
    "https://media.example.test/audio.wav#fragment",
])
def test_reference_to_audio_rejects_malformed_remote_audio_sources(reference: str):
    with pytest.raises(PodcastGenerationError):
        _resolve_reference_audios(
            [reference],
            project_root=Path("."),
            attachments=(),
            attachment_service=None,
            allow_external_absolute_paths=False,
        )


def test_podcast_billing_estimates_match_default_generation_and_separation_limits():
    assert _estimated_podcast_duration_ms(
        PodcastGenerationInput(mode="text_to_audio", prompt="主持人：开始。"), None
    ) == 60_000
    assert _estimated_podcast_duration_ms(
        PodcastGenerationInput(mode="audio_separation", prompt="分离人声。", source_audio="source.wav"), 12_000
    ) == 72_000
    assert _estimated_podcast_duration_ms(
        PodcastGenerationInput(mode="audio_separation", prompt="分离人声。", source_audio="https://example.test/source.wav"), None
    ) == 2_160_000


def test_reference_to_audio_supports_video_and_audio_references():
    request = podcast_generation_request(
        model=VOLCENGINE_PODCAST_DEFAULT_MODEL,
        request=PodcastGenerationInput(
            mode="reference_to_audio",
            prompt="使用参考视频的画面节奏，为参考人物配音。",
            reference_video_url="https://media.example.test/reference.mp4",
            include_video=True,
        ),
        reference_audios=(ReferenceAudio(b"voice", "audio/wav"),),
    )
    assert request["content"][1] == {
        "type": "video_url",
        "video_url": {"url": "https://media.example.test/reference.mp4"},
        "role": "reference_video",
    }
    assert request["content"][2] == {
        "type": "audio_url",
        "audio_url": {"url": "data:audio/wav;base64,dm9pY2U="},
        "role": "reference_audio",
    }
    assert request["include"] == ["subtitles.srt", "subtitles.jsonl", "video_url"]


def test_reference_to_audio_supports_image_but_rejects_combined_image_references():
    request_input = PodcastGenerationInput(
        mode="reference_to_audio",
        prompt="根据人物图片生成旁白。",
        reference_image="project-cover.png",
    )
    request = podcast_generation_request(
        model=VOLCENGINE_PODCAST_DEFAULT_MODEL,
        request=request_input,
        reference_image=SimpleNamespace(content=b"image", media_type="image/png"),
    )
    assert request["content"][1]["role"] == "reference_image"
    assert request["content"][1]["image_url"]["url"] == "data:image/png;base64,aW1hZ2U="
    with pytest.raises(ValueError, match="cannot be combined"):
        PodcastGenerationInput(
            mode="reference_to_audio",
            prompt="生成旁白。",
            reference_image="image.png",
            reference_audios=["voice.wav"],
        )


def test_audio_separation_request_uses_only_supported_audio_config():
    request = podcast_generation_request(
        model=VOLCENGINE_PODCAST_DEFAULT_MODEL,
        request=PodcastGenerationInput(
            mode="audio_separation",
            prompt="拆分成人声、背景音乐和音效三轨。",
            source_audio="mix.wav",
        ),
        source_audio=ReferenceAudio(b"source", "audio/wav"),
    )
    assert request["content"][1]["role"] == "separate_audio"
    assert request["audio_config"] == {"sample_rate": 44_100}
    assert "include" not in request
    with pytest.raises(ValueError, match="only valid for audio-generation modes"):
        PodcastGenerationInput(
            mode="audio_separation", prompt="拆分。", source_audio="mix.wav", speech_rate=10
        )


def test_video_dubbing_request_uses_native_video_output_and_subtitles():
    request = podcast_generation_request(
        model=VOLCENGINE_PODCAST_DEFAULT_MODEL,
        request=PodcastGenerationInput(
            mode="video_dubbing",
            source_video_url="tos://bucket/video.mp4",
            target_language="en",
            custom_subtitle_url="https://media.example.test/translated.srt",
        ),
    )
    assert request["content"] == [{
        "type": "video_url",
        "video_url": {"url": "tos://bucket/video.mp4"},
        "role": "dubbing_video",
    }]
    assert request["dubbing_config"] == {
        "target_language": "en",
        "dialogue_enhancement": "off",
        "custom_subtitle": {"format": "srt", "url": "https://media.example.test/translated.srt"},
    }
    assert request["include"] == ["video_url", "subtitles.srt", "subtitles.jsonl", "subtitles_source.srt", "subtitles_source.jsonl"]
    assert request["audio_config"] == {"sample_rate": 44_100}
    with pytest.raises(ValueError, match="requires source_video or source_video_url and target_language"):
        PodcastGenerationInput(mode="video_dubbing", source_video_url="https://example.test/video.mp4")


def test_video_input_accepts_local_attachment_or_path_reference():
    reference_request = PodcastGenerationInput(
        mode="reference_to_audio",
        prompt="根据视频画面生成配音。",
        reference_video="video-attachment-id",
    )
    assert reference_request.reference_video == "video-attachment-id"
    dubbing_request = PodcastGenerationInput(
        mode="video_dubbing",
        source_video="videos/demo.mp4",
        target_language="en",
    )
    assert dubbing_request.source_video == "videos/demo.mp4"
    with pytest.raises(ValueError, match="Use either source_video or source_video_url"):
        PodcastGenerationInput(
            mode="video_dubbing",
            source_video="videos/demo.mp4",
            source_video_url="https://example.test/demo.mp4",
            target_language="en",
        )


def test_seed_audio_response_reads_documented_audio_video_and_subtitle_artifacts():
    artifacts, duration_ms, request_id = _read_volcengine_audio_result({
        "id": "contents-req-2",
        "usage": {"duration_ms": 8_500},
        "content": {
            "audios": {"url": "https://tos-cn-beijing.volces.com/audio.wav", "type": "speaker", "description": "人声"},
            "video_url": {"url": "https://tos-cn-beijing.volces.com/output.mp4"},
            "subtitles": {"srt": "1\n00:00:00,000 --> 00:00:01,000\n你好"},
        },
    })
    assert [artifact.kind for artifact in artifacts] == ["audio", "video", "subtitle"]
    assert artifacts[0].url == "https://tos-cn-beijing.volces.com/audio.wav"
    assert artifacts[0].filename == "audio.wav"
    assert artifacts[0].track_type == "speaker"
    assert artifacts[0].description == "人声"
    assert artifacts[1].filename == "output.mp4"
    assert artifacts[2].filename == "subtitles.srt"
    assert duration_ms == 8_500
    assert request_id == "contents-req-2"


def test_audio_separation_response_allows_six_tracks_but_not_more():
    response_content = {"audios": [
        {"url": f"https://tos-cn-beijing.volces.com/track-{index}.wav", "type": "speaker"}
        for index in range(6)
    ]}
    artifacts, _, _ = _read_volcengine_audio_result({"content": response_content})
    assert len(artifacts) == 6
    response_content["audios"].append({"url": "https://tos-cn-beijing.volces.com/track-7.wav"})
    with pytest.raises(PodcastGenerationError, match="more than six"):
        _read_volcengine_audio_result({"content": response_content})


def test_raw_pcm_output_is_saved_with_pcm_media_type(monkeypatch):
    pcm_bytes = b"\x01\x00" * 100
    client = FakeClient(
        {"usage": {"duration_ms": 10_000}, "content": {"audios": {"url": "https://tos-cn-beijing.volces.com/audio.pcm"}}},
        audio_bytes=pcm_bytes,
    )
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    result = VolcenginePodcastProvider().generate(
        profile={
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(prompt="测试台词。", output_format="pcm", sample_rate=24_000),
    )
    assert result.artifacts[0].filename == "audio.pcm"
    assert result.artifacts[0].media_type == "audio/pcm"
    assert result.artifacts[0].content == pcm_bytes
    assert result.duration_ms == 10_000
    assert client.post_calls[0][1]["json"]["output_format"] == "pcm"
    assert client.post_calls[0][1]["json"]["audio_config"]["sample_rate"] == 24_000


def test_unknown_provider_response_reports_fields_without_values():
    with pytest.raises(PodcastGenerationError, match="top-level=audio_result,id,status") as captured:
        _read_volcengine_audio_result({"id": "secret-request", "status": "succeeded", "audio_result": "signed-url"})
    assert "secret-request" not in str(captured.value)
    assert "signed-url" not in str(captured.value)


def test_podcast_endpoint_requires_tls_except_loopback_development():
    assert validate_podcast_generation_base_url(PODCAST_GENERATION_DEFAULT_BASE_URL) == PODCAST_GENERATION_DEFAULT_BASE_URL
    assert podcast_generation_endpoint("http://127.0.0.1:8123") == "http://127.0.0.1:8123/api/v3/contents/generations"
    with pytest.raises(ValueError, match="must use HTTPS"):
        validate_podcast_generation_base_url("http://podcast.example.test")


def test_volcengine_provider_downloads_and_validates_audio(monkeypatch):
    client = FakeClient({
        "id": "contents-req-1",
        "usage": {"duration_ms": 12_340},
        "content": {"audios": {"url": "https://tos-cn-beijing.volces.com/podcast.mp3"}},
    }, audio_bytes=MP3_BYTES)
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    result = VolcenginePodcastProvider().generate(
        profile={
            "provider": "bytedance",
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(prompt="主持人：欢迎收听。"),
    )
    assert result.artifacts[0].content == MP3_BYTES
    assert result.artifacts[0].media_type == "audio/mpeg"
    assert result.duration_ms == 12_340
    assert result.request_id == "contents-req-1"
    assert client.post_calls[0][0] == "https://ark.cn-beijing.volces.com/api/v3/contents/generations"
    assert client.post_calls[0][1]["headers"]["Authorization"] == "Bearer ark-test-key"
    assert client.post_calls[0][1]["json"]["output_format"] == "mp3"
    assert client.stream_calls[0][1] == "https://tos-cn-beijing.volces.com/podcast.mp3"


@pytest.mark.parametrize(
    ("content_type", "expected_filename", "expected_media_type", "response_bytes"),
    [
        ("audio/mpeg", "audio.mp3", "audio/mpeg", MP3_BYTES),
        ("audio/wav", "audio.wav", "audio/wav", AUDIO_BYTES),
        ("audio/ogg", "audio.ogg", "audio/ogg", b"OggS-audio"),
    ],
)
def test_volcengine_provider_detects_direct_audio_response_format(
    monkeypatch, content_type, expected_filename, expected_media_type, response_bytes
):
    client = FakeClient(
        response_content=response_bytes,
        response_headers={"content-type": content_type},
    )
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr("app.podcast_generation._probe_podcast_audio_duration", lambda *_args: 10_000)
    result = VolcenginePodcastProvider().generate(
        profile={
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(prompt="测试台词。"),
    )
    assert result.artifacts[0].filename == expected_filename
    assert result.artifacts[0].media_type == expected_media_type
    assert result.artifacts[0].content == response_bytes


def test_local_video_is_uploaded_to_configured_tos_used_for_dubbing_and_deleted(monkeypatch):
    monkeypatch.setattr("app.podcast_generation.time.sleep", lambda _seconds: None)
    client = FakeClient(
        payload={
            "id": "generation-1",
            "usage": {"duration_ms": 5_000},
            "content": {"audios": {"url": "https://tos-cn-beijing.volces.com/dubbed.mp3"}},
        },
        upload_payload={
            "id": "file-upload-123",
            "filename": "source clip.mp4",
            "status": "processing",
            "tos": {"bucket": "hyperagent-video-test", "object_key": "podcast/uploads/hyperagent-upload.mp4"},
        },
        get_payloads=[{"status": "active"}],
        audio_bytes=MP3_BYTES,
    )
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    result = VolcenginePodcastProvider().generate(
        profile={
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
            "tos_bucket": "hyperagent-video-test",
            "tos_prefix": "podcast/uploads/",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(mode="video_dubbing", source_video="local-attachment-id", target_language="en"),
        local_video=LocalVideo(b"validated-video", "source clip.mp4"),
    )
    upload_url, upload = client.post_calls[0]
    generation_url, generation = client.post_calls[1]
    assert upload_url.endswith("/api/v3/files")
    assert upload["data"] == {
        "purpose": "user_data",
        "tos[bucket]": "hyperagent-video-test",
        "tos[prefix]": "podcast/uploads/",
    }
    uploaded_filename, uploaded_bytes, uploaded_media_type = upload["files"]["file"]
    assert uploaded_filename.startswith("hyperagent-") and uploaded_filename.endswith(".mp4")
    assert uploaded_bytes == b"validated-video"
    assert uploaded_media_type == "video/mp4"
    assert generation["json"]["content"] == [{
        "type": "video_url",
        "video_url": {"url": "tos://hyperagent-video-test/podcast/uploads/hyperagent-upload.mp4"},
        "role": "dubbing_video",
    }]
    assert client.delete_calls[0][0].endswith("/api/v3/files/file-upload-123")
    assert result.artifacts[0].content == MP3_BYTES


def test_local_video_path_is_uploaded_from_open_file_stream(monkeypatch, tmp_path: Path):
    video_path = tmp_path / "source.mp4"
    video_path.write_bytes(b"streamed-video-bytes")
    client = FakeClient(
        payload={
            "usage": {"duration_ms": 5_000},
            "content": {"audios": {"url": "https://tos-cn-beijing.volces.com/dubbed.mp3"}},
        },
        upload_payload={
            "id": "file-stream-123",
            "status": "active",
            "tos": {"bucket": "hyperagent-video-test", "object_key": "podcast/source.mp4"},
        },
        audio_bytes=MP3_BYTES,
    )
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    VolcenginePodcastProvider().generate(
        profile={
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
            "tos_bucket": "hyperagent-video-test",
            "tos_prefix": "podcast/",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(mode="video_dubbing", source_video="source.mp4", target_language="en"),
        local_video=LocalVideo(None, "source.mp4", path=video_path),
    )
    assert client.post_calls[0][1]["files"]["file"][1] == b"streamed-video-bytes"


def test_uploaded_file_cleanup_failure_is_logged(caplog):
    class FailedDeleteClient:
        def delete(self, *_args, **_kwargs):
            return FakeResponse(status_code=500)

    with caplog.at_level("WARNING", logger="app.podcast_generation"):
        _delete_uploaded_video(
            FailedDeleteClient(),
            base_url=VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            api_key="ark-test-key",
            file_id="file-upload-123",
        )
    assert "cleanup failed with HTTP 500" in caplog.text


def test_local_video_upload_requires_configured_authorized_bucket(monkeypatch):
    client = FakeClient(payload={})
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    with pytest.raises(PodcastGenerationError, match="Configure and authorize a TOS bucket"):
        VolcenginePodcastProvider().generate(
            profile={
                "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
                "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
                "transport_mode": "direct",
                "tos_bucket": "",
            },
            api_key="ark-test-key",
            request=PodcastGenerationInput(
                mode="video_dubbing", source_video="videos/demo.mp4", target_language="en"
            ),
            local_video=LocalVideo(b"video", "demo.mp4"),
        )


def test_local_reference_video_is_uploaded_and_used_for_reference_generation(monkeypatch):
    client = FakeClient(
        payload={
            "usage": {"duration_ms": 5_000},
            "content": {"audios": {"url": "https://tos-cn-beijing.volces.com/reference-result.mp3"}},
        },
        upload_payload={
            "id": "file-reference-123",
            "status": "active",
            "tos": {"bucket": "hyperagent-video-test", "object_key": "podcast/hyperagent-reference.mp4"},
        },
        audio_bytes=MP3_BYTES,
    )
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    result = VolcenginePodcastProvider().generate(
        profile={
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
            "tos_bucket": "hyperagent-video-test",
            "tos_prefix": "podcast/",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(
            mode="reference_to_audio",
            prompt="根据视频画面节奏生成旁白。",
            reference_video="videos/source.mp4",
            include_video=True,
        ),
        local_video=LocalVideo(b"validated-video", "source.mp4"),
    )
    generation_body = client.post_calls[1][1]["json"]
    assert generation_body["content"][1] == {
        "type": "video_url",
        "video_url": {"url": "tos://hyperagent-video-test/podcast/hyperagent-reference.mp4"},
        "role": "reference_video",
    }
    assert "video_url" in generation_body["include"]
    assert result.artifacts[0].content == MP3_BYTES


def test_audio_separation_provider_accepts_six_minute_tracks_and_bills_their_sum(monkeypatch):
    client = FakeClient({
        "usage": {"duration_ms": 720_000},
        "content": {"audios": [
            {"url": f"https://tos-cn-beijing.volces.com/track-{index}.wav", "type": "speaker", "duration_ms": 360_000}
            for index in range(2)
        ]},
    })
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)
    result = VolcenginePodcastProvider().generate(
        profile={
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "transport_mode": "direct",
        },
        api_key="ark-test-key",
        request=PodcastGenerationInput(mode="audio_separation", prompt="分离人声。", source_audio="source.wav"),
        source_audio=ReferenceAudio(b"source", "audio/wav"),
    )
    assert len(result.artifacts) == 2
    assert result.duration_ms == 720_000
    assert client.post_calls[0][1]["json"]["audio_config"] == {"sample_rate": 44_100}


def test_provider_rejects_untrusted_download_origin():
    from app.podcast_generation import _safe_podcast_audio_url

    with pytest.raises(PodcastGenerationError, match="trusted download domains"):
        _safe_podcast_audio_url("https://attacker.example/audio.wav")


def test_store_migrates_legacy_qwen_default_to_seed_audio(tmp_path: Path):
    database = tmp_path / "podcast-migration.sqlite3"
    store = Store(database)
    profile = store.ensure_default_podcast_generation_profile()
    timestamp = profile["created_at"]
    store.conn.execute(
        """INSERT INTO podcast_generation_profiles
           (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
            is_active, created_at, updated_at)
           VALUES ('podcast-qianwen-cloud', 'qianwen_cloud', 'Old Qwen profile', 'https://old.example',
                   'old-model', 'OLD_PODCAST_KEY', 'direct', '', '[]', 1, ?, ?)""",
        (timestamp, timestamp),
    )
    store.conn.execute("UPDATE podcast_generation_profiles SET is_active = 0 WHERE id = ?", (profile["id"],))
    store.conn.execute("DELETE FROM podcast_generation_profiles WHERE id = ?", (QWEN_TTS_PROFILE_ID,))
    store.conn.commit()
    store.conn.execute("PRAGMA user_version = 48")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    profiles = migrated.podcast_generation_profiles()
    assert len(profiles) == 1
    assert profiles[0]["id"] == VOLCENGINE_PODCAST_PROFILE_ID
    assert bool(profiles[0]["is_active"]) is True
    assert migrated.conn.execute(
        "SELECT is_active FROM podcast_generation_profiles WHERE id = 'podcast-qianwen-cloud'"
    ).fetchone()["is_active"] == 0
    migrated.close()


def test_store_migrates_existing_podcast_profile_with_tos_upload_settings(tmp_path: Path):
    database = tmp_path / "podcast-tos-migration.sqlite3"
    store = Store(database)
    store.ensure_default_podcast_generation_profile()
    store.conn.execute("ALTER TABLE podcast_generation_profiles DROP COLUMN tos_bucket")
    store.conn.execute("ALTER TABLE podcast_generation_profiles DROP COLUMN tos_prefix")
    store.conn.execute("PRAGMA user_version = 49")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    profile = migrated.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)
    assert profile["tos_bucket"] == ""
    assert profile["tos_prefix"] == "hyperagent/podcasts/"
    migrated.close()


def test_store_migrates_default_qwen_tts_endpoint(tmp_path: Path):
    database = tmp_path / "qwen-tts-endpoint-migration.sqlite3"
    store = Store(database)
    store.ensure_default_podcast_generation_profile()
    store.conn.execute(
        "UPDATE podcast_generation_profiles SET base_url = 'http://127.0.0.1:8000' WHERE id = ?",
        (QWEN_TTS_PROFILE_ID,),
    )
    store.conn.execute("PRAGMA user_version = 59")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    assert migrated.podcast_generation_profile(QWEN_TTS_PROFILE_ID)["base_url"] == QWEN_TTS_DEFAULT_BASE_URL
    migrated.close()


def test_store_updates_only_legacy_default_tos_prefix_to_hyperagent(tmp_path: Path):
    database = tmp_path / "podcast-tos-prefix-brand.sqlite3"
    store = Store(database)
    profile = store.ensure_default_podcast_generation_profile()
    store.conn.execute(
        "UPDATE podcast_generation_profiles SET tos_prefix = 'hydroagent/podcasts/' WHERE id = ?",
        (PODCAST_GENERATION_PROFILE_ID,),
    )
    store.conn.execute("PRAGMA user_version = 50")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    assert migrated.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)["tos_prefix"] == "hyperagent/podcasts/"
    migrated.save_podcast_generation_profile({**migrated.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID), "tos_prefix": "custom/archive/"})
    migrated.conn.execute("PRAGMA user_version = 50")
    migrated.conn.commit()
    migrated.close()

    reopened = Store(database)
    assert reopened.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)["tos_prefix"] == "custom/archive/"
    reopened.close()


def test_audio_generation_settings_support_qwen_and_keep_api_keys_protected(tmp_path: Path):
    store = Store(tmp_path / "podcast-settings.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    assert profile["provider"] == "bytedance"
    assert profile["id"] == PODCAST_GENERATION_PROFILE_ID
    assert profile["model_ids"] == [VOLCENGINE_PODCAST_DEFAULT_MODEL]
    assert profile["tos_bucket"] == ""
    assert profile["tos_prefix"] == "hyperagent/podcasts/"
    with pytest.raises(ValueError, match="Choose Volcengine Seed-Audio or Qwen3-TTS"):
        PodcastGenerationSettingsRequest(provider="qianwen_cloud")

    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    register_local_podcast_generation_routes(
        app,
        store=store,
        env_store=env_store,
        runtime_write_token="runtime-token",
        runtime_write_token_header="X-Runtime-Token",
    )
    client = TestClient(app)
    saved = client.put(
        "/podcast-generation-settings",
        headers={"X-Runtime-Token": "runtime-token"},
        json={
            "provider": "bytedance",
            "id": VOLCENGINE_PODCAST_PROFILE_ID,
            "name": "Seed-Audio 播客生成",
            "base_url": VOLCENGINE_PODCAST_DEFAULT_BASE_URL,
            "model": VOLCENGINE_PODCAST_DEFAULT_MODEL,
            "model_ids": [VOLCENGINE_PODCAST_DEFAULT_MODEL],
            "tos_bucket": "hyperagent-video-test",
            "tos_prefix": "podcast/local-inputs/",
            "api_key": "secret-ark-key",
            "is_active": True,
        },
    )
    assert saved.status_code == 200
    assert "secret-ark-key" not in saved.text
    assert saved.json()["api_key_configured"] is True
    assert saved.json()["tos_bucket"] == "hyperagent-video-test"
    assert saved.json()["tos_prefix"] == "podcast/local-inputs/"
    assert env_store.value(PODCAST_GENERATION_API_KEY_ENV) == "secret-ark-key"
    assert store.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)["tos_bucket"] == "hyperagent-video-test"
    key = client.get(
        f"/podcast-generation-settings/{PODCAST_GENERATION_PROFILE_ID}/api-key",
        headers={"X-Runtime-Token": "runtime-token"},
    )
    assert key.json() == {"api_key": "secret-ark-key"}
    qwen = client.put(
        "/podcast-generation-settings",
        headers={"X-Runtime-Token": "runtime-token"},
        json={
            "provider": "qwen3_tts",
            "id": QWEN_TTS_PROFILE_ID,
            "name": "Qwen3-TTS narration",
            "base_url": QWEN_TTS_DEFAULT_BASE_URL,
            "model": QWEN_TTS_DEFAULT_MODEL,
            "model_ids": [QWEN_TTS_DEFAULT_MODEL],
            "transport_mode": "direct",
            "proxy_url": "",
            "tos_bucket": "",
            "tos_prefix": "",
            "is_active": True,
        },
    )
    assert qwen.status_code == 200
    assert qwen.json()["api_key_configured"] is False
    assert store.active_podcast_generation_profile()["provider"] == "qwen3_tts"
    assert env_store.value(QWEN_TTS_API_KEY_ENV) == ""
    assert client.post(
        f"/podcast-generation-settings/{QWEN_TTS_PROFILE_ID}/activate",
        headers={"X-Runtime-Token": "runtime-token"},
    ).status_code == 200
    store.close()


def test_qwen_tts_provider_uses_openai_speech_endpoint_and_optional_auth(tmp_path: Path, monkeypatch):
    client = FakeClient(response_content=MP3_BYTES, response_headers={"x-request-id": "qwen-request"})
    monkeypatch.setattr(podcast_generation_module, "model_http_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr(podcast_generation_module, "_probe_podcast_audio_duration", lambda _content, _suffix: 2_500)
    monkeypatch.setattr(podcast_generation_module, "_validate_podcast_audio", lambda *_args, **_kwargs: None)
    profile = {
        "base_url": QWEN_TTS_DEFAULT_BASE_URL,
        "model": QWEN_TTS_DEFAULT_MODEL,
        "transport_mode": "direct",
        "proxy_url": "",
    }
    result = Qwen3TTSProvider().generate(
        profile=profile,
        api_key="",
        request=PodcastGenerationInput(
            engine="qwen3_tts",
            prompt="欢迎收听本期节目。",
            voice_instructions="温和、自然，语速稍慢。",
        ),
    )

    endpoint, arguments = client.post_calls[0]
    assert endpoint == f"{QWEN_TTS_DEFAULT_BASE_URL}/audio/speech"
    assert arguments["json"] == {
        "model": QWEN_TTS_DEFAULT_MODEL,
        "input": "欢迎收听本期节目。",
        "response_format": "mp3",
        "speed": 1,
        "pitch": 1,
        "stream": False,
        "instruct": "温和、自然，语速稍慢。",
    }
    assert "Authorization" not in arguments["headers"]
    assert result.duration_ms == 2_500
    assert result.request_id == "qwen-request"
    assert result.artifacts[0].content == MP3_BYTES


def test_podcast_tool_can_select_qwen_for_spoken_narration(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "qwen-podcast-tool.sqlite3")
    store.ensure_default_podcast_generation_profile()
    observed = {}

    def fake_generate(self, **arguments):
        observed.update(arguments)
        return GeneratedPodcast(
            (GeneratedArtifact("audio", MP3_BYTES, "speech.mp3", "audio/mpeg", duration_ms=4_000),),
            4_000,
            "qwen-tool-request",
        )

    monkeypatch.setattr(Qwen3TTSProvider, "generate", fake_generate)
    project = tmp_path / "project"
    project.mkdir()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
    )
    result = bundle.tools[0].invoke({
        "engine": "qwen3_tts",
        "prompt": "欢迎收听本期节目。",
        "voice_instructions": "温和、自然。",
    })

    assert result["ok"] is True
    assert result["provider"] == "qwen3_tts"
    assert result["model"] == QWEN_TTS_DEFAULT_MODEL
    assert observed["profile"]["provider"] == "qwen3_tts"
    assert observed["request"].voice_instructions == "温和、自然。"
    assert observed["request"].prompt == "欢迎收听本期节目。"
    store.close()


def test_podcast_tool_bills_actual_duration_and_saves_seed_audio_result(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "podcast-tool.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "ark-test-key")
    observed = {}

    def fake_generate(self, **arguments):
        observed.update(arguments)
        return GeneratedPodcast(
            (GeneratedArtifact("audio", MP3_BYTES, "audio.mp3", "audio/mpeg", duration_ms=63_240),),
            63_240,
            "request-1",
        )

    monkeypatch.setattr(VolcenginePodcastProvider, "generate", fake_generate)

    class Meter:
        def __init__(self):
            self.reservations = []
            self.settlements = []
            self.releases = []

        def reserve_native(self, category, quantity, *, provider, model):
            value = (category, quantity, provider, model)
            self.reservations.append(value)
            return value

        def settle_native(self, reservation, quantity, *, note):
            self.settlements.append((reservation, quantity, note))
            return True

        def release(self, reservation):
            self.releases.append(reservation)

    meter = Meter()
    project = tmp_path / "project"
    project.mkdir()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
        web_runtime=True,
        billing_meter=meter,
    )
    result = bundle.tools[0].invoke({"prompt": "两位主持人讨论茶文化。", "target_duration_seconds": 90})
    assert result["ok"] is True
    assert result["audio_paths"][0].startswith("generated/podcasts/audio/")
    assert result["audio_paths"][0].endswith(".mp3")
    assert (project / result["audio_paths"][0]).read_bytes() == MP3_BYTES
    assert result["duration_seconds"] == 63.24
    assert meter.reservations == [("podcast_generation", 90_000, "bytedance", VOLCENGINE_PODCAST_DEFAULT_MODEL)]
    assert meter.settlements == [(meter.reservations[0], 63_240, "Seed-Audio text_to_audio 用量")]
    assert meter.releases == []
    assert observed["request"].mode == "text_to_audio"
    assert observed["request"].output_format == "mp3"
    store.close()


def test_podcast_default_duration_is_sent_to_seed_audio_and_reserved(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "podcast-default-duration.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "ark-test-key")
    observed = {}

    def fake_generate(self, **arguments):
        observed.update(arguments)
        return GeneratedPodcast((GeneratedArtifact("audio", MP3_BYTES, "audio.mp3", "audio/mpeg", duration_ms=5_000),), 5_000, "default-duration")

    monkeypatch.setattr(VolcenginePodcastProvider, "generate", fake_generate)

    class Meter:
        def __init__(self):
            self.reservations = []

        def reserve_native(self, category, quantity, *, provider, model):
            self.reservations.append(quantity)
            return object()

        def settle_native(self, *_args, **_kwargs):
            return True

        def release(self, _reservation):
            raise AssertionError("Successful usage should not be released")

    project = tmp_path / "project"
    project.mkdir()
    meter = Meter()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
        web_runtime=True,
        billing_meter=meter,
    )
    result = bundle.tools[0].invoke({"prompt": "主持人：欢迎收听。"})
    assert result["ok"] is True
    assert meter.reservations == [60_000]
    assert observed["request"].target_duration_seconds == 60
    assert "目标时长约 60 秒" in observed["request"].prompt
    store.close()


def test_podcast_tool_resolves_local_video_and_passes_it_to_seed_audio_provider(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "podcast-local-video-tool.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True, "tos_bucket": "hyperagent-video-test"})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "ark-test-key")
    resolved_video = LocalVideo(b"validated-local-video", "sample.mp4")
    resolver_calls = []

    def fake_resolve(reference, **kwargs):
        resolver_calls.append((reference, kwargs["allow_external_absolute_paths"]))
        return resolved_video

    provider_calls = {}

    def fake_generate(self, **arguments):
        provider_calls.update(arguments)
        return GeneratedPodcast(
            (GeneratedArtifact("audio", MP3_BYTES, "audio.mp3", "audio/mpeg", duration_ms=5_000),),
            5_000,
            "local-video-request",
        )

    monkeypatch.setattr("app.podcast_generation._resolve_local_video", fake_resolve)
    monkeypatch.setattr(VolcenginePodcastProvider, "generate", fake_generate)
    project = tmp_path / "project"
    project.mkdir()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
        attachments=(),
        attachment_service=None,
    )
    result = bundle.tools[0].invoke({
        "mode": "video_dubbing",
        "source_video": "G:/Videos/sample.mp4",
        "target_language": "en",
    })
    assert result["ok"] is True
    assert resolver_calls == [("G:/Videos/sample.mp4", True)]
    assert provider_calls["local_video"] is resolved_video
    assert provider_calls["request"].source_video == "G:/Videos/sample.mp4"
    store.close()


def test_optional_local_cover_video_is_separate_from_provider_video(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "podcast-video.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "ark-test-key")
    monkeypatch.setattr(
        VolcenginePodcastProvider,
        "generate",
        lambda self, **_arguments: GeneratedPodcast(
            (GeneratedArtifact("audio", AUDIO_BYTES, "audio.wav", "audio/wav", duration_ms=10_000),),
            10_000,
            "request-cover",
        ),
    )
    rendered = {}

    def render_video(**arguments):
        rendered.update(arguments)
        return "generated/podcasts/video/local-cover.mp4"

    monkeypatch.setattr("app.podcast_generation._render_podcast_video", render_video)
    project = tmp_path / "project"
    project.mkdir()
    bundle = create_podcast_generation_tool_bundle(store=store, project=SimpleNamespace(canonical_path=str(project)))
    result = bundle.tools[0].invoke({"prompt": "主持人：欢迎收听。", "local_video": "cover_waveform"})
    assert result["ok"] is True
    assert result["video_paths"] == ["generated/podcasts/video/local-cover.mp4"]
    assert result["artifacts"][1]["kind"] == "cover_waveform_video"
    assert rendered["duration_ms"] == 10_000
    store.close()


def test_cancelled_podcast_tool_returns_structured_error(tmp_path: Path):
    store = Store(tmp_path / "podcast-cancel.sqlite3")
    project = tmp_path / "project"
    project.mkdir()
    event = threading.Event()
    event.set()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
        cancel_event=event,
    )
    assert bundle.tools[0].invoke({"prompt": "测试台词。"}) == {
        "ok": False,
        "error": {"code": "generation_cancelled", "message": "Audio generation was canceled."},
    }
    store.close()


def test_bundled_font_and_podcast_agent_are_registered(tmp_path: Path):
    assert PODCAST_GENERATION_FONT_PATH.is_file()
    assert _resolve_font(48).getbbox("春日散步，播客封面")[2] > 0
    store = Store(tmp_path / "podcast-agent.sqlite3")
    service = RuntimeService(store)
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    agent = AgentManager(tmp_path / "data", distribution_root).resolve("podcast-creator")
    assert PODCAST_GENERATION_CAPABILITY in service.builtin_tool_catalog.capabilities
    assert agent.builtin_capability_refs == (PODCAST_GENERATION_CAPABILITY,)
    assert "video_dubbing" in agent.instructions
    assert "absolute local paths" in agent.instructions
    store.close()
