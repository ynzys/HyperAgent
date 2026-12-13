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
from app.video_generation import (
    BYTEDANCE_VIDEO_DEFAULT_MODELS,
    BYTEDANCE_VIDEO_PROFILE_ID,
    GOOGLE_VIDEO_DEFAULT_MODEL,
    GOOGLE_VIDEO_PROFILE_ID,
    QIANWEN_VIDEO_DEFAULT_MODELS,
    QIANWEN_VIDEO_PROFILE_ID,
    ByteDanceArkVideoProvider,
    GoogleGeminiVideoProvider,
    QianwenCloudVideoProvider,
    ReferenceImage,
    VideoGenerationError,
    VideoGenerationInput,
    GOOGLE_VIDEO_API_KEY_ENV,
    create_video_generation_tool_bundle,
    _write_generated_video,
    bytedance_video_endpoint,
    google_video_endpoint,
    google_video_request,
    qianwen_video_endpoint,
    GeneratedVideo,
    VIDEO_GENERATION_CAPABILITY,
    _safe_video_url,
)
from app.attachments.file_validation import InvalidFile
from app.video_generation_settings import register_local_video_generation_routes


VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42isom"


@pytest.fixture(autouse=True)
def stub_video_media_validation(monkeypatch):
    monkeypatch.setattr(
        "app.video_generation.validate_audio_video",
        lambda path, _name: ("video/mp4", path.stat().st_size),
    )
    monkeypatch.setattr(
        "app.video_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("93.184.216.34", 443))],
    )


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
    def __init__(self, *, post_payload=None, task_payload=None, video_url=None, video_bytes=VIDEO_BYTES):
        self.post_payload = post_payload
        self.task_payload = task_payload
        self.video_url = video_url
        self.video_bytes = video_bytes
        self.post_calls = []
        self.get_calls = []
        self.stream_calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        return FakeResponse(self.post_payload)

    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        return FakeResponse(self.task_payload)

    def stream(self, method, url, **kwargs):
        self.stream_calls.append((method, url, kwargs))
        return FakeResponse(content=self.video_bytes)


def test_video_profile_defaults_are_isolated_and_keep_user_model_lists(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    profiles = store.ensure_default_video_generation_profiles()
    by_id = {profile["id"]: profile for profile in profiles}

    assert set(by_id) == {GOOGLE_VIDEO_PROFILE_ID, QIANWEN_VIDEO_PROFILE_ID, BYTEDANCE_VIDEO_PROFILE_ID}
    assert by_id[GOOGLE_VIDEO_PROFILE_ID]["model"] == GOOGLE_VIDEO_DEFAULT_MODEL
    assert by_id[QIANWEN_VIDEO_PROFILE_ID]["model_ids"] == list(QIANWEN_VIDEO_DEFAULT_MODELS)
    assert by_id[BYTEDANCE_VIDEO_PROFILE_ID]["model_ids"] == list(BYTEDANCE_VIDEO_DEFAULT_MODELS)
    assert bool(by_id[GOOGLE_VIDEO_PROFILE_ID]["is_active"]) is True
    assert bool(by_id[QIANWEN_VIDEO_PROFILE_ID]["is_active"]) is False
    assert bool(by_id[BYTEDANCE_VIDEO_PROFILE_ID]["is_active"]) is False

    bytedance = by_id[BYTEDANCE_VIDEO_PROFILE_ID]
    bytedance["model_ids"] = ["custom-seedance"]
    bytedance["model"] = "custom-seedance"
    store.save_video_generation_profile(bytedance)
    store.ensure_default_video_generation_profiles()

    assert store.video_generation_profile(BYTEDANCE_VIDEO_PROFILE_ID)["model_ids"] == ["custom-seedance"]


def test_video_generation_profile_tool_lists_safe_active_configuration(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    store.ensure_default_video_generation_profiles()
    profile = store.video_generation_profile(QIANWEN_VIDEO_PROFILE_ID)
    profile.update({
        "model": "happywan-prime",
        "model_ids": ["happywan-prime", "happywan"],
        "is_active": True,
    })
    store.save_video_generation_profile(profile)

    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(tmp_path)),
    )
    profiles_tool = next(tool for tool in bundle.tools if tool.name == "list_video_generation_profiles")
    result = profiles_tool.invoke({})

    assert result["active_profile"] == {
        "id": QIANWEN_VIDEO_PROFILE_ID,
        "provider": "qianwen_cloud",
        "name": "千问云 Wan 视频生成",
        "endpoint": "https://cn-beijing.maas.qianwenaiapi.com/api/v1",
        "model": "happywan-prime",
        "model_ids": ["happywan-prime", "happywan"],
        "is_active": True,
    }
    assert "api_key_env" not in str(result)
    assert "api_key" not in str(result)
    assert profiles_tool.name not in bundle.approval_tool_names

    store.close()


def test_video_generation_profile_tool_redacts_credentials_from_endpoint(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "state.sqlite3")
    store.ensure_default_video_generation_profiles()
    profiles = store.video_generation_profiles()
    profiles[0]["base_url"] = "https://user:password@example.com/api?token=secret#private"
    monkeypatch.setattr(store, "video_generation_profiles", lambda: profiles)

    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(tmp_path)),
    )
    profiles_tool = next(tool for tool in bundle.tools if tool.name == "list_video_generation_profiles")
    result = profiles_tool.invoke({})

    assert result["profiles"][0]["endpoint"] == "https://example.com/api"
    assert "user" not in str(result)
    assert "password" not in str(result)
    assert "secret" not in str(result)

    bundle.close()
    store.close()


def test_video_endpoints_and_google_request_defaults():
    assert google_video_endpoint("https://generativelanguage.googleapis.com") == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert qianwen_video_endpoint("https://cn-beijing.maas.qianwenaiapi.com") == "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/video-generation/video-synthesis"
    assert qianwen_video_endpoint("https://maas.qianwenaiapi.com/compatible-mode/v1") == "https://maas.qianwenaiapi.com/api/v1/services/aigc/video-generation/video-synthesis"
    assert bytedance_video_endpoint("https://ark.cn-beijing.volces.com/api/v3") == "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks"

    request = google_video_request(
        model="gemini-omni-1.2-flash",
        prompt="A small boat on a calm lake at sunrise.",
        aspect_ratio="16:9",
        duration=10,
        resolution="720p",
    )
    assert request["response_format"] == {
        "type": "video",
        "aspect_ratio": "16:9",
        "duration": "10s",
        "resolution": "720p",
    }
    assert request["background"] is False
    assert request["store"] is False
    assert request["stream"] is False


def test_qianwen_video_input_accepts_and_sends_adaptive_ratio(monkeypatch):
    arguments = VideoGenerationInput.model_validate({
        "prompt": "A cat running across a moonlit rooftop.",
        "aspect_ratio": "adaptive",
        "duration": 5,
        "resolution": "480p",
    })
    client = FakeClient(
        post_payload={"output": {"task_id": "qwen-adaptive"}},
        task_payload={"output": {
            "task_status": "SUCCEEDED",
            "video_url": "https://dashscope-result.oss-cn-beijing.aliyuncs.com/video.mp4",
            "duration": 5,
        }},
    )
    monkeypatch.setattr("app.video_generation.model_http_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr("app.video_generation.time.sleep", lambda _seconds: None)

    QianwenCloudVideoProvider().generate(
        profile={"base_url": "https://cn-beijing.maas.qianwenaiapi.com", "model": "wan3.0-video-prime", "transport_mode": "direct"},
        api_key="test-key",
        prompt=arguments.prompt,
        aspect_ratio=arguments.aspect_ratio,
        duration=arguments.duration,
        resolution=arguments.resolution,
    )

    assert client.post_calls[0][1]["json"]["parameters"] == {
        "ratio": "adaptive",
        "duration": 5,
        "resolution": "480P",
    }


def test_google_video_provider_decodes_interaction_video(monkeypatch):
    client = FakeClient(post_payload={"status": "completed", "steps": [{
        "type": "model_output",
        "content": [{"type": "video", "data": base64.b64encode(VIDEO_BYTES).decode("ascii")}],
    }]})
    monkeypatch.setattr("app.video_generation.model_http_client", lambda *_args, **_kwargs: client)

    generated = GoogleGeminiVideoProvider().generate(
        profile={"base_url": "https://generativelanguage.googleapis.com", "model": "gemini-omni-1.2-flash"},
        api_key="test-key",
        prompt="A calm lake at sunrise.",
        aspect_ratio="16:9",
        duration=10,
        resolution="720p",
    )

    assert generated.content == VIDEO_BYTES
    assert generated.duration is None
    assert client.post_calls[0][0] == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert client.post_calls[0][1]["headers"]["x-goog-api-key"] == "test-key"


def test_google_video_provider_sends_inline_reference_image(monkeypatch):
    client = FakeClient(post_payload={"status": "completed", "steps": [{
        "type": "model_output",
        "content": [{"type": "video", "data": base64.b64encode(VIDEO_BYTES).decode("ascii")}],
    }]})
    monkeypatch.setattr("app.video_generation.model_http_client", lambda *_args, **_kwargs: client)
    image = ReferenceImage(b"image-bytes", "image/png")

    GoogleGeminiVideoProvider().generate(
        profile={"base_url": "https://generativelanguage.googleapis.com", "model": "gemini-omni-1.2-flash"},
        api_key="test-key",
        prompt="Animate the subject gently.",
        aspect_ratio="16:9",
        duration=5,
        resolution="720p",
        reference_images=(image,),
    )

    image_part = client.post_calls[0][1]["json"]["input"][1]
    assert image_part == {
        "type": "image",
        "data": base64.b64encode(b"image-bytes").decode("ascii"),
        "mime_type": "image/png",
    }


def test_qianwen_video_provider_sends_reference_image_as_img_url(monkeypatch):
    client = FakeClient(
        post_payload={"output": {"task_id": "qwen-image-video"}},
        task_payload={"output": {
            "task_status": "SUCCEEDED",
            "video_url": "https://dashscope-result.oss-cn-beijing.aliyuncs.com/video.mp4",
            "duration": 5,
        }},
    )
    monkeypatch.setattr("app.video_generation.model_http_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr("app.video_generation.time.sleep", lambda _seconds: None)

    QianwenCloudVideoProvider().generate(
        profile={"base_url": "https://cn-beijing.maas.qianwenaiapi.com", "model": "wan3.0-video", "transport_mode": "direct"},
        api_key="test-key",
        prompt="Animate the subject gently.",
        aspect_ratio="adaptive",
        duration=5,
        resolution="480p",
        reference_images=(ReferenceImage(b"image-bytes", "image/png"),),
    )

    assert client.post_calls[0][1]["json"]["input"]["img_url"] == "data:image/png;base64,aW1hZ2UtYnl0ZXM="


def test_bytedance_video_provider_sends_reference_image_url_content(monkeypatch):
    client = FakeClient(
        post_payload={"id": "ark-image-video"},
        task_payload={"status": "succeeded", "content": {"video_url": "https://tos-cn-beijing.volces.com/video.mp4"}, "duration": 5},
    )
    monkeypatch.setattr("app.video_generation.model_http_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr("app.video_generation.time.sleep", lambda _seconds: None)

    ByteDanceArkVideoProvider().generate(
        profile={"base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seedance-2-5-260628", "transport_mode": "direct"},
        api_key="test-key",
        prompt="Animate the subject gently.",
        aspect_ratio="16:9",
        duration=5,
        resolution="720p",
        reference_images=(ReferenceImage(b"image-bytes", "image/png"),),
    )

    image_part = client.post_calls[0][1]["json"]["content"][1]
    assert image_part == {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64,aW1hZ2UtYnl0ZXM="},
    }


def test_video_tool_resolves_project_image_reference(tmp_path: Path, monkeypatch):
    from PIL import Image

    store = Store(tmp_path / "foundation.sqlite3")
    profile = next(
        item for item in store.ensure_default_video_generation_profiles()
        if item["id"] == GOOGLE_VIDEO_PROFILE_ID
    )
    monkeypatch.setenv(profile["api_key_env"], "google-test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()
    Image.new("RGB", (2, 2), "red").save(project_root / "frame.png")
    observed = {}

    def fake_generate(self, **arguments):
        observed.update(arguments)
        return GeneratedVideo(VIDEO_BYTES, 5, "16:9", "720p")

    monkeypatch.setattr(GoogleGeminiVideoProvider, "generate", fake_generate)
    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
    )

    result = bundle.tools[0].invoke({
        "prompt": "Animate this frame.",
        "model": "google",
        "reference_images": ["frame.png"],
    })

    assert result["ok"] is True
    assert len(observed["reference_images"]) == 1
    assert observed["reference_images"][0].media_type == "image/png"
    store.close()


def test_web_google_video_generation_bills_probed_media_duration(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = next(
        item for item in store.ensure_default_video_generation_profiles()
        if item["id"] == GOOGLE_VIDEO_PROFILE_ID
    )
    monkeypatch.setenv(profile["api_key_env"], "google-test-key")
    monkeypatch.setattr(
        GoogleGeminiVideoProvider,
        "generate",
        lambda self, **_arguments: GeneratedVideo(VIDEO_BYTES, None, "16:9", "720p"),
    )
    probed_content = []

    def probe_duration(content):
        probed_content.append(content)
        return 4

    monkeypatch.setattr("app.video_generation._probe_generated_video_duration_seconds", probe_duration)

    class Meter:
        def __init__(self):
            self.reservations = []
            self.settlements = []

        def reserve_native(self, category, quantity, *, provider, model):
            reservation = {"category": category, "quantity": quantity, "provider": provider, "model": model}
            self.reservations.append(reservation)
            return reservation

        def settle_native(self, reservation, quantity, *, note):
            self.settlements.append((reservation, quantity, note))
            return True

        def release(self, _reservation):
            raise AssertionError("Successful settlement must not release its reservation")

    meter = Meter()
    project_root = tmp_path / "project"
    project_root.mkdir()
    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        web_runtime=True,
        billing_meter=meter,
    )

    result = bundle.tools[0].invoke({"prompt": "A quiet lake at sunrise.", "model": "google"})

    assert result["ok"] is True
    assert result["duration"] == 4
    assert probed_content == [VIDEO_BYTES]
    assert meter.reservations[0]["quantity"] == 5
    assert meter.settlements == [(meter.reservations[0], 4, "视频生成用量")]
    store.close()


@pytest.mark.parametrize(
    ("provider", "profile", "post_payload", "task_payload", "expected_post", "expected_poll"),
    [
        (
            QianwenCloudVideoProvider(),
            {"base_url": "https://cn-beijing.maas.qianwenaiapi.com", "model": "wan3.0-video-prime", "transport_mode": "direct"},
            {"output": {"task_id": "qwen-task"}},
            {"output": {"task_status": "SUCCEEDED", "video_url": "https://dashscope-result.oss-cn-beijing.aliyuncs.com/video.mp4", "duration": 8}},
            "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/video-generation/video-synthesis",
            "https://cn-beijing.maas.qianwenaiapi.com/api/v1/tasks/qwen-task",
        ),
        (
            ByteDanceArkVideoProvider(),
            {"base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seedance-2-5-260628", "transport_mode": "direct"},
            {"id": "ark-task"},
            {"status": "succeeded", "content": {"video_url": "https://tos-cn-beijing.volces.com/video.mp4"}, "duration": 6},
            "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks",
            "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks/ark-task",
        ),
    ],
)
def test_async_video_providers_submit_poll_download(
    monkeypatch, provider, profile, post_payload, task_payload, expected_post, expected_poll,
):
    client = FakeClient(post_payload=post_payload, task_payload=task_payload)
    monkeypatch.setattr("app.video_generation.model_http_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr("app.video_generation.time.sleep", lambda _seconds: None)

    generated = provider.generate(
        profile=profile,
        api_key="test-key",
        prompt="A calm lake at sunrise.",
        aspect_ratio="16:9",
        duration=6,
        resolution="720p",
    )

    assert generated.content == VIDEO_BYTES
    assert client.post_calls[0][0] == expected_post
    assert client.get_calls[0][0] == expected_poll
    assert client.stream_calls[0][1] == task_payload.get("output", task_payload).get("video_url") or task_payload.get("content", {}).get("video_url")


def test_generated_video_is_written_inside_project(tmp_path: Path):
    relative = _write_generated_video(tmp_path, GeneratedVideo(VIDEO_BYTES, 5, "16:9", "720p"))
    output = tmp_path / relative

    assert relative.startswith("generated/videos/video-")
    assert output.suffix == ".mp4"
    assert output.read_bytes() == VIDEO_BYTES


def test_invalid_video_payload_is_not_written(tmp_path: Path):
    with pytest.raises(VideoGenerationError, match="not a valid MP4"):
        _write_generated_video(tmp_path, GeneratedVideo(b"not-video", 5, "16:9", "720p"))
    video_dir = tmp_path / "generated" / "videos"
    assert not video_dir.exists() or not list(video_dir.glob("video-*.mp4"))


def test_generated_video_is_rejected_when_media_probe_fails(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "app.video_generation.validate_audio_video",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(InvalidFile("no readable video stream")),
    )

    with pytest.raises(VideoGenerationError, match="unreadable MP4"):
        _write_generated_video(tmp_path, GeneratedVideo(VIDEO_BYTES, 4, "16:9", "720p"))

    video_dir = tmp_path / "generated" / "videos"
    assert not video_dir.exists() or not list(video_dir.glob("video-*.mp4"))


def test_video_download_url_rejects_untrusted_domains_and_private_dns(monkeypatch):
    with pytest.raises(VideoGenerationError, match="trusted download domains"):
        _safe_video_url("https://attacker.example/video.mp4", "Qwen Cloud")

    monkeypatch.setattr(
        "app.video_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("127.0.0.1", 443))],
    )
    with pytest.raises(VideoGenerationError, match="non-public network"):
        _safe_video_url("https://dashscope-result.oss-cn-beijing.aliyuncs.com/video.mp4", "Qwen Cloud")


@pytest.mark.parametrize("resolution", ["1080p", "4k"])
def test_seedance_flash_rejects_unsupported_resolution_before_request(resolution):
    with pytest.raises(VideoGenerationError, match="480p and 720p"):
        ByteDanceArkVideoProvider().generate(
            profile={"base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seedance-2-5-flash-261115"},
            api_key="test-key",
            prompt="A calm lake at sunrise.",
            aspect_ratio="16:9",
            duration=5,
            resolution=resolution,
        )


def test_canceled_video_generation_settles_provider_usage_without_saving(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = next(
        item for item in store.ensure_default_video_generation_profiles()
        if item["id"] == QIANWEN_VIDEO_PROFILE_ID
    )
    monkeypatch.setenv(profile["api_key_env"], "qianwen-test-key")
    cancel_event = threading.Event()

    def fake_generate(self, **_arguments):
        cancel_event.set()
        return GeneratedVideo(VIDEO_BYTES, 4, "16:9", "720p")

    monkeypatch.setattr(QianwenCloudVideoProvider, "generate", fake_generate)

    class Meter:
        def __init__(self):
            self.released = []
            self.settled = []

        def reserve_native(self, *_args, **_kwargs):
            return "reservation"

        def release(self, reservation):
            self.released.append(reservation)

        def settle_native(self, reservation, quantity, *, note):
            self.settled.append((reservation, quantity, note))
            return True

    meter = Meter()
    project = tmp_path / "project"
    project.mkdir()
    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project)),
        billing_meter=meter,
        cancel_event=cancel_event,
    )

    result = bundle.tools[0].invoke({"prompt": "A calm lake at sunrise.", "model": "qwen"})

    assert result["ok"] is False
    assert result["error"]["code"] == "generation_cancelled"
    assert meter.settled == [("reservation", 4, "视频生成用量")]
    assert meter.released == []
    assert not (project / "generated" / "videos").exists()
    store.close()


def test_provider_alias_selects_configured_inactive_profile_model(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    qianwen_profile = next(
        profile for profile in store.ensure_default_video_generation_profiles()
        if profile["id"] == QIANWEN_VIDEO_PROFILE_ID
    )
    assert not qianwen_profile["is_active"]
    monkeypatch.setenv(qianwen_profile["api_key_env"], "qianwen-test-key")
    selected = {}

    def fake_generate(self, **arguments):
        selected.update(arguments)
        return GeneratedVideo(VIDEO_BYTES, 4, "16:9", "720p")

    monkeypatch.setattr(QianwenCloudVideoProvider, "generate", fake_generate)
    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(tmp_path)),
    )

    result = bundle.tools[0].invoke({"prompt": "A cat stretching in warm sunlight.", "model": "qwen"})

    assert result["ok"] is True
    assert result["model"] == QIANWEN_VIDEO_DEFAULT_MODELS[0]
    assert selected["profile"]["id"] == QIANWEN_VIDEO_PROFILE_ID
    assert selected["profile"]["model"] == QIANWEN_VIDEO_DEFAULT_MODELS[0]
    store.close()


def test_web_video_generation_defaults_reserves_duration_and_settles_actual_duration(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = next(
        item for item in store.ensure_default_video_generation_profiles()
        if item["id"] == QIANWEN_VIDEO_PROFILE_ID
    )
    monkeypatch.setenv(profile["api_key_env"], "qianwen-test-key")
    provider_calls = []

    def fake_generate(self, **arguments):
        provider_calls.append(arguments)
        return GeneratedVideo(VIDEO_BYTES, 4, "16:9", "720p")

    monkeypatch.setattr(QianwenCloudVideoProvider, "generate", fake_generate)

    class Meter:
        def __init__(self):
            self.reservations = []
            self.settlements = []
            self.releases = []

        def reserve_native(self, category, quantity, *, provider, model):
            reservation = {"category": category, "quantity": quantity, "provider": provider, "model": model}
            self.reservations.append(reservation)
            return reservation

        def settle_native(self, reservation, quantity, *, note):
            self.settlements.append((reservation, quantity, note))
            return True

        def release(self, reservation):
            self.releases.append(reservation)

    meter = Meter()
    project_root = tmp_path / "project"
    project_root.mkdir()
    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        web_runtime=True,
        billing_meter=meter,
    )

    result = bundle.tools[0].invoke({"prompt": "A snow-covered village at dawn.", "model": "qwen"})

    assert result["ok"] is True
    assert result["duration"] == 4
    assert provider_calls[0]["duration"] == 5
    assert meter.reservations == [{
        "category": "video_generation",
        "quantity": 5,
        "provider": "qianwen_cloud",
        "model": QIANWEN_VIDEO_DEFAULT_MODELS[0],
    }]
    assert meter.settlements == [(meter.reservations[0], 4, "视频生成用量")]
    assert meter.releases == []
    store.close()


def test_web_video_generation_does_not_call_provider_when_billing_preflight_fails(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = next(
        item for item in store.ensure_default_video_generation_profiles()
        if item["id"] == QIANWEN_VIDEO_PROFILE_ID
    )
    monkeypatch.setenv(profile["api_key_env"], "qianwen-test-key")
    provider_calls = []

    def fake_generate(self, **arguments):
        provider_calls.append(arguments)
        return GeneratedVideo(VIDEO_BYTES, 5, "16:9", "720p")

    monkeypatch.setattr(QianwenCloudVideoProvider, "generate", fake_generate)

    class UnpricedMeter:
        def reserve_native(self, *_args, **_kwargs):
            raise RuntimeError("该专业服务尚未配置价格，当前无法调用")

    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(tmp_path)),
        web_runtime=True,
        billing_meter=UnpricedMeter(),
    )
    result = bundle.tools[0].invoke({"prompt": "A snow-covered village.", "model": "qwen"})

    assert result["ok"] is False
    assert result["error"]["code"] == "billing_preflight_failed"
    assert provider_calls == []
    store.close()


def test_web_video_generation_releases_reservation_when_output_cannot_be_saved(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = next(
        item for item in store.ensure_default_video_generation_profiles()
        if item["id"] == QIANWEN_VIDEO_PROFILE_ID
    )
    monkeypatch.setenv(profile["api_key_env"], "qianwen-test-key")

    def fake_generate(self, **_arguments):
        return GeneratedVideo(VIDEO_BYTES, 5, "16:9", "720p")

    monkeypatch.setattr(QianwenCloudVideoProvider, "generate", fake_generate)
    def fail_write(*_args, **_kwargs):
        raise VideoGenerationError("file_write_failed", "disk full")

    monkeypatch.setattr("app.video_generation._write_generated_video", fail_write)

    class Meter:
        def __init__(self):
            self.settlements = []
            self.releases = []

        def reserve_native(self, *_args, **_kwargs):
            return object()

        def settle_native(self, *args, **kwargs):
            self.settlements.append((args, kwargs))
            return True

        def release(self, reservation):
            self.releases.append(reservation)

    meter = Meter()
    project_root = tmp_path / "project"
    project_root.mkdir()
    bundle = create_video_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        web_runtime=True,
        billing_meter=meter,
    )

    result = bundle.tools[0].invoke({"prompt": "A snow-covered village.", "model": "qwen"})

    assert result["ok"] is False
    assert result["error"]["code"] == "file_write_failed"
    assert meter.settlements == []
    assert len(meter.releases) == 1
    store.close()


def test_video_duration_probe_rounds_actual_duration_up_to_billable_seconds(tmp_path: Path, monkeypatch):
    from app.video_generation import _probe_generated_video_duration_seconds

    probed_files = []

    def fake_probe(path):
        probed_files.append(path)
        assert path.suffix == ".mp4"
        assert path.read_bytes() == VIDEO_BYTES
        return 4_250

    monkeypatch.setattr("app.video_generation.media_duration_milliseconds", fake_probe)
    assert _probe_generated_video_duration_seconds(VIDEO_BYTES) == 5
    assert len(probed_files) == 1
    assert not probed_files[0].exists()


def test_video_generation_settings_keep_api_keys_out_of_profiles(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(GOOGLE_VIDEO_API_KEY_ENV, raising=False)
    store = Store(tmp_path / "foundation.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    register_local_video_generation_routes(
        app,
        store=store,
        env_store=env_store,
        runtime_write_token="runtime-token",
        runtime_write_token_header="X-Runtime-Token",
    )
    client = TestClient(app)

    profiles = client.get("/video-generation-settings").json()
    by_id = {profile["id"]: profile for profile in profiles}
    assert set(by_id) == {GOOGLE_VIDEO_PROFILE_ID, QIANWEN_VIDEO_PROFILE_ID, BYTEDANCE_VIDEO_PROFILE_ID}
    assert by_id[BYTEDANCE_VIDEO_PROFILE_ID]["model_ids"] == list(BYTEDANCE_VIDEO_DEFAULT_MODELS)
    assert by_id[QIANWEN_VIDEO_PROFILE_ID]["model_ids"] == list(QIANWEN_VIDEO_DEFAULT_MODELS)

    payload = {
        "id": GOOGLE_VIDEO_PROFILE_ID,
        "provider": "google",
        "name": "Gemini Omni",
        "base_url": "https://generativelanguage.googleapis.com",
        "model": GOOGLE_VIDEO_DEFAULT_MODEL,
        "model_ids": [GOOGLE_VIDEO_DEFAULT_MODEL],
        "transport_mode": "system",
        "proxy_url": "",
        "api_key": "video-secret",
        "is_active": True,
    }
    response = client.put("/video-generation-settings", headers={"X-Runtime-Token": "runtime-token"}, json=payload)
    assert response.status_code == 200
    assert "video-secret" not in response.text
    assert response.json()["api_key_configured"] is True
    assert env_store.value(GOOGLE_VIDEO_API_KEY_ENV) == "video-secret"
    assert "video-secret" not in str(store.video_generation_profile(GOOGLE_VIDEO_PROFILE_ID))
    assert client.get(f"/video-generation-settings/{GOOGLE_VIDEO_PROFILE_ID}/api-key").status_code == 403
    key_response = client.get(
        f"/video-generation-settings/{GOOGLE_VIDEO_PROFILE_ID}/api-key",
        headers={"X-Runtime-Token": "runtime-token"},
    )
    assert key_response.status_code == 200
    assert key_response.json() == {"api_key": "video-secret"}
    assert key_response.headers["cache-control"] == "private, no-store"

    store.close()


def test_video_creator_agent_and_runtime_capability_are_registered(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    service = RuntimeService(store)
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    agent = AgentManager(tmp_path / "data", distribution_root).resolve("video-creator")

    assert VIDEO_GENERATION_CAPABILITY in service.builtin_tool_catalog.capabilities
    assert agent.builtin_capability_refs == (VIDEO_GENERATION_CAPABILITY,)
    assert "generate_video" in agent.instructions
    assert "list_video_generation_profiles" in agent.instructions

    store.close()
