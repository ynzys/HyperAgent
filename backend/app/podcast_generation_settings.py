from __future__ import annotations

import asyncio
import os
import secrets
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import normalize_transport_settings
from .podcast_generation import (
    PODCAST_GENERATION_API_KEY_ENV,
    PODCAST_GENERATION_DEFAULT_BASE_URL,
    PODCAST_GENERATION_DEFAULT_MODEL,
    PODCAST_GENERATION_PROFILE_ID,
    QWEN_TTS_API_KEY_ENV,
    QWEN_TTS_PROFILE_ID,
    validate_podcast_generation_base_url,
)


class PodcastGenerationSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = "bytedance"
    id: str = PODCAST_GENERATION_PROFILE_ID
    name: str = Field(default="Seed-Audio 播客生成", min_length=1, max_length=120)
    base_url: str = Field(default=PODCAST_GENERATION_DEFAULT_BASE_URL, min_length=1, max_length=2_000)
    model: str = Field(default=PODCAST_GENERATION_DEFAULT_MODEL, min_length=1, max_length=512)
    model_ids: list[str] | None = Field(default=None, max_length=100)
    transport_mode: str = "direct"
    proxy_url: str = Field(default="", max_length=2_000)
    tos_bucket: str = Field(default="", max_length=63)
    tos_prefix: str = Field(default="hyperagent/podcasts/", max_length=512)
    api_key: str | None = Field(default=None, min_length=1, max_length=10_000, exclude=True)
    clear_api_key: bool = False
    is_active: bool = False

    @field_validator("id")
    @classmethod
    def validate_profile_id(cls, value: str, info) -> str:
        normalized = value.strip()
        expected_id = QWEN_TTS_PROFILE_ID if info.data.get("provider") == "qwen3_tts" else PODCAST_GENERATION_PROFILE_ID
        if normalized != expected_id:
            raise ValueError("Choose a supported audio-generation profile")
        return normalized

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, value: str) -> str:
        normalized = value.strip()
        if normalized not in {"bytedance", "qwen3_tts"}:
            raise ValueError("Choose Volcengine Seed-Audio or Qwen3-TTS")
        return normalized

    @field_validator("name", "base_url", "model")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Podcast-generation profile fields cannot be empty")
        return normalized

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        return validate_podcast_generation_base_url(value)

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
            raise ValueError("Podcast-generation model IDs must be 512 characters or fewer")
        return normalized

    @field_validator("transport_mode")
    @classmethod
    def validate_transport_mode(cls, value: str) -> str:
        if value not in {"system", "direct", "proxy"}:
            raise ValueError("Choose a supported network mode")
        return value

    @field_validator("proxy_url")
    @classmethod
    def validate_proxy_url(cls, value: str, info) -> str:
        try:
            _, proxy_url = normalize_transport_settings(info.data.get("transport_mode", "direct"), value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return proxy_url


def podcast_generation_settings_payload(profile: dict[str, Any], env_store) -> dict[str, Any]:
    api_key = env_store.value(profile["api_key_env"]) or ""
    return {
        **profile,
        "is_active": bool(profile["is_active"]),
        "api_key_configured": bool(api_key or env_store.configured(profile["api_key_env"])),
        "api_key_length": len(api_key),
    }


def podcast_generation_api_key_response(env_store, profile: dict[str, Any]) -> JSONResponse:
    key_name = profile["api_key_env"]
    api_key = env_store.value(key_name) or os.environ.get(key_name, "")
    if not api_key:
        raise HTTPException(404, "Podcast-generation API key is not configured")
    return JSONResponse({"api_key": api_key}, headers={"Cache-Control": "private, no-store"})


def save_podcast_generation_settings(body: PodcastGenerationSettingsRequest, *, store, env_store) -> dict[str, Any]:
    api_key_env = QWEN_TTS_API_KEY_ENV if body.provider == "qwen3_tts" else PODCAST_GENERATION_API_KEY_ENV
    existing_key = env_store.configured(api_key_env)
    requires_key = body.provider == "bytedance"
    if body.is_active and requires_key and not body.api_key and not existing_key:
        raise HTTPException(400, "Configure the Volcengine Ark API key before setting this profile as default")
    if body.is_active and requires_key and body.clear_api_key:
        raise HTTPException(400, "Configure the Volcengine Ark API key before setting this profile as default")
    previous_key = env_store.value(api_key_env)
    previous_process_key = os.environ.get(api_key_env)
    credential_changed = False
    try:
        if body.clear_api_key:
            env_store.remove(api_key_env)
            credential_changed = True
        elif body.api_key:
            env_store.set(api_key_env, body.api_key)
            credential_changed = True
        profile = store.save_podcast_generation_profile({
            **body.model_dump(exclude={"api_key", "clear_api_key"}),
            "api_key_env": api_key_env,
        })
    except Exception:
        if credential_changed:
            if previous_key:
                env_store.set(api_key_env, previous_key)
            else:
                env_store.remove(api_key_env)
            if previous_process_key is None:
                os.environ.pop(api_key_env, None)
            else:
                os.environ[api_key_env] = previous_process_key
        raise
    return podcast_generation_settings_payload(profile, env_store)


def _profile_response(store, env_store, profile_id: str) -> dict[str, Any]:
    try:
        return podcast_generation_settings_payload(store.podcast_generation_profile(profile_id), env_store)
    except KeyError as exc:
        raise HTTPException(404, "Podcast-generation profile not found") from exc


def _register_routes(router, *, store, env_store, authenticate, token_validator=None) -> None:
    async def list_profiles():
        await asyncio.to_thread(store.ensure_default_podcast_generation_profile)
        profiles = await asyncio.to_thread(store.podcast_generation_profiles)
        return [podcast_generation_settings_payload(profile, env_store) for profile in profiles]

    async def save_profile(body: PodcastGenerationSettingsRequest):
        try:
            return await asyncio.to_thread(save_podcast_generation_settings, body, store=store, env_store=env_store)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    async def profile_key(profile_id: str):
        return podcast_generation_api_key_response(env_store, _profile_response(store, env_store, profile_id))

    async def activate_profile(profile_id: str):
        try:
            profile = store.podcast_generation_profile(profile_id)
            if profile["provider"] == "bytedance" and not env_store.configured(profile["api_key_env"]):
                raise HTTPException(400, "Configure the Volcengine Ark API key before setting this profile as default")
            profile = await asyncio.to_thread(store.activate_podcast_generation_profile, profile_id)
        except KeyError as exc:
            raise HTTPException(404, "Podcast-generation profile not found") from exc
        return podcast_generation_settings_payload(profile, env_store)

    if token_validator:
        @router.get("/podcast-generation-settings")
        async def get_local_podcast_generation_settings():
            return await list_profiles()

        @router.put("/podcast-generation-settings")
        async def save_local_podcast_generation_settings(body: PodcastGenerationSettingsRequest, request: Request):
            token_validator(request)
            return await save_profile(body)

        @router.get("/podcast-generation-settings/{profile_id}/api-key")
        async def get_local_podcast_generation_api_key(profile_id: str, request: Request):
            token_validator(request)
            return await profile_key(profile_id)

        @router.post("/podcast-generation-settings/{profile_id}/activate")
        async def activate_local_podcast_generation_profile(profile_id: str, request: Request):
            token_validator(request)
            return await activate_profile(profile_id)
    else:
        @router.get("/admin/settings/podcast-generation")
        async def get_web_podcast_generation_settings(request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Podcast-generation settings are unavailable")
            return await list_profiles()

        @router.put("/admin/settings/podcast-generation")
        async def save_web_podcast_generation_settings(body: PodcastGenerationSettingsRequest, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Podcast-generation settings are unavailable")
            return await save_profile(body)

        @router.get("/admin/settings/podcast-generation/{profile_id}/api-key")
        async def get_web_podcast_generation_api_key(profile_id: str, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Podcast-generation settings are unavailable")
            return await profile_key(profile_id)

        @router.post("/admin/settings/podcast-generation/{profile_id}/activate")
        async def activate_web_podcast_generation_profile(profile_id: str, request: Request):
            await authenticate(request)
            if store is None or env_store is None:
                raise HTTPException(503, "Podcast-generation settings are unavailable")
            return await activate_profile(profile_id)


def register_local_podcast_generation_routes(app, *, store, env_store, runtime_write_token: str, runtime_write_token_header: str) -> None:
    def validate_runtime_token(request: Request) -> None:
        if not secrets.compare_digest(request.headers.get(runtime_write_token_header, ""), runtime_write_token):
            raise HTTPException(403, "Runtime request token is required")

    _register_routes(
        app,
        store=store,
        env_store=env_store,
        authenticate=lambda _request: None,
        token_validator=validate_runtime_token,
    )


def register_web_podcast_generation_routes(router, *, runtime_store, env_store, require_admin) -> None:
    async def authenticate(request: Request):
        await require_admin(request)

    _register_routes(router, store=runtime_store, env_store=env_store, authenticate=authenticate)
