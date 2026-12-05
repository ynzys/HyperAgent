from __future__ import annotations

import base64
import socket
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
    GeneratedPodcast,
    PodcastGenerationError,
    QwenCloudPodcastProvider,
    _resolve_font,
    create_podcast_generation_tool_bundle,
    podcast_generation_endpoint,
    podcast_generation_request,
    validate_podcast_generation_base_url,
)
from app.podcast_generation_settings import PodcastGenerationSettingsRequest, register_local_podcast_generation_routes
from app.tooling import BUILTIN_TOOL_SOURCE
from app.attachments.file_validation import InvalidFile


AUDIO_BYTES = b"ID3podcast-audio-bytes"


class FakeResponse:
    def __init__(self, payload=None, *, content=None, status_code=200):
        self.payload = payload
        self.content = content
        self.status_code = status_code
        self.is_error = status_code >= 400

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
    def __init__(self, payload=None, *, audio_bytes=AUDIO_BYTES):
        self.payload = payload
        self.audio_bytes = audio_bytes
        self.post_calls = []
        self.stream_calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        return FakeResponse(self.payload)

    def stream(self, method, url, **kwargs):
        self.stream_calls.append((method, url, kwargs))
        return FakeResponse(content=self.audio_bytes)


@pytest.fixture(autouse=True)
def stub_podcast_media(monkeypatch):
    monkeypatch.setattr("app.podcast_generation.validate_audio_video", lambda *_args, **_kwargs: ("audio/mpeg", len(AUDIO_BYTES)))
    monkeypatch.setattr(
        "app.podcast_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("93.184.216.34", 443))],
    )


def test_podcast_endpoint_and_request_support_ordered_reference_audio():
    assert podcast_generation_endpoint(PODCAST_GENERATION_DEFAULT_BASE_URL) == (
        "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/audio/tts/SpeechSynthesizer"
    )
    assert podcast_generation_endpoint(
        "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/audio/tts/SpeechSynthesizer"
    ) == "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/audio/tts/SpeechSynthesizer"
    request = podcast_generation_request(
        model=PODCAST_GENERATION_DEFAULT_MODEL,
        prompt="@voice1 说：欢迎收听。",
        reference_audios=(
            SimpleNamespace(content=b"first", media_type="audio/wav"),
            SimpleNamespace(content=b"second", media_type="audio/mpeg"),
        ),
    )
    assert request["model"] == "qwen-audio-3.1-tts-next"
    assert request["input"]["text_prompt"] == "@voice1 说：欢迎收听。"
    assert request["input"]["format"] == "mp3"
    assert request["input"]["references"] == [
        {"audio_data": "data:audio/wav;base64,Zmlyc3Q="},
        {"audio_data": "data:audio/mpeg;base64,c2Vjb25k"},
    ]


def test_podcast_api_endpoint_requires_tls_except_loopback_development():
    assert validate_podcast_generation_base_url(PODCAST_GENERATION_DEFAULT_BASE_URL) == PODCAST_GENERATION_DEFAULT_BASE_URL
    assert podcast_generation_endpoint("http://127.0.0.1:8123") == (
        "http://127.0.0.1:8123/api/v1/services/audio/tts/SpeechSynthesizer"
    )
    assert podcast_generation_endpoint("http://localhost:8123") == (
        "http://localhost:8123/api/v1/services/audio/tts/SpeechSynthesizer"
    )
    with pytest.raises(ValueError, match="must use HTTPS"):
        validate_podcast_generation_base_url("http://podcast.example.test")
    with pytest.raises(ValueError, match="must use HTTPS"):
        PodcastGenerationSettingsRequest(base_url="http://podcast.example.test")


def test_bundled_font_can_draw_simplified_chinese_podcast_title():
    assert PODCAST_GENERATION_FONT_PATH.is_file()
    font = _resolve_font(48)
    assert font.getbbox("春日散步，播客封面")[2] > 0


def test_qwen_provider_submits_downloads_and_reports_actual_duration(monkeypatch):
    client = FakeClient({
        "request_id": "podcast-req-1",
        "output": {"audio": {"url": "https://g-adoc.alcasset.com/podcast.mp3", "duration": 63.24}},
        "usage": {"duration": 63},
    })
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: client)

    result = QwenCloudPodcastProvider().generate(
        profile={"base_url": PODCAST_GENERATION_DEFAULT_BASE_URL, "model": PODCAST_GENERATION_DEFAULT_MODEL, "transport_mode": "direct"},
        api_key="podcast-key",
        prompt="Two hosts discuss the history of tea.",
    )

    assert result.content == AUDIO_BYTES
    assert result.duration_ms == 63_240
    assert result.request_id == "podcast-req-1"
    assert client.post_calls[0][0] == (
        "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/audio/tts/SpeechSynthesizer"
    )
    assert client.post_calls[0][1]["headers"]["Authorization"] == "Bearer podcast-key"
    assert client.post_calls[0][1]["json"]["input"]["format"] == "mp3"
    assert client.stream_calls[0][1] == "https://g-adoc.alcasset.com/podcast.mp3"


def test_store_migrates_only_the_old_podcast_default_endpoint(tmp_path: Path):
    database = tmp_path / "state.sqlite3"
    store = Store(database)
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "base_url": "https://maas.qianwenaiapi.com"})
    store.conn.execute("PRAGMA user_version = 44")
    store.close()

    migrated = Store(database)
    assert migrated.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)["base_url"] == PODCAST_GENERATION_DEFAULT_BASE_URL
    profile = migrated.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)
    custom_endpoint = "https://podcast.example.test"
    migrated.save_podcast_generation_profile({**profile, "base_url": custom_endpoint})
    migrated.conn.execute("PRAGMA user_version = 44")
    migrated.close()

    reopened = Store(database)
    assert reopened.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)["base_url"] == custom_endpoint
    reopened.close()


def test_qwen_provider_rejects_invalid_download_origins(monkeypatch):
    with pytest.raises(PodcastGenerationError, match="trusted download domains"):
        from app.podcast_generation import _safe_podcast_audio_url

        _safe_podcast_audio_url("https://attacker.example/audio.mp3")
    monkeypatch.setattr(
        "app.podcast_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("127.0.0.1", 443))],
    )
    with pytest.raises(PodcastGenerationError, match="non-public network"):
        from app.podcast_generation import _safe_podcast_audio_url

        _safe_podcast_audio_url("https://g-adoc.alcasset.com/audio.mp3")


def test_qwen_provider_accepts_http_audio_url_on_trusted_storage_domain(monkeypatch):
    from app.podcast_generation import _safe_podcast_audio_url

    observed = {}

    def resolve(hostname, port, *, type):
        observed.update(hostname=hostname, port=port, socket_type=type)
        return [(None, None, None, None, ("93.184.216.34", port))]

    monkeypatch.setattr("app.podcast_generation.socket.getaddrinfo", resolve)
    url = "http://g-adoc.alcasset.com/podcast.mp3?signature=example"

    assert _safe_podcast_audio_url(url) == url
    assert observed == {"hostname": "g-adoc.alcasset.com", "port": 80, "socket_type": socket.SOCK_STREAM}


def test_qwen_provider_cancel_uses_podcast_error_before_sending_request(monkeypatch):
    event = threading.Event()
    event.set()
    monkeypatch.setattr("app.podcast_generation.model_http_client", lambda *_args, **_kwargs: pytest.fail("provider request should not be sent"))

    with pytest.raises(PodcastGenerationError) as captured:
        QwenCloudPodcastProvider().generate(
            profile={"base_url": PODCAST_GENERATION_DEFAULT_BASE_URL, "model": PODCAST_GENERATION_DEFAULT_MODEL},
            api_key="podcast-key",
            prompt="A short test.",
            cancel_event=event,
        )

    assert captured.value.code == "generation_cancelled"


@pytest.mark.parametrize("url", [
    "http://g-adoc.alcasset.com:8080/podcast.mp3",
    "https://g-adoc.alcasset.com:80/podcast.mp3",
])
def test_qwen_provider_rejects_nonstandard_audio_url_ports(url):
    from app.podcast_generation import _safe_podcast_audio_url

    with pytest.raises(PodcastGenerationError, match="unsafe port"):
        _safe_podcast_audio_url(url)


def test_podcast_profile_defaults_and_api_key_route(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(PODCAST_GENERATION_API_KEY_ENV, raising=False)
    store = Store(tmp_path / "state.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    assert profile["id"] == PODCAST_GENERATION_PROFILE_ID
    assert profile["model_ids"] == [PODCAST_GENERATION_DEFAULT_MODEL]
    assert not profile["is_active"]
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
            "id": PODCAST_GENERATION_PROFILE_ID,
            "provider": "qianwen_cloud",
            "name": "千问云播客",
            "base_url": PODCAST_GENERATION_DEFAULT_BASE_URL,
            "model": PODCAST_GENERATION_DEFAULT_MODEL,
            "model_ids": [PODCAST_GENERATION_DEFAULT_MODEL],
            "transport_mode": "direct",
            "proxy_url": "",
            "api_key": "secret-podcast-key",
            "is_active": True,
        },
    )
    assert saved.status_code == 200
    assert "secret-podcast-key" not in saved.text
    assert saved.json()["api_key_configured"] is True
    assert env_store.value(PODCAST_GENERATION_API_KEY_ENV) == "secret-podcast-key"
    key = client.get(
        f"/podcast-generation-settings/{PODCAST_GENERATION_PROFILE_ID}/api-key",
        headers={"X-Runtime-Token": "runtime-token"},
    )
    assert key.json() == {"api_key": "secret-podcast-key"}
    store.close()


def test_podcast_tool_bills_actual_audio_duration_and_saves_result(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "state.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "podcast-test-key")
    observed = {}

    def fake_generate(self, **arguments):
        observed.update(arguments)
        return GeneratedPodcast(AUDIO_BYTES, 63_240, "request-1")

    monkeypatch.setattr(QwenCloudPodcastProvider, "generate", fake_generate)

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

    result = bundle.tools[0].invoke({
        "prompt": "Two hosts talk about tea.",
        "output": "audio",
        "target_duration_seconds": 90,
    })

    assert result["ok"] is True
    assert result["audio_path"].startswith("generated/podcasts/audio/")
    assert result["audio_path"].endswith(".mp3")
    assert (project / result["audio_path"]).read_bytes() == AUDIO_BYTES
    assert result["duration_seconds"] == 63.24
    assert result["cover_image_used"] is False
    assert result["cover_image_reference"] is None
    assert meter.reservations == [("podcast_generation", 90_000, "qianwen_cloud", PODCAST_GENERATION_DEFAULT_MODEL)]
    assert meter.settlements == [(meter.reservations[0], 63_240, "播客生成用量")]
    assert meter.releases == []
    store.close()


def test_cancelled_podcast_tool_returns_structured_error(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    project = tmp_path / "project"
    project.mkdir()
    event = threading.Event()
    event.set()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
        cancel_event=event,
    )

    result = bundle.tools[0].invoke({"prompt": "A short test."})

    assert result == {
        "ok": False,
        "error": {"code": "generation_cancelled", "message": "Podcast generation was canceled."},
    }
    store.close()


@pytest.mark.parametrize(("output", "expected_ok"), [("video", False), ("both", True)])
def test_video_render_failure_reports_partial_artifacts_truthfully(tmp_path: Path, monkeypatch, output: str, expected_ok: bool):
    store = Store(tmp_path / "state.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "podcast-test-key")
    monkeypatch.setattr(
        QwenCloudPodcastProvider,
        "generate",
        lambda self, **arguments: GeneratedPodcast(AUDIO_BYTES, 10_000, "request-render-failure"),
    )
    cover = SimpleNamespace(content=b"cover", media_type="image/jpeg")
    monkeypatch.setattr("app.podcast_generation._resolve_reference_images", lambda *_args, **_kwargs: (cover,))

    def fail_render(**_arguments):
        raise PodcastGenerationError("video_render_failed", "FFmpeg render failed")

    monkeypatch.setattr("app.podcast_generation._render_podcast_video", fail_render)
    project = tmp_path / "project"
    project.mkdir()
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
    )

    result = bundle.tools[0].invoke({
        "prompt": "A short test.",
        "output": output,
        "target_duration_seconds": 10,
        "cover_image": "cover.jpg",
    })

    assert result["ok"] is expected_ok
    assert result["partial"] is True
    assert result["video_path"] is None
    assert result["video_error"] == {"code": "video_render_failed", "message": "FFmpeg render failed"}
    assert result["cover_image_used"] is False
    assert result["cover_image_reference"] is None
    assert result["audio_path"] and (project / result["audio_path"]).read_bytes() == AUDIO_BYTES
    if output == "video":
        assert result["error"] == result["video_error"]
    else:
        assert result["media_type"] == "audio/mpeg"
    store.close()


def test_podcast_video_result_reports_the_cover_that_was_resolved(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "state.sqlite3")
    profile = store.ensure_default_podcast_generation_profile()
    store.save_podcast_generation_profile({**profile, "is_active": True})
    monkeypatch.setenv(PODCAST_GENERATION_API_KEY_ENV, "podcast-test-key")
    monkeypatch.setattr(
        QwenCloudPodcastProvider,
        "generate",
        lambda self, **arguments: GeneratedPodcast(AUDIO_BYTES, 10_000, "request-cover"),
    )
    cover_image = tmp_path / "project" / "generated" / "images" / "封面.jpg"
    cover_image.parent.mkdir(parents=True)
    cover_image.write_bytes(b"cover")
    resolved_cover = SimpleNamespace(content=b"normalized-cover", media_type="image/jpeg")
    monkeypatch.setattr("app.podcast_generation._resolve_reference_images", lambda *_args, **_kwargs: (resolved_cover,))
    observed = {}

    def render_video(**arguments):
        observed.update(arguments)
        return "generated/podcasts/video/podcast-cover.mp4"

    monkeypatch.setattr("app.podcast_generation._render_podcast_video", render_video)
    project = cover_image.parents[2]
    bundle = create_podcast_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
    )

    result = bundle.tools[0].invoke({
        "prompt": "A short podcast.",
        "output": "video",
        "target_duration_seconds": 10,
        "cover_image": "generated/images/封面.jpg",
    })

    assert result["ok"] is True
    assert result["video_path"] == "generated/podcasts/video/podcast-cover.mp4"
    assert result["cover_image_used"] is True
    assert result["cover_image_reference"] == "generated/images/封面.jpg"
    assert result["media_type"] is None
    assert observed["cover"] is resolved_cover
    store.close()


def test_podcast_creator_agent_and_capability_are_registered(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    service = RuntimeService(store)
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    agent = AgentManager(tmp_path / "data", distribution_root).resolve("podcast-creator")
    assert PODCAST_GENERATION_CAPABILITY in service.builtin_tool_catalog.capabilities
    assert agent.builtin_capability_refs == (PODCAST_GENERATION_CAPABILITY,)
    assert "generate_podcast" in agent.instructions
    store.close()
