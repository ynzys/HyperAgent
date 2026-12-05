from __future__ import annotations

import base64
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.env_store import LocalEnvStore
from app.image_generation import (
    BYTEDANCE_IMAGE_DEFAULT_MODELS,
    GOOGLE_IMAGE_API_KEY_ENV,
    GOOGLE_IMAGE_DEFAULT_MODEL,
    GOOGLE_IMAGE_DEFAULT_MODELS,
    GOOGLE_IMAGE_PROFILE_ID,
    IMAGE_GENERATION_CAPABILITY,
    GoogleImageGenerationProvider,
    OpenAICompatibleImageGenerationProvider,
    ImageGenerationError,
    QianwenImageGenerationProvider,
    QIANWEN_IMAGE_DEFAULT_MODELS,
    QIANWEN_IMAGE_DEFAULT_BASE_URL,
    QIANWEN_IMAGE_DEFAULT_MODEL,
    create_image_generation_tool_bundle,
    extract_google_image,
    google_image_endpoint,
    google_image_request,
    qianwen_image_endpoint,
)
from app.image_generation_settings import register_local_image_generation_routes, register_web_image_generation_routes
from app.service import RuntimeService
from app.store import Store


def png_bytes() -> bytes:
    output = BytesIO()
    Image.new("RGB", (8, 6), (12, 180, 90)).save(output, format="PNG")
    return output.getvalue()


def google_payload(image: bytes | None = None) -> dict:
    encoded = base64.b64encode(image or png_bytes()).decode("ascii")
    return {
        "candidates": [{
            "content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": encoded}}]},
        }],
    }


def test_google_image_endpoint_and_request_map_common_arguments():
    assert google_image_endpoint(
        "https://generativelanguage.googleapis.com", "gemini-3-pro-image-preview"
    ) == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-pro-image-preview:generateContent"
    assert google_image_endpoint("https://gateway.example/v1beta/", "image/model") == (
        "https://gateway.example/v1beta/models/image%2Fmodel:generateContent"
    )
    assert google_image_request("a lighthouse", "16:9") == {
        "contents": [{"parts": [{"text": "a lighthouse"}]}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": "16:9"},
        },
    }
    with pytest.raises(ValueError, match="absolute HTTP"):
        google_image_endpoint("https://user:password@gateway.example/v1beta?key=secret", "model")


def test_extract_google_image_rejects_missing_image():
    assert extract_google_image(google_payload())[1] == "image/png"
    with pytest.raises(ImageGenerationError, match="without returning an image"):
        extract_google_image({"candidates": [{"content": {"parts": [{"text": "blocked"}]}}]})


def test_google_provider_uses_scoped_client_and_validates_image(monkeypatch):
    profile = {
        "base_url": "https://generativelanguage.googleapis.com",
        "model": "gemini-3-pro-image-preview",
        "transport_mode": "proxy",
        "proxy_url": "http://127.0.0.1:7890",
    }
    calls = {}

    class Client:
        def post(self, url, *, headers, json):
            calls.update({"url": url, "headers": headers, "json": json})
            return httpx.Response(200, json=google_payload())

    @contextmanager
    def fake_client(mode, proxy_url, *, timeout):
        calls.update({"mode": mode, "proxy_url": proxy_url, "timeout": timeout})
        yield Client()

    monkeypatch.setattr("app.image_generation.model_http_client", fake_client)
    result = GoogleImageGenerationProvider().generate(
        profile=profile,
        api_key="test-key",
        prompt="a lighthouse",
        aspect_ratio="16:9",
    )

    assert result.media_type == "image/png"
    assert (result.width, result.height) == (8, 6)
    assert calls["mode"] == "proxy"
    assert calls["proxy_url"] == "http://127.0.0.1:7890"
    assert calls["headers"]["x-goog-api-key"] == "test-key"
    assert calls["json"]["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"


def test_bytedance_openai_compatible_image_provider_request(monkeypatch):
    calls = []

    class Client:
        def post(self, url, *, headers, json):
            calls.append((url, headers, json))
            encoded = base64.b64encode(png_bytes()).decode("ascii")
            return httpx.Response(200, json={"data": [{"b64_json": encoded}]})

    @contextmanager
    def fake_client(*_args, **_kwargs):
        yield Client()

    monkeypatch.setattr("app.image_generation.model_http_client", fake_client)
    provider = OpenAICompatibleImageGenerationProvider()
    profile = {
        "provider": "bytedance",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seedream-5-5-261028",
        "transport_mode": "direct",
        "proxy_url": "",
    }
    result = provider.generate(profile=profile, api_key="test-key", prompt="a lighthouse", aspect_ratio="16:9")
    assert result.media_type == "image/png"
    assert calls[-1][0] == "https://ark.cn-beijing.volces.com/api/v3/images/generations"
    assert calls[-1][1]["Authorization"] == "Bearer test-key"
    assert calls[-1][2]["model"] == "doubao-seedream-5-5-261028"
    assert calls[-1][2]["size"] == "1792x1024"


def test_qianwen_provider_uses_native_cloud_endpoint_and_response(monkeypatch):
    calls = {}

    class Client:
        def post(self, url, *, headers, json):
            calls.update(url=url, headers=headers, json=json)
            return httpx.Response(200, json={
                "output": {"choices": [{"message": {"content": [{"image": "https://images.example.test/result.png?signature=temporary"}]}}]},
            })

        @contextmanager
        def stream(self, method, url, *, follow_redirects):
            calls.update(download_method=method, download_url=url, follow_redirects=follow_redirects)
            yield httpx.Response(200, content=png_bytes(), headers={"content-type": "image/png"})

    @contextmanager
    def fake_client(mode, proxy_url, *, timeout):
        calls.update(mode=mode, proxy_url=proxy_url)
        yield Client()

    monkeypatch.setattr("app.image_generation.model_http_client", fake_client)
    profile = {
        "base_url": "https://cn-beijing.maas.qianwenaiapi.com",
        "model": "qwen-image-3.0-pro",
        "transport_mode": "direct",
        "proxy_url": "",
    }
    result = QianwenImageGenerationProvider().generate(
        profile=profile, api_key="test-key", prompt="a lighthouse", aspect_ratio="16:9",
    )

    assert qianwen_image_endpoint(profile["base_url"]) == (
        "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert qianwen_image_endpoint("https://maas.qianwenaiapi.com/compatible-mode/v1") == qianwen_image_endpoint(profile["base_url"])
    assert calls["url"] == qianwen_image_endpoint(profile["base_url"])
    assert calls["headers"]["Authorization"] == "Bearer test-key"
    assert calls["json"] == {
        "model": "qwen-image-3.0-pro",
        "input": {"messages": [{"role": "user", "content": [{"text": "a lighthouse"}]}]},
        "parameters": {"n": 1, "response_format": "url", "size": "2048*1152"},
    }
    assert calls["download_method"] == "GET"
    assert calls["follow_redirects"] is False
    assert result.media_type == "image/png"
    assert (result.width, result.height) == (8, 6)


def test_provider_image_download_rejects_non_https_urls():
    with pytest.raises(ImageGenerationError, match="unsafe image URL"):
        from app.image_generation import _validated_provider_image_url

        _validated_provider_image_url("http://127.0.0.1/private")


def test_image_generation_settings_keep_key_out_of_database_and_activate(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    register_local_image_generation_routes(
        app,
        store=store,
        env_store=env_store,
        runtime_write_token="runtime-token",
        runtime_write_token_header="X-Runtime-Token",
    )
    client = TestClient(app)

    initial = client.get("/image-generation-settings")
    assert initial.status_code == 200
    assert {profile["id"] for profile in initial.json()} == {"image-google", "image-qianwen-cloud", "image-bytedance"}
    assert next(profile for profile in initial.json() if profile["id"] == GOOGLE_IMAGE_PROFILE_ID)["is_active"] is False

    saved = client.put("/image-generation-settings", headers={"X-Runtime-Token": "runtime-token"}, json={
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Gemini image",
        "base_url": "https://generativelanguage.googleapis.com",
        "model": "gemini-3-pro-image-preview",
        "api_key": "secret-key",
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": True,
    })
    assert saved.status_code == 200
    assert saved.json()["api_key_configured"] is True
    assert "secret-key" not in saved.text
    profile = store.active_image_generation_profile()
    assert profile is not None
    assert profile["api_key_env"] == GOOGLE_IMAGE_API_KEY_ENV
    assert "secret-key" not in str(profile)
    assert env_store.value(GOOGLE_IMAGE_API_KEY_ENV) == "secret-key"
    assert store.conn.execute("SELECT api_key_env FROM image_generation_profiles").fetchone()[0] == GOOGLE_IMAGE_API_KEY_ENV
    assert client.get(f"/image-generation-settings/{GOOGLE_IMAGE_PROFILE_ID}/api-key").status_code == 403
    key_response = client.get(f"/image-generation-settings/{GOOGLE_IMAGE_PROFILE_ID}/api-key", headers={"X-Runtime-Token": "runtime-token"})
    assert key_response.status_code == 200
    assert key_response.json() == {"api_key": "secret-key"}
    assert key_response.headers["cache-control"] == "private, no-store"

    store.close()


def test_web_image_generation_settings_are_admin_only(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    router = APIRouter()

    async def require_admin(request):
        if request.headers.get("X-Admin") != "yes":
            raise HTTPException(403, "Administrator access is required")

    register_web_image_generation_routes(
        router,
        runtime_store=store,
        env_store=env_store,
        require_admin=require_admin,
    )
    app.include_router(router)
    client = TestClient(app)

    assert client.get("/admin/settings/image-generation").status_code == 403
    response = client.get("/admin/settings/image-generation", headers={"X-Admin": "yes"})
    assert response.status_code == 200
    assert next(profile for profile in response.json() if profile["id"] == GOOGLE_IMAGE_PROFILE_ID)["provider"] == "google"
    env_store.set(GOOGLE_IMAGE_API_KEY_ENV, "web-secret")
    key_response = client.get(
        f"/admin/settings/image-generation/{GOOGLE_IMAGE_PROFILE_ID}/api-key", headers={"X-Admin": "yes"}
    )
    assert key_response.status_code == 200
    assert key_response.json() == {"api_key": "web-secret"}

    store.close()


def test_image_profiles_migrate_legacy_google_only_provider_constraint(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    store.save_image_generation_profile({
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Saved Google image",
        "base_url": "https://generativelanguage.googleapis.com",
        "model": "gemini-3-pro-image-preview",
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": True,
    })
    store.conn.execute("ALTER TABLE image_generation_profiles RENAME TO image_generation_profiles_current")
    store.conn.execute(
        """CREATE TABLE image_generation_profiles (
             id TEXT PRIMARY KEY, provider TEXT NOT NULL CHECK (provider IN ('google')),
             name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL,
             api_key_env TEXT NOT NULL, transport_mode TEXT NOT NULL DEFAULT 'system',
             proxy_url TEXT NOT NULL DEFAULT '', is_active INTEGER NOT NULL DEFAULT 0,
             created_at TEXT NOT NULL, updated_at TEXT NOT NULL
           )"""
    )
    store.conn.execute(
        """INSERT INTO image_generation_profiles
           (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, is_active, created_at, updated_at)
           SELECT id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, is_active, created_at, updated_at
           FROM image_generation_profiles_current WHERE id = 'image-google'"""
    )
    store.conn.execute("DROP TABLE image_generation_profiles_current")
    store.conn.execute("PRAGMA user_version = 40")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    profiles = migrated.image_generation_profiles()
    assert {profile["provider"] for profile in profiles} == {"google"}
    migrated.ensure_default_image_generation_profile()
    migrated_profiles = {profile["id"]: profile for profile in migrated.image_generation_profiles()}
    assert {profile["provider"] for profile in migrated_profiles.values()} == {
        "google", "qianwen_cloud", "bytedance",
    }
    assert migrated_profiles[GOOGLE_IMAGE_PROFILE_ID]["model"] == GOOGLE_IMAGE_DEFAULT_MODEL
    assert migrated_profiles[GOOGLE_IMAGE_PROFILE_ID]["model_ids"] == list(GOOGLE_IMAGE_DEFAULT_MODELS)
    assert migrated_profiles["image-qianwen-cloud"]["transport_mode"] == "direct"
    assert migrated_profiles["image-qianwen-cloud"]["model_ids"] == list(QIANWEN_IMAGE_DEFAULT_MODELS)
    assert migrated_profiles["image-bytedance"]["transport_mode"] == "direct"
    assert migrated_profiles["image-bytedance"]["model_ids"] == list(BYTEDANCE_IMAGE_DEFAULT_MODELS)
    assert migrated_profiles["image-qianwen-cloud"]["base_url"] == QIANWEN_IMAGE_DEFAULT_BASE_URL
    assert migrated_profiles["image-qianwen-cloud"]["model"] == QIANWEN_IMAGE_DEFAULT_MODEL
    assert migrated_profiles[GOOGLE_IMAGE_PROFILE_ID]["model_ids"] == ["gemini-nano-banana-2.1"]
    assert migrated_profiles["image-qianwen-cloud"]["model_ids"] == ["qwen-image-3.0", "qwen-image-3.0-pro"]
    old_google_profile = migrated_profiles[GOOGLE_IMAGE_PROFILE_ID]
    migrated.save_image_generation_profile({
        **old_google_profile,
        "model": "gemini-3-pro-image",
        "model_ids": [
            "gemini-3-pro-image",
            "gemini-3.1-flash-image",
            "gemini-3.1-flash-lite-image",
            "gemini-nano-banana-2.1",
        ],
    })
    old_qianwen_profile = migrated_profiles["image-qianwen-cloud"]
    old_qianwen_models = [
        "qwen-image-3.0-pro",
        "qwen-image-3.0",
        "qwen-image-2.1-pro",
        "qwen-image-2.1-turbo",
        "qwen-image-2.0-pro",
        "qwen-image-2.0",
    ]
    migrated.save_image_generation_profile({
        **old_qianwen_profile,
        "model": "qwen-image-2.0-pro",
        "model_ids": old_qianwen_models,
    })
    old_bytedance_profile = migrated_profiles["image-bytedance"]
    old_bytedance_models = [
        "doubao-seedream-5-5-261028",
        "doubao-seedream-5-0-pro-260628",
        "doubao-seedream-5-0-flash-260915",
    ]
    migrated.save_image_generation_profile({
        **old_bytedance_profile,
        "model": old_bytedance_models[1],
        "model_ids": old_bytedance_models,
    })
    migrated.conn.execute("PRAGMA user_version = 41")
    migrated.conn.commit()
    migrated.close()
    migrated = Store(database)
    migrated_bytedance = migrated.image_generation_profile("image-bytedance")
    assert migrated_bytedance["model_ids"] == list(BYTEDANCE_IMAGE_DEFAULT_MODELS)
    assert migrated_bytedance["model"] == BYTEDANCE_IMAGE_DEFAULT_MODELS[1]
    migrated_google = migrated.image_generation_profile(GOOGLE_IMAGE_PROFILE_ID)
    assert migrated_google["model_ids"] == ["gemini-nano-banana-2.1"]
    assert migrated_google["model"] == "gemini-nano-banana-2.1"
    migrated_qianwen = migrated.image_generation_profile("image-qianwen-cloud")
    assert migrated_qianwen["model_ids"] == ["qwen-image-3.0", "qwen-image-3.0-pro"]
    assert migrated_qianwen["model"] == "qwen-image-3.0-pro"
    assert migrated_bytedance["model_ids"] == [
        "doubao-seedream-5-5-261028",
        "doubao-seedream-5-0-pro-260628",
        "doubao-seedream-5-0-260128",
        "doubao-seedream-5-0-flash-260915",
    ]
    migrated.save_image_generation_profile({
        **migrated_bytedance,
        "model": "Doubao-Seedream-5.0-pro",
        "model_ids": [
            "Doubao-Seedream-5.5",
            "Doubao-Seedream-5.0-flash",
            "Doubao-Seedream-5.0-pro",
            "custom-seedream-model",
        ],
    })
    migrated.conn.execute("PRAGMA user_version = 43")
    migrated.conn.commit()
    migrated.close()
    migrated = Store(database)
    migrated_bytedance = migrated.image_generation_profile("image-bytedance")
    assert migrated_bytedance["model_ids"] == [
        *BYTEDANCE_IMAGE_DEFAULT_MODELS,
        "custom-seedream-model",
    ]
    assert migrated_bytedance["model"] == "doubao-seedream-5-0-pro-260628"
    saved_custom_list = migrated_profiles["image-qianwen-cloud"]["model_ids"] + ["custom-qwen-image"]
    updated = migrated.save_image_generation_profile({
        **migrated_profiles["image-qianwen-cloud"],
        "model_ids": saved_custom_list,
    })
    assert updated["model_ids"] == saved_custom_list
    assert updated["transport_mode"] == "direct"
    migrated.close()


def test_image_generation_tool_writes_image_under_project(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Google image",
        "base_url": "https://generativelanguage.googleapis.com",
        "model": "gemini-3-pro-image-preview",
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": True,
    })
    monkeypatch.setenv(GOOGLE_IMAGE_API_KEY_ENV, "test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()

    class Provider:
        def generate(self, **_kwargs):
            from app.attachments.image_validation import normalize_image

            normalized = normalize_image(png_bytes())
            return SimpleNamespace(
                content=normalized.content,
                media_type=normalized.media_type,
                width=normalized.width,
                height=normalized.height,
            )

    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
    )
    result = bundle.tools[0].invoke({"prompt": "a lighthouse", "aspect_ratio": "1:1"})

    assert bundle.bindings[0].name == "generate_image"
    assert bundle.bindings[0].source == "builtin"
    assert bundle.bindings[0].requires_approval is True
    assert IMAGE_GENERATION_CAPABILITY == "builtin:image-generation"
    assert result["ok"] is True
    assert result["path"].startswith("generated/images/image-")
    output_path = project_root / result["path"]
    assert output_path.is_file()
    with Image.open(output_path) as image:
        assert image.size == (8, 6)

    store.close()


def test_image_tool_can_select_a_non_active_configured_model(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": "image-qianwen-cloud", "provider": "qianwen_cloud", "name": "Qwen Cloud",
        "base_url": "https://cn-beijing.maas.qianwenaiapi.com", "model": "qwen-image-3.0-pro",
        "api_key_env": "HYPERAGENT_IMAGE_PROFILE_IMAGE_QIANWEN_CLOUD_API_KEY", "is_active": False,
    })
    monkeypatch.setenv("HYPERAGENT_IMAGE_PROFILE_IMAGE_QIANWEN_CLOUD_API_KEY", "qwen-key")

    def fake_generate(self, *, profile, **_kwargs):
        assert profile["id"] == "image-qianwen-cloud"
        assert profile["model"] == "qwen-image-3.0"
        from app.attachments.image_validation import normalize_image
        image = normalize_image(png_bytes())
        return SimpleNamespace(content=image.content, media_type=image.media_type, width=image.width, height=image.height)

    monkeypatch.setattr("app.image_generation.QianwenImageGenerationProvider.generate", fake_generate)
    project_root = tmp_path / "project"
    project_root.mkdir()
    bundle = create_image_generation_tool_bundle(store=store, project=SimpleNamespace(canonical_path=str(project_root)))
    result = bundle.tools[0].invoke({"prompt": "a lighthouse", "model": "qwen-image-3.0"})

    assert result["ok"] is True
    assert result["provider"] == "qianwen_cloud"
    assert result["profile_id"] == "image-qianwen-cloud"
    store.close()


def test_runtime_registers_the_image_generation_capability(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    service = RuntimeService(store)

    assert IMAGE_GENERATION_CAPABILITY in service.builtin_tool_catalog.capabilities

    store.close()
