from __future__ import annotations

import asyncio
import os
import secrets
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .image_generation import (
    GOOGLE_IMAGE_API_KEY_ENV,
    GOOGLE_IMAGE_DEFAULT_BASE_URL,
    GOOGLE_IMAGE_DEFAULT_MODEL,
    GOOGLE_IMAGE_PROFILE_ID,
    image_api_key_env,
)
from .models import normalize_transport_settings


class ImageGenerationSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = GOOGLE_IMAGE_PROFILE_ID
    provider: Literal["google", "qianwen_cloud", "bytedance", "mlx"] = "google"
    name: str = Field(default="Google Gemini Image", min_length=1, max_length=120)
    base_url: str = Field(default=GOOGLE_IMAGE_DEFAULT_BASE_URL, min_length=1, max_length=2_000)
    model: str = Field(default=GOOGLE_IMAGE_DEFAULT_MODEL, min_length=1, max_length=512)
    model_ids: list[str] | None = Field(default=None, max_length=100)
    transport_mode: Literal["system", "direct", "proxy"] = "system"
    proxy_url: str = Field(default="", max_length=2_000)
    api_key: str | None = Field(default=None, min_length=1, max_length=10_000, exclude=True)
    clear_api_key: bool = False
    is_active: bool = False

    @field_validator("id")
    @classmethod
    def validate_profile_id(cls, value: str) -> str:
        normalized = value.strip()
        if normalized not in {"image-google", "image-qianwen-cloud", "image-bytedance", "image-mlx"}:
            raise ValueError("Choose one of the built-in image profiles")
        return normalized

    @field_validator("name", "base_url", "model")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Image-generation profile fields cannot be empty")
        return normalized

    @field_validator("model_ids")
    @classmethod
    def normalize_model_ids(cls, values: list[str] | None, info) -> list[str] | None:
        if values is None:
            return None
        normalized = list(dict.fromkeys(value.strip() for value in values if value.strip()))
        model = str(info.data.get("model") or "").strip()
        if model and model not in normalized:
            normalized.insert(0, model)
        if any(len(value) > 512 for value in normalized):
            raise ValueError("Image-generation model IDs must be 512 characters or fewer")
        return normalized

    @field_validator("proxy_url")
    @classmethod
    def validate_transport(cls, value: str, info) -> str:
        try:
            _, proxy_url = normalize_transport_settings(info.data.get("transport_mode", "system"), value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return proxy_url


def image_generation_settings_payload(profile: dict[str, Any], env_store) -> dict[str, Any]:
    api_key = env_store.value(profile["api_key_env"]) or ""
    return {
        **profile,
        "is_active": bool(profile["is_active"]),
        "api_key_configured": bool(api_key or env_store.configured(profile["api_key_env"])),
        "api_key_length": len(api_key),
    }


def image_generation_api_key_response(env_store, profile: dict[str, Any]) -> JSONResponse:
    key_name = profile["api_key_env"]
    api_key = env_store.value(key_name) or os.environ.get(key_name, "")
    if not api_key:
        raise HTTPException(404, "Image-generation API key is not configured")
    return JSONResponse({"api_key": api_key}, headers={"Cache-Control": "private, no-store"})


def save_image_generation_settings(body: ImageGenerationSettingsRequest, *, store, env_store) -> dict[str, Any]:
    api_key_env = image_api_key_env(body.id)
    existing_key = env_store.configured(api_key_env)
    requires_api_key = body.provider != "mlx"
    if body.is_active and requires_api_key and not body.api_key and not existing_key:
        raise HTTPException(400, "Configure an API key before activating this profile")
    if body.is_active and requires_api_key and body.clear_api_key:
        raise HTTPException(400, "Configure an API key before activating this profile")

    previous_stored_key = env_store.value(api_key_env)
    previous_process_key = os.environ.get(api_key_env)
    credential_changed = False
    try:
        if body.clear_api_key:
            env_store.remove(api_key_env)
            credential_changed = True
        elif body.api_key:
            env_store.set(api_key_env, body.api_key)
            credential_changed = True
        profile = store.save_image_generation_profile({
            **body.model_dump(exclude={"api_key", "clear_api_key"}),
            "api_key_env": api_key_env,
        })
    except Exception:
        if credential_changed:
            if previous_stored_key:
                env_store.set(api_key_env, previous_stored_key)
            else:
                env_store.remove(api_key_env)
            if previous_process_key is None:
                os.environ.pop(api_key_env, None)
            else:
                os.environ[api_key_env] = previous_process_key
        raise
    return image_generation_settings_payload(profile, env_store)


def _profile_response(store, env_store, profile_id: str) -> dict[str, Any]:
    try:
        profile = store.image_generation_profile(profile_id)
    except KeyError as exc:
        raise HTTPException(404, "Image-generation profile not found") from exc
    return image_generation_settings_payload(profile, env_store)


def _register_routes(router, *, store, env_store, authenticate, token_validator=None) -> None:
    async def list_profiles():
        await asyncio.to_thread(store.ensure_default_image_generation_profile)
        profiles = await asyncio.to_thread(store.image_generation_profiles)
        return [image_generation_settings_payload(profile, env_store) for profile in profiles]

    async def save_profile(body: ImageGenerationSettingsRequest):
        try:
            return await asyncio.to_thread(save_image_generation_settings, body, store=store, env_store=env_store)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    async def profile_key(profile_id: str):
        return image_generation_api_key_response(env_store, _profile_response(store, env_store, profile_id))

    async def activate_profile(profile_id: str):
        try:
            profile = store.image_generation_profile(profile_id)
            if profile["provider"] != "mlx" and not env_store.configured(profile["api_key_env"]):
                raise HTTPException(400, "Configure this profile's API key before activating it")
            profile = await asyncio.to_thread(store.activate_image_generation_profile, profile_id)
        except KeyError as exc:
            raise HTTPException(404, "Image-generation profile not found") from exc
        return image_generation_settings_payload(profile, env_store)

    async def delete_profile(profile_id: str):
        try:
            profile = await asyncio.to_thread(store.delete_image_generation_profile, profile_id)
        except KeyError as exc:
            raise HTTPException(404, "Image-generation profile not found") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        env_store.remove(profile["api_key_env"])
        return {"ok": True}

    if token_validator:
        @router.get("/image-generation-settings")
        async def get_local_image_generation_settings():
            return await list_profiles()

        @router.put("/image-generation-settings")
        async def save_local_image_generation_settings(body: ImageGenerationSettingsRequest, request: Request):
            token_validator(request)
            return await save_profile(body)

        @router.get("/image-generation-settings/{profile_id}/api-key")
        async def get_local_image_generation_api_key(profile_id: str, request: Request):
            token_validator(request)
            return await profile_key(profile_id)

        @router.post("/image-generation-settings/{profile_id}/activate")
        async def activate_local_image_generation_profile(profile_id: str, request: Request):
            token_validator(request)
            return await activate_profile(profile_id)

        @router.delete("/image-generation-settings/{profile_id}")
        async def delete_local_image_generation_profile(profile_id: str, request: Request):
            token_validator(request)
            return await delete_profile(profile_id)
    else:
        @router.get("/admin/settings/image-generation")
        async def get_web_image_generation_settings(request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Image-generation settings are unavailable")
            return await list_profiles()

        @router.put("/admin/settings/image-generation")
        async def save_web_image_generation_settings(body: ImageGenerationSettingsRequest, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Image-generation settings are unavailable")
            return await save_profile(body)

        @router.get("/admin/settings/image-generation/{profile_id}/api-key")
        async def get_web_image_generation_api_key(profile_id: str, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Image-generation settings are unavailable")
            return await profile_key(profile_id)

        @router.post("/admin/settings/image-generation/{profile_id}/activate")
        async def activate_web_image_generation_profile(profile_id: str, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Image-generation settings are unavailable")
            return await activate_profile(profile_id)

        @router.delete("/admin/settings/image-generation/{profile_id}")
        async def delete_web_image_generation_profile(profile_id: str, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Image-generation settings are unavailable")
            return await delete_profile(profile_id)


def register_local_image_generation_routes(app, *, store, env_store, runtime_write_token: str, runtime_write_token_header: str) -> None:
    def validate_runtime_token(request: Request) -> None:
        if not secrets.compare_digest(request.headers.get(runtime_write_token_header, ""), runtime_write_token):
            raise HTTPException(403, "Runtime request token is required")
    _register_routes(app, store=store, env_store=env_store, authenticate=lambda _request: None, token_validator=validate_runtime_token)


def register_web_image_generation_routes(router: APIRouter, *, runtime_store, env_store, require_admin) -> None:
    _register_routes(router, store=runtime_store, env_store=env_store, authenticate=require_admin)


__all__ = ["ImageGenerationSettingsRequest", "image_generation_settings_payload", "image_generation_api_key_response", "register_local_image_generation_routes", "register_web_image_generation_routes", "save_image_generation_settings"]
