import asyncio
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import repeat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

import app.runtime as runtime
from app.models import ModelCapability, ModelProfile
from app.runtime import DeepAgentsAdapter, EffectiveThreadContext, ManualCompactionResult, RunRequest


class _ToolBindingFakeModel(GenericFakeChatModel):
    """Minimal fake that accepts the tools Deep Agents binds before streaming."""

    bound_tool_names: list[str] = []
    profile: dict[str, int] | None = None

    def bind_tools(self, tools: Any, **kwargs: Any):
        self.bound_tool_names = [getattr(tool, "name", tool.get("name") if isinstance(tool, dict) else "") for tool in tools]
        return self


def _fake_compiled_agent(agent: Any) -> Any:
    agent.nodes = {
        "tools": SimpleNamespace(
            bound=SimpleNamespace(
                tools_by_name={},
                _injected_args={},
            )
        )
    }
    return agent


def test_assistant_text_supports_responses_content_blocks():
    assert runtime.assistant_text(SimpleNamespace(text="plain", content=[])) == "plain"
    assert runtime.assistant_text(
        SimpleNamespace(content=[{"type": "text", "text": "Response"}, {"type": "tool_call", "name": "read_file"}, {"type": "text", "text": " text"}])
    ) == "Response text"


def test_assistant_response_filter_excludes_tools_and_thinking_blocks():
    response_filter = runtime.AssistantResponseFilter()

    assert response_filter.feed(ToolMessage(content='{"path":"","entries":[]}', tool_call_id="call-1")) == []
    assert response_filter.feed(AIMessageChunk(content="<thi")) == []
    assert response_filter.feed(AIMessageChunk(content="nk>private reasoning</think>Visible")) == []
    assert response_filter.finish() == ["Visible"]


def test_assistant_response_filter_excludes_tool_call_chunks_but_keeps_text():
    response_filter = runtime.AssistantResponseFilter()

    assert response_filter.feed(AIMessageChunk(content="", tool_call_chunks=[{"name": "workspace_search", "args": "{}"}])) == []
    visible = response_filter.feed(AIMessageChunk(content="Visible response"))
    visible.extend(response_filter.finish())
    assert "".join(visible) == "Visible response"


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


@pytest.mark.parametrize(
    ("tool_ids", "expected_names"),
    [
        ((), []),
        (("workspace.read",), ["workspace_list", "workspace_read_file", "workspace_search"]),
    ],
)
def test_restrict_agent_tool_node_removes_deep_agents_builtin_tools(tmp_path: Path, tool_ids, expected_names):
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    create_deep_agent, StateBackend, _ChatOpenAI, _AgentMiddleware, _SummarizationMiddleware, _SqliteSaver = adapter._load_runtime_dependencies()
    runtime_tools = runtime.runtime_tools_for_ids(tool_ids, tmp_path, lambda _kind, _payload: None)
    agent = create_deep_agent(
        model=_ToolBindingFakeModel(messages=iter(())),
        tools=runtime_tools,
        backend=StateBackend(),
    )

    runtime._restrict_agent_tool_node(agent, runtime_tools)

    tool_node = agent.nodes["tools"].bound
    assert list(tool_node.tools_by_name) == expected_names
    assert list(tool_node._injected_args) == expected_names
    unavailable = tool_node._validate_tool_call({"name": "workspace_read", "id": "call-1"})
    assert unavailable is not None
    assert unavailable.content == "Tool workspace_read is not available in this Run."
    for builtin_name in ("ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep", "execute", "task"):
        assert builtin_name not in unavailable.content


def test_restrict_agent_tool_node_fails_closed_when_sdk_shape_changes():
    with pytest.raises(runtime.RuntimeDependencyError, match="configurable ToolNode"):
        runtime._restrict_agent_tool_node(SimpleNamespace(nodes={}), [])


def test_workspace_run_prompt_names_the_only_callable_tools():
    prompt = runtime._system_prompt_for_run(("workspace.read",))

    assert "workspace_list" in prompt
    assert "workspace_read_file" in prompt
    assert "workspace_search" in prompt
    assert "workspace_read, read_file" in prompt
    assert "Workspace paths must be relative to the current project root" in prompt


def test_sqlite_checkpointer_supports_sync_context(tmp_path: Path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    with SqliteSaver.from_conn_string(str(tmp_path / "langgraph.sqlite3")) as checkpointer:
        assert checkpointer is not None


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
    ("request_protocol", "uses_responses_api", "tool_ids", "expected_tool_names"),
    [
        ("chat_completions", False, (), []),
        ("responses", True, (), []),
        ("chat_completions", False, ("workspace.read",), ["workspace_list", "workspace_read_file", "workspace_search"]),
    ],
)
def test_deep_agents_adapter_streams_with_sync_sqlite_checkpointer(tmp_path: Path, monkeypatch, request_protocol, uses_responses_api, tool_ids, expected_tool_names):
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
        tool_ids=tool_ids,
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
    assert built_models[0].bound_tool_names == expected_tool_names


def test_deep_agents_adapter_emits_a_separate_summary_and_filters_summary_chunks(tmp_path: Path, monkeypatch):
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
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(runtime, "model_http_client", fake_model_http_client)
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeChatOpenAI,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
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
    assert events[2].payload["summary"] == "INTERNAL SUMMARY"
    assert events[3].payload["text"] == "NORMAL ANSWER"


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
        def _offload_to_backend(_backend, _messages):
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
    monkeypatch.setattr(
        adapter,
        "_load_runtime_dependencies",
        lambda: (
            fake_create_deep_agent,
            FakeStateBackend,
            FakeChatOpenAI,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    result = asyncio.run(adapter.compact(request))

    assert result == ManualCompactionResult(compacted=True, summarized_message_count=2, summary="Summary")
    assert captured["inputs"] == {"messages": []}
    assert captured["stream_mode"] == "updates"
    assert captured["command"]["jump_to"] == "end"
    assert captured["command"]["_summarization_event"]["cutoff_index"] == 2
    assert captured["summarization"]["trigger"] == ("fraction", 0.72)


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
        context_window=1_000,
        source="manual",
        discovered_at=now,
        updated_at=now,
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    monkeypatch.setenv("HYPERAGENT_TEST_API_KEY", "test-key")
    monkeypatch.setattr(langchain_openai, "ChatOpenAI", build_model)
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
            FakeChatOpenAI,
            FakeAgentMiddleware,
            FakeSummarizationMiddleware,
            SimpleNamespace(from_conn_string=fake_checkpointer),
        ),
    )

    events = asyncio.run(_collect_events(adapter, request))

    assert events[-1].kind == "completed"
    assert captured["model"].profile == expected_profile
    assert len(captured["middleware"]) == (2 if expects_compaction else 1)
    if expects_compaction:
        summarization = captured["summarization"]
        assert summarization["model"] is captured["model"]
        assert isinstance(summarization["backend"], FakeStateBackend)
        assert summarization["trigger"] == ("fraction", 0.72)
        assert summarization["keep"] == ("fraction", 0.10)
        assert summarization["truncate_args_settings"] == {
            "trigger": ("fraction", 0.72),
            "keep": ("fraction", 0.10),
        }
    else:
        assert "summarization" not in captured


async def _collect_events(adapter: DeepAgentsAdapter, request: RunRequest):
    return [event async for event in adapter.start(request)]
