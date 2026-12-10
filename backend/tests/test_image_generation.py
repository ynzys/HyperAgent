from __future__ import annotations

import base64
import json
import os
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
    GOOGLE_IMAGE_DEFAULT_BASE_URL,
    GOOGLE_IMAGE_DEFAULT_MODEL,
    GOOGLE_IMAGE_DEFAULT_MODELS,
    GOOGLE_IMAGE_PROFILE_ID,
    MLX_IMAGE_DEFAULT_BASE_URL,
    MLX_IMAGE_DEFAULT_MODEL,
    MLX_IMAGE_DEFAULT_MODELS,
    MLX_IMAGE_PROFILE_ID,
    IMAGE_GENERATION_CAPABILITY,
    GoogleImageGenerationProvider,
    OpenAICompatibleImageGenerationProvider,
    ImageGenerationError,
    GeneratedImage,
    QianwenImageGenerationProvider,
    QIANWEN_IMAGE_DEFAULT_MODELS,
    QIANWEN_IMAGE_DEFAULT_BASE_URL,
    QIANWEN_IMAGE_DEFAULT_MODEL,
    create_image_generation_tool_bundle,
    extract_google_image,
    google_image_endpoint,
    google_image_request,
    ReferenceImage,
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
            payload = google_payload()
            payload["candidates"].append(payload["candidates"][0])
            return httpx.Response(200, json=payload)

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
        reference_images=[ReferenceImage(png_bytes(), "image/png")],
        image_count=2,
    )

    assert len(result) == 2
    assert result[0].media_type == "image/png"
    assert (result[0].width, result[0].height) == (8, 6)
    assert calls["mode"] == "proxy"
    assert calls["proxy_url"] == "http://127.0.0.1:7890"
    assert calls["headers"]["x-goog-api-key"] == "test-key"
    assert calls["json"]["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    assert calls["json"]["generationConfig"]["candidateCount"] == 2
    reference_part = calls["json"]["contents"][0]["parts"][1]["inlineData"]
    assert reference_part["mimeType"] == "image/png"
    assert base64.b64decode(reference_part["data"]) == png_bytes()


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
    reference_images = [ReferenceImage(png_bytes(), "image/png"), ReferenceImage(png_bytes(), "image/png")]
    result = provider.generate(
        profile=profile,
        api_key="test-key",
        prompt="combine these references",
        aspect_ratio="16:9",
        reference_images=reference_images,
    )
    assert result[0].media_type == "image/png"
    assert calls[-1][0] == "https://ark.cn-beijing.volces.com/api/v3/images/generations"
    assert calls[-1][1]["Authorization"] == "Bearer test-key"
    assert calls[-1][2]["model"] == "doubao-seedream-5-5-261028"
    assert calls[-1][2]["size"] == "1792x1024"
    assert calls[-1][2]["image"] == [
        f"data:image/png;base64,{base64.b64encode(image.content).decode('ascii')}"
        for image in reference_images
    ]


def test_mlx_openai_compatible_image_provider_supports_optional_key(monkeypatch):
    calls = []
    encoded = base64.b64encode(png_bytes()).decode("ascii")

    class Client:
        def post(self, url, *, headers, json):
            calls.append((url, headers, json))
            return httpx.Response(200, json={"data": [{"b64_json": encoded}]})

    @contextmanager
    def fake_client(*_args, **_kwargs):
        yield Client()

    monkeypatch.setattr("app.image_generation.model_http_client", fake_client)
    profile = {
        "provider": "mlx",
        "base_url": MLX_IMAGE_DEFAULT_BASE_URL,
        "model": MLX_IMAGE_DEFAULT_MODEL,
        "transport_mode": "direct",
        "proxy_url": "",
    }
    images = OpenAICompatibleImageGenerationProvider().generate(
        profile=profile,
        api_key="",
        prompt="a red fox under a tree",
        aspect_ratio="1:1",
    )

    assert len(images) == 1
    assert images[0].media_type == "image/png"
    assert calls[0][0] == f"{MLX_IMAGE_DEFAULT_BASE_URL}/images/generations"
    assert calls[0][1] == {"Content-Type": "application/json"}
    assert calls[0][2] == {
        "model": MLX_IMAGE_DEFAULT_MODEL,
        "prompt": "a red fox under a tree",
        "response_format": "b64_json",
        "size": "1024x1024",
    }


def test_mlx_image_profile_defaults_and_allows_activation_without_api_key(tmp_path: Path):
    store = Store(tmp_path / "mlx-image.sqlite3")
    profiles = store.ensure_default_image_generation_profile()
    mlx_profile = store.image_generation_profile(MLX_IMAGE_PROFILE_ID)

    assert mlx_profile["provider"] == "mlx"
    assert mlx_profile["base_url"] == MLX_IMAGE_DEFAULT_BASE_URL
    assert mlx_profile["model"] == MLX_IMAGE_DEFAULT_MODEL
    assert mlx_profile["model_ids"] == list(MLX_IMAGE_DEFAULT_MODELS)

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
    activated = client.post(
        f"/image-generation-settings/{MLX_IMAGE_PROFILE_ID}/activate",
        headers={"X-Runtime-Token": "runtime-token"},
    )
    assert activated.status_code == 200
    assert activated.json()["is_active"] is True
    assert activated.json()["api_key_configured"] is False
    assert store.active_image_generation_profile()["id"] == MLX_IMAGE_PROFILE_ID
    assert profiles["id"] == GOOGLE_IMAGE_PROFILE_ID
    store.close()


def test_mlx_image_default_migration_replaces_only_the_previous_default(tmp_path: Path):
    database = tmp_path / "mlx-image-migration.sqlite3"
    store = Store(database)
    store.ensure_default_image_generation_profile()
    store.conn.execute(
        "UPDATE image_generation_profiles SET model = ?, model_ids_json = ? WHERE id = ?",
        ("Qwen-Image-2.1-MLX-Serve-8bit", json.dumps(["Qwen-Image-2.1-MLX-Serve-8bit"]), MLX_IMAGE_PROFILE_ID),
    )
    store.conn.execute("PRAGMA user_version = 61")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    mlx_profile = migrated.image_generation_profile(MLX_IMAGE_PROFILE_ID)
    assert mlx_profile["model"] == MLX_IMAGE_DEFAULT_MODEL
    assert mlx_profile["model_ids"] == [MLX_IMAGE_DEFAULT_MODEL, "Qwen-Image-2.1-MLX-Serve-8bit"]
    migrated.close()


def test_bytedance_supports_seedream4_group_output_and_layer_decomposition(monkeypatch):
    calls = []
    encoded = base64.b64encode(png_bytes()).decode("ascii")

    class Client:
        def post(self, _url, *, headers, json):
            calls.append(json)
            if json.get("layer_decomposition"):
                return httpx.Response(200, json={"data": [
                    {"b64_json": encoded, "z_index": 0, "name": "background"},
                    {
                        "b64_json": encoded,
                        "z_index": 1,
                        "name": "subject",
                        "description": "A red bicycle",
                        "bounding_box": {"absolute": [10, 20, 400, 500]},
                        "text_recognition": {"text": "SALE", "lines": []},
                    },
                ]})
            return httpx.Response(200, json={"data": [{"b64_json": encoded}, {"b64_json": encoded}]})

    @contextmanager
    def fake_client(*_args, **_kwargs):
        yield Client()

    monkeypatch.setattr("app.image_generation.model_http_client", fake_client)
    provider = OpenAICompatibleImageGenerationProvider()
    profile = {
        "provider": "bytedance",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seedream-4-0-250828",
        "transport_mode": "direct",
        "proxy_url": "",
    }
    group = provider.generate(profile=profile, api_key="key", prompt="storyboard", image_count=3)
    assert len(group) == 2
    assert calls[-1]["sequential_image_generation"] == "auto"
    assert calls[-1]["sequential_image_generation_options"] == {"max_images": 3}

    profile["model"] = "doubao-seedream-5-5-261028"
    layers = provider.generate(
        profile=profile,
        api_key="key",
        prompt="separate the subject into editable layers",
        reference_images=[ReferenceImage(png_bytes(), "image/png")],
        decompose_layers=True,
        max_layer_images=17,
    )
    assert len(layers) == 2
    assert layers[0].metadata == {"z_index": 0, "name": "background"}
    assert layers[1].metadata == {
        "z_index": 1,
        "name": "subject",
        "description": "A red bicycle",
        "bounding_box": {"absolute": [10, 20, 400, 500]},
        "text_recognition": {"text": "SALE", "lines": []},
    }
    assert calls[-1]["layer_decomposition"] is True
    assert calls[-1]["layer_decomposition_options"] == {"max_images": 17}
    with pytest.raises(ImageGenerationError, match="generates one image per request"):
        provider.generate(profile=profile, api_key="key", prompt="three variants", image_count=3)


def test_qianwen_provider_uses_native_cloud_endpoint_and_response(monkeypatch):
    calls = {"download_urls": []}

    class Client:
        def post(self, url, *, headers, json):
            calls.update(url=url, headers=headers, json=json)
            return httpx.Response(200, json={
                "output": {"choices": [{"message": {"content": [
                    {"image": "https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/result-1.png?signature=temporary"},
                    {"image": "https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/result-2.png?signature=temporary"},
                ]}}]},
            })

        @contextmanager
        def stream(self, method, url, *, follow_redirects):
            calls["download_urls"].append(url)
            calls.update(download_method=method, follow_redirects=follow_redirects)
            yield httpx.Response(200, content=png_bytes(), headers={"content-type": "image/png"})

    @contextmanager
    def fake_client(mode, proxy_url, *, timeout):
        calls.update(mode=mode, proxy_url=proxy_url)
        yield Client()

    monkeypatch.setattr("app.image_generation.model_http_client", fake_client)
    monkeypatch.setattr(
        "app.image_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
    )
    profile = {
        "base_url": "https://cn-beijing.maas.qianwenaiapi.com",
        "model": "qwen-image-3.0-pro",
        "transport_mode": "direct",
        "proxy_url": "",
    }
    result = QianwenImageGenerationProvider().generate(
        profile=profile, api_key="test-key", prompt="a lighthouse", aspect_ratio="16:9",
        reference_images=[
            ReferenceImage(png_bytes(), "image/png"),
            ReferenceImage(png_bytes(), "image/png"),
            ReferenceImage(png_bytes(), "image/png"),
        ],
        image_count=2,
    )

    assert qianwen_image_endpoint(profile["base_url"]) == (
        "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert qianwen_image_endpoint("https://maas.qianwenaiapi.com/compatible-mode/v1") == (
        "https://maas.qianwenaiapi.com/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert calls["url"] == qianwen_image_endpoint(profile["base_url"])
    assert calls["headers"]["Authorization"] == "Bearer test-key"
    assert calls["json"] == {
        "model": "qwen-image-3.0-pro",
        "input": {"messages": [{"role": "user", "content": [
            {"text": "a lighthouse"},
            *[
                {"image": f"data:image/png;base64,{base64.b64encode(png_bytes()).decode('ascii')}"}
                for _ in range(3)
            ],
        ]}]},
        "parameters": {"n": 2, "response_format": "url", "size": "2048*1152"},
    }
    assert calls["download_method"] == "GET"
    assert calls["follow_redirects"] is False
    assert len(calls["download_urls"]) == 2
    assert len(result) == 2
    assert result[0].media_type == "image/png"
    assert (result[0].width, result[0].height) == (8, 6)


def test_provider_image_download_rejects_untrusted_urls(monkeypatch):
    from app.image_generation import _validated_provider_image_url

    with pytest.raises(ImageGenerationError, match="unsafe image URL"):
        _validated_provider_image_url("http://127.0.0.1/private", provider="qianwen_cloud")
    with pytest.raises(ImageGenerationError, match="trusted download domains"):
        _validated_provider_image_url("https://attacker.example/image.png", provider="qianwen_cloud")

    monkeypatch.setattr(
        "app.image_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("127.0.0.1", 443))],
    )
    with pytest.raises(ImageGenerationError, match="non-public network"):
        _validated_provider_image_url(
            "https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/result.png",
            provider="qianwen_cloud",
        )


def test_provider_image_download_accepts_vendor_urls_only_when_dns_is_public(monkeypatch):
    from app.image_generation import _validated_provider_image_url

    monkeypatch.setattr(
        "app.image_generation.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
    )
    assert _validated_provider_image_url(
        "https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/result.png?signature=temp",
        provider="qianwen_cloud",
    ).startswith("https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/")


def test_image_generation_endpoint_rejects_invalid_ports(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    with pytest.raises(ValueError, match="valid absolute HTTP"):
        store.save_image_generation_profile({
            "id": GOOGLE_IMAGE_PROFILE_ID,
            "provider": "google",
            "name": "Google image",
            "base_url": "https://generativelanguage.googleapis.com:invalid",
            "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        })
    with pytest.raises(ValueError, match="port must be"):
        store.save_image_generation_profile({
            "id": GOOGLE_IMAGE_PROFILE_ID,
            "provider": "google",
            "name": "Google image",
            "base_url": "https://generativelanguage.googleapis.com:0",
            "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        })
    store.close()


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
    assert {profile["id"] for profile in initial.json()} == {"image-google", "image-qianwen-cloud", "image-bytedance", MLX_IMAGE_PROFILE_ID}
    assert next(profile for profile in initial.json() if profile["id"] == GOOGLE_IMAGE_PROFILE_ID)["is_active"] is True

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


def test_image_settings_restore_credentials_when_profile_save_fails(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    env_store.set(GOOGLE_IMAGE_API_KEY_ENV, "old-key")
    monkeypatch.setenv(GOOGLE_IMAGE_API_KEY_ENV, "external-override")
    app = FastAPI()
    register_local_image_generation_routes(
        app,
        store=store,
        env_store=env_store,
        runtime_write_token="runtime-token",
        runtime_write_token_header="X-Runtime-Token",
    )
    client = TestClient(app)
    response = client.put("/image-generation-settings", headers={"X-Runtime-Token": "runtime-token"}, json={
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Google image",
        "base_url": "https://generativelanguage.googleapis.com:invalid",
        "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        "api_key": "new-key",
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": False,
    })
    assert response.status_code == 400
    assert env_store.value(GOOGLE_IMAGE_API_KEY_ENV) == "old-key"
    assert os.environ[GOOGLE_IMAGE_API_KEY_ENV] == "external-override"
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
        "google", "qianwen_cloud", "bytedance", "mlx",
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
            return [GeneratedImage(
                content=normalized.content,
                media_type=normalized.media_type,
                width=normalized.width,
                height=normalized.height,
                metadata={"z_index": 1, "name": "subject", "bounding_box": {"absolute": [1, 2, 3, 4]}},
            )]

    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
    )
    generation_tool = next(tool for tool in bundle.tools if tool.name == "generate_image")
    result = generation_tool.invoke({"prompt": "a lighthouse", "aspect_ratio": "1:1"})

    assert next(binding for binding in bundle.bindings if binding.name == "generate_image").source == "builtin"
    assert next(binding for binding in bundle.bindings if binding.name == "generate_image").requires_approval is True
    assert next(binding for binding in bundle.bindings if binding.name == "list_image_generation_profiles").requires_approval is False
    assert IMAGE_GENERATION_CAPABILITY == "builtin:image-generation"
    assert result["ok"] is True
    assert result["path"].startswith("generated/images/image-")
    assert result["images"][0]["metadata"]["z_index"] == 1
    manifest_path = project_root / result["metadata_manifest_path"]
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["images"] == [{"path": result["path"], "metadata": result["images"][0]["metadata"]}]
    output_path = project_root / result["path"]
    assert output_path.is_file()
    with Image.open(output_path) as image:
        assert image.size == (8, 6)

    store.close()


def test_image_generation_profiles_tool_lists_selected_models_without_credentials(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    store.ensure_default_image_generation_profile()
    store.activate_image_generation_profile("image-qianwen-cloud")
    project_root = tmp_path / "project"
    project_root.mkdir()

    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
    )
    profiles_tool = next(tool for tool in bundle.tools if tool.name == "list_image_generation_profiles")
    result = profiles_tool.invoke({})

    assert result["active_profile"]["id"] == "image-qianwen-cloud"
    assert result["active_profile"]["model"] == QIANWEN_IMAGE_DEFAULT_MODEL
    assert {profile["provider"] for profile in result["profiles"]} == {"google", "qianwen_cloud", "bytedance", "mlx"}
    assert all("api_key_env" not in profile and "api_key" not in profile for profile in result["profiles"])

    store.close()


def test_web_image_generation_reserves_requested_count_and_settles_returned_images(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Google image",
        "base_url": GOOGLE_IMAGE_DEFAULT_BASE_URL,
        "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": True,
    })
    monkeypatch.setenv(GOOGLE_IMAGE_API_KEY_ENV, "test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()
    from app.attachments.image_validation import normalize_image

    normalized = normalize_image(png_bytes())
    image = GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height)
    provider_calls = []

    class Provider:
        def generate(self, **kwargs):
            provider_calls.append(kwargs)
            return [image, image]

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
    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
        web_runtime=True,
        billing_meter=meter,
    )

    result = bundle.tools[0].invoke({"prompt": "a paper crane", "image_count": 3})

    assert result["ok"] is True
    assert meter.reservations[0]["category"] == "image_generation"
    assert meter.reservations[0]["quantity"] == 3
    assert meter.settlements == [(meter.reservations[0], 2, "文生图生成用量")]
    assert meter.releases == []
    assert len(provider_calls) == 1

    no_meter = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
        web_runtime=True,
    )
    blocked = no_meter.tools[0].invoke({"prompt": "a paper crane"})
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "billing_context_missing"
    assert len(provider_calls) == 1
    store.close()


def test_web_image_generation_does_not_call_provider_when_price_or_balance_preflight_fails(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Google image",
        "base_url": GOOGLE_IMAGE_DEFAULT_BASE_URL,
        "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
        "is_active": True,
    })
    monkeypatch.setenv(GOOGLE_IMAGE_API_KEY_ENV, "test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()
    provider_calls = []

    class Provider:
        def generate(self, **kwargs):
            provider_calls.append(kwargs)
            return []

    class UnpricedMeter:
        def reserve_native(self, *_args, **_kwargs):
            raise RuntimeError("该专业服务尚未配置价格，当前无法调用")

    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
        web_runtime=True,
        billing_meter=UnpricedMeter(),
    )
    result = bundle.tools[0].invoke({"prompt": "a paper crane"})

    assert result["ok"] is False
    assert result["error"]["code"] == "billing_preflight_failed"
    assert provider_calls == []
    store.close()


def test_web_image_generation_releases_reservation_when_output_cannot_be_saved(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Google image",
        "base_url": GOOGLE_IMAGE_DEFAULT_BASE_URL,
        "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": True,
    })
    monkeypatch.setenv(GOOGLE_IMAGE_API_KEY_ENV, "test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()
    from app.attachments.image_validation import normalize_image

    normalized = normalize_image(png_bytes())
    image = GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height)

    class Provider:
        def generate(self, **_kwargs):
            return [image]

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

    def fail_write(*_args, **_kwargs):
        raise ImageGenerationError("file_write_failed", "disk full")

    monkeypatch.setattr("app.image_generation._write_generated_images", fail_write)
    meter = Meter()
    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
        web_runtime=True,
        billing_meter=meter,
    )

    result = bundle.tools[0].invoke({"prompt": "a paper crane"})

    assert result["ok"] is False
    assert result["error"]["code"] == "file_write_failed"
    assert meter.settlements == []
    assert len(meter.releases) == 1
    store.close()


def test_image_tool_resolves_reference_attachments_and_saves_multiple_outputs(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": GOOGLE_IMAGE_PROFILE_ID,
        "provider": "google",
        "name": "Google image",
        "base_url": "https://generativelanguage.googleapis.com",
        "model": GOOGLE_IMAGE_DEFAULT_MODEL,
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
        "transport_mode": "system",
        "proxy_url": "",
        "is_active": True,
    })
    monkeypatch.setenv(GOOGLE_IMAGE_API_KEY_ENV, "test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()
    attachment = SimpleNamespace(id="reference-1", media_type="image/png", storage_key="storage-key")
    attachment_service = SimpleNamespace(read=lambda storage_key: png_bytes())
    calls = {}

    class Provider:
        def generate(self, **kwargs):
            calls.update(kwargs)
            from app.attachments.image_validation import normalize_image

            normalized = normalize_image(png_bytes())
            image = GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height)
            return [image, image]

    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
        attachments=[attachment],
        attachment_service=attachment_service,
    )
    result = bundle.tools[0].invoke({
        "prompt": "make this image look cinematic",
        "reference_images": ["reference-1"],
        "image_count": 2,
    })

    assert result["ok"] is True
    assert calls["image_count"] == 2
    assert len(calls["reference_images"]) == 1
    assert calls["reference_images"][0].media_type == "image/png"
    assert len(result["paths"]) == 2
    assert result["path"] == result["paths"][0]
    assert all((project_root / path).is_file() for path in result["paths"])
    assert len(result["images"]) == 2

    refined = bundle.tools[0].invoke({
        "prompt": "make the car red",
        "reference_images": [result["path"]],
    })
    assert refined["ok"] is True
    assert calls["reference_images"][0].media_type == "image/png"
    outside_path = tmp_path / "outside.png"
    outside_path.write_bytes(png_bytes())
    rejected = bundle.tools[0].invoke({
        "prompt": "use an outside file",
        "reference_images": ["../outside.png"],
    })
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "reference_image_not_found"

    absolute_path_result = bundle.tools[0].invoke({
        "prompt": "use the explicitly supplied absolute image path",
        "reference_images": [str(outside_path.resolve())],
    })
    assert absolute_path_result["ok"] is True
    assert calls["reference_images"][0].media_type == "image/png"

    class Meter:
        def reserve_native(self, *_args, **_kwargs):
            return object()

        def settle_native(self, *_args, **_kwargs):
            return True

        def release(self, *_args, **_kwargs):
            return None

    web_bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
        provider=Provider(),
        web_runtime=True,
        billing_meter=Meter(),
    )
    web_rejected = web_bundle.tools[0].invoke({
        "prompt": "try to read outside the web project",
        "reference_images": [str(outside_path.resolve())],
    })
    assert web_rejected["ok"] is False
    assert web_rejected["error"]["code"] == "reference_path_outside_project"
    web_project_image = web_bundle.tools[0].invoke({
        "prompt": "use an absolute path inside the web project",
        "reference_images": [str((project_root / result["paths"][0]).resolve())],
    })
    assert web_project_image["ok"] is True
    store.close()


def test_bytedance_fans_out_independent_variations_for_seedream_55(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": "image-bytedance",
        "provider": "bytedance",
        "name": "ByteDance image",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seedream-5-5-261028",
        "api_key_env": "HYPERAGENT_TEST_IMAGE_API_KEY",
        "transport_mode": "direct",
        "proxy_url": "",
        "is_active": True,
    })
    monkeypatch.setenv("HYPERAGENT_TEST_IMAGE_API_KEY", "test-key")
    project_root = tmp_path / "project"
    project_root.mkdir()
    calls = []

    def fake_generate(_self, **kwargs):
        calls.append(kwargs)
        from app.attachments.image_validation import normalize_image

        image = normalize_image(png_bytes())
        if len(calls) == 2:
            raise ImageGenerationError("provider_error", "simulated request failure")
        return [GeneratedImage(image.content, image.media_type, image.width, image.height)]

    monkeypatch.setattr("app.image_generation.OpenAICompatibleImageGenerationProvider.generate", fake_generate)
    bundle = create_image_generation_tool_bundle(
        store=store,
        project=SimpleNamespace(canonical_path=str(project_root)),
    )

    result = bundle.tools[0].invoke({
        "prompt": "a mountain cabin at sunrise",
        "image_count": 3,
    })

    assert len(calls) == 3
    assert all(call["image_count"] == 1 for call in calls)
    assert all("Create independent variation" in call["prompt"] for call in calls)
    assert result["ok"] is True
    assert result["requested_image_count"] == 3
    assert result["image_count"] == 2
    assert result["generation_mode"] == "separate_single_image_requests"
    assert result["errors"] == [{"index": 2, "code": "provider_error", "message": "simulated request failure"}]
    assert result["partial"] is True
    assert len(result["paths"]) == 2
    assert all((project_root / path).is_file() for path in result["paths"])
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
        return [GeneratedImage(image.content, image.media_type, image.width, image.height)]

    monkeypatch.setattr("app.image_generation.QianwenImageGenerationProvider.generate", fake_generate)
    project_root = tmp_path / "project"
    project_root.mkdir()
    bundle = create_image_generation_tool_bundle(store=store, project=SimpleNamespace(canonical_path=str(project_root)))
    result = bundle.tools[0].invoke({"prompt": "a lighthouse", "model": "qwen-image-3.0"})

    assert result["ok"] is True
    assert result["provider"] == "qianwen_cloud"
    assert result["profile_id"] == "image-qianwen-cloud"
    store.close()


def test_image_tool_provider_alias_selects_inactive_qianwen_profile_model(tmp_path: Path, monkeypatch):
    store = Store(tmp_path / "foundation.sqlite3")
    store.save_image_generation_profile({
        "id": "image-qianwen-cloud", "provider": "qianwen_cloud", "name": "Qwen Cloud",
        "base_url": QIANWEN_IMAGE_DEFAULT_BASE_URL, "model": QIANWEN_IMAGE_DEFAULT_MODEL,
        "model_ids": list(QIANWEN_IMAGE_DEFAULT_MODELS),
        "api_key_env": "HYPERAGENT_IMAGE_PROFILE_IMAGE_QIANWEN_CLOUD_API_KEY", "is_active": False,
    })
    monkeypatch.setenv("HYPERAGENT_IMAGE_PROFILE_IMAGE_QIANWEN_CLOUD_API_KEY", "qwen-key")

    def fake_generate(self, *, profile, **_kwargs):
        assert profile["id"] == "image-qianwen-cloud"
        assert profile["model"] == QIANWEN_IMAGE_DEFAULT_MODEL
        from app.attachments.image_validation import normalize_image
        image = normalize_image(png_bytes())
        return [GeneratedImage(image.content, image.media_type, image.width, image.height)]

    monkeypatch.setattr("app.image_generation.QianwenImageGenerationProvider.generate", fake_generate)
    project_root = tmp_path / "project"
    project_root.mkdir()
    bundle = create_image_generation_tool_bundle(store=store, project=SimpleNamespace(canonical_path=str(project_root)))
    result = bundle.tools[0].invoke({"prompt": "a lighthouse", "model": "qwen"})

    assert result["ok"] is True
    assert result["model"] == QIANWEN_IMAGE_DEFAULT_MODEL
    assert result["provider"] == "qianwen_cloud"
    assert result["profile_id"] == "image-qianwen-cloud"
    store.close()


def test_runtime_registers_the_image_generation_capability(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    service = RuntimeService(store)

    assert IMAGE_GENERATION_CAPABILITY in service.builtin_tool_catalog.capabilities

    store.close()
