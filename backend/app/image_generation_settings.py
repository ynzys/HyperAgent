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
)
from .models import normalize_transport_settings


class ImageGenerationSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = GOOGLE_IMAGE_PROFILE_ID
    provider: Literal["google"] = "google"
    name: str = Field(default="Google Gemini Image", min_length=1, max_length=120)
    base_url: str = Field(default=GOOGLE_IMAGE_DEFAULT_BASE_URL, min_length=1, max_length=2_000)
    model: str = Field(default=GOOGLE_IMAGE_DEFAULT_MODEL, min_length=1, max_length=512)
    transport_mode: Literal["system", "direct", "proxy"] = "system"
    proxy_url: str = Field(default="", max_length=2_000)
    api_key: str | None = Field(default=None, min_length=1, max_length=10_000, exclude=True)
    clear_api_key: bool = False
    is_active: bool = False

    @field_validator("id")
    @classmethod
    def validate_profile_id(cls, value: str) -> str:
        if value != GOOGLE_IMAGE_PROFILE_ID:
            raise ValueError("The Google image-generation profile ID is fixed")
        return value

    @field_validator("name", "base_url", "model")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Image-generation profile fields cannot be empty")
        return normalized

    @field_validator("proxy_url")
    @classmethod
    def validate_transport(cls, value: str, info) -> str:
        transport_mode = info.data.get("transport_mode", "system")
        try:
            _, proxy_url = normalize_transport_settings(transport_mode, value)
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


def image_generation_api_key_response(env_store) -> JSONResponse:
    api_key = env_store.value(GOOGLE_IMAGE_API_KEY_ENV) or os.environ.get(GOOGLE_IMAGE_API_KEY_ENV, "")
    if not api_key:
        raise HTTPException(404, "Google image-generation API key is not configured")
    return JSONResponse({"api_key": api_key}, headers={"Cache-Control": "private, no-store"})


def save_image_generation_settings(body: ImageGenerationSettingsRequest, *, store, env_store) -> dict[str, Any]:
    existing_key = env_store.configured(GOOGLE_IMAGE_API_KEY_ENV)
    if body.is_active and not body.api_key and not existing_key:
        raise HTTPException(400, "Configure a Google image-generation API key before activating this profile")
    if body.is_active and body.clear_api_key:
        raise HTTPException(400, "Configure an API key before activating this profile")

    profile = store.save_image_generation_profile({
        **body.model_dump(exclude={"api_key", "clear_api_key"}),
        "api_key_env": GOOGLE_IMAGE_API_KEY_ENV,
    })
    if body.clear_api_key:
        env_store.remove(GOOGLE_IMAGE_API_KEY_ENV)
    elif body.api_key:
        env_store.set(GOOGLE_IMAGE_API_KEY_ENV, body.api_key)
    return image_generation_settings_payload(profile, env_store)


def register_local_image_generation_routes(
    app,
    *,
    store,
    env_store,
    runtime_write_token: str,
    runtime_write_token_header: str,
) -> None:
    def validate_runtime_token(request: Request) -> None:
        provided_token = request.headers.get(runtime_write_token_header, "")
        if not secrets.compare_digest(provided_token, runtime_write_token):
            raise HTTPException(403, "Runtime request token is required")

    @app.get("/image-generation-settings")
    async def get_local_image_generation_settings():
        profile = await asyncio.to_thread(store.ensure_default_image_generation_profile)
        return image_generation_settings_payload(profile, env_store)

    @app.get("/image-generation-settings/api-key")
    async def get_local_image_generation_api_key(request: Request):
        validate_runtime_token(request)
        return image_generation_api_key_response(env_store)

    @app.put("/image-generation-settings")
    async def save_local_image_generation_settings(body: ImageGenerationSettingsRequest, request: Request):
        validate_runtime_token(request)
        try:
            return await asyncio.to_thread(
                save_image_generation_settings, body, store=store, env_store=env_store
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


def register_web_image_generation_routes(
    router: APIRouter,
    *,
    runtime_store,
    env_store,
    require_admin,
) -> None:
    @router.get("/admin/settings/image-generation")
    async def get_web_image_generation_settings(request: Request):
        await require_admin(request)
        if runtime_store is None or env_store is None:
            raise HTTPException(503, "Image-generation settings are unavailable")
        profile = await asyncio.to_thread(runtime_store.ensure_default_image_generation_profile)
        return image_generation_settings_payload(profile, env_store)

    @router.get("/admin/settings/image-generation/api-key")
    async def get_web_image_generation_api_key(request: Request):
        await require_admin(request)
        if runtime_store is None or env_store is None:
            raise HTTPException(503, "Image-generation settings are unavailable")
        return image_generation_api_key_response(env_store)

    @router.put("/admin/settings/image-generation")
    async def save_web_image_generation_settings(body: ImageGenerationSettingsRequest, request: Request):
        await require_admin(request)
        if runtime_store is None or env_store is None:
            raise HTTPException(503, "Image-generation settings are unavailable")
        try:
            return await asyncio.to_thread(
                save_image_generation_settings, body, store=runtime_store, env_store=env_store
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


__all__ = [
    "ImageGenerationSettingsRequest",
    "image_generation_settings_payload",
    "image_generation_api_key_response",
    "register_local_image_generation_routes",
    "register_web_image_generation_routes",
    "save_image_generation_settings",
]
