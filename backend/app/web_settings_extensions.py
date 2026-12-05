"""Web-only use catalogs and administrator settings read endpoints.

Configuration catalogs remain administrator-only. These use catalogs deliberately
project metadata, never server launch configuration or credential values.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .web_access import DEEPSEEK_API_KEY_ENV, TAVILY_API_KEY_ENV
from .image_generation_settings import register_web_image_generation_routes
from .video_generation_settings import register_web_video_generation_routes
from .podcast_generation_settings import register_web_podcast_generation_routes


def agent_use_catalog(
    catalog, allowed_names: set[str] | None, *, include_project_agents: bool = True,
    key_allowed_names: set[str] | None = None,
) -> dict:
    fields = {"name", "version", "description", "scope", "source", "status", "content_hash",
              "capability_hash", "resource_count", "mcp_requirements", "overrides", "overridden_by", "effective"}
    def visible(item, group: str) -> bool:
        if item.status != "ready":
            return False
        if group == "project_agents":
            return include_project_agents and (key_allowed_names is None or item.name in key_allowed_names)
        if allowed_names is None:
            return key_allowed_names is None or item.name in key_allowed_names
        if group == "effective_agents" and item.scope == "project":
            return include_project_agents and (key_allowed_names is None or item.name in key_allowed_names)
        return item.name in allowed_names and (key_allowed_names is None or item.name in key_allowed_names)

    return {**{
        group: [item.model_dump(mode="json", include=fields) for item in getattr(catalog, group)
                if visible(item, group)]
        for group in ("distribution_agents", "global_agents", "project_agents", "effective_agents")
    }, "catalog_hash": catalog.catalog_hash}


def register_web_settings_extensions(
    router: APIRouter, *, identity, runtime, env, skills, mcp,
    require_account: Callable, require_admin: Callable, require_project: Callable,
) -> None:
    register_web_image_generation_routes(
        router,
        runtime_store=runtime,
        env_store=env,
        require_admin=require_admin,
    )
    register_web_video_generation_routes(
        router,
        runtime_store=runtime,
        env_store=env,
        require_admin=require_admin,
    )
    register_web_podcast_generation_routes(
        router,
        runtime_store=runtime,
        env_store=env,
        require_admin=require_admin,
    )

    async def use_project(request: Request, project_id: str | None):
        account = await require_account(request)
        if account.role != "admin":
            grant = await asyncio.to_thread(identity.service_grant, account.id)
            if not grant.service_enabled:
                raise HTTPException(403, "Service access is not enabled")
        return await require_project(account, project_id, request) if project_id is not None else None

    @router.get("/skills")
    async def available_skills(request: Request, project_id: str | None = None):
        project = await use_project(request, project_id)
        if skills is None:
            raise HTTPException(503, "Skill catalog is unavailable")
        catalog = await asyncio.to_thread(skills.catalog, project)
        fields = {"name", "description", "scope", "source", "status", "content_hash", "resource_count"}
        return {**{
            group: [item.model_dump(mode="json", include=fields) for item in getattr(catalog, group) if item.status == "ready"]
            for group in ("global_skills", "project_skills", "effective_skills")
        }, "catalog_hash": catalog.catalog_hash}

    @router.get("/mcp/servers")
    async def available_mcp_servers(request: Request, project_id: str | None = None):
        project = await use_project(request, project_id)
        if mcp is None:
            raise HTTPException(503, "MCP catalog is unavailable")
        catalog = await asyncio.to_thread(mcp.catalog, Path(project.canonical_path) if project else None)
        fields = {"server_id", "scope", "source", "status", "transport", "enabled", "trusted", "config_fingerprint"}
        return {"servers": [
            {**item.model_dump(mode="json", include=fields), "args": [], "env_keys": [], "header_keys": [], "tool_allowlist": [], "tool_denylist": []}
            for item in catalog.servers if item.status == "ready" and item.enabled and item.trusted
        ], "catalog_hash": catalog.catalog_hash}

    async def secret_response(request: Request, kind: str, profile_id: str | None = None):
        await require_admin(request)
        if env is None or (kind not in {"tavily", "deepseek"} and runtime is None):
            raise HTTPException(503, "Credential settings are unavailable")
        try:
            if kind == "model":
                profile = await asyncio.to_thread(runtime.profile_or_raise, profile_id)
                name = profile.api_key_env
            elif kind == "audio":
                profile = await asyncio.to_thread(runtime.audio_transcription_profile, profile_id)
                name = profile["api_key_env"]
            elif kind == "video":
                profile = await asyncio.to_thread(runtime.video_understanding_profile, profile_id)
                name = profile["api_key_env"]
            elif kind == "ocr":
                profile = await asyncio.to_thread(runtime.ocr_profile, profile_id)
                name = profile["api_key_env"]
            elif kind == "deepseek":
                name = DEEPSEEK_API_KEY_ENV
            else:
                name = TAVILY_API_KEY_ENV
        except KeyError as exc:
            raise HTTPException(404, "Profile not found") from exc
        return JSONResponse({"api_key": env.value(name) or os.environ.get(name, "")}, headers={"Cache-Control": "private, no-store"})

    @router.get("/models/{profile_id}/api-key")
    async def model_api_key(profile_id: str, request: Request):
        return await secret_response(request, "model", profile_id)

    @router.get("/admin/settings/audio-profiles/{profile_id}/api-key")
    async def audio_api_key(profile_id: str, request: Request):
        return await secret_response(request, "audio", profile_id)

    @router.get("/admin/settings/video-profiles/{profile_id}/api-key")
    async def video_api_key(profile_id: str, request: Request):
        return await secret_response(request, "video", profile_id)

    @router.get("/admin/settings/ocr-profiles/{profile_id}/api-key")
    async def ocr_api_key(profile_id: str, request: Request):
        return await secret_response(request, "ocr", profile_id)

    @router.get("/admin/settings/web/tavily-api-key")
    async def tavily_api_key(request: Request):
        return await secret_response(request, "tavily")

    @router.get("/admin/settings/web/deepseek-api-key")
    async def deepseek_api_key(request: Request):
        return await secret_response(request, "deepseek")

    @router.get("/admin/accounts/{account_id}/projects")
    async def account_projects(account_id: str, request: Request):
        await require_admin(request)
        if runtime is None:
            raise HTTPException(503, "Project catalog is unavailable")
        if await asyncio.to_thread(identity.account, account_id) is None:
            raise HTTPException(404, "Account not found")
        result = []
        for project_id in await asyncio.to_thread(identity.owned_project_ids, account_id):
            try:
                project = await asyncio.to_thread(runtime.project, project_id)
            except KeyError:
                continue
            result.append({"id": project.id, "display_name": project.display_name,
                           "archived": project.archived, "removed": project.removed,
                           "owner_account_id": account_id})
        return {"items": result}
