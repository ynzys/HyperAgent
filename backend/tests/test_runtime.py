import asyncio
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import app.runtime as runtime
from app.models import ModelProfile
from app.runtime import DeepAgentsAdapter, RunRequest


class _ToolBindingFakeModel(GenericFakeChatModel):
    """Minimal fake that accepts the tools Deep Agents binds before streaming."""

    bound_tool_names: list[str] = []

    def bind_tools(self, tools: Any, **kwargs: Any):
        self.bound_tool_names = [getattr(tool, "name", tool.get("name") if isinstance(tool, dict) else "") for tool in tools]
        return self


def test_assistant_text_supports_responses_content_blocks():
    assert runtime.assistant_text(SimpleNamespace(text="plain", content=[])) == "plain"
    assert runtime.assistant_text(
        SimpleNamespace(content=[{"type": "text", "text": "Response"}, {"type": "tool_call", "name": "read_file"}, {"type": "text", "text": " text"}])
    ) == "Response text"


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


def test_sqlite_checkpointer_supports_sync_context(tmp_path: Path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    with SqliteSaver.from_conn_string(str(tmp_path / "langgraph.sqlite3")) as checkpointer:
        assert checkpointer is not None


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


@pytest.mark.parametrize(
    ("request_protocol", "uses_responses_api"),
    [("chat_completions", False), ("responses", True)],
)
def test_deep_agents_adapter_streams_with_sync_sqlite_checkpointer(tmp_path: Path, monkeypatch, request_protocol, uses_responses_api):
    import langchain_openai

    model_kwargs: dict[str, Any] = {}
    built_models: list[_ToolBindingFakeModel] = []
    transport_calls: list[dict[str, Any]] = []
    scoped_client = object()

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
        assert all(len(callbacks) == 1 for callbacks in event_hooks.values())
        yield scoped_client

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", build_model)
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
    )

    async def stream_events():
        adapter = DeepAgentsAdapter(tmp_path / "runtime")
        return [event async for event in adapter.start(request)]

    events = asyncio.run(stream_events())

    assert events[0].kind == "runtime"
    assert events[-1].kind == "completed"
    assert all(event.kind != "error" for event in events)
    assert "streamed reply" in "".join(event.payload.get("text", "") for event in events)
    assert transport_calls == [{"transport_mode": "proxy", "proxy_url": "https://proxy.example.test:8443", "timeout": 120.0}]
    assert model_kwargs["http_client"] is scoped_client
    assert model_kwargs["use_responses_api"] is uses_responses_api
    assert built_models[0].bound_tool_names == []
