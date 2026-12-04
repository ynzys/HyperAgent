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
    GOOGLE_IMAGE_API_KEY_ENV,
    GOOGLE_IMAGE_PROFILE_ID,
    IMAGE_GENERATION_CAPABILITY,
    GoogleImageGenerationProvider,
    ImageGenerationError,
    create_image_generation_tool_bundle,
    extract_google_image,
    google_image_endpoint,
    google_image_request,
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
    assert initial.json()["id"] == GOOGLE_IMAGE_PROFILE_ID
    assert initial.json()["is_active"] is False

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
    assert client.get("/image-generation-settings/api-key").status_code == 403
    key_response = client.get("/image-generation-settings/api-key", headers={"X-Runtime-Token": "runtime-token"})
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
    assert response.json()["provider"] == "google"
    env_store.set(GOOGLE_IMAGE_API_KEY_ENV, "web-secret")
    key_response = client.get(
        "/admin/settings/image-generation/api-key", headers={"X-Admin": "yes"}
    )
    assert key_response.status_code == 200
    assert key_response.json() == {"api_key": "web-secret"}

    store.close()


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


def test_runtime_registers_the_image_generation_capability(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    service = RuntimeService(store)

    assert IMAGE_GENERATION_CAPABILITY in service.builtin_tool_catalog.capabilities

    store.close()
