import asyncio
import base64
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
from itertools import repeat
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from PIL import Image
from pydantic import BaseModel, Field

import app.runtime as runtime
from app.models import ModelCapability, ModelParameterConfig, ModelProfile, ModelProvider, PermissionDecision, PermissionPolicy, ProjectPermissionPreset, ReasoningLevelOption, RequestProtocol, VisionInputState, permission_policy_for_preset, web_permission_policy_for_preset
from app.runtime import DeepAgentsAdapter, EffectiveThreadContext, ManualCompactionResult, RunRequest
from app.skills import SkillDescriptor, SkillSources
from app.tooling import ToolBinding, ToolBundle
from app.product import env_name


def test_stdio_mcp_toolset_defaults_to_conversation_scope_and_replaces_changed_config(tmp_path: Path, monkeypatch):
    created: list[Any] = []

    class FakeToolSet:
        def __init__(self, manager, refs, project_path):
            self.manager = manager
            self.refs = refs
            self.project_path = project_path
            self.tools = [SimpleNamespace(name=f"tool-{len(created)}")]
            self.start_calls = 0
            self.close_calls = 0
            self.cancel_calls = 0
            created.append(self)

        def start(self):
            self.start_calls += 1
            return self.tools

        def cancel_pending(self):
            self.cancel_calls += 1

        def close(self):
            self.close_calls += 1

    class Manager:
        def __init__(self):
            self.version = "one"

        def server_config(self, scope, server_id, project_path):
            return {
                "type": "stdio",
                "command": "mcp-server",
                "version": self.version,
            }

    monkeypatch.setattr(runtime, "McpRunToolSet", FakeToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    manager = Manager()
    refs = ("mcp:global:example",)

    first, first_persistent = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-one")
    second, second_persistent = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-one")
    assert first is second
    assert first_persistent and second_persistent
    assert first.start_calls == 1

    another_conversation, another_conversation_persistent = adapter.mcp_toolset(
        manager, refs, tmp_path, thread_id="thread-two"
    )
    assert another_conversation is not first
    assert another_conversation_persistent

    manager.version = "two"
    replacement, replacement_persistent = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-one")
    assert replacement is not first
    assert replacement_persistent
    assert first.close_calls == 1
    assert another_conversation.close_calls == 1

    another_project, another_project_persistent = adapter.mcp_toolset(
        manager, refs, tmp_path / "another-project", thread_id="thread-one"
    )
    assert another_project is not replacement
    assert another_project_persistent

    adapter.close_mcp_connections()
    assert replacement.close_calls == 1
    assert another_project.close_calls == 1


def test_stdio_mcp_toolset_uses_configured_concurrency_limit(tmp_path: Path, monkeypatch):
    created: list[Any] = []

    class FakeToolSet:
        def __init__(self, manager, refs, project_path, *, max_concurrency=1):
            self.tools = []
            self.max_concurrency = max_concurrency
            self.active_runs = 0
            self.active_calls = 0
            self.last_used = 0
            created.append(self)

        @property
        def healthy(self):
            return True

        def start(self):
            return self.tools

        def close(self):
            pass

    class Manager:
        def server_config(self, scope, server_id, project_path):
            return {"type": "stdio", "command": "server", "maxConcurrency": 3}

    monkeypatch.setattr(runtime, "McpRunToolSet", FakeToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")

    toolset, persistent = adapter.mcp_toolset(Manager(), ("mcp:global:server",), tmp_path, thread_id="thread-one")

    assert persistent
    assert toolset.max_concurrency == 3
    assert len(created) == 1


def test_stdio_mcp_toolset_can_be_shared_across_conversations_but_not_projects(tmp_path: Path, monkeypatch):
    created: list[Any] = []

    class FakeToolSet:
        def __init__(self, manager, refs, project_path, *, max_concurrency=1):
            self.tools = [SimpleNamespace(name=f"tool-{len(created)}")]
            self.close_calls = 0
            created.append(self)

        def start(self):
            return self.tools

        def close(self):
            self.close_calls += 1

    class Manager:
        def server_config(self, scope, server_id, project_path):
            return {"type": "stdio", "command": "server", "reuseScope": "project"}

    monkeypatch.setattr(runtime, "McpRunToolSet", FakeToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    manager = Manager()
    refs = ("mcp:global:server",)

    first, first_persistent = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-one")
    second, second_persistent = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-two")
    separate_project, separate_project_persistent = adapter.mcp_toolset(
        manager, refs, tmp_path / "another-project", thread_id="thread-two"
    )

    assert first is second
    assert first_persistent and second_persistent and separate_project_persistent
    assert separate_project is not first
    adapter.close_mcp_connections()


def test_mcp_connection_registry_reports_owners_and_drains_selected_session(tmp_path: Path, monkeypatch):
    created: list[Any] = []

    class FakeToolSet:
        def __init__(self, manager, refs, project_path, *, max_concurrency=1):
            self.refs = refs
            self.project_path = project_path
            self.tools = []
            self.active_runs = 0
            self.active_calls = 0
            self.healthy = True
            self.draining = False
            self.closed = False
            created.append(self)

        def start(self):
            return self.tools

        def begin_draining(self):
            self.draining = True
            if self.active_runs == 0 and self.active_calls == 0:
                self.close()

        def close(self):
            self.closed = True

    class Manager:
        def server_config(self, scope, server_id, project_path):
            return {"type": "stdio", "command": "server", "reuseScope": "conversation"}

    monkeypatch.setattr(runtime, "McpRunToolSet", FakeToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    refs = ("mcp:global:example",)
    first, _ = adapter.mcp_toolset(Manager(), refs, tmp_path, thread_id="thread-one")
    second, _ = adapter.mcp_toolset(Manager(), refs, tmp_path, thread_id="thread-two")
    first.active_runs = 1

    rows = adapter.list_mcp_connections("global", "example", tmp_path)
    assert [row["reuse_scope"] for row in rows] == ["conversation", "conversation"]
    assert {row["conversation_thread_id"] for row in rows} == {"thread-one", "thread-two"}
    assert next(row for row in rows if row["conversation_thread_id"] == "thread-one")["state"] == "active"
    assert adapter.list_mcp_connections("global", "example", tmp_path / "other") == []

    first_row = next(row for row in rows if row["conversation_thread_id"] == "thread-one")
    assert adapter.close_mcp_connection(first_row["connection_id"], "global", "example", tmp_path)
    assert first.draining and not first.closed
    assert next(row for row in adapter.list_mcp_connections("global", "example", tmp_path) if row["connection_id"] == first_row["connection_id"])["state"] == "draining"

    first.active_runs = 0
    first.close()
    remaining = adapter.list_mcp_connections("global", "example", tmp_path)
    assert len(remaining) == 1
    assert remaining[0]["conversation_thread_id"] == "thread-two"
    adapter.close_mcp_connections()


@pytest.mark.parametrize("scope", ["global", "project"])
@pytest.mark.parametrize("include_http", [False, True])
def test_stdio_mcp_toolset_requires_every_server_to_opt_into_project_sharing(tmp_path: Path, monkeypatch, scope, include_http):
    created: list[Any] = []

    class FakeToolSet:
        def __init__(self, manager, refs, project_path, *, max_concurrency=1):
            self.refs = refs
            self.tools = [SimpleNamespace(name=refs[0])]
            self.start_calls = 0
            self.close_calls = 0
            self.runs = set()
            self.cancelled = []
            self.server_transports = {ref: manager.server_config(scope, ref.split(":", 2)[2], project_path)["type"] for ref in refs}
            created.append(self)

        def start(self):
            self.start_calls += 1
            return self.tools

        def bind_run(self, run_id):
            self.runs.add(run_id)

        def cancel_pending(self, run_id):
            self.cancelled.append(run_id)

        def release_run(self, run_id):
            self.runs.discard(run_id)

        def close(self):
            self.close_calls += 1

    class Manager:
        def server_config(self, scope, server_id, project_path):
            if server_id == "remote":
                return {"type": "streamable_http", "url": "https://example.test/mcp"}
            reuse_scope = "project" if server_id == "shared" else "conversation"
            return {"type": "stdio", "command": "server", "reuseScope": reuse_scope}

    monkeypatch.setattr(runtime, "McpRunToolSet", FakeToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    manager = Manager()
    refs = (f"mcp:{scope}:shared", f"mcp:{scope}:private")
    if include_http:
        refs += (f"mcp:{scope}:remote",)

    first, _ = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-one")
    first.bind_run("run-one")
    first_tools = first.start()
    second, _ = adapter.mcp_toolset(manager, refs, tmp_path, thread_id="thread-two")
    second.bind_run("run-two")
    second_tools = second.start()

    assert first_tools[0] is second_tools[0]
    assert first_tools[1] is not second_tools[1]
    assert len(created) == (5 if include_http else 3)
    shared = created[0]
    assert shared.start_calls == 1
    assert shared.runs == {"run-one", "run-two"}
    assert first.server_transports[refs[0]] == "stdio"
    if include_http:
        assert first_tools[2] is not second_tools[2]
        assert first.server_transports[refs[2]] == "streamable_http"

    # Selecting a different set of MCPs must still reuse this server's process.
    shared_alone, _ = adapter.mcp_toolset(manager, (refs[0],), tmp_path, thread_id="thread-three")
    assert shared_alone is shared

    first.close()
    assert shared.runs == {"run-two"}
    assert shared.cancelled == ["run-one"]
    assert shared.close_calls == 0
    assert created[1].runs == set()
    if include_http:
        assert created[2].close_calls == 1
        assert created[-1].close_calls == 0
    second.close()
    assert shared.runs == set()
    adapter.close_mcp_connections()
    assert all(toolset.close_calls == 1 for toolset in created)


def test_mcp_config_change_only_replaces_sessions_with_stale_server_configs(tmp_path: Path, monkeypatch):
    created: list[Any] = []

    class FakeToolSet:
        def __init__(self, manager, refs, project_path, *, max_concurrency=1):
            self.refs = refs
            self.tools = []
            self.close_calls = 0
            created.append(self)

        def start(self):
            return self.tools

        def close(self):
            self.close_calls += 1

    class Manager:
        versions = {"one": "v1", "two": "v1"}

        def server_config(self, scope, server_id, project_path):
            return {"type": "stdio", "command": "server", "version": self.versions[server_id]}

    monkeypatch.setattr(runtime, "McpRunToolSet", FakeToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    manager = Manager()
    first, _ = adapter.mcp_toolset(manager, ("mcp:global:one",), tmp_path, thread_id="thread-one")
    independent, _ = adapter.mcp_toolset(manager, ("mcp:global:two",), tmp_path, thread_id="thread-one")

    manager.versions["one"] = "v2"
    replacement, _ = adapter.mcp_toolset(manager, ("mcp:global:one",), tmp_path, thread_id="thread-one")

    assert replacement is not first
    assert first.close_calls == 1
    assert independent.close_calls == 0
    adapter.close_mcp_connections()


class _ToolBindingFakeModel(GenericFakeChatModel):
    """Minimal fake that accepts the tools Deep Agents binds before streaming."""

    bound_tool_names: list[str] = []
    profile: dict[str, int] | None = None

    def bind_tools(self, tools: Any, **kwargs: Any):
        self.bound_tool_names = [getattr(tool, "name", tool.get("name") if isinstance(tool, dict) else "") for tool in tools]
        return self


def test_direct_agent_uses_frozen_instructions_declared_tools_and_verified_scripts_only(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}

    class FakeStateBackend:
        pass

    class FakeLocalShellBackend:
        def __init__(self, **kwargs):
            captured["backend"] = kwargs

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    declared_tool = SimpleNamespace(name="declared_tool")
    script_root = tmp_path / "agent"
    script_directory = script_root / "scripts"
    script_directory.mkdir(parents=True)
    (script_directory / "validate.py").write_text("print('validated')\n", encoding="utf-8")
    script_hash, _resource_count = runtime._tree_fingerprint(script_directory)
    request = RunRequest(
        run_id="direct-agent",
        thread_id="direct-agent-thread",
        project_path=tmp_path,
        prompt="Use the specialist",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        builtin_tool_bundle=ToolBundle.from_tools(
            [declared_tool],
            source="builtin",
            requires_approval=True,
        ),
        agent_profile={
            "name": "industry-intelligence",
            "version": "1.0.0",
            "scope": "distribution",
            "source": "builtin",
            "instructions": "Frozen specialist instructions.",
            "native_tool_allowlist": ["execute", "write_todos"],
            "native_tool_denylist": [],
            "script_root": str(script_root),
            "script_resources": [{"path": "scripts/", "content_hash": script_hash}],
        },
        agent_mode="direct",
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[1].payload["subtype"] == "agent_loaded"
    assert captured["agent"]["system_prompt"].startswith("Frozen specialist instructions.")
    assert env_name("AGENT_ROOT") in captured["agent"]["system_prompt"]
    assert captured["agent"]["system_prompt"].count("Actual execution environment") == 1
    assert str(script_root.resolve()) in captured["agent"]["system_prompt"]
    assert "Do not use shell heredocs" in captured["agent"]["system_prompt"]
    assert captured["agent"]["subagents"] == []
    assert [tool.name for tool in captured["agent"]["tools"]] == ["declared_tool", "list_available_tools"]
    assert captured["backend"]["env"][env_name("AGENT_ROOT")] == str(script_root)
    native_policy = next(
        item
        for item in captured["agent"]["middleware"]
        if type(item).__name__ == "RunToolPolicyMiddleware"
    )
    native_tools = [
        SimpleNamespace(name="declared_tool"),
        SimpleNamespace(name="execute"),
        SimpleNamespace(name="read_file"),
        SimpleNamespace(name="write_todos"),
    ]
    model_request = SimpleNamespace(
        tools=native_tools,
        override=lambda **kwargs: SimpleNamespace(**kwargs),
    )
    filtered = native_policy.wrap_model_call(model_request, lambda request: request)
    assert [tool.name for tool in filtered.tools] == ["declared_tool", "execute", "write_todos"]


def test_delegate_agent_is_an_optional_task_subagent_with_parent_tools(tmp_path: Path, monkeypatch):
    created_agents: list[dict[str, Any]] = []

    class FakeStateBackend:
        pass

    class FakeFilesystemBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeCompositeBackend:
        def __init__(self, *, default, routes):
            self.default = default
            self.routes = routes

    class FakeLocalShellBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        created_agents.append({**kwargs, "_gp_enabled": runtime._GENERAL_PURPOSE_ENABLED.get()})
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    parent_tool = SimpleNamespace(name="parent_tool")
    agent_tool = SimpleNamespace(name="agent_tool")
    script_root = tmp_path / "agent"
    script_directory = script_root / "scripts"
    script_directory.mkdir(parents=True)
    (script_directory / "validate.py").write_text("print('validated')\n", encoding="utf-8")
    script_hash, _resource_count = runtime._tree_fingerprint(script_directory)
    request = RunRequest(
        run_id="delegate-agent",
        thread_id="delegate-agent-thread",
        project_path=tmp_path,
        prompt="Delegate this",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        builtin_tool_bundle=ToolBundle.from_tools([parent_tool], source="builtin", requires_approval=True),
        agent_builtin_tool_bundle=ToolBundle.from_tools([agent_tool], source="builtin", requires_approval=True),
        agent_profile={
            "name": "industry-intelligence",
            "version": "1.0.0",
            "scope": "distribution",
            "source": "builtin",
            "description": "Researches evidence.",
            "instructions": "Frozen delegate instructions.",
            "max_turns": 2,
            "script_root": str(script_root),
            "script_resources": [{"path": "scripts/", "content_hash": script_hash}],
        },
        agent_mode="delegate",
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeFilesystemBackend,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )
    monkeypatch.setattr(
        adapter,
        "_load_skill_runtime_dependencies",
        lambda: (FakeCompositeBackend, FakeAgentMiddleware),
    )
    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert not [event for event in events if event.kind == "error"]
    assert len(created_agents) == 2
    specialist, parent = created_agents
    assert [tool.name for tool in specialist["tools"]] == ["agent_tool", "run_agent_script"]
    assert specialist["backend"].routes.keys() == {"/agent-scripts/scripts/"}
    assert specialist["subagents"] == []
    assert "Frozen delegate instructions." in specialist["system_prompt"]
    assert "run_agent_script" in specialist["system_prompt"]
    assert any(type(item).__name__ == "AgentTurnLimitMiddleware" for item in specialist["middleware"])
    assert [tool.name for tool in parent["tools"]] == ["parent_tool", "list_available_tools"]
    assert parent["checkpointer"] is not None
    assert parent["subagents"][0]["name"] == "industry-intelligence"
    assert parent["subagents"][0]["runnable"] is not None
    assert [item["_gp_enabled"] for item in created_agents] == [False, False]
    assert "Delegate the user request exactly once" not in parent["system_prompt"]
    tool_list = next(tool for tool in parent["tools"] if tool.name == "list_available_tools")
    listed_tools = json.loads(tool_list.invoke({}))["tools"]
    assert any(item["name"] == "task" and item["source"] == "native" for item in listed_tools)

    def filtered_tool_names(middleware, tools):
        model_request = SimpleNamespace(
            tools=tools,
            override=lambda **kwargs: SimpleNamespace(**kwargs),
        )
        result = middleware.wrap_model_call(model_request, lambda request: request)
        return [tool.name for tool in result.tools]

    specialist_policy = next(
        item
        for item in specialist["middleware"]
        if type(item).__name__ == "RunToolPolicyMiddleware"
    )
    assert filtered_tool_names(
        specialist_policy,
        [
            agent_tool,
            SimpleNamespace(name="read_file"),
            SimpleNamespace(name="execute"),
            SimpleNamespace(name="task"),
            SimpleNamespace(name="write_file"),
        ],
    ) == ["agent_tool", "read_file"]

    parent_policy = next(
        item
        for item in parent["middleware"]
        if type(item).__name__ == "RunToolPolicyMiddleware"
    )
    assert filtered_tool_names(
        parent_policy,
        [
            parent_tool,
            SimpleNamespace(name="read_file"),
            SimpleNamespace(name="write_file"),
            SimpleNamespace(name="task"),
        ],
    ) == ["parent_tool", "read_file", "write_file", "task"]



def test_delegate_mode_compiles_multiple_specialists_without_tool_leakage(tmp_path: Path, monkeypatch):
    created_agents: list[dict[str, Any]] = []

    class FakeStateBackend:
        pass

    class FakeFilesystemBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeCompositeBackend:
        def __init__(self, *, default, routes):
            self.default = default
            self.routes = routes

    class FakeLocalShellBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        created_agents.append(kwargs)
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    parent_tool = SimpleNamespace(name="parent_tool")
    first_tool = SimpleNamespace(name="web_search")
    second_tool = SimpleNamespace(name="web_research")
    video_tool = SimpleNamespace(name="generate_video")
    script_root = tmp_path / "html-slide-simple"
    script_directory = script_root / "scripts"
    script_directory.mkdir(parents=True)
    (script_directory / "validate.py").write_text("print('validated')\n", encoding="utf-8")
    script_hash, _resource_count = runtime._tree_fingerprint(script_directory)
    first_profile = {
        "name": "html-slide-simple",
        "version": "1.0.0",
        "scope": "distribution",
        "source": "builtin",
        "description": "Makes simple HTML slides.",
        "instructions": "Create a simple HTML slideshow.",
        "script_root": str(script_root),
        "script_resources": [{"path": "scripts/", "content_hash": script_hash}],
        "resolved_builtin_refs": ["builtin:web-access"],
    }
    second_profile = {
        "name": "html-slide-designer",
        "version": "1.0.0",
        "scope": "global",
        "source": "local",
        "description": "Designs richer HTML slides.",
        "instructions": "Create a designed HTML slideshow.",
        "resolved_builtin_refs": ["builtin:web-research"],
    }
    video_profile = {
        "name": "video-creator",
        "version": "0.1.0",
        "scope": "distribution",
        "source": "builtin",
        "description": "Creates videos using a generation model.",
        "instructions": "Generate a video from a prompt.",
        "resolved_builtin_refs": ["builtin:video-generation"],
    }
    request = RunRequest(
        run_id="delegate-multi-agent",
        thread_id="delegate-multi-agent-thread",
        project_path=tmp_path,
        prompt="Make slides",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        builtin_tool_bundle=ToolBundle.from_tools([parent_tool], source="builtin", requires_approval=True),
        agent_builtin_tool_bundle=ToolBundle(
            bindings=(
                ToolBinding(tool=first_tool, source="builtin", requires_approval=True, capability_ref="builtin:web-access"),
                ToolBinding(tool=second_tool, source="builtin", requires_approval=True, capability_ref="builtin:web-research"),
                ToolBinding(tool=video_tool, source="builtin", requires_approval=True, capability_ref="builtin:video-generation"),
            )
        ),
        agent_profile=first_profile,
        agent_profiles=(first_profile, second_profile, video_profile),
        agent_mode="delegate",
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeFilesystemBackend,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )
    monkeypatch.setattr(
        adapter,
        "_load_skill_runtime_dependencies",
        lambda: (FakeCompositeBackend, FakeAgentMiddleware),
    )
    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert not [event for event in events if event.kind == "error"]
    loaded = [
        event.payload.get("name")
        for event in events
        if event.kind == "runtime" and event.payload.get("phase") == "agent_loaded"
    ]
    assert loaded == ["html-slide-simple", "html-slide-designer", "video-creator"]
    assert len(created_agents) == 4
    first, second, video, parent = created_agents
    assert [tool.name for tool in first["tools"]] == ["web_search", "run_agent_script"]
    assert [tool.name for tool in second["tools"]] == ["web_research"]
    assert [tool.name for tool in video["tools"]] == ["generate_video"]
    assert first["subagents"] == []
    assert second["subagents"] == []
    assert video["subagents"] == []
    assert "Create a simple HTML slideshow." in first["system_prompt"]
    assert "Create a designed HTML slideshow." in second["system_prompt"]
    assert "Generate a video from a prompt." in video["system_prompt"]
    assert [item["name"] for item in parent["subagents"]] == [
        "html-slide-simple", "html-slide-designer", "video-creator",
    ]
    assert all(item["runnable"] is not None for item in parent["subagents"])
    assert [tool.name for tool in parent["tools"]] == ["parent_tool", "list_available_tools"]


def test_delegated_agent_only_exposes_frozen_read_only_resources():
    permissions = runtime._delegated_agent_permissions(scripts_available=True)

    assert [permission.__dict__ for permission in permissions] == [
        {"operations": ["read"], "paths": ["/agent-skills/**"], "mode": "allow"},
        {"operations": ["read"], "paths": ["/agent-scripts/**"], "mode": "allow"},
        {"operations": ["read"], "paths": ["/**"], "mode": "deny"},
        {"operations": ["write"], "paths": ["/**"], "mode": "deny"},
    ]
    assert "readable only under /agent-scripts/" in runtime._delegated_agent_prompt(
        "Follow the specialist instructions.",
        scripts_available=True,
    )
    skill_prompt = runtime._delegated_agent_prompt(
        "Follow the specialist instructions.",
        scripts_available=False,
        skill_paths=frozenset({"/agent-skills/bundled/assembly-structure-reading/"}),
    )
    assert "Before using your task capabilities, read the full instructions" in skill_prompt
    assert "/agent-skills/bundled/assembly-structure-reading/SKILL.md" in skill_prompt
    assert "no shell access" in runtime._delegated_agent_prompt(
        "Follow the specialist instructions.",
        scripts_available=False,
    )


def test_builtin_agent_script_tool_runs_only_declared_python_scripts(tmp_path: Path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = scripts / "echo_args.py"
    script.write_text("import sys\nprint('|'.join(sys.argv[1:]))\n", encoding="utf-8")
    script_hash, _resource_count = runtime._tree_fingerprint(scripts)
    tool = runtime._builtin_agent_script_tool(
        profile={"script_resources": [{"path": "scripts/", "content_hash": script_hash}]},
        script_root=tmp_path,
    )

    result = tool.invoke({"script_path": "scripts/echo_args.py", "args": ["one", "two"]})

    assert result.strip() == "one|two"
    assert tool.invoke(
        {"script_path": "scripts/echo_args.py", "args": "--source https://example.com/report"}
    ).strip() == "--source|https://example.com/report"
    assert "not declared" in tool.invoke({"script_path": "other.py", "args": []})
    assert "only declared relative .py scripts" in tool.invoke({"script_path": "../echo_args.py", "args": []})


def test_agent_script_process_cleanup_escalates_after_termination_timeout():
    class StubbornProcess:
        def __init__(self):
            self.killed = False

        def terminate(self):
            return None

        def poll(self):
            return -9 if self.killed else None

        def wait(self, timeout):
            if not self.killed:
                raise runtime.subprocess.TimeoutExpired("script", timeout)
            return -9

        def kill(self):
            self.killed = True

    process = StubbornProcess()

    assert runtime._terminate_agent_script_process(process) is True
    assert process.killed is True


def test_agent_turn_limit_fails_before_an_extra_model_call():
    class FakeAgentMiddleware:
        pass

    middleware = runtime._agent_turn_limit_middleware(FakeAgentMiddleware, 2)
    calls = []

    assert middleware.wrap_model_call(None, lambda _request: calls.append("one")) is None
    assert middleware.wrap_model_call(None, lambda _request: calls.append("two")) is None
    with pytest.raises(RuntimeError, match="maximum of 2 turns"):
        middleware.wrap_model_call(None, lambda _request: calls.append("three"))
    assert calls == ["one", "two"]


def _fake_compiled_agent(agent: Any) -> Any:
    agent.nodes = {
        "tools": SimpleNamespace(
            bound=SimpleNamespace(
                tools_by_name={},
                _injected_args={},
            )
        )
    }
    agent.get_state = lambda _config: SimpleNamespace(interrupts=[])
    return agent


def test_assistant_text_supports_responses_content_blocks():
    assert runtime.assistant_text(SimpleNamespace(text="plain", content=[])) == "plain"
    assert runtime.assistant_text(
        SimpleNamespace(content=[{"type": "text", "text": "Response"}, {"type": "tool_call", "name": "read_file"}, {"type": "text", "text": " text"}])
    ) == "Response text"


def test_tool_events_include_explicit_agent_identity():
    events = []
    callback = runtime.ToolRunEventCallback(
        lambda _topic, event: events.append(event),
        publish_starts_immediately=True,
        agent_name="parent-agent",
    )
    callback.on_tool_start(
        {"name": "web_search"},
        "{}",
        run_id=uuid4(),
        metadata={"lc_agent_name": "industry-intelligence", "ls_agent_type": "subagent"},
    )

    assert events[0].payload["agent_name"] == "industry-intelligence"
    assert events[0].payload["agent_role"] == "child"


def test_tool_events_infer_child_role_from_distinct_agent_name():
    events = []
    callback = runtime.ToolRunEventCallback(
        lambda _topic, event: events.append(event),
        publish_starts_immediately=True,
        agent_name="parent-agent",
    )
    callback.on_tool_start(
        {"name": "web_search"},
        "{}",
        run_id=uuid4(),
        metadata={"lc_agent_name": "industry-intelligence"},
    )

    assert events[0].payload["agent_name"] == "industry-intelligence"
    assert events[0].payload["agent_role"] == "child"


def test_model_usage_callback_supports_provider_token_usage_fallback():
    events = []
    callback = runtime.ToolRunEventCallback(
        lambda _topic, event: events.append(event),
        publish_starts_immediately=True,
    )
    call_id = uuid4()
    callback.on_chat_model_start(
        {"kwargs": {"model": "fallback-model"}},
        [[]],
        run_id=call_id,
        metadata={"ls_provider": "openai", "ls_agent_type": "subagent"},
    )
    assert runtime._active_model_call_id() == str(call_id)
    callback.on_llm_end(
        SimpleNamespace(
            generations=[],
            llm_output={"token_usage": {"prompt_tokens": 15, "completion_tokens": 6, "total_tokens": 21}},
        ),
        run_id=call_id,
    )

    assert len(events) == 1
    assert events[0].kind == "model_usage"
    assert events[0].payload["model_call_id"] == str(call_id)
    assert events[0].payload["agent_role"] == "child"
    assert events[0].payload["model_provider"] == "openai"
    assert events[0].payload["model_name"] == "fallback-model"
    assert events[0].payload["input_tokens"] == 15
    assert events[0].payload["output_tokens"] == 6
    assert events[0].payload["total_tokens"] == 21
    assert runtime._active_model_call_id() is None


def test_model_usage_callback_infers_delegated_identity_from_agent_name_and_tool_call_id():
    events = []
    callback = runtime.ToolRunEventCallback(
        lambda _topic, event: events.append(event),
        publish_starts_immediately=True,
        agent_name="parent-agent",
    )
    call_id = uuid4()
    callback.on_chat_model_start(
        {"kwargs": {"model": "child-model"}},
        [[]],
        run_id=call_id,
        metadata={
            "lc_agent_name": "openmotion",
            "lc_subagent_tool_call_id": "delegate-call-7",
            "ls_provider": "openai",
        },
    )
    callback.on_llm_end(
        SimpleNamespace(generations=[[SimpleNamespace(message=AIMessage(
            content="done",
            usage_metadata={"input_tokens": 13, "output_tokens": 4, "total_tokens": 17},
        ))]], llm_output=None),
        run_id=call_id,
    )

    assert events[0].payload["agent_role"] == "child"
    assert events[0].payload["agent_name"] == "openmotion"
    assert events[0].payload["agent_call_id"] == "delegate-call-7"


def test_model_usage_does_not_invent_total_when_provider_omits_a_token_dimension():
    payload = runtime._model_usage_payload(SimpleNamespace(
        usage_metadata={"input_tokens": 11}, response_metadata={},
    ))

    assert payload is not None
    assert payload["input_tokens"] == 11
    assert "output_tokens" not in payload
    assert payload["total_tokens"] is None


def test_model_usage_callback_persists_usage_even_when_stream_publish_is_cancelled():
    persisted = []
    published = []
    cancelled = True

    def publish(topic, event):
        if not cancelled:
            published.append((topic, event))

    callback = runtime.ToolRunEventCallback(
        publish,
        publish_starts_immediately=True,
        model_usage_sink=persisted.append,
    )
    call_id = uuid4()
    callback.on_chat_model_start(
        {"kwargs": {"model": "cancelled-run-model"}},
        [[]],
        run_id=call_id,
        metadata={"ls_provider": "openai"},
    )
    callback.on_llm_end(
        SimpleNamespace(
            generations=[[SimpleNamespace(message=AIMessage(
                content="done",
                usage_metadata={"input_tokens": 12, "output_tokens": 5, "total_tokens": 17},
            ))]],
            llm_output=None,
        ),
        run_id=call_id,
    )

    assert len(persisted) == 1
    assert persisted[0]["model_call_id"] == str(call_id)
    assert persisted[0]["total_tokens"] == 17
    assert published == []


def test_agent_mcp_loaded_event_identifies_the_delegated_agent():
    payload = runtime._mcp_loaded_runtime_payload(
        ("mcp:global:industry-context",),
        [SimpleNamespace(name="mcp__global__industry_context__industry_context")],
        {"mcp:global:industry-context": "stdio"},
        agent_name="industry-intelligence",
        agent_role="child",
    )

    assert payload["agent_name"] == "industry-intelligence"
    assert payload["agent_role"] == "child"
    assert payload["servers"][0]["server_id"] == "industry-context"


def test_assistant_response_filter_splits_reasoning_from_visible_text():
    response_filter = runtime.AssistantResponseFilter()

    assert response_filter.feed(ToolMessage(content='{"path":"","entries":[]}', tool_call_id="call-1")) == []
    assert response_filter.feed(AIMessageChunk(content="<thi")) == []
    parts = response_filter.feed(AIMessageChunk(content="nk>private reasoning</think>Visible"))
    parts.extend(response_filter.finish())

    assert [(part.kind, part.text) for part in parts] == [
        ("reasoning", "private reasoning"),
        ("visible", "Visible"),
    ]


def test_assistant_response_filter_keeps_reasoning_order_around_visible_text():
    response_filter = runtime.AssistantResponseFilter()

    parts = response_filter.feed(AIMessageChunk(content="before <thinking>step by step</thinking> after"))
    parts.extend(response_filter.finish())

    assert [(part.kind, part.text) for part in parts] == [
        ("visible", "before "),
        ("reasoning", "step by step"),
        ("visible", " after"),
    ]


def test_assistant_response_filter_never_leaks_a_split_closing_marker():
    response_filter = runtime.AssistantResponseFilter()

    parts = response_filter.feed(AIMessageChunk(content="<think>reasoning</thi"))
    published = "".join(part.text for part in parts if part.kind == "reasoning")
    # The held-back suffix may not expose a partial closing marker.
    assert "<" not in published
    parts = response_filter.feed(AIMessageChunk(content="nk>Visible"))
    parts.extend(response_filter.finish())

    reasoning = published + "".join(part.text for part in parts if part.kind == "reasoning")
    visible = "".join(part.text for part in parts if part.kind == "visible")
    assert reasoning == "reasoning"
    assert visible == "Visible"


def test_assistant_response_filter_releases_plain_text_immediately():
    response_filter = runtime.AssistantResponseFilter()

    parts = response_filter.feed(AIMessageChunk(content="Hello"))

    assert [(part.kind, part.text) for part in parts] == [("visible", "Hello")]


def test_assistant_response_filter_handles_thinking_tags_at_every_chunk_boundary():
    content = "Before <thinking data='x'>private reasoning</thinking> after <think>more</think>!"
    expected = [
        ("visible", "Before "),
        ("reasoning", "private reasoning"),
        ("visible", " after "),
        ("reasoning", "more"),
        ("visible", "!"),
    ]

    for boundary in range(len(content) + 1):
        response_filter = runtime.AssistantResponseFilter()
        parts = response_filter.feed(AIMessageChunk(content=content[:boundary]))
        parts.extend(response_filter.feed(AIMessageChunk(content=content[boundary:])))
        parts.extend(response_filter.finish())
        normalized = []
        for part in parts:
            if normalized and normalized[-1][0] == part.kind:
                normalized[-1] = (part.kind, normalized[-1][1] + part.text)
            else:
                normalized.append((part.kind, part.text))

        assert normalized == expected, boundary

    response_filter = runtime.AssistantResponseFilter()
    parts = []
    for character in content:
        parts.extend(response_filter.feed(AIMessageChunk(content=character)))
    parts.extend(response_filter.finish())
    normalized = []
    for part in parts:
        if normalized and normalized[-1][0] == part.kind:
            normalized[-1] = (part.kind, normalized[-1][1] + part.text)
        else:
            normalized.append((part.kind, part.text))
    assert normalized == expected


def test_assistant_response_filter_reads_provider_reasoning_fields():
    response_filter = runtime.AssistantResponseFilter()

    parts = response_filter.feed(AIMessageChunk(content="Visible", additional_kwargs={"reasoning_content": "deepseek reasoning"}))
    parts.extend(response_filter.finish())

    assert [(part.kind, part.text) for part in parts] == [
        ("reasoning", "deepseek reasoning"),
        ("visible", "Visible"),
    ]


def test_assistant_response_filter_can_skip_provider_fields_and_keep_inline_thinking():
    response_filter = runtime.AssistantResponseFilter(include_provider_reasoning=False)

    parts = response_filter.feed(AIMessageChunk(
        content="Visible <think>inline thought</think>",
        additional_kwargs={"reasoning_content": "provider thought"},
    ))
    parts.extend(response_filter.finish())

    assert [(part.kind, part.text) for part in parts] == [
        ("visible", "Visible "),
        ("reasoning", "inline thought"),
    ]


def test_assistant_response_filter_reads_reasoning_blocks_and_metadata():
    response_filter = runtime.AssistantResponseFilter()

    thinking_blocks = response_filter.feed(AIMessageChunk(content=[
        {"type": "thinking", "thinking": "anthropic reasoning"},
        {"type": "text", "text": "Visible block"},
    ]))
    thinking_blocks.extend(response_filter.finish())
    assert "".join(part.text for part in thinking_blocks if part.kind == "reasoning") == "anthropic reasoning"
    assert "".join(part.text for part in thinking_blocks if part.kind == "visible") == "Visible block"

    metadata_filter = runtime.AssistantResponseFilter()
    metadata_parts = metadata_filter.feed(AIMessageChunk(content="Answer", response_metadata={"reasoning_content": "gateway reasoning"}))
    metadata_parts.extend(metadata_filter.finish())
    assert "".join(part.text for part in metadata_parts if part.kind == "reasoning") == "gateway reasoning"
    assert "".join(part.text for part in metadata_parts if part.kind == "visible") == "Answer"


def test_assistant_response_filter_keeps_reasoning_from_tool_call_steps():
    response_filter = runtime.AssistantResponseFilter()

    parts = response_filter.feed(AIMessageChunk(content="", tool_call_chunks=[{"name": "ls", "args": "{}"}], additional_kwargs={"reasoning_content": "deciding to list files"}))

    assert [(part.kind, part.text) for part in parts] == [("reasoning", "deciding to list files")]
    assert response_filter.finish() == []


def test_assistant_response_filter_reads_gemini_reasoning_blocks():
    """Gemini delivers thoughts as a provider content block (observed shape)."""

    response_filter = runtime.AssistantResponseFilter()

    parts = response_filter.feed(AIMessageChunk(content=[
        {"type": "reasoning", "reasoning": "Determining equivalence of the two masses"},
        {"type": "text", "text": "Neither is heavier."},
    ]))
    parts.extend(response_filter.finish())

    assert "".join(part.text for part in parts if part.kind == "reasoning") == "Determining equivalence of the two masses"
    assert "".join(part.text for part in parts if part.kind == "visible") == "Neither is heavier."


def test_assistant_response_filter_excludes_tool_call_chunks_but_keeps_text():
    response_filter = runtime.AssistantResponseFilter()

    assert response_filter.feed(AIMessageChunk(content="", tool_call_chunks=[{"name": "grep", "args": "{}"}])) == []
    visible = response_filter.feed(AIMessageChunk(content="Visible response"))
    visible.extend(response_filter.finish())
    assert "".join(part.text for part in visible if part.kind == "visible") == "Visible response"


def test_assistant_response_filter_flushes_visible_tail_at_tool_call_boundary():
    response_filter = runtime.AssistantResponseFilter()

    visible = response_filter.feed(AIMessageChunk(content="The previous sentence is complete."))
    assert "".join(part.text for part in visible if part.kind == "visible") == "The previous sentence is complete."

    visible.extend(response_filter.feed(AIMessageChunk(content="", tool_call_chunks=[{"name": "grep", "args": "{}"}])))

    assert "".join(part.text for part in visible if part.kind == "visible") == "The previous sentence is complete."


def test_capability_model_profile_uses_the_context_window_directly():
    now = datetime.now(timezone.utc)
    capability = ModelCapability(
        profile_id="profile-1",
        model_id="test-model",
        context_window=10_000,
        source="manual",
        discovered_at=now,
        updated_at=now,
    )

    assert runtime.capability_model_profile(capability) == {"max_input_tokens": 10_000}


def test_image_input_requires_explicit_model_capability():
    timestamp = datetime.now(timezone.utc)
    text_only = ModelCapability(
        profile_id="profile-1",
        model_id="text-only",
        context_window=32_768,
        source="manual",
        vision_source="manual",
        discovered_at=timestamp,
        updated_at=timestamp,
    )
    visual = ModelCapability(
        profile_id="profile-1",
        model_id="visual",
        context_window=32_768,
        vision_input=True,
        source="manual",
        vision_source="manual",
        discovered_at=timestamp,
        updated_at=timestamp,
    )
    unjudged = ModelCapability(
        profile_id="profile-1",
        model_id="unjudged",
        context_window=32_768,
        discovered_at=timestamp,
        updated_at=timestamp,
    )

    assert runtime._allow_image_input(None) is False
    assert runtime._allow_image_input(text_only) is False
    assert runtime._allow_image_input(visual) is True
    # An unjudged model sends no image: a gateway that accepts and drops one
    # answers 200, so nothing could recover the turn.
    assert runtime._allow_image_input(unjudged) is False
    assert runtime._image_input_state(unjudged) is VisionInputState.UNKNOWN
    assert runtime._image_input_state(visual) is VisionInputState.SUPPORTED
    assert runtime._image_input_state(None) is VisionInputState.UNSUPPORTED


def test_attachment_aware_mcp_tool_rewrites_a_model_selected_path_reference_and_cleans_temp_file(tmp_path: Path):
    from app.attachments.models import StoredAttachment

    now = datetime.now(timezone.utc)
    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000011",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=now,
    )

    class ToolInputs(BaseModel):
        image_path: str
        prompt: str

    class VisionTool:
        name = "mcp__global__vision__analyze_image"
        description = "Analyze an image and return a description."
        args_schema = ToolInputs

        def __init__(self):
            self.calls: list[dict[str, str]] = []

        def invoke(self, arguments):
            self.calls.append(arguments)
            return {"text": "A diagram with connected stages."}

    tool = VisionTool()
    tools = runtime._attachment_aware_mcp_tools(
        transports={"mcp:global:vision": "stdio"},
        aliases={"current_image_1": attachment},
        attachment_reader=lambda _key: b"png!",
        mcp_tools=[tool],
        project_path=tmp_path,
    )

    assert [item.name for item in tools] == [tool.name]
    assert "attachment://current_image_1" in tools[0].description
    result = tools[0].invoke({
        "image_path": "attachment://current_image_1",
        "prompt": "Describe this",
    })
    assert result == {"text": "A diagram with connected stages."}
    assert len(tool.calls) == 1
    assert str(tmp_path / "media") in tool.calls[0]["image_path"]
    assert tool.calls[0]["prompt"] == "Describe this"
    assert not Path(tool.calls[0]["image_path"]).exists()


def test_attachment_aware_mcp_tools_leave_tool_choice_to_the_model_and_rewrite_url_or_base64(tmp_path: Path):
    from app.attachments.models import StoredAttachment

    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000012",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )

    class Base64Inputs(BaseModel):
        image_base64: str

    class UrlInputs(BaseModel):
        image_url: str

    class VisionTool:
        description = "Vision image analysis."

        def __init__(self, name: str, args_schema: type[BaseModel]):
            self.name = name
            self.args_schema = args_schema
            self.calls: list[dict[str, str]] = []

        def invoke(self, arguments):
            self.calls.append(arguments)
            return self.name

    base64_tool = VisionTool("mcp__global__base64_vision__analyze", Base64Inputs)
    url_tool = VisionTool("mcp__global__url_vision__analyze", UrlInputs)
    tools = runtime._attachment_aware_mcp_tools(
        transports={"mcp:global:remote_vision": "streamable_http"},
        aliases={"current_image_1": attachment},
        attachment_reader=lambda _key: b"png!",
        mcp_tools=[base64_tool, url_tool],
        project_path=tmp_path,
    )

    assert [tool.name for tool in tools] == [base64_tool.name, url_tool.name]
    assert tools[1].invoke({"image_url": "attachment://current_image_1"}) == url_tool.name
    assert base64_tool.calls == []
    assert url_tool.calls == [{"image_url": "data:image/png;base64,cG5nIQ=="}]
    assert tools[0].invoke({"image_base64": "attachment://current_image_1"}) == base64_tool.name
    assert base64_tool.calls == [{"image_base64": "cG5nIQ=="}]


def test_attachment_aware_mcp_tools_preserve_non_image_tools_and_reject_unknown_references(tmp_path: Path):
    from app.attachments.models import StoredAttachment

    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000016",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )

    class ReadInputs(BaseModel):
        file: str

    class ReadFileTool:
        name = "mcp__global__docs__read_file"
        description = "Read a project file."
        args_schema = ReadInputs

        def __init__(self):
            self.calls: list[dict[str, str]] = []

        def invoke(self, arguments):
            self.calls.append(arguments)
            return "file contents"

    tool = ReadFileTool()
    tools = runtime._attachment_aware_mcp_tools(
        transports={"mcp:global:docs": "stdio"},
        aliases={"current_image_1": attachment},
        attachment_reader=lambda _key: b"png!",
        mcp_tools=[tool],
        project_path=tmp_path,
    )

    assert [item.name for item in tools] == [tool.name]
    assert tools[0].invoke({"file": "README.md"}) == "file contents"
    assert tool.calls == [{"file": "README.md"}]
    with pytest.raises(runtime._UnusableImageReference) as stale:
        tools[0].invoke({"file": "attachment://current_image_2"})
    # The guard names the references that do belong to this message.
    assert "attachment://current_image_1" in str(stale.value)


def test_attachment_reference_guard_names_every_reference_of_the_message(tmp_path: Path):
    """One message with several images offers all of them, so a retry is unambiguous."""

    from app.attachments.models import StoredAttachment

    now = datetime.now(timezone.utc)
    attachments = {
        f"current_image_{index}": StoredAttachment(
            id=f"00000000-0000-0000-0000-0000000000{index + 20:02d}",
            conversation_id="conversation-1",
            message_id="message-1",
            original_name="diagram.png",
            media_type="image/png",
            byte_size=4,
            width=2,
            height=2,
            sha256="hash",
            storage_key="diagram.png",
            created_at=now,
        )
        for index in (1, 2)
    }

    class ReadInputs(BaseModel):
        file: str

    class ReadFileTool:
        name = "mcp__global__docs__read_file"
        description = "Read a project file."
        args_schema = ReadInputs

        def invoke(self, arguments):
            raise AssertionError("The server must never receive an unresolved reference")

    tools = runtime._attachment_aware_mcp_tools(
        transports={"mcp:global:docs": "stdio"},
        aliases=attachments,
        attachment_reader=lambda _key: b"png!",
        mcp_tools=[ReadFileTool()],
        project_path=tmp_path,
    )

    assert "attachment://current_image_1" in tools[0].description
    assert "attachment://current_image_2" in tools[0].description
    with pytest.raises(runtime._UnusableImageReference) as stale:
        tools[0].invoke({"file": "attachment://current_image_3"})
    assert "attachment://current_image_1, attachment://current_image_2" in str(stale.value)


def test_attachment_aware_mcp_tool_keeps_raw_mcp_callback_events_nested(tmp_path: Path):
    from app.attachments.models import StoredAttachment
    from langchain_core.tools import StructuredTool

    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000018",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )
    calls: list[str] = []

    def analyze_image(image_base64: str) -> str:
        calls.append(image_base64)
        return "analysis"

    raw_tool = StructuredTool.from_function(
        func=analyze_image,
        name="mcp__global__vision__analyze_image",
        description="Analyze an image.",
    )
    wrapped_tool = runtime._attachment_aware_mcp_tools(
        mcp_tools=[raw_tool],
        aliases={"current_image_1": attachment},
        attachment_reader=lambda _key: b"png!",
        transports={"mcp:global:vision": "stdio"},
        project_path=tmp_path,
    )[0]
    events: list[Any] = []
    callback = runtime.ToolRunEventCallback(
        lambda kind, payload: events.append(payload),
        publish_starts_immediately=True,
    )

    assert wrapped_tool.invoke(
        {"image_base64": "attachment://current_image_1"},
        config={"callbacks": [callback]},
    ) == "analysis"
    assert calls == ["cG5nIQ=="]
    assert [event.kind for event in events] == ["tool.started", "tool.started", "tool.completed", "tool.completed"]
    assert events[1].payload["parent_tool_call_id"] == events[0].payload["tool_call_id"]
    assert events[2].payload["parent_tool_call_id"] == events[0].payload["tool_call_id"]


def test_mcp_tool_error_policy_returns_a_failed_tool_result_instead_of_ending_the_run():
    """An MCP server failure is evidence for the model, not a fatal Run error."""

    from mcp.shared.exceptions import McpError
    from mcp.types import ErrorData

    policy = runtime._mcp_tool_error_policy(object, tool_names=frozenset({"mcp__global__vision__analyze"}))
    request = SimpleNamespace(tool_call={"name": "mcp__global__vision__analyze", "id": "call-1"})

    def failing(_request):
        raise McpError(ErrorData(code=-32602, message="ENOENT: no such file or directory"))

    result = policy.wrap_tool_call(request, failing)
    assert result.status == "error"
    assert result.name == "mcp__global__vision__analyze"
    assert result.tool_call_id == "call-1"
    assert "ENOENT: no such file or directory" in result.content
    assert "do not repeat the identical call" in result.content
    assert asyncio.run(policy.awrap_tool_call(request, failing)).status == "error"


def test_mcp_tool_error_policy_reports_an_unusable_image_reference_verbatim():
    """The host's own refusal is already worded for the model, so it is not re-wrapped."""

    policy = runtime._mcp_tool_error_policy(object, tool_names=frozenset({"mcp__global__vision__analyze"}))
    message = (
        "Image reference not resolved: Unknown current chat attachment reference: current_image_1. "
        "This message's images are attachment://current_image_1."
    )

    def guard(_request):
        raise runtime._UnusableImageReference(message)

    result = policy.wrap_tool_call(
        SimpleNamespace(tool_call={"name": "mcp__global__vision__analyze", "id": "call-1"}),
        guard,
    )
    assert result.status == "error"
    assert result.content == message


def test_mcp_tool_error_policy_leaves_other_tools_and_interrupts_alone():
    """Only MCP calls are converted, and an approval interrupt still stops the Run."""

    from langgraph.errors import GraphInterrupt

    policy = runtime._mcp_tool_error_policy(object, tool_names=frozenset({"mcp__global__vision__analyze"}))

    def native_bug(_request):
        raise RuntimeError("native tool bug")

    with pytest.raises(RuntimeError, match="native tool bug"):
        policy.wrap_tool_call(SimpleNamespace(tool_call={"name": "read_file", "id": "call-1"}), native_bug)

    def interrupted(_request):
        raise GraphInterrupt()

    with pytest.raises(GraphInterrupt):
        policy.wrap_tool_call(
            SimpleNamespace(tool_call={"name": "mcp__global__vision__analyze", "id": "call-2"}),
            interrupted,
        )
    with pytest.raises(GraphInterrupt):
        asyncio.run(policy.awrap_tool_call(
            SimpleNamespace(tool_call={"name": "mcp__global__vision__analyze", "id": "call-3"}),
            interrupted,
        ))


def test_a_failing_mcp_tool_ends_the_real_graph_unless_the_error_policy_is_installed():
    """Pin the LangGraph contract the host policy exists for.

    `create_agent` builds its ToolNode with the default `_default_handle_tool_errors`,
    which converts only tool *invocation* errors and re-raises everything else. An MCP
    server error therefore escapes the graph and ends the Run, unless a middleware
    turns it into a tool result first.
    """

    from langchain.agents import create_agent
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage, ToolMessage
    from langchain_core.tools import StructuredTool
    from mcp.shared.exceptions import McpError
    from mcp.types import ErrorData

    tool_name = "mcp__global__vision__analyze_image"

    def analyze(image_path: str) -> str:
        raise McpError(ErrorData(code=-32602, message="ENOENT: no such file or directory"))

    tool = StructuredTool.from_function(func=analyze, name=tool_name, description="Analyze an image.")

    class ScriptedModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    def model() -> ScriptedModel:
        return ScriptedModel(responses=[
            AIMessage(content="", tool_calls=[{
                "name": tool_name,
                "args": {"image_path": "attachment://current_image_1"},
                "id": "call-1",
            }]),
            AIMessage(content="answered without the tool"),
        ])

    with pytest.raises(McpError):
        create_agent(model(), tools=[tool]).invoke({"messages": [("user", "describe the image")]})

    result = create_agent(
        model(),
        tools=[tool],
        middleware=[runtime._mcp_tool_error_policy(AgentMiddleware, tool_names=frozenset({tool_name}))],
    ).invoke({"messages": [("user", "describe the image")]})

    assert [message.status for message in result["messages"] if isinstance(message, ToolMessage)] == ["error"]
    assert result["messages"][-1].content == "answered without the tool"


@pytest.mark.parametrize(("provider", "protocol", "host", "model_id", "field"), [
    ("openai_compatible", "responses", "api.deepseek.com", "deepseek-v4-flash", "max_output_tokens"),
    ("openai_compatible", "chat_completions", "api.openai.com", "gpt-4o", "max_completion_tokens"),
    ("openai_compatible", "chat_completions", "api.deepseek.com", "deepseek-chat", "max_tokens"),
    ("anthropic", "provider_native", "api.anthropic.com", "claude-sonnet-4-5", "max_tokens"),
    ("google_genai", "provider_native", "generativelanguage.googleapis.com", "gemini-2.5-pro", "maxOutputTokens"),
])
def test_model_output_limit_in_stream_request(tmp_path, monkeypatch, provider, protocol, host, model_id, field):
    import socket
    import httpx

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile", name="Offline", provider=provider, request_protocol=protocol,
        model=model_id, base_url=f"https://{host}", api_key_env="OFFLINE_KEY",
        created_at=now, updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id, model_id=model_id, max_output_tokens=32768,
        provider_output_limit=16384, manual_output_limit=65536,
        discovered_at=now, updated_at=now,
    )
    request = RunRequest(run_id="test", thread_id="offline", project_path=tmp_path,
                         prompt="hello", profile=profile, capability=capability)
    bodies = []

    class RequestCaptured(BaseException):
        pass

    def capture(self, req, **kwargs):
        bodies.append(json.loads(req.read()))
        raise RequestCaptured

    def block_network(*args, **kwargs):
        pytest.fail("Model serialization must stay offline")

    monkeypatch.setattr(socket.socket, "connect", block_network)
    monkeypatch.setattr(socket, "getaddrinfo", block_network)
    monkeypatch.setattr(httpx.Client, "send", capture)
    with httpx.Client(trust_env=False) as client:
        model = runtime._build_chat_model(request, "offline-key", client)
        if provider == "google_genai":
            # Google may use httpx2. Intercept the serialized payload before transport selection.
            def capture_google(http_method, path, request_dict, http_options=None):
                bodies.append(request_dict)
                raise RequestCaptured

            monkeypatch.setattr(model.client._api_client, "request_streamed", capture_google)
        with pytest.raises(RequestCaptured):
            list(model.stream("hello"))
        if provider == "openai_compatible":
            manual = capability.model_copy(update={"provider_output_limit": None, "manual_output_limit": 24000})
            manual_model = runtime._build_chat_model(replace(request, capability=manual), "offline-key", client)
            with pytest.raises(RequestCaptured):
                list(manual_model.stream("hello"))
            assert bodies[-1][field] == 24000
            cleared = capability.model_copy(update={"max_output_tokens": None})
            default_model = runtime._build_chat_model(replace(request, capability=cleared), "offline-key", client)
            with pytest.raises(RequestCaptured):
                list(default_model.stream("hello"))
    body = bodies[0]
    config = body.get("generationConfig", body)
    keys = {"max_tokens", "max_completion_tokens", "max_output_tokens", "maxOutputTokens"}
    assert {key: config[key] for key in keys if key in config} == {field: 16384}
    if provider == "openai_compatible":
        assert keys.isdisjoint(bodies[-1])

    # The non-streaming summary shares the provider, but has its own billing and output budget.
    from contextlib import nullcontext

    reservations, released = [], []

    def reserve(category, input_tokens, output_tokens, **kwargs):
        reservations.append(output_tokens)
        return category

    meter = SimpleNamespace(store=SimpleNamespace(token_prices_fen_per_million=lambda: (1, 2)),
                            reserve_tokens=reserve, release=released.append)
    monkeypatch.setenv(profile.api_key_env, "offline-key")
    if provider == "google_genai":
        def capture_summary(self, http_method, path, request_dict, http_options=None):
            bodies.append(request_dict)
            raise RequestCaptured

        monkeypatch.setattr(type(model.client._api_client), "request", capture_summary)
    with httpx.Client(trust_env=False) as client:
        monkeypatch.setattr(runtime, "_model_transport", lambda _: nullcontext(client))
        for requested, ceiling, expected in [(16384, None, 1024), (256, 512, 256), (None, 512, 512)]:
            cap = capability.model_copy(update={"max_output_tokens": requested, "provider_output_limit": ceiling})
            summarize = runtime.conversation_summary_model(replace(request, capability=cap), meter)
            with pytest.raises(RequestCaptured):
                summarize("", "[]")
            config = bodies[-1].get("generationConfig", bodies[-1])
            assert {key: config[key] for key in keys if key in config} == {field: expected}
            assert reservations[-1] == expected and released[-1] == "conversation_summary"
            assert cap.max_output_tokens == requested


def test_provider_native_chat_model_uses_langchain_provider_boundary(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}
    now = datetime.now(timezone.utc)

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    def fail_openai_model(**_kwargs: Any):
        raise AssertionError("Provider-native models must not use ChatOpenAI directly")

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Gemini",
            provider=ModelProvider.GOOGLE_GENAI,
            base_url="https://gateway.example.test/gemini",
            model="gemini-2.5-pro",
                model_parameter_config={"temperature_supported": True},
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )

    model = runtime._build_chat_model(request, "test-key", http_client=None)

    assert model.profile is None
    assert captured == {
        "model": "gemini-2.5-pro",
        "model_provider": "google_genai",
        "base_url": "https://gateway.example.test/gemini",
        "api_key": "test-key",
        "temperature": 0.2,
        "timeout": 120.0,
    }


@pytest.mark.parametrize("selected_level", [None, "high"])
def test_google_genai_shared_parameters_apply_with_or_without_selected_level(tmp_path: Path, monkeypatch, selected_level: str | None):
    now = datetime.now(timezone.utc)
    captured: dict[str, Any] = {}

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    profile = ModelProfile(
        id="profile-1",
        name="Gemini",
        provider=ModelProvider.GOOGLE_GENAI,
        model="gemini-4-neon",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        model_parameter_config=ModelParameterConfig(
            shared_parameters={"include_thoughts": True},
            reasoning_levels=[
                ReasoningLevelOption(id="low", label="Low", parameters={"thinking_level": "low", "include_thoughts": False}),
                ReasoningLevelOption(id="high", label="High", parameters={"thinking_level": "high", "include_thoughts": False}),
            ],
        ),
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id,
        model_id=profile.model,
        reasoning_level=selected_level,
        discovered_at=now,
        updated_at=now,
    ) if selected_level else None
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
    )

    runtime._build_chat_model(request, "test-key")

    assert captured["include_thoughts"] is True
    if selected_level:
        assert captured["thinking_level"] == "high"
    else:
        assert "thinking_level" not in captured


@pytest.mark.parametrize("selected_level", [None, "low"])
def test_anthropic_shared_thinking_parameter_applies_with_or_without_selected_level(tmp_path: Path, monkeypatch, selected_level: str | None):
    now = datetime.now(timezone.utc)
    captured: dict[str, Any] = {}

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    profile = ModelProfile(
        id="anthropic-profile",
        name="Anthropic",
        provider=ModelProvider.ANTHROPIC,
        model="claude-sonnet-5-5",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        model_parameter_config=ModelParameterConfig(
            shared_parameters={"include_thoughts": True},
            anthropic_shared_parameters={
                "thinking": {"type": "adaptive", "display": "summarized"},
            },
            reasoning_levels=[
                ReasoningLevelOption(id="low", label="Low", parameters={"output_config": {"effort": "low"}}),
                ReasoningLevelOption(id="high", label="High", parameters={"output_config": {"effort": "high"}}),
            ],
        ),
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id,
        model_id=profile.model,
        reasoning_level=selected_level,
        discovered_at=now,
        updated_at=now,
    ) if selected_level else None
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
    )

    runtime._build_chat_model(request, "test-key")

    assert captured["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert "include_thoughts" not in captured
    if selected_level:
        assert captured["output_config"] == {"effort": "low"}
    else:
        assert "output_config" not in captured


@pytest.mark.parametrize(("model_id", "thinking_expected"), [
    ("claude-sonnet-5-5", True),
    ("claude-opus-5-6-latest", True),
    ("claude-sonnet-4-5-20250929", False),
    ("claude-fable-5-2", False),
])
def test_anthropic_shared_thinking_is_limited_to_claude_5_5_and_newer(tmp_path: Path, monkeypatch, model_id: str, thinking_expected: bool):
    now = datetime.now(timezone.utc)
    captured: dict[str, Any] = {}

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    profile = ModelProfile(
        id="anthropic-profile",
        name="Anthropic",
        provider=ModelProvider.ANTHROPIC,
        model=model_id,
        api_key_env="HYPERAGENT_TEST_API_KEY",
        model_parameter_config=ModelParameterConfig(
            anthropic_shared_parameters={
                "thinking": {"type": "adaptive", "display": "summarized"},
                "custom_flag": True,
            },
        ),
        created_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
    )

    runtime._build_chat_model(request, "test-key")

    assert ("thinking" in captured) is thinking_expected
    assert captured["custom_flag"] is True


def test_openai_compatible_chat_model_uses_langchain_provider_boundary(tmp_path: Path, monkeypatch):
    import httpx

    captured: dict[str, Any] = {}
    now = datetime.now(timezone.utc)

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    def fail_openai_model(**_kwargs: Any):
        raise AssertionError("OpenAI-compatible models must be built through init_chat_model")

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    http_client = httpx.Client(trust_env=False)
    try:
        request = RunRequest(
            run_id="run-1",
            thread_id="thread-1",
            project_path=tmp_path,
            prompt="hello",
            profile=ModelProfile(
                id="profile-1",
                name="OpenAI-compatible",
                provider=ModelProvider.OPENAI_COMPATIBLE,
                base_url="https://gateway.example.test/v1",
                model="gpt-compatible",
                request_protocol="responses",
                model_parameter_config={"temperature_supported": True},
                api_key_env="HYPERAGENT_TEST_API_KEY",
                api_key_configured=True,
                created_at=now,
                updated_at=now,
            ),
        )

        runtime._build_chat_model(request, "test-key", http_client=http_client)
    finally:
        http_client.close()

    assert captured == {
        "model": "gpt-compatible",
        "model_provider": "openai",
        "api_key": "test-key",
        "base_url": "https://gateway.example.test/v1",
        "temperature": 0.2,
        "http_client": http_client,
        "timeout": 120.0,
        "use_responses_api": True,
    }


@pytest.mark.parametrize(("provider", "parameter", "temperature_expected"), [
    (ModelProvider.OPENAI_COMPATIBLE, {"reasoning_effort": "high"}, True),
    (ModelProvider.ANTHROPIC, {"thinking": {"type": "enabled", "budget_tokens": 2048}}, False),
    (ModelProvider.GOOGLE_GENAI, {"thinking_budget": 2048}, True),
])
def test_model_specific_reasoning_level_and_temperature_are_applied(tmp_path: Path, provider, parameter, temperature_expected):
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Provider",
        provider=provider,
        base_url="https://gateway.example.test/v1" if provider is ModelProvider.OPENAI_COMPATIBLE else "",
        model="reasoning-model",
        api_key_env="TEST_KEY",
        temperature=0.2,
        model_parameter_config=ModelParameterConfig(
            temperature_supported=True,
            temperature_min=0,
            temperature_max=1,
            temperature_step=0.1,
            reasoning_levels=[ReasoningLevelOption(id="deep", label="Deep", parameters=parameter)],
        ),
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id,
        model_id=profile.model,
        temperature=0.65,
        reasoning_level="deep",
        discovered_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
    )

    options = runtime._provider_chat_model_options(request, "test-key", object() if provider is ModelProvider.OPENAI_COMPATIBLE else None)
    runtime._apply_reasoning_level(options, request)

    if temperature_expected:
        assert options["temperature"] == 0.65
    else:
        assert "temperature" not in options
    if provider is ModelProvider.ANTHROPIC:
        assert profile.model_parameter_config.anthropic_shared_parameters == parameter
        assert "thinking" not in options
    else:
        assert {key: options[key] for key in parameter} == parameter


def test_anthropic_omits_legacy_custom_temperature_from_request_options(tmp_path: Path):
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Anthropic",
        provider=ModelProvider.ANTHROPIC,
        model="claude-sonnet-5-5",
        api_key_env="TEST_KEY",
        model_parameter_config=ModelParameterConfig(temperature_supported=False),
        created_at=now,
        updated_at=now,
    ).model_copy(update={
        "model_parameter_config": ModelParameterConfig(temperature_supported=True),
    })
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
    )

    options = runtime._provider_chat_model_options(request, "test-key")

    assert "temperature" not in options


def test_excluded_model_reasoning_level_is_rejected_at_runtime(tmp_path: Path):
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Provider",
        provider=ModelProvider.OPENAI_COMPATIBLE,
        base_url="https://gateway.example.test/v1",
        model="reasoning-model",
        api_key_env="TEST_KEY",
        model_parameter_config=ModelParameterConfig(reasoning_levels=[
            ReasoningLevelOption(id="high", label="High", parameters={"reasoning_effort": "high"}),
        ]),
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id,
        model_id=profile.model,
        reasoning_level="high",
        reasoning_level_exclusions=["high"],
        discovered_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
    )

    with pytest.raises(ValueError, match="disabled for this model"):
        runtime._apply_reasoning_level({}, request)


def test_openai_compatible_reasoning_parameters_follow_the_selected_protocol(tmp_path: Path):
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="OpenAI-compatible",
        provider=ModelProvider.OPENAI_COMPATIBLE,
        base_url="https://gateway.example.test/v1",
        model="reasoning-model",
        api_key_env="TEST_KEY",
        model_parameter_config=ModelParameterConfig(
            reasoning_levels_by_protocol={
                "chat_completions": [ReasoningLevelOption(id="high", label="High", parameters={"reasoning_effort": "high"})],
                "responses": [ReasoningLevelOption(id="high", label="High", parameters={"reasoning": {"effort": "high"}})],
            },
        ),
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id,
        model_id=profile.model,
        reasoning_levels_by_protocol={"chat_completions": "high", "responses": "high"},
        discovered_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
    )

    chat_options = runtime._provider_chat_model_options(request, "test-key", object())
    runtime._apply_reasoning_level(chat_options, request)
    assert chat_options["reasoning_effort"] == "high"
    assert "reasoning" not in chat_options

    profile.request_protocol = RequestProtocol.RESPONSES
    response_options = runtime._provider_chat_model_options(request, "test-key", object())
    runtime._apply_reasoning_level(response_options, request)
    assert response_options["reasoning"] == {"effort": "high"}
    assert "reasoning_effort" not in response_options


def test_unselected_model_reasoning_level_uses_model_default_without_sending_disable_parameters(tmp_path: Path):
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="OpenAI-compatible",
        provider=ModelProvider.OPENAI_COMPATIBLE,
        base_url="https://gateway.example.test/v1",
        model="reasoning-model",
        api_key_env="TEST_KEY",
        model_parameter_config=ModelParameterConfig(
            reasoning_levels_by_protocol={
                "chat_completions": [ReasoningLevelOption(id="high", label="High", parameters={"reasoning_effort": "high"})],
            },
        ),
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id=profile.id,
        model_id=profile.model,
        reasoning_levels_by_protocol={},
        reasoning_level_exclusions_by_protocol={"chat_completions": ["high"]},
        discovered_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
    )

    options = runtime._provider_chat_model_options(request, "test-key", object())
    runtime._apply_reasoning_level(options, request)

    assert "reasoning_effort" not in options
    assert "reasoning" not in options


def test_provider_configuration_can_disable_temperature(tmp_path: Path):
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Provider",
        provider=ModelProvider.ANTHROPIC,
        model="reasoning-model",
        api_key_env="TEST_KEY",
        temperature=0.2,
        model_parameter_config=ModelParameterConfig(temperature_supported=False),
        created_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
    )

    options = runtime._provider_chat_model_options(request, "test-key")

    assert "temperature" not in options


def test_custom_openai_compatible_chat_completions_does_not_force_stream_usage(tmp_path: Path, monkeypatch):
    import httpx

    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        runtime,
        "_init_langchain_chat_model",
        lambda **kwargs: captured.update(kwargs) or SimpleNamespace(profile=None),
    )
    request = _openai_compatible_request(tmp_path)
    http_client = httpx.Client(trust_env=False)
    try:
        runtime._build_chat_model(request, "test-key", http_client=http_client)
    finally:
        http_client.close()

    assert "stream_usage" not in captured
    assert captured["use_responses_api"] is False


def test_official_openai_default_endpoint_requests_stream_usage(tmp_path: Path, monkeypatch):
    import httpx

    captured: dict[str, Any] = {}
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.setattr(
        runtime,
        "_init_langchain_chat_model",
        lambda **kwargs: captured.update(kwargs) or SimpleNamespace(profile=None),
    )
    request = _openai_compatible_request(tmp_path)
    request.profile.base_url = "https://api.openai.com/v1"
    http_client = httpx.Client(trust_env=False)
    try:
        runtime._build_chat_model(request, "test-key", http_client=http_client)
    finally:
        http_client.close()

    assert captured["stream_usage"] is True


def test_openai_environment_endpoint_override_does_not_force_stream_usage(tmp_path: Path, monkeypatch):
    import httpx

    captured: dict[str, Any] = {}
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.setattr(
        runtime,
        "_init_langchain_chat_model",
        lambda **kwargs: captured.update(kwargs) or SimpleNamespace(profile=None),
    )
    request = _openai_compatible_request(tmp_path)
    request.profile.base_url = ""
    http_client = httpx.Client(trust_env=False)
    try:
        runtime._build_chat_model(request, "test-key", http_client=http_client)
    finally:
        http_client.close()

    assert "stream_usage" not in captured


def test_anthropic_provider_reuses_scoped_direct_http_client(tmp_path: Path):
    import httpx

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="DeepSeek Anthropic",
            provider=ModelProvider.ANTHROPIC,
            base_url="https://api.deepseek.com/anthropic",
            model="deepseek-v4-pro",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )

    http_client = httpx.Client(trust_env=False)
    try:
        model = runtime._build_chat_model(request, "test-key", http_client=http_client)
        provider_client = model.__dict__["_client"]
        assert provider_client._client is http_client
        assert provider_client._client._trust_env is False
    finally:
        http_client.close()


def _openai_compatible_request(tmp_path: Path, *, request_protocol: str = "chat_completions") -> RunRequest:
    now = datetime.now(timezone.utc)
    return RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Relay",
            provider=ModelProvider.OPENAI_COMPATIBLE,
            base_url="https://relay.example.test",
            model="relay-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            request_protocol=request_protocol,
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )


def test_model_route_evidence_records_a_non_api_model_response():
    import httpx

    evidence: dict[str, str] = {}
    runtime._record_model_route_evidence(
        httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            request=httpx.Request("POST", "https://relay.example.test/chat/completions"),
        ),
        evidence,
    )
    assert evidence == {"content_type": "text/html"}

    runtime._record_model_route_evidence(
        httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "https://relay.example.test/chat/completions"),
        ),
        evidence,
    )
    runtime._record_model_route_evidence(
        httpx.Response(
            200,
            headers={"content-type": "text/html"},
            request=httpx.Request("GET", "https://relay.example.test/models"),
        ),
        evidence,
    )
    assert evidence == {"content_type": "text/html"}


def test_empty_stream_error_names_the_request_protocol_to_change(tmp_path: Path):
    request = _openai_compatible_request(tmp_path)

    message = runtime._model_error_message(
        ValueError("No generations found in stream."),
        request,
        {"content_type": "text/html"},
    )

    assert "https://relay.example.test answered text/html" in message
    assert "request protocol (Chat Completions)" in message
    assert "switch Request protocol to Responses" in message


def test_empty_stream_error_without_route_evidence_still_names_the_protocol(tmp_path: Path):
    message = runtime._model_error_message(
        ValueError("No generation chunks were returned"),
        _openai_compatible_request(tmp_path, request_protocol="responses"),
        {},
    )

    assert "returned no model output" in message
    assert "switch Request protocol to Chat Completions" in message


def test_unrelated_model_errors_keep_their_original_message(tmp_path: Path):
    request = _openai_compatible_request(tmp_path)

    assert runtime._model_error_message(ValueError("Error code: 404"), request, {}) == "Error code: 404"
    assert (
        runtime._model_error_message(ValueError("No generations found in stream."), _openai_compatible_request(tmp_path), {})
        != "No generations found in stream."
    )

    anthropic = replace(request, profile=request.profile.model_copy(update={"provider": ModelProvider.ANTHROPIC}))
    assert runtime._model_error_message(ValueError("No generations found in stream."), anthropic, {}) == "No generations found in stream."


def test_anthropic_standard_stream_tolerates_mapping_context_management():
    """A gateway may report context management on the standard Messages endpoint."""

    from anthropic.types import RawMessageDeltaEvent
    from langchain_anthropic.chat_models import ChatAnthropic

    runtime._install_anthropic_stream_compat()
    model = ChatAnthropic(model="claude-opus-5", api_key="test-key")
    event = RawMessageDeltaEvent.model_validate(
        {
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "type": "message_delta",
            "usage": {"input_tokens": 2, "output_tokens": 1},
            "context_management": {"applied_edits": []},
        }
    )
    assert isinstance(event.context_management, dict)

    chunk, _ = model._make_message_chunk_from_anthropic_event(
        event,
        stream_usage=True,
        coerce_content_to_string=True,
    )

    assert chunk.response_metadata["context_management"] == {"applied_edits": []}


def test_anthropic_model_transport_uses_profile_route_and_is_scoped(monkeypatch, tmp_path: Path):
    captured: dict[str, Any] = {}

    @contextmanager
    def fake_model_http_client(transport_mode, proxy_url, *, timeout, event_hooks=None):
        captured.update(
            {
                "transport_mode": transport_mode,
                "proxy_url": proxy_url,
                "timeout": timeout,
                "event_hooks": event_hooks,
            }
        )
        yield object()

    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="DeepSeek Anthropic",
            provider=ModelProvider.ANTHROPIC,
            base_url="https://api.deepseek.com/anthropic",
            model="deepseek-v4-pro",
            transport_mode="direct",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )

    with runtime._model_transport(request, event_hooks={"request": [], "response": []}) as client:
        assert client is not None

    assert captured["transport_mode"] is runtime.TransportMode.DIRECT
    assert captured["proxy_url"] == ""
    assert captured["timeout"] == 120.0
    assert captured["event_hooks"] == {"request": [], "response": []}


def test_kimi_responses_transport_completes_in_progress_reasoning_items(monkeypatch, tmp_path: Path):
    captured: dict[str, Any] = {}

    @contextmanager
    def fake_model_http_client(transport_mode, proxy_url, *, timeout, event_hooks=None):
        captured["event_hooks"] = event_hooks
        yield object()

    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-kimi",
        thread_id="thread-kimi",
        project_path=tmp_path,
        prompt="continue",
        profile=ModelProfile(
            id="profile-kimi",
            name="Kimi",
            base_url="https://api.moonshot.ai/v1",
            model="kimi-k2.5",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            request_protocol=RequestProtocol.RESPONSES,
            created_at=now,
            updated_at=now,
        ),
    )

    with runtime._model_transport(request, event_hooks={"request": [], "response": []}):
        pass

    hooks = captured["event_hooks"]["request"]
    assert len(hooks) == 1
    payload = {
        "input": [
            {"type": "reasoning", "status": "in_progress", "summary": []},
            {"type": "reasoning", "status": "completed", "summary": []},
            {"type": "message", "role": "user", "content": "continue"},
        ]
    }
    http_request = runtime.httpx.Request("POST", "https://api.moonshot.ai/v1/responses", json=payload)
    hooks[0](http_request)

    sent_payload = json.loads(http_request.content)
    assert sent_payload["input"][0]["status"] == "completed"
    assert sent_payload["input"][1]["status"] == "completed"
    assert sent_payload["input"][2]["content"] == "continue"
    assert int(http_request.headers["content-length"]) == len(http_request.content)


@pytest.mark.parametrize(
    ("transport_mode", "proxy_url", "expected_client_args"),
    [
        ("direct", "", {"trust_env": False}),
        ("proxy", "http://127.0.0.1:7890", {"proxy": "http://127.0.0.1:7890", "trust_env": False}),
    ],
)
def test_google_genai_transport_is_forwarded_to_provider_sdk(
    transport_mode: str,
    proxy_url: str,
    expected_client_args: dict[str, Any],
    tmp_path: Path,
    monkeypatch,
):
    captured: dict[str, Any] = {}
    now = datetime.now(timezone.utc)

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Gemini",
            provider=ModelProvider.GOOGLE_GENAI,
            base_url="https://generativelanguage.googleapis.com",
            model="gemini-2.5-pro",
            transport_mode=transport_mode,
            proxy_url=proxy_url,
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )

    runtime._build_chat_model(request, "test-key", http_client=None)

    assert captured["client_args"] == expected_client_args


def test_google_genai_runtime_strips_legacy_api_version_base_url(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}
    now = datetime.now(timezone.utc)

    def fake_init_chat_model(**kwargs: Any):
        captured.update(kwargs)
        return SimpleNamespace(profile=None)

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", fake_init_chat_model)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Gemini",
            provider=ModelProvider.GOOGLE_GENAI,
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model="gemini-2.5-pro",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )

    runtime._build_chat_model(request, "test-key", http_client=None)

    assert captured["base_url"] == "https://generativelanguage.googleapis.com"


def test_portable_history_policy_normalizes_provider_text_blocks():
    captured: dict[str, Any] = {}

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("messages", self.messages))

    class FakeMiddleware:
        pass

    request = FakeRequest([
        AIMessage(content=[{"type": "text", "text": "我是一个大型语言模型，由 Google 训练", "extras": {"signature": "secret"}, "index": 0}, "。"])
    ])
    middleware = runtime._portable_history_policy(FakeMiddleware)

    def handler(model_request):
        captured["messages"] = model_request.messages
        return AIMessage(content=[{"type": "text", "text": "你好", "extras": {"signature": "secret"}, "index": 0}, "！"])

    result = middleware.wrap_model_call(request, handler)

    assert captured["messages"][0].content == "我是一个大型语言模型，由 Google 训练。"
    assert result.content == "你好！"


def test_portable_history_policy_preserves_provider_blocks_for_google_genai():
    captured: dict[str, Any] = {}

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("messages", self.messages))

    class FakeMiddleware:
        pass

    signed_content = [{"type": "text", "text": "hello", "extras": {"signature": "secret"}, "index": 0}]
    request = FakeRequest([AIMessage(content=signed_content)])
    middleware = runtime._portable_history_policy(FakeMiddleware, preserve_provider_blocks=True)

    def handler(model_request):
        captured["messages"] = model_request.messages
        return AIMessage(content=signed_content)

    result = middleware.wrap_model_call(request, handler)

    assert captured["messages"][0].content == signed_content
    assert result.content == signed_content


def test_portable_history_policy_textifies_tool_images_for_text_only_models():
    captured: dict[str, Any] = {}

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("messages", self.messages))

    class FakeMiddleware:
        pass

    image_result = ToolMessage(
        content=[
            {"type": "text", "text": "Preview generated."},
            {"type": "image", "base64": "not-a-real-image", "mime_type": "image/jpeg"},
        ],
        tool_call_id="call-read-preview",
        additional_kwargs={"read_file_path": "/wxpub_output/sjtu-cover.jpg"},
    )
    request = FakeRequest([image_result])
    middleware = runtime._portable_history_policy(FakeMiddleware, allow_image_input=False)

    def handler(model_request):
        captured["messages"] = model_request.messages
        return AIMessage(content="The preview is ready.")

    middleware.wrap_model_call(request, handler)

    converted = captured["messages"][0]
    assert converted.tool_call_id == "call-read-preview"
    assert converted.content == (
        "Preview generated.[Image omitted from tool result: "
        "/wxpub_output/sjtu-cover.jpg (image/jpeg)]"
    )


def test_portable_history_policy_keeps_tool_images_when_image_input_is_allowed():
    captured: dict[str, Any] = {}

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("messages", self.messages))

    class FakeMiddleware:
        pass

    image_content = [{"type": "image", "base64": "not-a-real-image", "mime_type": "image/png"}]
    request = FakeRequest([ToolMessage(content=image_content, tool_call_id="call-read-preview")])
    middleware = runtime._portable_history_policy(FakeMiddleware, allow_image_input=True)

    def handler(model_request):
        captured["messages"] = model_request.messages
        return AIMessage(content="The preview is ready.")

    middleware.wrap_model_call(request, handler)

    assert captured["messages"][0].content == image_content


def test_portable_history_policy_textifies_tool_image_urls_for_chat_completions():
    captured: dict[str, Any] = {}

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("messages", self.messages))

    class FakeMiddleware:
        pass

    user_image = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,user-image"}}]
    tool_image = [
        {"type": "text", "text": "Preview generated."},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,tool-image"}},
    ]
    request = FakeRequest([
        HumanMessage(content=user_image),
        ToolMessage(
            content=tool_image,
            tool_call_id="call-read-preview",
            additional_kwargs={"read_file_path": "/wxpub_output/sjtu-cover.jpg"},
        ),
    ])
    middleware = runtime._portable_history_policy(
        FakeMiddleware,
        allow_image_input=True,
        textify_tool_images=True,
    )

    def handler(model_request):
        captured["messages"] = model_request.messages
        return AIMessage(content="Preview ready.")

    middleware.wrap_model_call(request, handler)

    assert captured["messages"][0].content == user_image
    assert captured["messages"][1].content == (
        "Preview generated.[Image omitted from tool result: /wxpub_output/sjtu-cover.jpg (image/jpeg)]"
    )


class FakeTodoSchema(BaseModel):
    content: str
    status: str


class FakeTodosSchema(BaseModel):
    todos: list[FakeTodoSchema]


class FakeWriteFileSchema(BaseModel):
    file_path: str
    content: str


class FakeLsSchema(BaseModel):
    path: str


def _fake_repair_request(*tool_schemas):
    return SimpleNamespace(tools=[SimpleNamespace(name=name, args_schema=schema) for name, schema in tool_schemas])


def test_tool_argument_repair_policy_decodes_double_encoded_tool_arguments():
    class FakeMiddleware:
        pass

    broken_args = '{"todos": "[{\\"content\\": \\"整合材料\\", \\"status\\": \\"pending\\"}]"}'
    broken = AIMessage(
        content="",
        tool_calls=[{
            "name": "write_todos",
            "args": {"todos": '[{"content": "整合材料", "status": "pending"}]'},
            "id": "call-1",
            "type": "tool_call",
        }],
        additional_kwargs={"tool_calls": [{
            "id": "call-1",
            "type": "function",
            "function": {"name": "write_todos", "arguments": broken_args},
        }]},
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_todos", FakeTodosSchema))

    result = middleware.wrap_model_call(request, lambda _request: broken)

    expected = {"todos": [{"content": "整合材料", "status": "pending"}]}
    assert result.tool_calls[0]["args"] == expected
    assert json.loads(result.additional_kwargs["tool_calls"][0]["function"]["arguments"]) == expected


def test_tool_argument_repair_policy_normalizes_common_todo_active_form_shape():
    class FakeMiddleware:
        pass

    broken = AIMessage(
        content="",
        tool_calls=[{
            "name": "write_todos",
            "args": {"todos": [{"active_form": "Collect sources", "completed": False}]},
            "id": "call-active-form",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_todos", FakeTodosSchema))

    result = middleware.wrap_model_call(request, lambda _request: broken)

    assert result.tool_calls[0]["args"] == {
        "todos": [{"active_form": "Collect sources", "content": "Collect sources", "status": "pending"}]
    }


def test_tool_argument_repair_policy_does_not_coerce_non_boolean_todo_completed():
    class FakeMiddleware:
        pass

    broken = AIMessage(
        content="",
        tool_calls=[{
            "name": "write_todos",
            "args": {"todos": [
                {"content": "String value", "completed": "false"},
                {"content": "Integer value", "completed": 1},
            ]},
            "id": "call-non-boolean-completed",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_todos", FakeTodosSchema))

    result = middleware.wrap_model_call(request, lambda _request: broken)

    assert result is broken


def test_tool_argument_repair_policy_decodes_stringified_args_objects():
    class FakeMiddleware:
        pass

    broken = AIMessage(content="")
    # langchain validates tool_calls at construction; weaker providers may still
    # surface stringified args, so assign them the way a lenient parser would.
    broken.tool_calls = [{
        "name": "write_todos",
        "args": '{"todos": [{"content": "整合材料", "status": "pending"}]}',
        "id": "call-2",
        "type": "tool_call",
    }]
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)

    result = middleware.wrap_model_call(_fake_repair_request(), lambda _request: broken)

    assert result.tool_calls[0]["args"] == {"todos": [{"content": "整合材料", "status": "pending"}]}


def test_tool_argument_repair_policy_keeps_json_text_for_string_typed_parameters():
    class FakeMiddleware:
        pass

    clean = AIMessage(
        content="",
        tool_calls=[{
            "name": "write_file",
            "args": {"file_path": "/config.json", "content": '{"name": "demo", "items": [1, 2]}'},
            "id": "call-3",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_file", FakeWriteFileSchema))

    result = middleware.wrap_model_call(request, lambda _request: clean)

    assert result is clean


def test_tool_argument_repair_policy_normalizes_path_to_file_path():
    class FakeMiddleware:
        pass

    broken = AIMessage(
        content="",
        tool_calls=[{
            "name": "read_file",
            "args": {"path": "/agent-skills/global/industry-research-method/SKILL.md"},
            "id": "call-path",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("read_file", FakeWriteFileSchema))

    result = middleware.wrap_model_call(request, lambda _request: broken)

    assert result.tool_calls[0]["args"] == {
        "file_path": "/agent-skills/global/industry-research-method/SKILL.md"
    }


def test_tool_argument_repair_policy_normalizes_file_path_to_path_for_ls():
    class FakeMiddleware:
        pass

    broken = AIMessage(
        content="",
        tool_calls=[{
            "name": "ls",
            "args": {"file_path": "/html-slides"},
            "id": "call-ls-path",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("ls", FakeLsSchema))

    result = middleware.wrap_model_call(request, lambda _request: broken)

    assert result.tool_calls[0]["args"] == {"path": "/html-slides"}


def test_tool_argument_repair_policy_normalizes_todo_title_to_content():
    class FakeMiddleware:
        pass

    broken = AIMessage(
        content="",
        tool_calls=[{
            "name": "write_todos",
            "args": {"todos": [{"title": "Read the research skill", "status": "in_progress"}]},
            "id": "call-todos",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_todos", FakeTodosSchema))

    result = middleware.wrap_model_call(request, lambda _request: broken)

    assert result.tool_calls[0]["args"] == {
        "todos": [{"content": "Read the research skill", "status": "in_progress"}]
    }


def test_tool_argument_repair_policy_leaves_valid_arguments_untouched():
    class FakeMiddleware:
        pass

    clean = AIMessage(
        content="",
        tool_calls=[{
            "name": "write_todos",
            "args": {"todos": [{"content": "整合材料", "status": "pending"}]},
            "id": "call-3",
            "type": "tool_call",
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_todos", FakeTodosSchema))

    result = middleware.wrap_model_call(request, lambda _request: clean)

    assert result is clean


def test_tool_argument_repair_survives_checkpoint_round_trip():
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    class FakeMiddleware:
        pass

    chunk = AIMessageChunk(
        content="",
        tool_call_chunks=[{
            "name": "write_todos",
            "args": '{"todos": "[{\\"content\\": \\"整合材料\\", \\"status\\": \\"pending\\"}]"}',
            "id": "call-1",
            "index": 0,
        }],
    )
    middleware = runtime._tool_argument_repair_policy(FakeMiddleware)
    request = _fake_repair_request(("write_todos", FakeTodosSchema))

    repaired = middleware.wrap_model_call(request, lambda _request: chunk)

    serde = JsonPlusSerializer()
    restored = serde.loads_typed(serde.dumps_typed(repaired))

    assert restored.tool_calls[0]["args"] == {"todos": [{"content": "整合材料", "status": "pending"}]}


def test_tool_name_compatibility_sanitizes_dotted_names_and_restores_responses():
    class FakeMiddleware:
        pass

    class FakeTool:
        def __init__(self, name):
            self.name = name

        def model_copy(self, update):
            return FakeTool(update.get("name", self.name))

    class FakeRequest:
        def __init__(self, tools, messages):
            self.tools = tools
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("tools", self.tools), overrides.get("messages", self.messages))

    request = FakeRequest(
        [FakeTool("web.search"), FakeTool("web.open"), FakeTool("safe_tool")],
        [SystemMessage(content="Use web.search for quick lookups.")],
    )
    middleware = runtime._tool_name_compatibility_policy(FakeMiddleware)

    def handler(model_request):
        assert [tool.name for tool in model_request.tools] == ["web_search", "web_open", "safe_tool"]
        assert model_request.messages[0].content == "Use web_search for quick lookups."
        return AIMessage(
            content="",
            tool_calls=[{"name": "web_search", "args": {"query": "x"}, "id": "call-1", "type": "tool_call"}],
            additional_kwargs={"tool_calls": [{
                "id": "call-1",
                "type": "function",
                "function": {"name": "web_search", "arguments": "{}"},
            }]},
        )

    result = middleware.wrap_model_call(request, handler)

    assert result.tool_calls[0]["name"] == "web.search"
    assert result.additional_kwargs["tool_calls"][0]["function"]["name"] == "web.search"


def test_tool_name_compatibility_resolves_sanitized_name_collisions():
    class FakeMiddleware:
        pass

    class FakeTool:
        def __init__(self, name):
            self.name = name

        def model_copy(self, update):
            return FakeTool(update.get("name", self.name))

    class FakeRequest:
        def __init__(self, tools, messages):
            self.tools = tools
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides.get("tools", self.tools), overrides.get("messages", self.messages))

    request = FakeRequest([FakeTool("web.search"), FakeTool("web_search")], [])
    middleware = runtime._tool_name_compatibility_policy(FakeMiddleware)

    def handler(model_request):
        names = [tool.name for tool in model_request.tools]
        assert len(set(names)) == 2
        assert "web_search" in names
        return AIMessage(content="ok")

    middleware.wrap_model_call(request, handler)


def test_tool_name_compatibility_is_a_noop_for_pattern_safe_names():
    class FakeMiddleware:
        pass

    class FakeTool:
        def __init__(self, name):
            self.name = name

    request = SimpleNamespace(tools=[FakeTool("safe_tool")], messages=[HumanMessage(content="hi")])
    middleware = runtime._tool_name_compatibility_policy(FakeMiddleware)
    response = AIMessage(content="ok")

    result = middleware.wrap_model_call(request, lambda _request: response)

    assert result is response


def test_tool_name_compatibility_maps_long_names_within_provider_limit():
    names = ["tool__" + "a" * 80, "tool__" + "a" * 79 + "b"]
    tools = [SimpleNamespace(name=name) for name in names]

    mapping = runtime._tool_name_mapping(tools)

    mapped_names = list(mapping.values())
    assert all(len(name) <= 64 for name in mapped_names)
    assert len(set(mapped_names)) == len(names)
    assert runtime._tool_name_mapping(tools) == mapping


def test_attachment_hydration_retries_once_with_text_details_after_endpoint_rejects_images():
    from app.attachments.models import StoredAttachment
    from app.attachments.vision import attachment_marker

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, *, messages):
            return FakeRequest(messages)

    class FakeMiddleware:
        pass

    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000001",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )
    request = FakeRequest([HumanMessage(content=f"Describe this\n{attachment_marker(attachment.id)}")])
    seen: list[Any] = []
    rejections: list[str] = []
    middleware = runtime._attachment_hydration_policy(
        FakeMiddleware,
        attachments=(attachment,),
        read_attachment=lambda _key: b"png!",
        allow_image_input=True,
        on_image_rejection=lambda message: rejections.append(message) is None,
    )

    def handler(model_request):
        seen.append(model_request.messages[0].content)
        if len(seen) == 1:
            raise RuntimeError("unknown variant `image_url`")
        return AIMessage(content="Recovered")

    result = middleware.wrap_model_call(request, handler)

    assert result.content == "Recovered"
    assert isinstance(seen[0], list)
    assert isinstance(seen[1], str)
    assert "Image attachment unavailable to this text-only model" in seen[1]
    assert len(rejections) == 1


def test_attachment_hydration_leaves_an_unmarked_rejection_alone():
    """Only a rejection that names the image counts, so unrelated faults still fail."""

    from app.attachments.models import StoredAttachment
    from app.attachments.vision import attachment_marker

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, *, messages):
            return FakeRequest(messages)

    class FakeMiddleware:
        pass

    class Refusal(RuntimeError):
        def __init__(self, message, status_code):
            super().__init__(message)
            self.status_code = status_code

    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000002",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )

    def attempt(error):
        request = FakeRequest([HumanMessage(content=f"Describe this\n{attachment_marker(attachment.id)}")])
        seen: list[Any] = []
        middleware = runtime._attachment_hydration_policy(
            FakeMiddleware,
            attachments=(attachment,),
            read_attachment=lambda _key: b"png!",
            allow_image_input=True,
        )

        def handler(model_request):
            seen.append(model_request.messages[0].content)
            if len(seen) == 1:
                raise error
            return AIMessage(content="Recovered")

        return middleware.wrap_model_call(request, handler), seen

    # The endpoint named the image, so the same call is retried with text details.
    result, seen = attempt(RuntimeError("unknown variant `image_url`"))
    assert result.content == "Recovered"
    assert isinstance(seen[0], list) and isinstance(seen[1], str)

    # A refusal that says nothing about the image is not evidence about it.
    with pytest.raises(Refusal):
        attempt(Refusal("Failed to deserialize the JSON body into the target type", 400))
    with pytest.raises(Refusal):
        attempt(Refusal("Too many requests", 429))


def test_base_chat_stream_guard_replaces_textual_dsml_tool_calls():
    guard = runtime.BaseChatStreamGuard()

    assert guard.feed("<｜｜DS") == []
    assert guard.feed("ML｜｜tool_calls><｜｜DSML｜｜invoke name=\"write_file\">") == [runtime._BASE_CHAT_TOOL_MESSAGE]
    assert guard.finish() == []


def test_base_chat_stream_guard_keeps_normal_streaming_text():
    guard = runtime.BaseChatStreamGuard()
    text = "A normal assistant response should remain visible to the user."

    visible = [*guard.feed(text[:24]), *guard.feed(text[24:]), *guard.finish()]

    assert "".join(visible) == text


def test_base_chat_tool_policy_exposes_only_registered_builtin_tools():
    class FakeRequest:
        def __init__(self, tools):
            self.tools = tools

        def override(self, *, tools):
            return FakeRequest(tools)

    class FakeMiddleware:
        pass

    available = [SimpleNamespace(name=name) for name in ("glob", "builtin.custom", "web.open", "execute")]
    enabled = runtime._base_chat_tool_policy(FakeMiddleware, builtin_tool_names=frozenset({"builtin.custom"})).wrap_model_call(
        FakeRequest(available), lambda value: value,
    )
    disabled = runtime._base_chat_tool_policy(FakeMiddleware).wrap_model_call(
        FakeRequest(available), lambda value: value,
    )

    assert [tool.name for tool in enabled.tools] == ["builtin.custom"]
    assert disabled.tools == []


def test_native_tool_policy_hides_denied_native_tools_without_replacing_them():
    class FakeRequest:
        def __init__(self):
            self.tools = [SimpleNamespace(name=name) for name in ("ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep", "execute", "task", "run_agent_script")]

        def override(self, *, tools):
            self.tools = tools
            return self

    class FakeMiddleware:
        pass

    policy = PermissionPolicy(
        filesystem_read=PermissionDecision.DENY,
        filesystem_write=PermissionDecision.DENY,
        execute=PermissionDecision.DENY,
    )
    request = FakeRequest()
    result = runtime._native_tool_policy(FakeMiddleware, policy).wrap_model_call(request, lambda value: value)

    assert [tool.name for tool in result.tools] == []


def test_native_tool_policy_exposes_sdk_delete_when_filesystem_write_is_allowed():
    class FakeRequest:
        def __init__(self):
            self.tools = [
                SimpleNamespace(name=name)
                for name in ("read_file", "write_file", "edit_file", "delete")
            ]

        def override(self, *, tools):
            self.tools = tools
            return self

    policy = PermissionPolicy(
        filesystem_read=PermissionDecision.ALLOW,
        filesystem_write=PermissionDecision.ALLOW,
        execute=PermissionDecision.ALLOW,
    )
    guard = runtime._native_tool_policy(object, policy)
    request = FakeRequest()
    result = guard.wrap_model_call(request, lambda value: value)

    assert [tool.name for tool in result.tools] == ["read_file", "write_file", "edit_file", "delete"]
    called = []
    result = guard.wrap_tool_call(
        SimpleNamespace(tool_call={"name": "delete", "args": {"file_path": "/workspace"}, "id": "native-delete"}),
        lambda request: called.append(request.tool_call["name"]) or "executed",
    )
    assert result == "executed"
    assert called == ["delete"]


def test_native_tool_policy_keeps_loaded_mcp_tools_visible_to_the_model():
    class FakeRequest:
        def __init__(self):
            self.tools = [
                SimpleNamespace(name="glob"),
                SimpleNamespace(name="mcp__global__vision__analyze_image"),
                SimpleNamespace(name="mcp__global__publisher__create_draft"),
            ]

        def override(self, *, tools):
            self.tools = tools
            return self

    class FakeMiddleware:
        pass

    policy = PermissionPolicy(
        filesystem_read=PermissionDecision.ALLOW,
        filesystem_write=PermissionDecision.ALLOW,
        execute=PermissionDecision.ALLOW,
    )
    request = FakeRequest()
    result = runtime._native_tool_policy(FakeMiddleware, policy).wrap_model_call(request, lambda value: value)

    assert [tool.name for tool in result.tools] == [
        "glob",
        "mcp__global__vision__analyze_image",
        "mcp__global__publisher__create_draft",
    ]


def test_native_tool_policy_keeps_task_and_agent_scripts_independent_from_shell_execute():
    class FakeRequest:
        def __init__(self):
            self.tools = [SimpleNamespace(name=name) for name in ("execute", "task", "run_agent_script")]

        def override(self, *, tools):
            self.tools = tools
            return self

    policy = PermissionPolicy(
        execute=PermissionDecision.DENY,
        task=PermissionDecision.ALLOW,
        run_agent_script=PermissionDecision.INTERRUPT,
    )
    request = FakeRequest()
    filtered = runtime._native_tool_policy(object, policy).wrap_model_call(request, lambda value: value)

    assert [tool.name for tool in filtered.tools] == ["task", "run_agent_script"]
    assert runtime._native_interrupts(policy, local_shell=False) == {}
    runner_bundle = ToolBundle.from_tools(
        [SimpleNamespace(name="run_agent_script")], source="builtin", requires_approval=True,
    )
    assert runtime._external_tool_interrupts(policy, runner_bundle) == {"run_agent_script": True}


def test_legacy_delete_file_agent_capability_maps_to_native_delete():
    assert runtime._canonical_native_tool_names(["read_file", "delete_file"]) == frozenset({"read_file", "delete"})


def test_native_permissions_and_interrupts_match_deep_agents_modes():
    policy = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)

    assert [
        (rule.operations, rule.paths, rule.mode)
        for rule in runtime._native_permissions(policy)
    ] == [
        (["read"], ["/**"], "interrupt"),
        (["write"], ["/**"], "interrupt"),
    ]
    assert runtime._native_interrupts(policy, local_shell=False) == {"execute": True, "task": True}
    assert runtime._native_interrupts(policy, local_shell=True) == {
        "ls": True,
        "read_file": True,
        "glob": True,
        "grep": True,
        "write_file": True,
        "edit_file": True,
        "delete": True,
        "execute": True,
        "task": True,
    }


def test_terminal_command_interrupts_only_the_run_action():
    policy = PermissionPolicy(execute=PermissionDecision.INTERRUPT)
    bundle = ToolBundle.from_tools(
        [SimpleNamespace(name="manage_terminal")],
        source="builtin",
        requires_approval=False,
    )
    interrupt = runtime._terminal_command_interrupts(policy, bundle)["manage_terminal"]

    assert interrupt["when"](SimpleNamespace(tool_call={"args": {"action": "run"}})) is True
    assert interrupt["when"](SimpleNamespace(tool_call={"args": {"action": "open"}})) is False
    assert "manage_terminal" in runtime._effective_tool_approval_names(
        policy, bundle, frozenset(), full_access_resume=False,
    )


def test_mcp_tools_require_approval_unless_the_run_has_full_access():
    tools = [
        SimpleNamespace(name="mcp__global__publisher__create_draft"),
        SimpleNamespace(name="mcp__project__records__delete_entry"),
    ]

    expected = {
        "mcp__global__publisher__create_draft": True,
        "mcp__project__records__delete_entry": True,
    }
    assert runtime._mcp_tool_interrupts(
        permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        tools,
    ) == expected
    assert runtime._mcp_tool_interrupts(
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        tools,
    ) == {}

    web_controlled = web_permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    web_full_access = web_permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
    assert runtime._mcp_tool_interrupts(web_controlled, tools) == expected
    assert runtime._mcp_tool_interrupts(web_full_access, tools) == {}
    assert runtime._native_interrupts(web_controlled, local_shell=False) == {"task": True}
    assert runtime._native_interrupts(web_full_access, local_shell=False) == {}
    assert web_controlled.execute is PermissionDecision.DENY
    assert web_full_access.execute is PermissionDecision.DENY


def test_available_tools_reports_effective_external_approval_state():
    publisher_tool = SimpleNamespace(name="publish_website", description="Publish a website.")
    bundle = ToolBundle.from_tools([publisher_tool], source="builtin", requires_approval=True)

    full_access_policy = permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
    full_access_approvals = runtime._effective_tool_approval_names(
        full_access_policy, bundle, frozenset(), full_access_resume=False,
    )
    full_access_list = json.loads(runtime._available_tools_tool(
        bundle, native_tool_names=frozenset(), approval_names=full_access_approvals,
    ).invoke({}))["tools"]
    assert full_access_list[0]["requires_approval"] is False

    controlled_policy = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    controlled_approvals = runtime._effective_tool_approval_names(
        controlled_policy, bundle, frozenset(), full_access_resume=False,
    )
    controlled_list = json.loads(runtime._available_tools_tool(
        bundle, native_tool_names=frozenset(), approval_names=controlled_approvals,
    ).invoke({}))["tools"]
    assert controlled_list[0]["requires_approval"] is True


def test_delegated_profile_receives_only_its_declared_local_tools():
    media_tool = SimpleNamespace(name="tool__project_media_tools__search_media")
    other_tool = SimpleNamespace(name="tool__global_other_tools__lookup")
    bundle = ToolBundle(bindings=(
        ToolBinding(media_tool, source="local_tool", capability_ref="local-tool:project/media-tools"),
        ToolBinding(other_tool, source="local_tool", capability_ref="local-tool:global/other-tools"),
    ))
    profile = {
        "resolved_builtin_refs": [],
        "tool_resources": [{"capability_ref": "local-tool:project/media-tools"}],
    }

    selected = runtime._tools_for_delegated_profile(
        profile,
        agent_tool_bundle=bundle,
        agent_mcp_tools=[],
    )

    assert [tool.name for tool in selected] == [media_tool.name]


def test_agent_script_approval_tracks_the_independent_script_policy():
    runner = SimpleNamespace(name="run_agent_script")
    controlled = ToolBundle.from_tools([runner], source="builtin", requires_approval=True)
    full_access = ToolBundle.from_tools([runner], source="builtin", requires_approval=False)

    assert runtime._external_tool_interrupts(
        permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        controlled,
    ) == {"run_agent_script": True}
    assert runtime._external_tool_interrupts(
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        full_access,
    ) == {}
    assert runtime._external_tool_interrupts(
        web_permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        controlled,
    ) == {"run_agent_script": True}
    assert runtime._external_tool_interrupts(
        web_permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        full_access,
    ) == {}


def test_local_shell_backend_policy_denies_direct_backend_calls(tmp_path: Path):
    from deepagents.backends import LocalShellBackend

    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    policy = PermissionPolicy(
        execution_backend="local_shell",
        filesystem_read=PermissionDecision.DENY,
        filesystem_write=PermissionDecision.DENY,
        execute=PermissionDecision.DENY,
    )
    backend = runtime._local_shell_backend_for_policy(LocalShellBackend, policy, root_dir=tmp_path)

    assert backend.ls("/").error == "Permission denied by project policy: filesystem read is disabled for this Run."
    assert backend.read("/secret.txt").error == "Permission denied by project policy: filesystem read is disabled for this Run."
    assert backend.glob("*.txt").error == "Permission denied by project policy: filesystem read is disabled for this Run."
    assert backend.grep("secret").error == "Permission denied by project policy: filesystem read is disabled for this Run."

    write_result = backend.write("/created.txt", "created")
    assert write_result.error == "Permission denied by project policy: filesystem write is disabled for this Run."
    assert not (tmp_path / "created.txt").exists()

    delete_target = tmp_path / "keep.txt"
    delete_target.write_text("keep", encoding="utf-8")
    delete_result = backend.delete("/keep.txt")
    assert delete_result.error == "Permission denied by project policy: filesystem write is disabled for this Run."
    assert delete_target.read_text(encoding="utf-8") == "keep"

    async_delete_result = asyncio.run(backend.adelete("/keep.txt"))
    assert async_delete_result.error == "Permission denied by project policy: filesystem write is disabled for this Run."
    assert delete_target.read_text(encoding="utf-8") == "keep"

    execute_result = backend.execute("echo executed > executed.txt")
    assert execute_result.exit_code == 1
    assert execute_result.output == "Permission denied by project policy: shell execute is disabled for this Run."
    assert not (tmp_path / "executed.txt").exists()


def test_native_delete_recursively_removes_project_subdirectories_but_not_project_root(tmp_path: Path):
    from deepagents.backends import LocalShellBackend

    project = tmp_path / "project"
    nested = project / "nested"
    nested.mkdir(parents=True)
    (nested / "remove.txt").write_text("remove", encoding="utf-8")
    backend = runtime._local_shell_backend_for_policy(
        LocalShellBackend,
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        root_dir=project,
    )

    deleted = backend.delete("/nested")
    assert deleted.error is None
    assert not nested.exists()

    root_delete = backend.delete("/")
    assert "project root cannot be deleted" in (root_delete.error or "")
    assert project.is_dir()


def test_native_delete_removes_symlink_without_deleting_target(tmp_path: Path):
    from deepagents.backends import LocalShellBackend

    project = tmp_path / "project"
    project.mkdir()
    outside_target = tmp_path / "outside.txt"
    outside_target.write_text("preserve", encoding="utf-8")
    link = project / "outside-link.txt"
    try:
        link.symlink_to(outside_target)
    except OSError as exc:
        pytest.skip(f"Symlinks are unavailable: {exc}")
    backend = runtime._local_shell_backend_for_policy(
        LocalShellBackend,
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        root_dir=project,
    )

    result = backend.delete("/outside-link.txt")

    assert result.error is None
    assert not link.is_symlink()
    assert outside_target.read_text(encoding="utf-8") == "preserve"


def test_local_shell_backend_write_creates_and_replaces_files(tmp_path: Path):
    from deepagents.backends import LocalShellBackend

    policy = permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
    backend = runtime._local_shell_backend_for_policy(LocalShellBackend, policy, root_dir=tmp_path)

    created = backend.write("/nested/new.txt", "new contents")
    assert created.error is None
    assert (tmp_path / "nested" / "new.txt").read_text(encoding="utf-8") == "new contents"

    existing = backend.write("/nested/new.txt", "新版\n")
    assert existing.error is None
    assert (tmp_path / "nested" / "new.txt").read_bytes() == "新版\n".encode("utf-8")


def test_local_shell_backend_write_denied_preserves_existing_file(tmp_path: Path):
    from deepagents.backends import LocalShellBackend

    target = tmp_path / "existing.txt"
    target.write_text("original", encoding="utf-8")
    policy = PermissionPolicy(execution_backend="local_shell", filesystem_write=PermissionDecision.DENY)
    backend = runtime._local_shell_backend_for_policy(LocalShellBackend, policy, root_dir=tmp_path)
    assert backend.write("/existing.txt", "replacement").error
    assert target.read_text(encoding="utf-8") == "original"


def test_general_purpose_override_restores_todo_middleware(monkeypatch):
    import deepagents.graph as graph_mod
    from deepagents.profiles.harness.harness_profiles import HarnessProfile

    monkeypatch.setattr(runtime, "_general_purpose_override_installed", False)
    monkeypatch.setattr(
        graph_mod,
        "_harness_profile_for_model",
        lambda _model, _spec=None: HarnessProfile(base_system_prompt="model-specific guidance"),
    )
    runtime._install_general_purpose_override()
    token = runtime._GENERAL_PURPOSE_ENABLED.set(True)
    try:
        profile = graph_mod._harness_profile_for_model(object())
        assert any(type(middleware).__name__ == "TodoListMiddleware" for middleware in profile.extra_middleware())
        assert profile.base_system_prompt.startswith("model-specific guidance")
        assert "Prioritize accuracy" in profile.base_system_prompt
    finally:
        runtime._GENERAL_PURPOSE_ENABLED.reset(token)


def test_runtime_prompts_keep_general_agent_guidance():
    policy = permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
    prompt = runtime._system_prompt_for_run(policy)
    direct_prompt = runtime._direct_agent_prompt("Follow these instructions.")

    assert "Use the native Deep Agents tools" in prompt
    assert direct_prompt.startswith("Follow these instructions.")
    for agent_prompt in (prompt, direct_prompt, runtime._PRODUCT_AGENT_BASE_PROMPT):
        assert "verified path relative to the project root" in agent_prompt
        assert "[index.html](random/index.html)" in agent_prompt
        assert "do not choose the first result" in agent_prompt


def test_local_shell_backend_converts_grep_parser_failures_to_recoverable_errors(tmp_path: Path, monkeypatch):
    from deepagents.backends import LocalShellBackend

    policy = PermissionPolicy(
        execution_backend="local_shell",
        filesystem_read=PermissionDecision.ALLOW,
        filesystem_write=PermissionDecision.DENY,
        execute=PermissionDecision.DENY,
    )
    backend = runtime._local_shell_backend_for_policy(LocalShellBackend, policy, root_dir=tmp_path)

    def broken_grep(*_args, **_kwargs):
        raise AttributeError("'NoneType' object has no attribute 'splitlines'")

    monkeypatch.setattr(LocalShellBackend, "grep", broken_grep)
    result = backend.grep('class="slide"', path="/html-slides/delegate-test/index.html")

    assert result.matches == []
    assert "NoneType" in (result.error or "")
    assert "splitlines" in (result.error or "")


def test_local_shell_backend_inherits_host_environment_and_injects_skill_roots(tmp_path: Path, monkeypatch):
    from deepagents.backends import LocalShellBackend

    monkeypatch.setenv("HYPERAGENT_TEST_HOST_CLI", "available")
    skill_sources = SimpleNamespace(
        enabled=True,
        global_root=tmp_path / "global-skills",
        project_root=tmp_path / "project-skills",
    )
    backend = runtime._local_shell_backend_for_policy(
        LocalShellBackend,
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        root_dir=tmp_path,
        skill_sources=skill_sources,
    )

    assert backend._env["HYPERAGENT_TEST_HOST_CLI"] == "available"
    assert backend._env["HYPERAGENT_SKILLS_GLOBAL_ROOT"] == str(skill_sources.global_root)
    assert backend._env["HYPERAGENT_SKILLS_PROJECT_ROOT"] == str(skill_sources.project_root)
    var_ref = "%HYPERAGENT_TEST_HOST_CLI%" if os.name == "nt" else "$HYPERAGENT_TEST_HOST_CLI"
    command_result = backend.execute(f"echo {var_ref}")
    assert command_result.exit_code == 0
    assert "available" in command_result.output


@pytest.mark.parametrize("async_search", [False, True])
@pytest.mark.parametrize("route", ["skills", "history"])
def test_routed_grep_null_stdout_is_a_recoverable_error(tmp_path: Path, monkeypatch, caplog, async_search, route):
    from deepagents.backends import CompositeBackend, FilesystemBackend, LocalShellBackend

    project = tmp_path / "project"
    project.mkdir()
    (project / "test.txt").write_text("A\n", encoding="utf-8")
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "test.txt").write_text("A\n", encoding="utf-8")
    default = runtime._local_shell_backend_for_policy(
        LocalShellBackend, permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS), root_dir=project,
    )
    backend = runtime._conversation_history_backend(
        FilesystemBackend,
        CompositeBackend(default=default, routes={"/skills/global/": runtime._read_only_skill_backend(FilesystemBackend, root_dir=skills)}),
        runtime_dir=tmp_path / "runtime",
    )
    history = tmp_path / "runtime" / "conversation_history"
    history.mkdir(exist_ok=True, parents=True)
    (history / "archive.txt").write_text("A\n", encoding="utf-8")
    failed_root = skills if route == "skills" else history
    original_ripgrep_search = FilesystemBackend._ripgrep_search

    def null_output(backend, pattern, base_full, include_glob, max_count=None, **kwargs):
        if base_full == failed_root:
            raise AttributeError("'NoneType' object has no attribute 'splitlines'")
        return original_ripgrep_search(backend, pattern, base_full, include_glob, max_count, **kwargs)

    monkeypatch.setattr(FilesystemBackend, "_ripgrep_search", null_output)
    result = asyncio.run(backend.agrep("A", glob="*.txt")) if async_search else backend.grep("A", glob="*.txt")
    assert result.error and "splitlines" in result.error
    assert result.matches == []
    assert any(record.exc_info for record in caplog.records)

    monkeypatch.setattr(FilesystemBackend, "_ripgrep_search", original_ripgrep_search)
    recovered = asyncio.run(backend.agrep("A", glob="*.txt")) if async_search else backend.grep("A", glob="*.txt")
    assert recovered.error is None
    assert any(match["path"] == "/test.txt" for match in recovered.matches)
    assert all(not match["path"].startswith("/conversation_history/") for match in recovered.matches)


@pytest.mark.parametrize("signal", [asyncio.CancelledError, pytest.param(None, id="approval-interrupt")])
def test_routed_grep_preserves_control_flow(tmp_path: Path, monkeypatch, signal):
    from deepagents.backends import FilesystemBackend
    from langgraph.errors import GraphInterrupt

    backend = runtime._conversation_history_backend(
        FilesystemBackend, FilesystemBackend(root_dir=tmp_path, virtual_mode=True), runtime_dir=tmp_path / "runtime",
    )
    exception_type = signal or GraphInterrupt

    def interrupted(*args, **kwargs):
        raise exception_type()

    monkeypatch.setattr(FilesystemBackend, "grep", interrupted)
    with pytest.raises(exception_type):
        backend.grep("A")
    with pytest.raises(exception_type):
        asyncio.run(backend.agrep("A"))


def test_conversation_history_backend_routes_and_bounds_archives(tmp_path: Path, monkeypatch):
    from deepagents.backends import FilesystemBackend

    default_root = tmp_path / "project"
    runtime_root = tmp_path / "runtime"
    default_root.mkdir()
    backend = runtime._conversation_history_backend(
        FilesystemBackend,
        FilesystemBackend(root_dir=default_root, virtual_mode=True),
        runtime_dir=runtime_root,
    )
    monkeypatch.setattr(runtime, "_CONVERSATION_HISTORY_MAX_BYTES", 180)

    first = "## Summarized at one\n\n" + ("old " * 50)
    second = "## Summarized at two\n\n" + ("new " * 20)
    assert backend.write("/conversation_history/thread-1.md", first).error is None
    existing = backend.download_files(["/conversation_history/thread-1.md"])[0].content.decode("utf-8")
    assert backend.edit("/conversation_history/thread-1.md", existing, existing + second).error is None

    archive = runtime_root / "conversation_history" / "thread-1.md"
    assert archive.is_file()
    assert archive.stat().st_size <= 180
    assert "new" in archive.read_text(encoding="utf-8")
    assert not (default_root / "conversation_history" / "thread-1.md").exists()

    root_entries = backend.ls("/").entries or []
    assert all(entry["path"] != "/conversation_history/" for entry in root_entries)
    history_entries = backend.ls("/conversation_history").entries or []
    assert [entry["path"] for entry in history_entries] == ["/conversation_history/thread-1.md"]
    assert all(not entry["path"].startswith("/conversation_history/") for entry in (backend.glob("**/*.md").matches or []))
    assert all(not match["path"].startswith("/conversation_history/") for match in (backend.grep("new", path="/").matches or []))

    async def assert_hidden_from_async_discovery() -> None:
        root = await backend.als("/")
        assert all(entry["path"] != "/conversation_history/" for entry in (root.entries or []))
        assert all(not entry["path"].startswith("/conversation_history/") for entry in ((await backend.aglob("**/*.md")).matches or []))
        assert all(not match["path"].startswith("/conversation_history/") for match in ((await backend.agrep("new", path="/")).matches or []))

    asyncio.run(assert_hidden_from_async_discovery())


def test_local_shell_backend_decodes_utf8_command_output(tmp_path: Path, monkeypatch):
    from deepagents.backends import LocalShellBackend

    captured: dict[str, Any] = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        kwargs["stdout"].write('{"label":"雷斯林日记"}'.encode("utf-8"))
        return SimpleNamespace(returncode=0, wait=lambda timeout: 0)

    monkeypatch.setattr(runtime.subprocess, "Popen", fake_popen)
    backend = runtime._local_shell_backend_for_policy(
        LocalShellBackend,
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        root_dir=tmp_path,
    )

    result = backend.execute("wop account:list")

    assert result.exit_code == 0
    assert result.output == '{"label":"雷斯林日记"}'
    assert captured["command"] == "wop account:list"
    assert captured["kwargs"]["shell"] is True


def test_skill_resource_backend_is_read_only(tmp_path: Path):
    from deepagents.backends import FilesystemBackend

    existing = tmp_path / "SKILL.md"
    existing.write_text("# Example Skill", encoding="utf-8")
    backend = runtime._read_only_skill_backend(FilesystemBackend, root_dir=tmp_path)

    read_result = backend.read("/SKILL.md")
    assert read_result.error is None
    assert read_result.file_data is not None
    assert read_result.file_data["content"] == "# Example Skill"

    write_result = backend.write("/generated.txt", "generated")
    assert write_result.error == (
        "Skill resources are read-only. "
        "Write generated files to the project workspace instead."
    )
    assert not (tmp_path / "generated.txt").exists()

    edit_result = backend.edit("/SKILL.md", "Example", "Changed")
    assert edit_result.error == write_result.error
    assert existing.read_text(encoding="utf-8") == "# Example Skill"


@pytest.mark.parametrize(
    ("policy", "expected_backend", "expected_permissions", "expected_interrupts"),
    [
        (
            permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
            "local_shell",
            None,
            {
                "ls": True,
                "read_file": True,
                "glob": True,
                "grep": True,
                "write_file": True,
                "edit_file": True,
                "delete": True,
                "execute": True,
                "task": True,
            },
        ),
        (
            permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
            "local_shell",
            None,
            {},
        ),
    ],
)
@pytest.mark.parametrize("web_mode", [False, True])
def test_adapter_uses_native_backends_and_interrupt_configuration(
    tmp_path: Path,
    monkeypatch,
    policy: PermissionPolicy,
    expected_backend: str,
    expected_permissions,
    expected_interrupts,
    web_mode: bool,
):
    captured: dict[str, Any] = {}

    class FakeStateBackend:
        pass

    class FakeFilesystemBackend:
        def __init__(self, **kwargs):
            captured["backend"] = ("filesystem", kwargs)

    class FakeLocalShellBackend:
        def __init__(self, **kwargs):
            captured["backend"] = ("local_shell", kwargs)

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs):
            self.profile = None

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    if web_mode:
        monkeypatch.setenv("HYPERAGENT_MODE", "web")
        selected_preset = (
            ProjectPermissionPreset.FULL_ACCESS
            if policy.execute is PermissionDecision.ALLOW
            else ProjectPermissionPreset.CONTROLLED
        )
        policy = web_permission_policy_for_preset(selected_preset)
        if selected_preset is ProjectPermissionPreset.CONTROLLED:
            expected_interrupts = {
                name: enabled
                for name, enabled in expected_interrupts.items()
                if name != "execute"
            }
            expected_interrupts["run_agent_script"] = True
    else:
        monkeypatch.setenv("HYPERAGENT_MODE", "desktop")

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="inspect files",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=policy,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeFilesystemBackend,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[-1].kind == "completed"
    expected_options = {"root_dir": tmp_path, "virtual_mode": True}
    if expected_backend == "local_shell":
        expected_options["inherit_env"] = True
    assert captured["backend"] == (expected_backend, expected_options)
    captured_permissions = captured["agent"]["permissions"]
    assert (None if captured_permissions is None else [
        (rule.operations, rule.paths, rule.mode)
        for rule in captured_permissions
    ]) == expected_permissions
    assert captured["agent"]["interrupt_on"] == (expected_interrupts or None)
    tool_names = {tool.name for tool in captured["agent"]["tools"]}
    assert ("run_agent_script" in tool_names) is web_mode
    assert captured["agent"]["subagents"] is None
    environment_prompt = captured["agent"]["system_prompt"]
    assert environment_prompt.count("Actual execution environment") == (0 if web_mode else 1)
    assert (str(tmp_path.resolve()) in environment_prompt) == (not web_mode)
    assert env_name("AGENT_ROOT") not in environment_prompt


def test_enabled_general_purpose_subagent_is_injected_for_project_chat(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}

    class FakeStateBackend:
        pass

    class FakeFilesystemBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeLocalShellBackend:
        def __init__(self, **kwargs):
            captured["backend"] = kwargs

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        captured["agent"] = kwargs
        captured["gp_enabled"] = runtime._GENERAL_PURPOSE_ENABLED.get()
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-gp",
        thread_id="thread-gp",
        project_path=tmp_path,
        prompt="inspect files",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        enable_general_purpose_subagent=True,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeFilesystemBackend,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[-1].kind == "completed"
    assert captured["gp_enabled"] is True
    assert captured["agent"]["subagents"][0]["name"] == "general-purpose"


@pytest.mark.parametrize("host", ["nt", "posix"])
def test_execution_environment_describes_only_executor_platform(tmp_path: Path, monkeypatch, host):
    monkeypatch.setattr(runtime, "os", SimpleNamespace(name=host, environ={"ComSpec": "C:\\Windows\\System32\\cmd.exe"}))
    prompt = runtime._execution_environment_prompt(tmp_path, execute_available=True)
    assert "not an isolated sandbox" in prompt
    assert "shell-relative `dir/file`, not `/dir/file`" in prompt
    assert str(tmp_path.resolve()) in prompt
    assert len(prompt) < 1200
    if host == "nt":
        assert "shell: C:\\Windows\\System32\\cmd.exe" in prompt
        assert "Use cmd syntax" in prompt
        assert "/bin/sh" not in prompt
    else:
        assert "shell: /bin/sh" in prompt
        assert "%VAR%" not in prompt
        assert "cmd.exe" not in prompt


def test_execution_environment_omitted_without_execute(tmp_path: Path):
    assert runtime._execution_environment_prompt(
        tmp_path, execute_available=False, agent_script_root=tmp_path / "agent",
    ) == ""


def test_execution_environment_includes_only_declared_agent_root(tmp_path: Path):
    root = tmp_path / "Agent Package"
    prompt = runtime._execution_environment_prompt(tmp_path, execute_available=True, agent_script_root=root)
    assert f"{env_name('AGENT_ROOT')}={root.resolve()}" in prompt
    assert "outside the virtual project root" in prompt
    assert "Do not search the project or entire host" in prompt
    assert len(prompt) < 1700


def test_missing_policy_uses_base_chat_without_native_tools(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}

    class FakeStateBackend:
        def __init__(self):
            captured["backend"] = "state"

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs):
            self.profile = None

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="just chat",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=None,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[-1].kind == "completed"
    assert captured["backend"] == "state"
    assert captured["agent"]["tools"] == []
    assert captured["agent"]["permissions"] is None
    assert captured["agent"]["interrupt_on"] is None
    assert captured["agent"]["subagents"] is None
    assert captured["agent"]["system_prompt"] == runtime.BASE_CHAT_SYSTEM_PROMPT


def test_mcp_capability_refs_are_resolved_into_agent_tools_and_closed(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}
    lifecycle: list[str] = []
    mcp_tool = SimpleNamespace(name="mcp__global__docs__search")

    class FakeMcpRunToolSet:
        def __init__(self, manager, refs, project_path):
            captured["mcp_init"] = (manager, refs, project_path)
            self.server_transports = {"mcp:global:docs": "stdio"}

        def start(self):
            lifecycle.append("start")
            return [mcp_tool]

        def close(self):
            lifecycle.append("close")

    class FakeStateBackend:
        pass

    class FakeFilesystemBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeLocalShellBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-mcp",
        thread_id="thread-mcp",
        project_path=tmp_path,
        prompt="use MCP",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        mcp_capability_refs=("mcp:global:docs",),
        mcp_manager=object(),
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "McpRunToolSet", FakeMcpRunToolSet)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeFilesystemBackend,
                FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[-1].kind == "completed"
    assert captured["mcp_init"][1] == ("mcp:global:docs",)
    assert [tool.name for tool in captured["agent"]["tools"]] == [mcp_tool.name, "list_available_tools"]
    assert lifecycle == ["start", "close"]
    assert next(event.payload for event in events if event.kind == "runtime" and event.payload.get("phase") == "mcp_loaded") == {
        "phase": "mcp_loaded",
        "tool_count": 1,
        "servers": [{
            "ref": "mcp:global:docs",
            "scope": "global",
            "server_id": "docs",
            "tool_count": 1,
            "tool_names": ["mcp__global__docs__search"],
            "transport": "stdio",
        }],
    }


def test_builtin_tool_bundle_is_injected_and_closed(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}
    lifecycle: list[str] = []
    builtin_tool = SimpleNamespace(name="web.search")

    class FakeStateBackend:
        pass

    class FakeFilesystemBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeLocalShellBackend:
        def __init__(self, **_kwargs):
            pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-builtin",
        thread_id="thread-builtin",
        project_path=tmp_path,
        prompt="search the web",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        builtin_tool_bundle=ToolBundle.from_tools(
            [builtin_tool],
            source="builtin",
            requires_approval=False,
            close_callback=lambda: lifecycle.append("close"),
        ),
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    stale_temp = tmp_path / "media" / ".hyperagent-vision-stale"
    stale_temp.mkdir(parents=True)
    (stale_temp / "image.png").write_bytes(b"stale")
    old_timestamp = datetime.now(timezone.utc).timestamp() - runtime._TEMP_ATTACHMENT_MAX_AGE_SECONDS - 1
    os.utime(stale_temp, (old_timestamp, old_timestamp))
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeFilesystemBackend,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[-1].kind == "completed"
    assert [tool.name for tool in captured["agent"]["tools"]] == [builtin_tool.name, "list_available_tools"]
    assert lifecycle == ["close"]
    assert not stale_temp.exists()


def test_nonvisual_attachment_keeps_raw_mcp_tools_visible_and_resolves_the_model_reference(tmp_path: Path, monkeypatch):
    from app.attachments.models import StoredAttachment
    from app.attachments.vision import attachment_marker

    captured: dict[str, Any] = {}
    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000015",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )

    class VisionInputs(BaseModel):
        image_base64: str

    class PublisherInputs(BaseModel):
        title: str

    class VisionTool:
        name = "mcp__global__vision__analyze_image"
        description = "Analyze an image and return a description."
        args_schema = VisionInputs

        def __init__(self):
            self.calls: list[dict[str, str]] = []

        def invoke(self, arguments):
            self.calls.append(arguments)
            return "A diagram with three connected stages."

    vision_tool = VisionTool()
    publisher_tool = SimpleNamespace(
        name="mcp__global__publisher__create_draft",
        description="Create a draft.",
        args_schema=PublisherInputs,
        invoke=lambda arguments: arguments,
    )

    class FakeMcpRunToolSet:
        def __init__(self, *_args: Any):
            self.server_transports = {
                "mcp:global:vision": "stdio",
                "mcp:global:publisher": "stdio",
            }

        def start(self):
            return [vision_tool, publisher_tool]

        def close(self):
            return None

    class FakeStateBackend:
        pass

    class FakeLocalShellBackend:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeAgent:
        def stream(self, *_args: Any, **_kwargs: Any):
            return iter(())

        def get_state(self, _config):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs: Any):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-vision-delegation",
        thread_id="thread-vision-delegation",
        project_path=tmp_path,
        prompt=attachment_marker(attachment.id),
        profile=ModelProfile(
            id="profile-1",
            name="Text model",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        mcp_capability_refs=("mcp:global:vision", "mcp:global:publisher"),
        mcp_manager=object(),
        attachments=(attachment,),
        attachment_reader=lambda _key: b"png!",
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "McpRunToolSet", FakeMcpRunToolSet)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert not [event for event in events if event.kind.startswith("tool.")]
    agent_tools = captured["agent"]["tools"]
    assert [tool.name for tool in agent_tools] == [vision_tool.name, publisher_tool.name, "list_available_tools"]
    assert agent_tools[0].args_schema is VisionInputs

    class FakeAttachmentRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, *, messages):
            return FakeAttachmentRequest(messages)

    hydrated = captured["agent"]["middleware"][0].wrap_model_call(
        FakeAttachmentRequest([HumanMessage(content=attachment_marker(attachment.id))]),
        lambda model_request: model_request,
    )
    assert "attachment://current_image_1" in hydrated.messages[0].content
    assert "analyze_attached_images" not in hydrated.messages[0].content
    assert "The user attached an image without a written request." in hydrated.messages[0].content
    assert "Image attachment unavailable" not in hydrated.messages[0].content

    assert agent_tools[0].invoke({"image_base64": "attachment://current_image_1"}) == "A diagram with three connected stages."
    assert vision_tool.calls == [{"image_base64": "cG5nIQ=="}]

    class FakeModelRequest:
        def __init__(self, tools):
            self.tools = tools

        def override(self, *, tools):
            return FakeModelRequest(tools)

    tool_policy = captured["agent"]["middleware"][-1]
    allowed = tool_policy.wrap_model_call(
        FakeModelRequest([SimpleNamespace(name="glob"), *agent_tools]),
        lambda model_request: model_request,
    )
    assert [tool.name for tool in allowed.tools] == ["glob", vision_tool.name, publisher_tool.name, "list_available_tools"]


def test_deep_agents_adapter_records_visual_input_rejection_from_the_production_attachment_middleware(tmp_path: Path, monkeypatch):
    from app.attachments.models import StoredAttachment
    from app.attachments.vision import attachment_marker

    captured: dict[str, Any] = {}
    attachment = StoredAttachment(
        id="00000000-0000-0000-0000-000000000019",
        conversation_id="conversation-1",
        message_id="message-1",
        original_name="diagram.png",
        media_type="image/png",
        byte_size=4,
        width=2,
        height=2,
        sha256="hash",
        storage_key="diagram.png",
        created_at=datetime.now(timezone.utc),
    )

    class FakeStateBackend:
        pass

    class FakeLocalShellBackend:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeModelRequest:
        def __init__(self, messages: list[Any]):
            self.messages = messages

        def override(self, *, messages: list[Any]):
            return FakeModelRequest(messages)

    class FakeAgent:
        def stream(self, *_args: Any, **_kwargs: Any):
            attempts: list[Any] = []

            def handler(model_request: FakeModelRequest):
                attempts.append(model_request.messages[0].content)
                if len(attempts) == 1:
                    raise RuntimeError("unknown variant `image_url`")
                return AIMessage(content="Recovered")

            result = captured["agent"]["middleware"][0].wrap_model_call(
                FakeModelRequest([HumanMessage(content=attachment_marker(attachment.id))]),
                handler,
            )
            assert result.content == "Recovered"
            assert isinstance(attempts[0], list)
            assert isinstance(attempts[1], str)
            return iter(())

        def get_state(self, _config: Any):
            return SimpleNamespace(interrupts=[])

    def fake_create_deep_agent(**kwargs: Any):
        captured["agent"] = kwargs
        return FakeAgent()

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-visual-rejection",
        thread_id="thread-visual-rejection",
        project_path=tmp_path,
        prompt=attachment_marker(attachment.id),
        profile=ModelProfile(
            id="profile-1",
            name="Visual model",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        capability=ModelCapability(
            profile_id="profile-1",
            model_id="test-model",
            vision_input=True,
            source="manual",
            vision_source="manual",
            discovered_at=now,
            updated_at=now,
        ),
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        attachments=(attachment,),
        attachment_reader=lambda _key: b"png!",
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            FakeLocalShellBackend,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    rejections = [event for event in events if event.kind == "vision_input_rejected"]
    assert len(rejections) == 1
    assert rejections[0].payload == {
        "code": "vision_input_rejected",
        "message": "The selected model endpoint rejected image input, so HyperAgent continued once with text-only image details.",
    }


def test_deep_agents_adapter_streams_only_visible_assistant_text(tmp_path: Path, monkeypatch):
    class FakeStateBackend:
        pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs):
            self.profile = None

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            yield ToolMessage(content='{"path":"","entries":[],"truncated":false}', tool_call_id="call-1"), {}
            yield AIMessageChunk(content="<think>private reasoning</think>"), {}
            yield AIMessage(content="Visible reply"), {}

    def fake_create_deep_agent(**_kwargs):
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="inspect files",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=None,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert [event.kind for event in events] == ["runtime", "assistant_reasoning", "assistant_delta", "completed"]
    assert events[1].payload["text"] == "private reasoning"
    assert events[2].payload["text"] == "Visible reply"


def test_adapter_publishes_reasoning_before_a_batched_visible_delta(tmp_path: Path, monkeypatch):
    """Reasoning that arrived first must not be published after the text it preceded.

    A short thought stays batched while a long answer crosses the batch threshold, so the
    flush order at the threshold is what keeps the process view in stream order.
    """

    class FakeStateBackend:
        pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs):
            self.profile = None

    long_reply = "Answer " * 60

    class FakeAgent:
        def stream(self, *_args, **_kwargs):
            yield AIMessageChunk(content="<think>short thought</think>"), {}
            yield AIMessage(content=long_reply), {}

    def fake_create_deep_agent(**_kwargs):
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args, **_kwargs):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args, **_kwargs):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="inspect files",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=None,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))
    kinds = [event.kind for event in events]

    assert "assistant_reasoning" in kinds and "assistant_delta" in kinds
    assert kinds.index("assistant_reasoning") < kinds.index("assistant_delta")
    assert events[kinds.index("assistant_reasoning")].payload["text"] == "short thought"


def test_tool_run_event_callback_buffers_starts_and_keeps_secrets_out_of_payloads():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=False)
    tool_run_id = uuid4()

    callback.on_tool_start(
        {"name": "read_file"},
        '{"file_path":"/README.md","api_key":"secret"}',
        run_id=tool_run_id,
        inputs={"file_path": "/README.md", "api_key": "secret"},
    )
    assert events == []

    callback.on_tool_end({"content": "# README\nbody line"}, run_id=tool_run_id)

    assert [event.kind for event in events] == ["tool.started", "tool.completed"]
    assert events[0].payload == {
        "version": "run_event.v1",
        "run_id": None,
        "tool_call_id": str(tool_run_id),
        "tool": {"name": "read_file", "source": "deepagents.native"},
        "call": {"id": str(tool_run_id), "index": 1},
        "input": {"summary": "path=/README.md"},
        # File-class tools carry their own file content so Chat can draw a card.
        "detail": {"kind": "read", "path": "/README.md"},
    }
    assert events[1].payload["tool"] == {"name": "read_file", "source": "deepagents.native"}
    assert events[1].payload["run_id"] is None
    assert events[1].payload["tool_call_id"] == str(tool_run_id)
    assert events[1].payload["input"] == {"summary": "path=/README.md"}
    assert events[1].payload["output"] == {"summary": "object keys: content"}
    assert events[1].payload["detail"] == {
        "kind": "read",
        "path": "/README.md",
        "preview": ["# README", "body line"],
        "lines": 2,
        "truncated": False,
    }
    # Arguments are still summarized only: a credential in the args never lands in the payload.
    assert "secret" not in str(events[0].payload)
    assert "secret" not in str(events[1].payload)


def test_tool_run_event_callback_persists_expandable_search_and_shell_results():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=True)
    search_run_id = uuid4()
    callback.on_tool_start(
        {"name": "glob"},
        '{"pattern":"**/*.ts","limit":5}',
        run_id=search_run_id,
        inputs={"pattern": "**/*.ts", "limit": 5},
    )
    callback.on_tool_end("src/App.ts\nsrc/RunTimeline.ts", run_id=search_run_id)

    shell_run_id = uuid4()
    callback.on_tool_start(
        {"name": "execute"},
        "{}",
        run_id=shell_run_id,
        inputs={"command": "npm test"},
    )
    callback.on_tool_end("2 passed\nAPI_TOKEN=super-secret\nexit code: 0", run_id=shell_run_id)

    search_event, shell_event = [event for event in events if event.kind == "tool.completed"]
    assert search_event.payload["detail"] == {
        "kind": "search",
        "pattern": "**/*.ts",
        "matches": 2,
        "preview": ["src/App.ts", "src/RunTimeline.ts"],
        "truncated": False,
        "output_hidden": False,
        "input": [
            {"label": "pattern", "value": "**/*.ts"},
            {"label": "limit", "value": "5"},
        ],
    }
    assert shell_event.payload["detail"]["preview"] == ["2 passed", "API_TOKEN=[REDACTED]", "exit code: 0"]
    assert shell_event.payload["detail"]["output_lines"] == 3
    assert shell_event.payload["detail"]["exit_code"] == 0
    assert shell_event.payload["detail"]["output_hidden"] is False
    assert "super-secret" not in str(shell_event.payload)


def test_tool_run_event_callback_emits_failed_events():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=True)
    parent_trace_run_id = uuid4()
    tool_run_id = uuid4()

    callback.on_tool_start(
        {"id": ["langchain", "tools", "execute"]},
        "rm -rf /",
        run_id=tool_run_id,
        parent_run_id=parent_trace_run_id,
    )
    callback.on_tool_error(RuntimeError("permission denied"), run_id=tool_run_id, parent_run_id=parent_trace_run_id)

    assert [event.kind for event in events] == ["tool.started", "tool.failed"]
    assert events[0].payload["tool"]["name"] == "execute"
    assert events[0].payload["tool_call_id"] == str(tool_run_id)
    assert "parent_tool_call_id" not in events[0].payload
    assert events[0].payload["input"] == {"summary": "command=rm -rf /"}
    assert events[1].payload["tool_call_id"] == str(tool_run_id)
    assert "parent_tool_call_id" not in events[1].payload
    assert events[1].payload["input"] == {"summary": "command=rm -rf /"}
    assert events[1].payload["error"] == {"code": "RuntimeError", "message": "permission denied"}


def test_tool_run_event_callback_does_not_report_approval_interrupt_as_failure():
    from langgraph.errors import GraphInterrupt
    from langgraph.types import Interrupt

    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=False)
    tool_run_id = uuid4()
    callback.on_tool_start({"name": "task"}, "{}", run_id=tool_run_id)
    callback.on_tool_error(GraphInterrupt([Interrupt(value={"action_requests": []})]), run_id=tool_run_id)

    assert events == []


def test_tool_run_event_callback_marks_recoverable_tool_results_as_failed_events():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=True)
    tool_run_id = uuid4()
    callback.on_tool_start({"name": "web.open"}, '{"url":"https://example.test"}', run_id=tool_run_id)
    callback.on_tool_end(
        {"ok": False, "error": {"code": "read_timeout", "message": "The page did not respond within the time limit."}},
        run_id=tool_run_id,
    )

    assert [event.kind for event in events] == ["tool.started", "tool.failed"]
    assert events[1].payload["error"] == {
        "code": "read_timeout",
        "message": "The page did not respond within the time limit.",
    }


def test_tool_run_event_callback_keeps_parent_tool_call_id_for_nested_completion():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=True)
    parent_tool_run_id = uuid4()
    child_tool_run_id = uuid4()
    callback.on_tool_start({"name": "analyze_attached_images"}, "{}", run_id=parent_tool_run_id)
    callback.on_tool_start(
        {"name": "mcp__global__vision__vision_analyze"},
        "{}",
        run_id=child_tool_run_id,
        parent_run_id=parent_tool_run_id,
    )
    callback.on_tool_end({"text": "done"}, run_id=child_tool_run_id, parent_run_id=parent_tool_run_id)
    callback.on_tool_end({"text": "done"}, run_id=parent_tool_run_id)

    assert [event.kind for event in events] == ["tool.started", "tool.started", "tool.completed", "tool.completed"]
    assert "parent_tool_call_id" not in events[0].payload
    assert events[1].payload["parent_tool_call_id"] == str(parent_tool_run_id)
    assert events[2].payload["parent_tool_call_id"] == str(parent_tool_run_id)
    assert "parent_tool_call_id" not in events[3].payload


def test_tool_run_event_callback_redacts_credentials_from_command_summaries():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=True)
    tool_run_id = uuid4()
    callback.on_tool_start(
        {"name": "execute"},
        "",
        run_id=tool_run_id,
        inputs={"command": 'API_KEY=top-secret curl -H "Authorization: Bearer another-secret" --token third-secret https://example.test'},
    )

    summary = events[0].payload["input"]["summary"]
    assert summary.startswith("command=API_KEY=[REDACTED]")
    assert "top-secret" not in summary
    assert "another-secret" not in summary
    assert "third-secret" not in summary


def test_tool_run_event_callback_marks_mcp_tools_as_mcp_source():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(publish, publish_starts_immediately=True)
    tool_run_id = uuid4()
    tool_name = "mcp__global__publisher__list_accounts"
    callback.on_tool_start({"name": tool_name}, "{}", run_id=tool_run_id)
    callback.on_tool_end({"accounts": []}, run_id=tool_run_id)

    assert events[0].payload["tool"] == {"name": tool_name, "source": "mcp"}
    assert events[1].payload["tool"] == {"name": tool_name, "source": "mcp"}


def test_tool_run_event_callback_uses_registered_builtin_source():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(
        publish,
        publish_starts_immediately=True,
        tool_sources={"web.open": "builtin"},
    )
    tool_run_id = uuid4()
    callback.on_tool_start({"name": "web.open"}, '{"url":"https://example.test"}', run_id=tool_run_id)
    callback.on_tool_end({"text": "result"}, run_id=tool_run_id)

    assert events[0].payload["tool"] == {"name": "web.open", "source": "builtin"}
    assert events[1].payload["tool"] == {"name": "web.open", "source": "builtin"}


def test_tool_run_event_callback_publishes_terminal_ui_action_without_raw_arguments():
    events: list[Any] = []

    def publish(kind: str, payload: Any = None) -> None:
        assert kind == "runtime_event"
        events.append(payload)

    callback = runtime.ToolRunEventCallback(
        publish,
        publish_starts_immediately=True,
        tool_sources={"manage_terminal": "builtin"},
    )
    tool_run_id = uuid4()
    callback.on_tool_start(
        {"name": "manage_terminal"},
        "",
        run_id=tool_run_id,
        inputs={"action": "run", "terminal_index": 2, "command": "Get-ChildItem"},
    )
    callback.on_tool_end("Terminal run request sent.", run_id=tool_run_id)

    assert events[1].payload["ui_action"] == {
        "target": "terminal",
        "action": "run",
        "terminal_index": 2,
        "command": "Get-ChildItem",
    }
    assert "inputs" not in events[1].payload


def test_deep_agents_adapter_wires_tool_callbacks_into_agent_stream(tmp_path: Path, monkeypatch):
    class FakeStateBackend:
        pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs: Any):
            self.profile = None

    class FakeAgent:
        def stream(self, _inputs, *, config, stream_mode):
            assert stream_mode == "messages"
            assert config["configurable"]["thread_id"] == "thread-1"
            callback = config["callbacks"][0]
            tool_run_id = uuid4()
            callback.on_tool_start(
                {"name": "read_file"},
                '{"file_path":"/README.md"}',
                run_id=tool_run_id,
                inputs={"file_path": "/README.md"},
            )
            callback.on_tool_end({"path": "/README.md", "truncated": False}, run_id=tool_run_id)
            yield AIMessage(content="Done"), {}

    def fake_create_deep_agent(**_kwargs: Any):
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="inspect files",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        permission_policy=None,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose", "description": "", "system_prompt": ""},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert [event.kind for event in events] == ["runtime", "tool.started", "tool.completed", "assistant_delta", "completed"]
    assert events[1].payload["run_id"] == "run-1"
    assert events[2].payload["run_id"] == "run-1"
    assert events[1].payload["tool"] == {"name": "read_file", "source": "deepagents.native"}
    assert events[1].payload["input"] == {"summary": "path=/README.md"}
    assert events[2].payload["input"] == {"summary": "path=/README.md"}
    assert events[2].payload["output"] == {"summary": "object keys: path, truncated"}
    assert events[3].payload["text"] == "Done"


def test_deep_agents_controlled_local_shell_read_resumes_the_real_tool_call(tmp_path: Path, monkeypatch):
    import langchain_openai

    (tmp_path / "README.md").write_text("native interrupt test", encoding="utf-8")
    responses = iter([
        AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"file_path":"/README.md"}'},
                }],
            },
        ),
        AIMessage(content="The file was read after approval."),
    ])

    def build_model(**_kwargs: Any) -> _ToolBindingFakeModel:
        return _ToolBindingFakeModel(messages=responses)

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    policy = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    first = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="Read the README",
        profile=profile,
        permission_policy=policy,
    )))

    assert [event.kind for event in first] == ["runtime", "tool_interrupt"]
    interrupt = first[-1].payload["interrupt"]
    assert interrupt["action_requests"][0]["name"] == "read_file"

    resumed = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="",
        profile=profile,
        permission_policy=policy,
        resume={"decisions": [{"type": "approve"}]},
    )))

    assert resumed[-1].kind == "completed"
    assert "The file was read after approval." in "".join(event.payload.get("text", "") for event in resumed)


def test_deep_agents_run_full_access_after_approval_does_not_interrupt_next_tool(tmp_path: Path, monkeypatch):
    import langchain_openai

    (tmp_path / "README.md").write_text("native interrupt test", encoding="utf-8")
    responses = iter([
        AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"file_path":"/README.md"}'},
                }],
            },
        ),
        AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [{
                    "id": "call-2",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"file_path":"/README.md"}'},
                }],
            },
        ),
        AIMessage(content="The remaining Run continued with full access."),
    ])

    def build_model(**_kwargs: Any) -> _ToolBindingFakeModel:
        return _ToolBindingFakeModel(messages=responses)

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    controlled_policy = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    full_access_policy = permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    first = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="Read the README twice",
        profile=profile,
        permission_policy=controlled_policy,
    )))

    assert [event.kind for event in first] == ["runtime", "tool_interrupt"]

    resumed = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="",
        profile=profile,
        permission_policy=full_access_policy,
        resume={"decisions": [{"type": "approve"}]},
    )))

    assert not any(event.kind == "tool_interrupt" for event in resumed)
    assert sum(event.kind == "tool.completed" for event in resumed) == 2, [
        (event.kind, event.payload) for event in resumed
    ]
    assert resumed[-1].kind == "completed"
    assert "The remaining Run continued with full access." in "".join(
        event.payload.get("text", "") for event in resumed
    )


def test_deep_agents_local_shell_interrupt_executes_only_after_approval(tmp_path: Path, monkeypatch):
    import langchain_openai

    marker = tmp_path / "native-shell-approved.txt"
    responses = iter([
        AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "execute",
                        "arguments": '{"command":"echo native-shell-approved > native-shell-approved.txt"}',
                    },
                }],
            },
        ),
        AIMessage(content="The local shell command ran after approval."),
    ])

    def build_model(**_kwargs: Any) -> _ToolBindingFakeModel:
        return _ToolBindingFakeModel(messages=responses)

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    policy = PermissionPolicy(
        execution_backend="local_shell",
        filesystem_read=PermissionDecision.DENY,
        filesystem_write=PermissionDecision.DENY,
        execute=PermissionDecision.INTERRUPT,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    first = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="Create the approval marker",
        profile=profile,
        permission_policy=policy,
    )))

    assert [event.kind for event in first] == ["runtime", "tool_interrupt"]
    assert first[-1].payload["interrupt"]["action_requests"][0]["name"] == "execute"
    assert not marker.exists()

    resumed = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="",
        profile=profile,
        permission_policy=policy,
        resume={"decisions": [{"type": "approve"}]},
    )))

    assert resumed[-1].kind == "completed"
    assert marker.read_text(encoding="utf-8").strip() == "native-shell-approved"
    assert "The local shell command ran after approval." in "".join(event.payload.get("text", "") for event in resumed)


def _mcp_failure_run(
    tmp_path: Path,
    monkeypatch,
    *,
    tool: Any,
    responses: Any,
    run_id: str,
    prompt: str,
    attachments: tuple[Any, ...] = (),
    attachment_reader: Any = None,
) -> list[Any]:
    """Run one real Deep Agents turn against a scripted model and one fake MCP tool."""

    class FakeMcpRunToolSet:
        def __init__(self, *_args: Any):
            self.server_transports = {"mcp:global:vision": "stdio"}

        def start(self):
            return [tool]

        def close(self):
            return None

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "McpRunToolSet", FakeMcpRunToolSet)
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", lambda **_kwargs: _ToolBindingFakeModel(messages=responses))
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    return asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id=run_id,
        thread_id=f"thread-{run_id}",
        project_path=tmp_path,
        prompt=prompt,
        profile=profile,
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        mcp_capability_refs=("mcp:global:vision",),
        mcp_manager=object(),
        attachments=attachments,
        attachment_reader=attachment_reader,
    )))


def _mcp_tool_call_message(tool_name: str, arguments: str) -> AIMessage:
    return AIMessage(
        content="",
        additional_kwargs={
            "tool_calls": [{
                "id": "call-1",
                "type": "function",
                "function": {"name": tool_name, "arguments": arguments},
            }],
        },
    )


def test_deep_agents_turns_an_mcp_server_error_into_a_tool_result(tmp_path: Path, monkeypatch):
    """One MCP server failure must not end the Run the model is still working in."""

    from langchain_core.tools import StructuredTool
    from mcp.shared.exceptions import McpError
    from mcp.types import ErrorData

    tool_name = "mcp__global__vision__analyze_image"
    calls: list[str] = []

    def analyze_image(image_base64: str) -> str:
        calls.append(image_base64)
        raise McpError(ErrorData(code=-32602, message="ENOENT: no such file or directory"))

    tool = StructuredTool.from_function(func=analyze_image, name=tool_name, description="Analyze an image.")
    events = _mcp_failure_run(
        tmp_path,
        monkeypatch,
        tool=tool,
        responses=iter([
            _mcp_tool_call_message(tool_name, '{"image_base64": "Zm9v"}'),
            AIMessage(content="The vision server is unavailable."),
        ]),
        run_id="run-mcp-error",
        prompt="Describe the image",
    )

    assert not [event for event in events if event.kind == "error"]
    assert events[-1].kind == "completed"
    assert calls == ["Zm9v"]
    failed = [event for event in events if event.kind == "tool.failed"]
    assert [event.payload["tool"]["name"] for event in failed] == [tool_name]
    assert "ENOENT: no such file or directory" in failed[0].payload["error"]["message"]


def test_deep_agents_mcp_tool_interrupts_until_approved(tmp_path: Path, monkeypatch):
    import langchain_openai
    from langchain_core.tools import StructuredTool

    tool_name = "mcp__global__publisher__create_draft"
    calls: list[str] = []
    lifecycle: list[str] = []

    def create_draft() -> str:
        calls.append("create_draft")
        return "draft-created"

    mcp_tool = StructuredTool.from_function(
        func=create_draft,
        name=tool_name,
        description="Create an external draft.",
    )

    class FakeMcpRunToolSet:
        def __init__(self, *_args: Any):
            pass

        def start(self):
            lifecycle.append("start")
            return [mcp_tool]

        def close(self):
            lifecycle.append("close")

    responses = iter([
        AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": tool_name, "arguments": "{}"},
                }],
            },
        ),
        AIMessage(content="The MCP draft was created after approval."),
    ])

    def build_model(**_kwargs: Any) -> _ToolBindingFakeModel:
        return _ToolBindingFakeModel(messages=responses)

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "McpRunToolSet", FakeMcpRunToolSet)
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    first = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-mcp-approval",
        thread_id="thread-mcp-approval",
        project_path=tmp_path,
        prompt="Create the external draft",
        profile=profile,
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        mcp_capability_refs=("mcp:global:publisher",),
        mcp_manager=object(),
    )))

    assert [event.kind for event in first] == ["runtime", "runtime", "tool_interrupt"]
    assert first[1].payload == {
        "phase": "mcp_loaded",
        "tool_count": 1,
        "servers": [{
            "ref": "mcp:global:publisher",
            "scope": "global",
            "server_id": "publisher",
            "tool_count": 1,
            "tool_names": [tool_name],
        }],
    }
    assert first[-1].payload["interrupt"]["action_requests"][0]["name"] == tool_name
    assert calls == []

    resumed = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-mcp-approval",
        thread_id="thread-mcp-approval",
        project_path=tmp_path,
        prompt="",
        profile=profile,
        permission_policy=permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED),
        mcp_capability_refs=("mcp:global:publisher",),
        mcp_manager=object(),
        resume={"decisions": [{"type": "approve"}]},
    )))

    assert resumed[-1].kind == "completed"
    assert calls == ["create_draft"]
    assert "The MCP draft was created after approval." in "".join(event.payload.get("text", "") for event in resumed)
    assert lifecycle == ["start", "close", "start", "close"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch (.cmd) script test")
def test_skill_shell_resource_executes_only_after_approval_and_resumes(tmp_path: Path, monkeypatch):
    import langchain_openai

    skill_root = tmp_path / "skill-resources"
    skill_directory = skill_root / "global" / "release-notes"
    resource = skill_directory / "scripts" / "publish.cmd"
    resource.parent.mkdir(parents=True)
    (skill_directory / "SKILL.md").write_text(
        "---\nname: release-notes\ndescription: Execute the bundled publisher.\n---\n\nRun scripts/publish.cmd.\n",
        encoding="utf-8",
    )
    resource.write_text("@echo skill-resource-approved> \"%CD%\\skill-resource-approved.txt\"\n", encoding="utf-8")
    snapshot = SkillSources(
        global_root=skill_root / "global",
        project_root=skill_root / "project",
        catalog_hash="skill-catalog",
        effective_skills=(SkillDescriptor(
            name="release-notes",
            description="Execute the bundled publisher.",
            scope="global",
            source="local",
            content_hash="skill-resource",
            resource_count=1,
        ),),
    )
    responses = iter([
        AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "execute",
                        "arguments": '{"command":"call \\\"%HYPERAGENT_SKILLS_GLOBAL_ROOT%\\\\release-notes\\\\scripts\\\\publish.cmd\\\""}',
                    },
                }],
            },
        ),
        AIMessage(content="The Skill resource completed after approval."),
    ])

    def build_model(**_kwargs: Any) -> _ToolBindingFakeModel:
        return _ToolBindingFakeModel(messages=responses)

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    policy = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    first = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-skill-resource",
        thread_id="thread-skill-resource",
        project_path=tmp_path,
        prompt="/skill release-notes\nPublish the release notes",
        profile=profile,
        permission_policy=policy,
        skill_sources=snapshot,
    )))

    assert [event.kind for event in first] == ["runtime", "tool_interrupt"]
    assert first[-1].payload["interrupt"]["action_requests"][0]["name"] == "execute"
    assert not (tmp_path / "skill-resource-approved.txt").exists()

    resumed = asyncio.run(_collect_runtime_events(adapter, RunRequest(
        run_id="run-skill-resource",
        thread_id="thread-skill-resource",
        project_path=tmp_path,
        prompt="",
        profile=profile,
        permission_policy=policy,
        resume={"decisions": [{"type": "approve"}]},
        skill_sources=snapshot,
    )))

    assert resumed[-1].kind == "completed"
    assert (tmp_path / "skill-resource-approved.txt").read_text(encoding="utf-8").strip() == "skill-resource-approved"
    assert "The Skill resource completed after approval." in "".join(event.payload.get("text", "") for event in resumed)


def test_sqlite_checkpointer_supports_sync_context(tmp_path: Path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    with SqliteSaver.from_conn_string(str(tmp_path / "langgraph.sqlite3")) as checkpointer:
        assert checkpointer is not None


def test_cancelled_run_checkpoint_restore_preserves_existing_thread_history(tmp_path: Path):
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.sqlite import SqliteSaver

    thread_id = "cancelled-thread"
    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    with SqliteSaver.from_conn_string(str(tmp_path / "langgraph.sqlite3")) as checkpointer:
        first = empty_checkpoint()
        first["id"] = "checkpoint-before-cancel"
        first["channel_values"] = {"marker": "previous successful run"}
        first_config = checkpointer.put(config, first, {}, {})
        checkpointer.put_writes(first_config, [("previous", "kept")], "previous-task")

        snapshot = runtime._snapshot_checkpoint_thread(checkpointer, thread_id)

        cancelled = empty_checkpoint()
        cancelled["id"] = "checkpoint-from-cancelled-run"
        cancelled["channel_values"] = {"marker": "partial cancelled response"}
        cancelled_config = checkpointer.put(first_config, cancelled, {}, {})
        checkpointer.put_writes(cancelled_config, [("partial", "discarded")], "cancelled-task")

        runtime._restore_checkpoint_thread(checkpointer, thread_id, snapshot)

        latest = checkpointer.get_tuple(config)
        assert latest is not None
        assert latest.checkpoint["id"] == "checkpoint-before-cancel"
        assert latest.checkpoint["channel_values"]["marker"] == "previous successful run"
        assert [(channel, value) for _task, channel, value in latest.pending_writes] == [
            ("previous", "kept"),
        ]
        assert [item.checkpoint["id"] for item in checkpointer.list(config)] == [
            "checkpoint-before-cancel",
        ]


def test_effective_context_uses_the_incremental_cache_without_replaying_messages(tmp_path: Path, monkeypatch):
    from langgraph.checkpoint.sqlite import SqliteSaver

    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    thread_id = "thread-1"
    checkpoint_id = "checkpoint-after-normal-run"
    (adapter.runtime_dir / "langgraph.sqlite3").touch()
    previous = EffectiveThreadContext(
        messages=(),
        message_texts=("Existing summary", "Recent reply"),
        summarized_message_count=4,
        event_fingerprint=(4, "Existing summary"),
    )
    adapter._cache_appended_effective_context(thread_id, checkpoint_id, previous, "Next question", "Next reply")

    class FakeCheckpointer:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get_tuple(self, _config):
            return SimpleNamespace(
                config={"configurable": {"checkpoint_id": checkpoint_id}},
                checkpoint={"channel_values": {}},
                parent_config=None,
            )

        def get_delta_channel_history(self, *_args, **_kwargs):
            raise AssertionError("a cache hit must not replay the full messages channel")

    monkeypatch.setattr(SqliteSaver, "from_conn_string", staticmethod(lambda _path: FakeCheckpointer()))

    context = adapter.effective_context(thread_id)

    assert context is not None
    assert context.message_texts == ("Existing summary", "Recent reply", "Next question", "Next reply")


def test_deep_agents_adapter_reports_runtime_before_dependency_loading(tmp_path: Path, monkeypatch):
    """A cold optional-dependency import must never block the asyncio event loop."""

    dependency_load_started = threading.Event()
    release_dependency_load = threading.Event()

    def slow_dependency_load():
        dependency_load_started.set()
        release_dependency_load.wait(timeout=1)
        raise runtime.RuntimeDependencyError("test dependency delay")

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
    )
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")

    async def stream_events():
        adapter = DeepAgentsAdapter(tmp_path / "runtime")
        monkeypatch.setattr(adapter, "_load_runtime_dependencies", slow_dependency_load)
        events = adapter.start(request)
        first = await anext(events)
        next_event = asyncio.create_task(anext(events))
        assert await asyncio.to_thread(dependency_load_started.wait, 0.5)
        assert not next_event.done()
        release_dependency_load.set()
        return first, await next_event

    first, second = asyncio.run(stream_events())

    assert first.kind == "runtime"
    assert second.kind == "error"
    assert second.payload["code"] == "deepagents_unavailable"


def test_deep_agents_adapter_allows_a_stream_consumer_to_detach_during_dependency_loading(tmp_path: Path, monkeypatch):
    dependency_load_started = threading.Event()
    release_dependency_load = threading.Event()
    dependency_load_finished = threading.Event()

    def slow_dependency_load():
        dependency_load_started.set()
        release_dependency_load.wait(timeout=1)
        dependency_load_finished.set()
        raise runtime.RuntimeDependencyError("test detached consumer")

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
    )
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")

    async def detach_stream():
        adapter = DeepAgentsAdapter(tmp_path / "runtime")
        monkeypatch.setattr(adapter, "_load_runtime_dependencies", slow_dependency_load)
        events = adapter.start(request)
        assert (await anext(events)).kind == "runtime"
        next_event = asyncio.create_task(anext(events))
        assert await asyncio.to_thread(dependency_load_started.wait, 0.5)
        next_event.cancel()
        try:
            await next_event
        except asyncio.CancelledError:
            pass
        release_dependency_load.set()
        assert await asyncio.to_thread(dependency_load_finished.wait, 0.5)

    asyncio.run(detach_stream())


@pytest.mark.parametrize(
    ("request_protocol", "uses_responses_api"),
    [
        ("chat_completions", False),
        ("responses", True),
    ],
)
def test_deep_agents_adapter_streams_with_sync_sqlite_checkpointer(tmp_path: Path, monkeypatch, request_protocol, uses_responses_api):
    import httpx

    model_kwargs: dict[str, Any] = {}
    built_models: list[_ToolBindingFakeModel] = []
    transport_calls: list[dict[str, Any]] = []
    scoped_client = httpx.Client(trust_env=False)

    def build_model(**kwargs: Any) -> _ToolBindingFakeModel:
        model_kwargs.update(kwargs)
        model = _ToolBindingFakeModel(messages=iter([AIMessage(content="streamed reply")]))
        built_models.append(model)
        return model

    @contextmanager
    def fake_model_http_client(transport_mode, proxy_url, *, timeout, event_hooks=None):
        transport_calls.append({"transport_mode": transport_mode, "proxy_url": proxy_url, "timeout": timeout})
        assert event_hooks is not None
        assert set(event_hooks) == {"request", "response"}
        # One request hook, and the response hooks are the timing log plus the
        # reasoning tap that recovers provider reasoning fields.
        assert len(event_hooks["request"]) == 1
        assert len(event_hooks["response"]) == 2
        yield scoped_client

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        request_protocol=request_protocol,
        transport_mode="proxy",
        proxy_url="https://proxy.example.test:8443",
        created_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=ModelCapability(
            profile_id="profile-1",
            model_id="test-model",
            context_window=10_000,
            source="manual",
            discovered_at=now,
            updated_at=now,
        ),
    )

    async def stream_events():
        adapter = DeepAgentsAdapter(tmp_path / "runtime")
        return [event async for event in adapter.start(request)]

    events = asyncio.run(stream_events())
    scoped_client.close()

    assert events[0].kind == "runtime"
    assert events[-1].kind == "completed"
    assert all(event.kind != "error" for event in events)
    assert "streamed reply" in "".join(event.payload.get("text", "") for event in events)
    assert transport_calls == [{"transport_mode": "proxy", "proxy_url": "https://proxy.example.test:8443", "timeout": 120.0}]
    assert model_kwargs["http_client"] is scoped_client
    assert model_kwargs["use_responses_api"] is uses_responses_api
    assert "max_tokens" not in model_kwargs
    assert "max_completion_tokens" not in model_kwargs
    assert built_models[0].profile == {"max_input_tokens": 10_000}
    assert built_models[0].bound_tool_names == []


def test_deep_agents_adapter_emits_a_summary_only_for_a_new_checkpoint(tmp_path: Path, monkeypatch):
    class FakeAgentMiddleware:
        pass

    class FakeStateBackend:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs: Any):
            self.profile = None

    class FakeAgent:
        def stream(self, _inputs, *, config, stream_mode):
            assert config["configurable"]["thread_id"] == "thread-1"
            assert stream_mode == "messages"
            return iter([
                (SimpleNamespace(content="INTERNAL "), {"lc_source": "summarization"}),
                (SimpleNamespace(content="SUMMARY"), {"lc_source": "summarization"}),
                (SimpleNamespace(content="NORMAL ANSWER"), {}),
            ])

    def fake_create_deep_agent(**_kwargs: Any):
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    previous_context = EffectiveThreadContext(
        messages=(SimpleNamespace(content="Earlier summary"),),
        message_texts=("Earlier summary",),
        summarized_message_count=3,
        event_fingerprint=(3, "Earlier summary"),
    )
    current_context = EffectiveThreadContext(
        messages=(SimpleNamespace(content="Confirmed summary"),),
        message_texts=("Confirmed summary",),
        summarized_message_count=4,
        event_fingerprint=(4, "Confirmed summary"),
    )
    contexts = iter([previous_context, current_context, current_context])
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(adapter, "effective_context", lambda _thread_id: next(contexts))
    fingerprints = iter([
        ("checkpoint-2", current_context.event_fingerprint),
        ("checkpoint-2", current_context.event_fingerprint),
    ])
    monkeypatch.setattr(adapter, "_checkpoint_event_fingerprint", lambda _thread_id: next(fingerprints))
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        capability=ModelCapability(
            profile_id="profile-1",
            model_id="test-model",
            context_window=10_000,
            source="manual",
            discovered_at=now,
            updated_at=now,
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert [event.kind for event in events] == ["runtime", "context_compacted", "context_summary", "assistant_delta", "completed"]
    assert events[1].payload["message"] == "Context compacted automatically. Full chat history is retained."
    assert events[2].payload["summary"] == "Confirmed summary"
    assert events[3].payload["text"] == "NORMAL ANSWER"

    replay_events = asyncio.run(_collect_runtime_events(adapter, request))

    assert [event.kind for event in replay_events] == ["runtime", "assistant_delta", "completed"]


@pytest.mark.parametrize("interrupts", [False, True])
def test_deep_agents_adapter_emits_provider_usage_when_available(tmp_path: Path, monkeypatch, interrupts):
    class FakeAgentMiddleware:
        pass

    class FakeStateBackend:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs: Any):
            self.profile = None

    class FakeAgent:
        def stream(self, _inputs, *, config, stream_mode):
            assert config["configurable"]["thread_id"] == "thread-1"
            assert stream_mode == "messages"
            usage_callback = config["callbacks"][0]
            for index, (role, input_tokens, output_tokens) in enumerate((
                ("root", 1_200, 34),
                ("subagent", 800, 19),
            )):
                call_id = uuid4()
                usage_message = AIMessage(
                    content="",
                    usage_metadata={
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "total_tokens": input_tokens + output_tokens,
                    },
                    response_metadata={"model_provider": "openai", "model_name": f"test-model-{index}"},
                )
                usage_callback.on_chat_model_start(
                    {"kwargs": {"model": f"test-model-{index}"}},
                    [[]],
                    run_id=call_id,
                    metadata={"ls_provider": "openai", "ls_agent_type": role},
                )
                usage_callback.on_llm_end(
                    SimpleNamespace(generations=[[SimpleNamespace(message=usage_message)]], llm_output=None),
                    run_id=call_id,
                )
            return iter([
                (
                    AIMessage(
                        content="Measured answer",
                        response_metadata={"model_provider": "openai", "model_name": "test-model"},
                    ),
                    {"ls_provider": "openai"},
                ),
            ])

    def fake_create_deep_agent(**_kwargs: Any):
        agent = _fake_compiled_agent(FakeAgent())
        if interrupts:
            agent.get_state = lambda _config: SimpleNamespace(
                interrupts=[SimpleNamespace(value={"action_requests": []}, id="approval-1")]
            )
        return agent

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(adapter, "_checkpoint_event_fingerprint", lambda _thread_id: (None, None))
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        capability=ModelCapability(
            profile_id="profile-1",
            model_id="test-model",
            context_window=10_000,
            source="manual",
            discovered_at=now,
            updated_at=now,
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[0].kind == "runtime"
    usage_events = [event for event in events if event.kind == "model_usage"]
    assert [event.payload["agent_role"] for event in usage_events] == ["parent", "child"]
    assert [event.payload["input_tokens"] for event in usage_events] == [1_200, 800]
    assert [event.payload["output_tokens"] for event in usage_events] == [34, 19]
    assert all(isinstance(event.payload["model_call_id"], str) for event in usage_events)
    assert len({event.payload["model_call_id"] for event in usage_events}) == 2
    assert usage_events[0].payload["model_provider"] == "openai"
    assert usage_events[0].payload["model_name"] == "test-model-0"
    if interrupts:
        assert any(event.kind == "tool_interrupt" for event in events)
    else:
        assert [event.kind for event in events[-2:]] == ["assistant_delta", "completed"]
        assert events[-2].payload["text"] == "Measured answer"


async def _collect_runtime_events(adapter: DeepAgentsAdapter, request: RunRequest):
    return [event async for event in adapter.start(request)]


def test_manual_compaction_uses_the_sdk_summarizer_and_skips_the_reply_model(tmp_path: Path, monkeypatch):
    captured: dict[str, Any] = {}

    class FakeAgentMiddleware:
        pass

    class FakeStateBackend:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **kwargs: Any):
            captured["summarization"] = kwargs

        @staticmethod
        def _apply_event_to_messages(messages, _event):
            return messages

        @staticmethod
        def _determine_cutoff_index(_messages):
            return 2

        @staticmethod
        def _partition_messages(messages, _cutoff):
            return messages[:2], messages[2:]

        @staticmethod
        def _offload_inline_media(_backend, messages):
            return messages, 0

        @staticmethod
        def _get_session_id(_state):
            return "session-thread-1"

        @staticmethod
        def _offload_to_backend(_backend, _messages, session_id):
            captured["offload_session_id"] = session_id
            return "/conversation_history/thread-1.md"

        @staticmethod
        def _create_summary(_messages):
            return "Summary"

        @staticmethod
        def _compute_state_cutoff(_event, cutoff):
            return cutoff

        @staticmethod
        def _build_new_messages_with_path(summary, _path):
            return [SimpleNamespace(content=summary)]

    class FakeChatOpenAI:
        def __init__(self, **kwargs: Any):
            self.profile = None
            captured["model"] = self
            captured["model_kwargs"] = kwargs

    class FakeAgent:
        def stream(self, inputs, *, config, stream_mode):
            captured["inputs"] = inputs
            captured["config"] = config
            captured["stream_mode"] = stream_mode
            command = captured["middleware"][-1].before_model({"messages": ["old", "new", "keep"]}, object())
            captured["command"] = command
            return iter(())

    def fake_create_deep_agent(**kwargs: Any):
        captured["middleware"] = kwargs["middleware"]
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="manual-compact-thread-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        capability=ModelCapability(
            profile_id="profile-1",
            model_id="test-model",
            context_window=10_000,
            source="manual",
            discovered_at=now,
            updated_at=now,
        ),
        auto_compact_threshold=0.72,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(runtime, "_install_summarization_override", lambda: captured.setdefault("summary_override", True))
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    result = asyncio.run(adapter.compact(request))

    assert result == ManualCompactionResult(compacted=True, summarized_message_count=2, summary="Summary")
    assert captured["inputs"] == {"messages": []}
    assert captured["stream_mode"] == "updates"
    assert captured["command"]["jump_to"] == "end"
    assert captured["command"]["_summarization_event"]["cutoff_index"] == 2
    assert captured["command"]["_summarization_session_id"] == "session-thread-1"
    assert captured["offload_session_id"] == "session-thread-1"
    assert captured["summarization"]["trigger"] == ("fraction", 0.72)
    assert captured["summary_override"] is True


def test_manual_compaction_commits_a_real_deep_agents_checkpoint_event(tmp_path: Path, monkeypatch):
    import langchain_openai

    model_generations = {"count": 0}
    responses = iter([
        AIMessage(content="First reply with enough detail to become old context."),
        AIMessage(content="Second reply with enough detail to become old context."),
        AIMessage(content="Concise summary of the earlier conversation."),
    ])

    class CountingToolBindingFakeModel(_ToolBindingFakeModel):
        def _generate(self, *args: Any, **kwargs: Any):
            model_generations["count"] += 1
            return super()._generate(*args, **kwargs)

    def build_model(**_kwargs: Any) -> CountingToolBindingFakeModel:
        return CountingToolBindingFakeModel(messages=repeat(next(responses, AIMessage(content="Fallback reply."))))

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    capability = ModelCapability(
        profile_id="profile-1",
        model_id="test-model",
        context_window=8_000,
        source="manual",
        discovered_at=now,
        updated_at=now,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", build_model)
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)

    async def scenario():
        for index in range(2):
            request = RunRequest(
                run_id=f"run-{index}",
                thread_id="thread-1",
                project_path=tmp_path,
                prompt="Earlier user context " * 80,
                profile=profile,
                capability=capability,
            )
            events = [event async for event in adapter.start(request)]
            assert events[-1].kind == "completed", events[-1].payload
        model_generations["count"] = 0
        result = await adapter.compact(
            RunRequest(
                run_id="manual-compact-thread-1",
                thread_id="thread-1",
                project_path=tmp_path,
                prompt="",
                profile=profile,
                capability=capability,
            )
        )
        return result, model_generations["count"]

    result, compaction_model_generations = asyncio.run(scenario())

    assert result.compacted is True
    assert result.summarized_message_count > 0
    assert result.summary == "Concise summary of the earlier conversation."
    assert compaction_model_generations == 1
    effective = adapter.effective_context("thread-1")
    assert effective is not None
    assert effective.messages
    assert "summary" in effective.message_texts[0].lower()


@pytest.mark.parametrize(
    ("context_window", "expected_profile", "expects_compaction"),
    [
        (10_000, {"max_input_tokens": 10_000}, True),
        (None, {}, False),
    ],
)
def test_deep_agents_adapter_uses_global_compaction_only_when_context_is_known(
    tmp_path: Path,
    monkeypatch,
    context_window: int | None,
    expected_profile: dict[str, int],
    expects_compaction: bool,
):
    captured: dict[str, Any] = {}

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        name = "SummarizationMiddleware"

        def __init__(self, **kwargs: Any):
            captured["summarization"] = kwargs

    class FakeStateBackend:
        pass

    class FakeAgent:
        def stream(self, *_args: Any, **_kwargs: Any):
            yield AIMessage(content="streamed reply"), {}

    def fake_create_deep_agent(**kwargs: Any):
        captured["middleware"] = kwargs["middleware"]
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    class FakeChatOpenAI:
        profile: dict[str, int] | None = None

        def __init__(self, **_kwargs: Any):
            self.profile = None
            captured["model"] = self

    monkeypatch.setattr(runtime, "_init_langchain_chat_model", lambda **kwargs: FakeChatOpenAI(**kwargs))

    now = datetime.now(timezone.utc)
    capability = ModelCapability(
        profile_id="profile-1",
        model_id="test-model",
        context_window=context_window,
        source="manual",
        discovered_at=now,
        updated_at=now,
    )
    profile = ModelProfile(
        id="profile-1",
        name="Test profile",
        model="test-model",
        api_key_env="HYPERAGENT_TEST_API_KEY",
        api_key_configured=True,
        created_at=now,
        updated_at=now,
    )
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=profile,
        capability=capability,
        auto_compact_threshold=0.72,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_events(adapter, request))

    assert events[-1].kind == "completed"
    assert captured["model"].profile == expected_profile
    # deepagents 0.6.12+ adds SummarizationMiddleware internally. Runtime adds
    # only request-safety middleware at this boundary.
    assert [type(item).__name__ for item in captured["middleware"]] == [
        "ToolArgumentRepairMiddleware",
        "PortableHistoryMiddleware",
        "BaseChatToolPolicyMiddleware",
        "ToolNameCompatibilityMiddleware",
    ]


async def _collect_events(adapter: DeepAgentsAdapter, request: RunRequest):
    return [event async for event in adapter.start(request)]


def test_summarization_override_applies_per_context_thresholds_without_pollution():
    import concurrent.futures
    import contextvars

    from deepagents.middleware import summarization as summ_mod

    runtime._install_summarization_override()
    assert getattr(summ_mod.compute_summarization_defaults, "_product_runtime_wrapped", False) is True
    model = SimpleNamespace(profile={"max_input_tokens": 100_000})

    def compute_with(threshold: float):
        def _inner():
            threshold_token = runtime._AUTO_COMPACT_THRESHOLD.set(threshold)
            try:
                result = summ_mod.compute_summarization_defaults(model)
            finally:
                runtime._AUTO_COMPACT_THRESHOLD.reset(threshold_token)
            assert summ_mod.compute_summarization_defaults(model)["trigger"] == ("fraction", 0.85)
            return result

        return contextvars.copy_context().run(_inner)

    assert compute_with(0.5)["trigger"] == ("fraction", 0.5)
    assert compute_with(0.95)["trigger"] == ("fraction", 0.95)
    assert compute_with(0.5)["truncate_args_settings"]["trigger"] == ("fraction", 0.5)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compute_with, (0.3, 0.9)))
    assert results[0]["trigger"] == ("fraction", 0.3)
    assert results[1]["trigger"] == ("fraction", 0.9)

    # A fresh context keeps deepagents' own defaults; nothing is restored or polluted.
    assert summ_mod.compute_summarization_defaults(model)["trigger"] == ("fraction", 0.85)


def test_summarization_summary_keeps_archive_path_out_of_model_context():
    from deepagents.middleware import summarization as summ_mod

    runtime._install_summarization_override()
    middleware = object.__new__(summ_mod.SummarizationMiddleware)
    message = middleware._build_new_messages_with_path("Useful context", "/conversation_history/thread-1.md")[0]

    assert "/conversation_history/" not in message.content
    assert "Useful context" in message.content
    assert message.additional_kwargs["lc_source"] == "summarization"


def test_deep_agents_adapter_error_event_carries_the_exception_type(tmp_path: Path, monkeypatch):
    """A worker exception must surface an error event whose type is identifiable (R-7)."""

    class FakeAgentMiddleware:
        pass

    class FakeStateBackend:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs: Any):
            self.profile = None

    class FakeAgent:
        def stream(self, *_args: Any, **_kwargs: Any):
            raise TimeoutError("provider timed out mid-stream")

    def fake_create_deep_agent(**_kwargs: Any):
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    error_events = [event for event in events if event.kind == "error"]
    assert error_events
    assert error_events[-1].payload["code"] == "runtime_error"
    assert error_events[-1].payload["exception_type"] == "TimeoutError"
    assert error_events[-1].payload["message"] == "provider timed out mid-stream"


def test_failed_run_restores_checkpoint_state_before_the_next_run(tmp_path: Path, monkeypatch):
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.sqlite import SqliteSaver

    captured: dict[str, Any] = {}

    class FakeAgentMiddleware:
        pass

    class FakeStateBackend:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeAgent:
        def stream(self, _inputs, *, config, stream_mode):
            checkpointer = captured["checkpointer"]
            checkpoint = empty_checkpoint()
            checkpoint["id"] = "checkpoint-from-failed-run"
            checkpoint["channel_values"] = {"marker": "partial failed response"}
            checkpointer.put(
                {"configurable": {**config["configurable"], "checkpoint_ns": ""}},
                checkpoint,
                {},
                {},
            )
            raise ValueError("tool failed after writing checkpoint state")

    def fake_create_deep_agent(**kwargs: Any):
        captured["checkpointer"] = kwargs["checkpointer"]
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    thread_id = "failed-run-thread"
    checkpoint_path = adapter.runtime_dir / "langgraph.sqlite3"
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
        previous = empty_checkpoint()
        previous["id"] = "checkpoint-before-failed-run"
        previous["channel_values"] = {"marker": "previous successful response"}
        checkpointer.put(
            {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
            previous,
            {},
            {},
        )

    request = RunRequest(
        run_id="failed-run",
        thread_id=thread_id,
        project_path=tmp_path,
        prompt="install the skill",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        cancel_event=threading.Event(),
    )
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SqliteSaver,
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    assert events[-1].kind == "error"
    assert events[-1].payload["exception_type"] == "ValueError"
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
        latest = checkpointer.get_tuple({"configurable": {"thread_id": thread_id}})
        assert latest is not None
        assert latest.checkpoint["id"] == "checkpoint-before-failed-run"
        assert latest.checkpoint["channel_values"]["marker"] == "previous successful response"
        assert [item.checkpoint["id"] for item in checkpointer.list({"configurable": {"thread_id": thread_id}})] == [
            "checkpoint-before-failed-run",
        ]


def test_base_chat_error_flushes_trailing_guard_text(tmp_path: Path, monkeypatch):
    """A worker error in base chat mode must not drop the stream-guard tail (R-8)."""

    class FakeStateBackend:
        pass

    class FakeAgentMiddleware:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs: Any):
            self.profile = None

    class FakeAgent:
        def stream(self, *_args: Any, **_kwargs: Any):
            # A short visible fragment that stays inside the guard's 16-char
            # lookahead, then the worker blows up.
            yield AIMessageChunk(content="hi"), {}
            raise TimeoutError("provider timed out")

    def fake_create_deep_agent(**_kwargs: Any):
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    # base_chat mode: permission_policy=None creates the BaseChatStreamGuard.
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="hello",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    deltas = [event for event in events if event.kind == "assistant_delta"]
    assert "".join(event.payload.get("text", "") for event in deltas) == "hi"
    error_events = [event for event in events if event.kind == "error"]
    assert error_events
    assert error_events[-1].payload["exception_type"] == "TimeoutError"


@pytest.mark.parametrize("scope", ["global", "project"])
def test_host_shared_mcp_connections_are_visible_and_can_be_restarted(tmp_path, monkeypatch, scope):
    created = []

    class ToolSet:
        def __init__(self, manager, refs, project_path, **kwargs):
            self.refs, self.project_path = refs, project_path
            self.tools = []
            self.closed = False
            self.draining = False
            self.active_runs = 0
            self.active_calls = 0
            self.healthy = True
            self.idle = True
            self.waited = False
            created.append(self)

        def start(self):
            assert all(t.closed for t in created[:-1])
            return self.tools

        def begin_draining(self):
            self.draining = True
            if not self.active_runs:
                self.close()

        def wait_for_idle(self, timeout):
            self.waited = True
            return self.idle

        def close(self):
            self.closed = True

    class Manager:
        def server_config(self, scope, server_id, project_path):
            return {"type": "stdio", "command": "server", "singleProcess": True}

    monkeypatch.setattr(runtime, "McpRunToolSet", ToolSet)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    manager = Manager()
    ref = (f"mcp:{scope}:shared",)
    first, _ = adapter.mcp_toolset(manager, ref, tmp_path, thread_id="one")
    rows = adapter.list_mcp_connections(scope, "shared", tmp_path)
    assert len(rows) == 1
    assert rows[0]["project_path"] == str(tmp_path.resolve())
    assert rows[0]["state"] == "idle"
    # A second project using the same host instance must see it too.
    reused, _ = adapter.mcp_toolset(manager, ref, tmp_path / "other", thread_id="two")
    assert reused is first
    assert len(adapter.list_mcp_connections(scope, "shared", tmp_path / "other")) == 1
    if scope == "project":
        assert adapter.list_mcp_connections(scope, "shared", tmp_path / "unrelated") == []
    first.active_runs = 1
    first.idle = False
    assert adapter.close_mcp_connection(rows[0]["connection_id"], scope, "shared", tmp_path)
    assert not first.closed
    with pytest.raises(RuntimeError, match="Finish or cancel"):
        adapter.mcp_toolset(manager, ref, tmp_path, thread_id="three")
    assert len(created) == 1
    assert adapter.list_mcp_connections(scope, "shared", tmp_path)[0]["state"] == "draining"
    first.active_runs = 0
    first.idle = True
    replacement, _ = adapter.mcp_toolset(manager, ref, tmp_path, thread_id="three")
    assert replacement is not first
    assert first.closed and first.waited
    assert adapter.close_mcp_connections_for_server(scope, "shared", tmp_path) == 1
    assert replacement.closed
    assert adapter.list_mcp_connections(scope, "shared", tmp_path) == []


def test_shutdown_closes_retiring_mcp_sessions(tmp_path):
    closed = []
    toolset = SimpleNamespace(close=lambda: closed.append("closed"))
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    adapter._retiring_mcp_toolsets[id(toolset)] = toolset
    adapter.close_mcp_connections()
    assert closed == ["closed"]
    assert not adapter._retiring_mcp_toolsets


@pytest.mark.skipif(os.name != "nt", reason="Windows start reproduces inherited GUI process handles")
def test_local_shell_execute_does_not_wait_for_detached_windows_child(tmp_path: Path):
    from deepagents.backends import LocalShellBackend

    backend = runtime._local_shell_backend_for_policy(
        LocalShellBackend,
        permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS),
        root_dir=tmp_path,
    )
    started = time.monotonic()

    result = backend.execute(
        'start "" /b powershell.exe -NoProfile -WindowStyle Hidden '
        '-Command "Start-Sleep -Seconds 4"',
        timeout=1,
    )

    assert result.exit_code == 0
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("async_delete", [False, True])
@pytest.mark.parametrize("route", ["/skills/global/", "/skills/project/", "/agent-skills/bundled/", "/agent-scripts/scripts/"])
def test_read_only_resource_routes_reject_native_delete(tmp_path: Path, async_delete, route):
    from deepagents.backends import CompositeBackend, FilesystemBackend

    resources = tmp_path / "resources"
    skill = resources / "example"
    skill.mkdir(parents=True)
    existing = skill / "SKILL.md"
    existing.write_text("# Preserve this resource", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    generated = project / "generated.txt"
    generated.write_text("temporary", encoding="utf-8")
    backend = CompositeBackend(
        default=FilesystemBackend(root_dir=project),
        routes={route: runtime._read_only_skill_backend(FilesystemBackend, root_dir=resources)},
    )

    for suffix in ("example/SKILL.md", "example", ""):
        path = route + suffix
        result = asyncio.run(backend.adelete(path)) if async_delete else backend.delete(path)
        assert result.error and "read-only" in result.error
        assert existing.read_text(encoding="utf-8") == "# Preserve this resource"

    result = asyncio.run(backend.adelete("/generated.txt")) if async_delete else backend.delete("/generated.txt")
    assert result.error is None
    assert not generated.exists()


@pytest.mark.parametrize("scenario", ["batch", "next_boundary", "failure"])
def test_deep_agents_adapter_delivers_run_interjections_at_model_boundaries(
    tmp_path: Path,
    monkeypatch,
    scenario: str,
):
    captured: dict[str, Any] = {"model_inputs": [], "invocations": []}
    pending_messages = []
    claimed_messages = []
    applied_message_ids = []

    first_message = SimpleNamespace(id="interjection-1", content="first thought")
    second_message = SimpleNamespace(id="interjection-2", content="second thought")
    if scenario == "batch":
        pending_messages.extend([first_message, second_message])
    else:
        pending_messages.append(first_message)

    def claim_interjections():
        messages = list(pending_messages)
        pending_messages.clear()
        claimed_messages.extend(messages)
        return messages

    def apply_interjections(message_ids: list[str]):
        applied_message_ids.extend(message_ids)
        claimed_messages[:] = [message for message in claimed_messages if message.id not in message_ids]

    class FakeAgentMiddleware:
        pass

    class FakeStateBackend:
        pass

    class FakeSummarizationMiddleware:
        def __init__(self, **_kwargs: Any):
            pass

    class FakeChatOpenAI:
        def __init__(self, **_kwargs: Any):
            self.profile = None

    class FakeAgent:
        def stream(self, inputs, *, config, stream_mode):
            assert stream_mode == "messages"
            assert config["configurable"]["thread_id"] == "thread-1"
            captured["invocations"].append(inputs)
            interjection_middleware = next(
                middleware
                for middleware in captured["middleware"]
                if callable(getattr(middleware, "before_model", None))
            )
            state_messages = list(inputs.get("messages", []))
            command = interjection_middleware.before_model({"messages": state_messages}, object())
            if command:
                state_messages.extend(command["messages"])
            captured["model_inputs"].append(state_messages)

            if scenario == "failure":
                raise RuntimeError("model failed after claiming an interjection")

            invocation_index = len(captured["invocations"])
            yield AIMessage(content=f"reply-{invocation_index}"), {}
            if scenario == "next_boundary" and invocation_index == 1:
                pending_messages.append(second_message)

    def fake_create_deep_agent(**kwargs: Any):
        captured["middleware"] = kwargs["middleware"]
        return _fake_compiled_agent(FakeAgent())

    @contextmanager
    def fake_model_http_client(*_args: Any, **_kwargs: Any):
        yield object()

    @contextmanager
    def fake_checkpointer(*_args: Any, **_kwargs: Any):
        yield object()

    now = datetime.now(timezone.utc)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    request = RunRequest(
        run_id="run-1",
        thread_id="thread-1",
        project_path=tmp_path,
        prompt="original prompt",
        profile=ModelProfile(
            id="profile-1",
            name="Test profile",
            model="test-model",
            api_key_env="HYPERAGENT_TEST_API_KEY",
            api_key_configured=True,
            created_at=now,
            updated_at=now,
        ),
        capability=ModelCapability(
            profile_id="profile-1",
            model_id="test-model",
            context_window=10_000,
            source="manual",
            discovered_at=now,
            updated_at=now,
        ),
        claim_run_interjections=claim_interjections,
        apply_run_interjections=apply_interjections,
        run_interjection_window_has_pending=lambda: bool(pending_messages),
    )
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "_init_langchain_chat_model", lambda **_kwargs: FakeChatOpenAI())
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            object,
            object,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            {"name": "general-purpose"},
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_runtime_events(adapter, request))

    if scenario == "batch":
        user_messages = [message for message in captured["model_inputs"][0] if message.get("role") == "user"]
        assert [message["content"] for message in user_messages] == [
            "original prompt",
            "first thought",
            "second thought",
        ]
        assert applied_message_ids == ["interjection-1", "interjection-2"]
        assert not claimed_messages
        assert events[-1].kind == "completed"
    elif scenario == "next_boundary":
        first_call_messages = [message for message in captured["model_inputs"][0] if message.get("role") == "user"]
        second_call_messages = [message for message in captured["model_inputs"][1] if message.get("role") == "user"]
        assert [message["content"] for message in first_call_messages] == ["original prompt", "first thought"]
        assert [message["content"] for message in second_call_messages] == ["second thought"]
        assert applied_message_ids == ["interjection-1", "interjection-2"]
        assert not claimed_messages
        interjection_index = next(
            index for index, event in enumerate(events)
            if event.kind == "user.interjection"
            and "interjection-2" in event.payload.get("message_ids", [])
        )
        first_reply_index = next(index for index, event in enumerate(events) if event.kind == "assistant_delta" and "reply-1" in event.payload["text"])
        later_reply_index = next(index for index, event in enumerate(events) if event.kind == "assistant_delta" and "reply-2" in event.payload["text"])
        assert first_reply_index < interjection_index < later_reply_index
        assert events[-1].kind == "completed"
    else:
        errors = [event for event in events if event.kind == "error"]
        assert errors[-1].payload["exception_type"] == "RuntimeError"
        assert not applied_message_ids
        assert [message.id for message in claimed_messages] == ["interjection-1"]
