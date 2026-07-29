from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .env_store import LocalEnvStore
from .model_catalog import DiscoveredModel, fetch_openai_model_catalog, normalize_base_url
from .models import (
    ConversationState,
    RequestProtocol,
    TransportMode,
    normalize_auto_compact_threshold,
    normalize_transport_settings,
)
from .service import CheckpointCleanupError, RuntimeService
from .store import Store

logger = logging.getLogger("hyperagent.api")

DATA_ROOT = Path(os.environ.get("HYPERAGENT_DATA_DIR", Path.home() / ".hyperagent"))
STATE_ROOT = DATA_ROOT / "hyperagent"
store = Store(STATE_ROOT / "foundation.sqlite3")
local_env = LocalEnvStore(STATE_ROOT / ".env")
local_env.load_into_process()
service = RuntimeService(store)

app = FastAPI(title="HyperAgent Runtime")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:7173", "http://localhost:7173", "http://tauri.localhost"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class OpenProjectRequest(BaseModel):
    path: str


class ProjectTitleRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Project name must not be empty")
        return normalized


class ProjectOrderRequest(BaseModel):
    state: str
    project_ids: list[str]

    @field_validator("state")
    @classmethod
    def validate_project_state(cls, value: str) -> str:
        if value not in {"active", "archived", "removed"}:
            raise ValueError("Project state must be active, archived, or removed")
        return value


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)


class ContextUsageRequest(BaseModel):
    draft: str = Field(default="", max_length=100_000)


class ContextSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_compact_threshold: float

    @field_validator("auto_compact_threshold", mode="before")
    @classmethod
    def validate_auto_compact_threshold(cls, value: float | int) -> float:
        return normalize_auto_compact_threshold(value)


class CreateConversationRequest(BaseModel):
    model_profile_id: str | None = None
    model_id: str | None = None


class ConversationModelProfileRequest(BaseModel):
    model_profile_id: str | None
    model_id: str | None = None


class ConversationTitleRequest(BaseModel):
    title: str

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Conversation title must not be empty")
        if len(normalized) > 120:
            raise ValueError("Conversation title must be at most 120 characters")
        return normalized


class ConversationOrderRequest(BaseModel):
    state: ConversationState
    conversation_ids: list[str]


class ProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = None
    name: str
    provider: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key_env: str = ""
    api_key: str | None = Field(default=None, min_length=1, max_length=10_000, exclude=True)
    clear_api_key: bool = False
    temperature: float = 0.2
    request_protocol: RequestProtocol = RequestProtocol.CHAT_COMPLETIONS
    transport_mode: TransportMode = TransportMode.SYSTEM
    proxy_url: str = ""
    is_default: bool = False

    @field_validator("api_key_env")
    @classmethod
    def validate_api_key_env(cls, value: str) -> str:
        value = value.strip()
        if value and not value.replace("_", "a").isalnum() or value[:1].isdigit():
            raise ValueError("API key environment variable must be an environment-variable name, such as OPENAI_API_KEY")
        return value

    @model_validator(mode="after")
    def validate_transport_settings(self) -> "ProfileRequest":
        self.transport_mode, self.proxy_url = normalize_transport_settings(self.transport_mode, self.proxy_url)
        return self


class ModelCapabilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=512)
    context_window: int | None = Field(default=None, ge=1)

    @field_validator("model_id")
    @classmethod
    def validate_model_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A model ID is required")
        return normalized

@app.get("/health")
def health():
    return {"ok": True, "data_root": str(DATA_ROOT)}


@app.get("/context-settings")
def get_context_settings():
    return store.context_settings().model_dump(mode="json")


@app.put("/context-settings")
def save_context_settings(body: ContextSettingsRequest):
    return store.save_context_settings(body.auto_compact_threshold).model_dump(mode="json")


@app.get("/projects")
def list_projects(state: str | None = None, archived: bool = False):
    try:
        return store.projects(state=state or ("archived" if archived else "active"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/projects/order")
def reorder_projects(body: ProjectOrderRequest):
    try:
        return store.reorder_projects(body.state, body.project_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/projects/open")
def open_project(body: OpenProjectRequest):
    try:
        project = store.open_project(body.path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"project": project, "conversations": store.conversations(project.id)}


@app.post("/projects/choose-folder")
def choose_project_folder():
    """Open the native folder picker on the machine running this Runtime."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            selected_path = filedialog.askdirectory(parent=root, title="Select HyperAgent project folder")
        finally:
            root.destroy()
    except Exception as exc:
        raise HTTPException(501, "The local folder picker is unavailable in this Runtime") from exc

    if not selected_path:
        return {"cancelled": True}

    try:
        project = store.open_project(selected_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"cancelled": False, "project": project, "conversations": store.conversations(project.id)}


@app.patch("/projects/{project_id}")
def rename_project(project_id: str, body: ProjectTitleRequest):
    try:
        return store.rename_project(project_id, body.display_name)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/projects/{project_id}/archive")
def archive_project(project_id: str):
    try:
        return store.archive_project(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/projects/{project_id}/restore")
def restore_project(project_id: str):
    try:
        return store.restore_project(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/projects/{project_id}/remove")
async def remove_project(project_id: str):
    try:
        return await service.remove_project(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/projects/{project_id}/restore-to-list")
def restore_project_to_list(project_id: str):
    try:
        return store.restore_project_to_list(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/projects/{project_id}/open-directory")
def open_project_directory(project_id: str):
    try:
        project_path = Path(store.project(project_id).canonical_path)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    if not project_path.is_dir():
        raise HTTPException(409, "The project directory is no longer available")

    command = ["explorer.exe", str(project_path)] if sys.platform == "win32" else ["open", str(project_path)] if sys.platform == "darwin" else ["xdg-open", str(project_path)]
    try:
        subprocess.Popen(command)
    except OSError as exc:
        logger.warning("Unable to open project directory %s", project_path, exc_info=exc)
        raise HTTPException(503, "Unable to open the project directory") from exc
    return {"ok": True}


@app.delete("/projects/{project_id}")
async def delete_project(project_id: str):
    try:
        await service.delete_project(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except CheckpointCleanupError as exc:
        raise HTTPException(500, "Unable to clear the project runtime state; the project was not deleted.") from exc
    return {"ok": True}


@app.get("/projects/{project_id}")
def get_project(project_id: str, state: ConversationState = ConversationState.ACTIVE):
    try:
        return {"project": store.project(project_id), "conversations": store.conversations(project_id, state)}
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/projects/{project_id}/conversations")
def list_conversations(project_id: str, state: ConversationState = ConversationState.ACTIVE):
    try:
        store.project(project_id)
        return store.conversations(project_id, state)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/projects/{project_id}/conversations/order")
def reorder_conversations(project_id: str, body: ConversationOrderRequest):
    try:
        return store.reorder_conversations(project_id, body.state, body.conversation_ids)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/projects/{project_id}/tree")
def project_tree(project_id: str, path: str = "", depth: int = 1):
    try:
        root = Path(store.project(project_id).canonical_path)
        target = (root / path).resolve()
        target.relative_to(root)
    except (KeyError, ValueError) as exc:
        raise HTTPException(404, "Project or path not found") from exc
    if not target.exists() or not target.is_dir():
        raise HTTPException(400, "Path is not a directory")
    items: list[dict[str, Any]] = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:250]:
        items.append({"name": entry.name, "path": entry.relative_to(root).as_posix(), "kind": "directory" if entry.is_dir() else "file"})
    return {"path": path, "items": items}


@app.post("/projects/{project_id}/conversations")
def create_conversation(project_id: str, body: CreateConversationRequest | None = None):
    try:
        return store.create_conversation(project_id, body.model_profile_id if body else None, body.model_id if body else None)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str):
    try:
        return store.conversation_detail(conversation_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/conversations/{conversation_id}/context-usage")
def get_context_usage(conversation_id: str, body: ContextUsageRequest):
    try:
        return service.context_usage(conversation_id, body.draft)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/conversations/{conversation_id}/compact")
async def compact_conversation(conversation_id: str):
    try:
        result = await service.compact(conversation_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {
        "compacted": result.compacted,
        "summarized_message_count": result.summarized_message_count,
    }


@app.patch("/conversations/{conversation_id}")
async def update_conversation_title(conversation_id: str, body: ConversationTitleRequest):
    try:
        return await service.rename_conversation(conversation_id, body.title)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.patch("/conversations/{conversation_id}/model-profile")
async def update_conversation_model_profile(conversation_id: str, body: ConversationModelProfileRequest):
    try:
        return await service.set_conversation_model_profile(conversation_id, body.model_profile_id, body.model_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/conversations/{conversation_id}/archive")
async def archive_conversation(conversation_id: str):
    try:
        return await service.archive_conversation(conversation_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/conversations/{conversation_id}/restore")
async def restore_conversation(conversation_id: str):
    try:
        return await service.restore_conversation(conversation_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    try:
        await service.delete_conversation(conversation_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except CheckpointCleanupError as exc:
        raise HTTPException(500, "Unable to clear the conversation runtime state; the conversation was not deleted.") from exc
    return {"ok": True}


@app.post("/conversations/{conversation_id}/messages")
async def send_message(conversation_id: str, body: SendMessageRequest):
    try:
        message, run, queued = await service.start(conversation_id, body.content)
        return {"message": message, "run": run, "queued": queued}
    except (KeyError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/runs/{run_id}/events")
async def run_events(run_id: str):
    async def source():
        async for event in service.events(run_id):
            yield f"event: {event.kind}\ndata: {json.dumps(event.model_dump())}\n\n"
        yield "event: end\ndata: {}\n\n"
    return StreamingResponse(source(), media_type="text/event-stream")


@app.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str):
    try:
        run = await service.cancel(run_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"run": run}


@app.get("/model-profiles")
def profiles():
    return [profile_response(profile) for profile in store.model_profiles()]


def profile_response(profile):
    stored_api_key = local_env.value(profile.api_key_env)
    return profile.model_dump(mode="json") | {
        "api_key_configured": local_env.configured(profile.api_key_env),
        "api_key_length": len(stored_api_key),
    }


def model_catalog_response(profile):
    capabilities = store.model_capabilities_for_profile(profile.id)
    return {
        "base_url": normalize_base_url(profile.base_url),
        "models": [capability.model_id for capability in capabilities],
        "capabilities": [capability.model_dump(mode="json") for capability in capabilities],
    }


def preview_model_catalog_response(base_url: str, models: list[str | DiscoveredModel]):
    """Return discovery data without assigning it to a saved Profile."""

    discovered_by_id: dict[str, DiscoveredModel] = {}
    for item in models:
        model = DiscoveredModel(item) if isinstance(item, str) else item
        model_id = model.model_id.strip()
        if not model_id:
            continue
        existing = discovered_by_id.get(model_id)
        discovered_by_id[model_id] = DiscoveredModel(
            model_id=model_id,
            context_window=model.context_window if model.context_window is not None else (existing.context_window if existing else None),
        )
    discovered_models = [discovered_by_id[model_id] for model_id in sorted(discovered_by_id)]
    return {
        "base_url": normalize_base_url(base_url),
        "models": [model.model_id for model in discovered_models],
        "capabilities": [
            {
                "model_id": model.model_id,
                "context_window": model.context_window,
                "source": "provider" if model.context_window is not None else "unknown",
            }
            for model in discovered_models
        ],
    }


@app.post("/model-profiles")
def save_profile(body: ProfileRequest):
    try:
        profile_data = body.model_dump(exclude={"api_key", "clear_api_key"})
        profile = store.save_profile(profile_data)
        if body.clear_api_key:
            local_env.remove(profile.api_key_env)
        elif body.api_key:
            local_env.set(profile.api_key_env, body.api_key)
        return profile_response(profile)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/model-profiles/{profile_id}/api-key")
def profile_api_key(profile_id: str):
    try:
        profile = store._profile_or_raise(profile_id)
        return {"api_key": local_env.value(profile.api_key_env)}
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/model-profiles/models/preview")
def preview_profile_models(body: ProfileRequest):
    """Discover models for a not-yet-saved connection without persisting a catalog."""
    try:
        base_url = normalize_base_url(body.base_url)
        if not base_url:
            raise ValueError("Set an API URL before loading models")
        if not body.api_key:
            raise ValueError("Enter an API key before loading models")
        models = fetch_openai_model_catalog(
            base_url,
            body.api_key,
            transport_mode=body.transport_mode,
            proxy_url=body.proxy_url,
        )
        return preview_model_catalog_response(base_url, models)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/model-profiles/{profile_id}/models")
def profile_models(profile_id: str):
    try:
        profile = store._profile_or_raise(profile_id)
        return model_catalog_response(profile)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/model-profiles/{profile_id}/models/refresh")
def refresh_profile_models(profile_id: str):
    try:
        profile = store._profile_or_raise(profile_id)
        base_url = normalize_base_url(profile.base_url)
        api_key = os.environ.get(profile.api_key_env, "")
        if not base_url:
            raise ValueError("Set an API URL before loading models")
        if not api_key:
            raise ValueError("Save an API key before loading models")
        store.replace_models_for_profile(
            profile.id,
            fetch_openai_model_catalog(
                base_url,
                api_key,
                transport_mode=profile.transport_mode,
                proxy_url=profile.proxy_url,
            ),
        )
        return model_catalog_response(profile)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/model-profiles/{profile_id}/model-capabilities")
def save_model_capability(profile_id: str, body: ModelCapabilityRequest):
    try:
        profile = store._profile_or_raise(profile_id)
        capability = store.save_model_capability(
            profile.id,
            body.model_id,
            context_window=body.context_window,
        )
        return capability.model_dump(mode="json")
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/model-profiles/{profile_id}/default")
def set_default_profile(profile_id: str):
    try:
        profile = store.set_default_profile(profile_id)
        return profile_response(profile)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/model-profiles/{profile_id}")
def delete_profile(profile_id: str):
    try:
        profile = store.delete_profile(profile_id)
        if not store.api_key_env_is_referenced(profile.api_key_env):
            local_env.remove(profile.api_key_env)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ok": True}
