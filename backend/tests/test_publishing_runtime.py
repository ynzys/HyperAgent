from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime

from langchain_core.messages import AIMessage

from app import runtime
from app.models import ModelProfile, ProjectPermissionPreset, permission_policy_for_preset
from app.publishing import create_publishing_bundle, get_local_publisher
from app.runtime import DeepAgentsAdapter, RunRequest
from test_runtime import _ToolBindingFakeModel, _collect_runtime_events


def test_real_agent_publishing_tool_waits_for_approval_and_publishes(tmp_path, monkeypatch):
    """Exercise actual DeepAgents tool binding and interrupt/resume, not a fake adapter."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>Runtime publication</h1>", encoding="utf-8")
    responses = iter([
        AIMessage(content="", additional_kwargs={"tool_calls": [{
            "id": "publish-call", "type": "function",
            "function": {"name": "publish_website", "arguments": json.dumps({"source_path": "site"})},
        }]}),
        AIMessage(content="Published through the built-in tool."),
    ])
    models = []

    def build_model(**_kwargs):
        model = _ToolBindingFakeModel(messages=responses)
        models.append(model)
        return model

    @contextmanager
    def transport(*_args, **_kwargs):
        yield object()

    monkeypatch.setenv("HYDROAGENT_TEST_API_KEY", "fake-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", transport)
    publisher = get_local_publisher(tmp_path / "state")
    now = datetime.now(UTC)
    profile = ModelProfile(id="profile", name="Test", model="test-model", api_key_env="HYDROAGENT_TEST_API_KEY",
                           api_key_configured=True, created_at=now, updated_at=now)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")

    def request(resume=None):
        return RunRequest(run_id="publish-run", thread_id="publish-thread", project_path=tmp_path,
                          prompt="Publish site" if resume is None else "", profile=profile,
                          permission_policy=permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
                          builtin_tool_bundle=create_publishing_bundle(publisher, tmp_path, "owner"), resume=resume)

    first = asyncio.run(_collect_runtime_events(adapter, request()))
    assert first[-1].kind == "tool_interrupt"
    assert first[-1].payload["interrupt"]["action_requests"][0]["name"] == "publish_website"
    assert publisher.list_sites("owner") == {"publications": []}
    resumed = asyncio.run(_collect_runtime_events(adapter, request({"decisions": [{"type": "approve"}]})))
    assert resumed[-1].kind == "completed", resumed[-1]
    assert "publish_website" in models[-1].bound_tool_names
    assert len(publisher.list_sites("owner")["publications"]) == 1
    assert any(event.kind == "tool.completed" and event.payload.get("tool", {}).get("name") == "publish_website" for event in resumed)
