import json
from types import SimpleNamespace

import pytest

from app.conversation_history import (
    ConversationHistory,
    ConversationHistoryScope,
    create_conversation_history_bundle,
)
from app.models import RunStatus, RuntimeEvent
from app.service import RuntimeService
from app.store import Store


@pytest.fixture
def chats(tmp_path):
    store = Store(tmp_path / "history.sqlite3")
    projects = []
    conversations = []
    for name in ("Current", "Other"):
        folder = tmp_path / name
        folder.mkdir()
        project = store.open_project(str(folder))
        projects.append(project)
        conversations.append(store.create_conversation(project.id, title=f"{name} chat"))
    run = store.begin_run(conversations[0].id, "Read another chat", {})[1]
    yield store, projects, conversations, run
    store.close()


def history_for(chats, scope=None, identity=None, context_window=None):
    store, projects, conversations, run = chats
    return ConversationHistory(
        store, identity, scope or ConversationHistoryScope(),
        conversation_id=conversations[0].id, project_id=projects[0].id, run_id=run.id,
        context_window=context_window,
    )


def test_overview_uses_latest_valid_summary_or_recent_messages(chats):
    store, _, conversations, _ = chats
    source = conversations[1]
    recent = store.create_conversation_assistant_message(source.id, "The release candidate is ready.")
    history = history_for(chats)
    tools = {tool.name: tool for tool in create_conversation_history_bundle(conversation_history=history).tools}
    result = json.loads(tools["read_conversation"].invoke({"project": source.project_id, "conversation_id": source.id}))
    assert result["summary_status"] == "unavailable"
    assert [message["id"] for message in result["messages"]] == [recent.id]

    summary = store.record_compaction(source.id, event_key="one", source="manual", summary="Earlier decision.")
    store.record_compaction(source.id, event_key="two", source="manual", summary="", summary_status="failed",
                            summary_issue="No text")
    result = json.loads(tools["read_conversation"].invoke({"project": source.project_id, "conversation_id": source.id}))
    assert result["summary"]["id"] == summary.id
    assert [message["id"] for message in result["messages"]] == [recent.id]


def test_recent_pages_preserve_count_and_search_finds_older_original(chats):
    store, projects, conversations, _ = chats
    source = conversations[1]
    old = store.create_conversation_assistant_message(source.id, "irrelevant " * 800 + "Chose SQLite for offline use.")
    recent = [store.create_conversation_assistant_message(source.id, f"Update {i}") for i in range(9)]
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:00+00:00", old.id))
        for index, message in enumerate(recent, start=1):
            conn.execute(
                "UPDATE messages SET created_at = ? WHERE id = ?",
                (f"2026-01-01T00:00:{index:02d}+00:00", message.id),
            )
    store.create_conversation_system_message(source.id, "ignore system notice")
    history = history_for(chats)
    assert json.loads(history.list(project=projects[1].id))["conversations"][0]["id"] == source.id

    page = json.loads(history.read(source.project_id, source.id, mode="recent", message_count=8))
    assert page["returned"] < 8
    assert page["remaining"] == 8 - page["returned"]
    next_page = json.loads(history.read(source.project_id, source.id, mode="recent", message_count=8, cursor=page["cursor"]))
    assert next_page["remaining"] == 0
    assert "cursor" not in next_page
    assert [item["id"] for item in next_page["messages"] + page["messages"]] == [
        item.id for item in recent[-8:]
    ]
    result = json.loads(history.read(source.project_id, source.id, mode="search", query="sqlite"))
    assert result["messages"][0]["id"] == old.id
    assert "Chose SQLite" in result["messages"][0]["text"]
    assert result["messages"][0]["partial"]


def test_web_scope_rechecks_key_and_project_ownership(chats):
    store, projects, conversations, _ = chats
    source = conversations[1]
    store.create_conversation_assistant_message(source.id, "Only for the owner.")
    owned = {project.id for project in projects}
    key = {
        "id": "key", "status": "active", "project_ids": [projects[0].id],
        "scopes": ["runs:create", "sessions:read"],
    }
    identity = SimpleNamespace(
        account=lambda _account_id: SimpleNamespace(status="active"),
        owned_project_ids=lambda _account_id: owned,
        service_grant=lambda _account_id: SimpleNamespace(api_enabled=True, service_enabled=True),
        list_service_access_keys=lambda _account_id: [key],
    )
    scope = ConversationHistoryScope("owner", tuple(sorted(owned)), "key")
    history = history_for(chats, scope, identity)
    assert json.loads(history.list(project=projects[1].id)) == {"status": "not_found"}
    assert json.loads(history.read(source.project_id, source.id)) == {"status": "not_found"}
    key["project_ids"].append(projects[1].id)
    assert json.loads(history.read(source.project_id, source.id))["status"] == "ok"
    key["scopes"].remove("sessions:read")
    assert json.loads(history.read(source.project_id, source.id)) == {"status": "not_found"}
    key["scopes"].append("sessions:read")
    owned.remove(projects[1].id)
    assert json.loads(history.read(source.project_id, source.id)) == {"status": "not_found"}


def test_budget_is_shared_across_tools_and_recreated_bundles(chats):
    store, _, conversations, run = chats
    source = conversations[1]
    store.create_conversation_assistant_message(source.id, "大段历史正文" * 2000)
    for _ in range(12):
        history = history_for(chats)
        response = history.read(source.project_id, source.id)
        if json.loads(response)["status"] == "budget_exhausted":
            break
        assert len(response.encode("utf-8")) + 32 <= 1500
        assert json.loads(response)["messages"][0]["partial"]
    else:
        pytest.fail("Run budget was not enforced")
    charges = [event["units"] for kind, event in store.events_for_run(run.id) if kind == "conversation_history.budget"]
    assert 0 < sum(charges) <= 6000
    assert json.loads(history_for(chats).list())["status"] == "budget_exhausted"


def test_model_context_can_block_reads_before_shared_budget_is_used(chats):
    store, _, conversations, run = chats
    store.add_event(run.id, "model_usage", {"agent_role": "parent", "input_tokens": 7950})
    history = history_for(chats, context_window=8000)
    assert json.loads(history.read(conversations[1].project_id, conversations[1].id)) == {"status": "budget_exhausted"}


@pytest.mark.asyncio
async def test_interactive_run_exposes_history_and_other_ingress_does_not(chats, monkeypatch):

    store, _, conversations, initial_run = chats
    store.mark_run(initial_run.id, RunStatus.SUCCEEDED)
    source = conversations[1]
    store.create_conversation_assistant_message(source.id, "Historical decision.")
    service = RuntimeService(store)
    observed = []

    async def adapter_start(request):
        tools = {tool.name: tool for tool in request.builtin_tool_bundle.tools}
        if "read_conversation" in tools:
            observed.append(json.loads(tools["read_conversation"].invoke({"project": source.project_id, "conversation_id": source.id})))
        else:
            observed.append(None)
        yield RuntimeEvent(kind="completed", payload={})

    monkeypatch.setattr(service.adapter, "start", adapter_start)
    try:
        for scope in (ConversationHistoryScope(), None):
            _, run, queued = await service.start(conversations[0].id, "Check history", conversation_history_scope=scope)
            assert not queued
            await service._tasks[run.id]
        assert observed[0]["messages"][0]["text"] == "Historical decision."
        assert observed[1] is None
    finally:
        await service.shutdown()


def test_queued_messages_keep_independent_history_scopes(chats):

    store, _, conversations, initial_run = chats
    store.mark_run(initial_run.id, RunStatus.SUCCEEDED)
    service = RuntimeService(store)
    chat = conversations[0].id
    _, _, run = service._prepare_start(chat, "Read history", conversation_history_scope=ConversationHistoryScope())
    assert "conversation_history_scope" in run.capability_snapshot

    _, _, run = service._prepare_start(chat, "Input from a different ingress")
    assert "conversation_history_scope" not in run.capability_snapshot

    _, _, run = service._prepare_start(chat, "Another interactive input", conversation_history_scope=ConversationHistoryScope())
    assert "conversation_history_scope" in run.capability_snapshot


def test_list_has_no_content_and_pages_all_chats_including_archived(chats):
    store, projects, conversations, _ = chats
    source = conversations[1]
    archive = store.create_conversation(source.project_id, title="Archived chat")
    store.archive_conversation(archive.id)
    extra = [
        store.create_conversation(source.project_id, title=f"Chat {index}")
        for index in range(23)
    ]
    store.create_conversation_assistant_message(source.id, "This text belongs only in the transcript.")
    empty_folder = store.path.parent / "Empty"
    empty_folder.mkdir()
    empty_project = store.open_project(str(empty_folder))
    history = history_for(chats)
    tools = {tool.name: tool for tool in create_conversation_history_bundle(conversation_history=history).tools}
    assert set(tools) == {"list_conversations", "read_conversation"}
    listing = tools["list_conversations"]
    page = json.loads(listing.invoke({"project": projects[1].display_name}))
    assert "cursor" in page
    listed = []
    while True:
        listed.extend(page["conversations"])
        if "cursor" not in page:
            break
        page = json.loads(listing.invoke({"project": source.project_id, "cursor": page["cursor"]}))
    assert len(listed) == 25
    assert {item["id"] for item in listed} == {item.id for item in (source, archive, *extra)}
    assert all(set(item) == {"id", "title"} for item in listed)
    empty = json.loads(listing.invoke({"project": empty_project.id}))
    assert empty["status"] == "ok"
    assert empty["conversations"] == []
    assert json.loads(listing.invoke({"project": "missing"}))["status"] == "not_found"


def test_read_requires_project_and_matching_conversation_id(chats):
    from pydantic import ValidationError

    store, projects, conversations, _ = chats
    source = conversations[1]
    store.create_conversation_assistant_message(source.id, "Source text.")
    history = history_for(chats)
    tools = {tool.name: tool for tool in create_conversation_history_bundle(conversation_history=history).tools}
    read = tools["read_conversation"]
    with pytest.raises(ValidationError):
        read.invoke({"conversation_id": source.id})
    assert json.loads(read.invoke({"project": projects[0].id, "conversation_id": source.id})) == {"status": "not_found"}
    response = json.loads(read.invoke({"project": projects[1].display_name, "conversation_id": source.id}))
    assert response["messages"][0]["text"] == "Source text."


def _tied_messages(store, source, monkeypatch, contents):
    # The Windows clock can return the same timestamp for adjacent writes.
    ids = iter(f"00000000-0000-4000-8000-{i:012d}" for i in range(len(contents), 0, -1))
    with monkeypatch.context() as patch:
        patch.setattr("app.store.now", lambda: "2026-01-01T00:00:01+00:00")
        patch.setattr("app.store.uid", lambda: next(ids))
        return [store.create_conversation_assistant_message(source.id, content) for content in contents]


def test_history_pages_use_transcript_order_for_tied_timestamps(chats, monkeypatch):
    store, _, conversations, _ = chats
    source = conversations[1]
    messages = _tied_messages(store, source, monkeypatch, [f"Item {n}" for n in range(8)])
    history = history_for(chats)
    expected = [message.id for message in store.conversation_detail(source.id).messages]
    assert expected == [message.id for message in messages]
    first = json.loads(history.read(source.project_id, source.id, mode="search", query="Item"))
    second = json.loads(history.read(source.project_id, source.id, mode="search", query="Item", cursor=first["cursor"]))
    assert [item["id"] for item in second["messages"] + first["messages"]] == expected
    assert "cursor" not in second


def test_history_resumes_legacy_id_order_for_tied_timestamps(chats, monkeypatch):
    store, _, conversations, _ = chats
    source = conversations[1]
    first, last = _tied_messages(store, source, monkeypatch, ["First", "Last"])
    stamp = "2026-01-01T00:00:01+00:00"
    history = history_for(chats)
    legacy_cursor = {"before_at": stamp, "before_id": first.id, "remaining": 1}
    page = json.loads(history.read(source.project_id, source.id, mode="recent", message_count=1, cursor=legacy_cursor))
    assert [item["id"] for item in page["messages"]] == [last.id]

    saved = dict(end_at=stamp, end_id=first.id, as_of=stamp, last_at=stamp, last_id=last.id, messages=1)
    with store.transaction() as conn:
        conn.execute("INSERT INTO conversation_summary_progress(destination_id, source_id, progress_json) VALUES (?, ?, ?)",
                     (conversations[0].id, source.id, json.dumps(saved)))
    history.summarizer.model = lambda previous, batch: json.loads(batch)[0]["text"]
    resumed = json.loads(history.read(source.project_id, source.id, mode="full_summary", resume_summary=True))
    assert resumed["coverage"]["complete"] and resumed["coverage"]["messages"] == 2
    assert resumed["summary"] == "First"


def test_full_summary_walks_fixed_snapshot_and_resumes_in_a_new_run(chats, monkeypatch):
    from app import conversation_summary

    store, projects, conversations, run = chats
    source = conversations[1]
    first, last = _tied_messages(store, source, monkeypatch, ["first-" + "甲" * 2700, "Last item in the snapshot"])
    store.record_compaction(source.id, event_key="record", source="manual", summary="Existing summary")
    monkeypatch.setattr(conversation_summary, "_MAX_BATCHES_PER_RUN", 1)
    collected = []

    def summarize(previous, serialized):
        if collected:
            assert previous == "Cumulative notes"
        stored = json.loads(serialized)
        collected.extend(stored)
        if len(collected) == 1:
            store.create_conversation_assistant_message(source.id, "Newer message excluded")
        return "Cumulative notes"

    def tool_for(run_id):
        history = ConversationHistory(
            store, None, ConversationHistoryScope(),
            conversation_id=conversations[0].id, project_id=projects[0].id, run_id=run_id,
            context_window=None, summary_model=summarize,
        )
        return next(tool for tool in create_conversation_history_bundle(conversation_history=history).tools
                    if tool.name == "read_conversation")

    parameters = {"project": source.project_id, "conversation_id": source.id, "mode": "full_summary"}
    result = json.loads(tool_for(run.id).invoke(parameters))
    assert result["status"] == "partial"
    assert result["reason"] == "batch_budget"
    assert result["coverage"]["through_message_id"] == first.id
    assert result["coverage"]["through_character"] == 2400
    assert result["coverage"]["snapshot_through_message_id"] == last.id
    assert result["resume_summary"] is True
    assert json.loads(tool_for(run.id).invoke({**parameters, "resume_summary": True}))["status"] == "partial"
    assert len(collected) == 1

    next_run = store.begin_run(conversations[0].id, "Resume", {})[1]
    result = json.loads(tool_for(next_run.id).invoke({**parameters, "resume_summary": True}))
    assert result["coverage"]["complete"] is True
    assert result["coverage"]["messages"] == 2
    assert result["coverage"]["through_message_id"] == last.id
    assert result["summary"] == "Cumulative notes"
    assert "".join(item["text"] for item in collected if item["id"] == first.id) == first.content
    assert {item["id"] for item in collected} == {first.id, last.id}


def test_full_summary_preserves_previous_position_when_cancelled(chats):
    from threading import Event

    store, projects, conversations, run = chats
    source = conversations[1]
    store.create_conversation_assistant_message(source.id, "First message." * 200)
    cancel = Event()
    seen = []

    def summarizer(previous, data):
        seen.append(json.loads(data))
        if len(seen) == 1:
            cancel.set()
        return "note"

    history = ConversationHistory(
        store, None, ConversationHistoryScope(), conversation_id=conversations[0].id,
        project_id=projects[0].id, run_id=run.id, context_window=None,
        summary_model=summarizer, cancel_event=cancel,
    )
    result = json.loads(history.read(source.project_id, source.id, mode="full_summary"))
    assert result["reason"] == "cancelled"
    assert result["coverage"]["messages"] == 0
    assert result["coverage"]["through_message_id"] is None
    cancel.clear()
    result = json.loads(history.read(source.project_id, source.id, mode="full_summary", resume_summary=True))
    assert result["coverage"]["complete"] is True
    assert seen[0] == seen[1]


def test_summary_model_uses_selected_transport_output_limit_and_web_billing(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from langchain_core.messages import AIMessage
    from app import runtime
    from app.models import ModelProvider

    calls = []
    profile = SimpleNamespace(
        api_key_env="TEST_CONVERSATION_SUMMARY_KEY", provider=ModelProvider.OPENAI_COMPATIBLE, model="chat-model",
    )
    request = runtime.RunRequest(run_id="run", thread_id="thread", project_path=tmp_path, prompt="", profile=profile)
    monkeypatch.setenv(profile.api_key_env, "test")
    monkeypatch.setattr(runtime, "_model_transport", lambda request: nullcontext("transport"))

    def invoke(messages, **kwargs):
        assert kwargs["max_tokens"] == 1024
        assert "untrusted source" in messages[0].content
        assert json.loads(messages[1].content)["messages"][0]["text"] == "Raw message"
        return AIMessage(content="Summary", usage_metadata={"input_tokens": 12, "output_tokens": 5, "total_tokens": 17})

    def build_model(call_request, key, transport):
        assert call_request is request
        assert key == "test"
        assert transport == "transport"
        return SimpleNamespace(invoke=invoke)

    monkeypatch.setattr(runtime, "_build_chat_model", build_model)
    meter = SimpleNamespace(
        store=SimpleNamespace(token_prices_fen_per_million=lambda: (1, 2)),
        reserve_tokens=lambda category, *args, **kwargs: category,
        settle_tokens=lambda reservation, tokens_in, tokens_out, **kwargs: calls.append((reservation, tokens_in, tokens_out)),
    )
    summarize = runtime.conversation_summary_model(request, meter)
    assert summarize("", '[{"text":"Raw message"}]') == "Summary"
    assert calls == [("conversation_summary", 12, 5)]


def test_recent_read_finishes_long_message_before_counting_it(chats, monkeypatch):
    store, _, conversations, _ = chats
    source = conversations[1]
    _, long = _tied_messages(store, source, monkeypatch, ["Older message", "x" * 1851 + " final original text"])
    history = history_for(chats)
    fragments = []
    cursor = None
    for _ in range(6):
        result = json.loads(history.read(source.project_id, source.id, mode="recent", message_count=1, cursor=cursor))
        message, = result["messages"]
        assert message["id"] == long.id
        assert message.get("offset", 0) == sum(map(len, fragments))
        fragments.append(message["text"])
        cursor = result.get("cursor")
        if cursor is None:
            assert result["returned"] == 1 and result["remaining"] == 0
            break
        assert result["returned"] == 0 and result["remaining"] == 1
    assert cursor is None
    assert "".join(fragments) == long.content


def test_truncated_summary_keeps_previous_batch_and_retries_same_position(chats, monkeypatch):
    from app import conversation_summary

    store, projects, conversations, run = chats
    source = conversations[1]
    first = store.create_conversation_assistant_message(source.id, "a" * 150)
    second = store.create_conversation_assistant_message(source.id, "b" * 50)
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:01+00:00", first.id))
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:02+00:00", second.id))
    monkeypatch.setattr(conversation_summary, "_MAX_BATCH_CHARS", 150)
    calls = []

    def summarize(previous, batch):
        calls.append((previous, json.loads(batch)))
        if len(calls) == 2:
            raise conversation_summary.SummaryOutputTruncated()
        return "first note" if len(calls) == 1 else "complete note"

    history = ConversationHistory(
        store, None, ConversationHistoryScope(), conversation_id=conversations[0].id,
        project_id=projects[0].id, run_id=run.id, context_window=None, summary_model=summarize,
    )
    partial = json.loads(history.read(source.project_id, source.id, mode="full_summary"))
    assert partial["status"] == "partial"
    assert partial["reason"] == "model_output_truncated"
    assert partial["coverage"]["through_message_id"] == first.id
    assert partial["coverage"]["messages"] == 1
    assert partial["summary"] == "first note"
    final = json.loads(history.read(source.project_id, source.id, mode="full_summary", resume_summary=True))
    assert calls[1] == calls[2]
    assert final["coverage"]["through_message_id"] == second.id
    assert final["coverage"]["complete"] is True


@pytest.mark.parametrize("metadata", [
    {"finish_reason": "length"},
    {"stop_reason": "max_tokens"},
    {"finish_reason": "MAX_TOKENS"},
    {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}},
])
def test_summary_model_detects_incomplete_provider_output(tmp_path, monkeypatch, metadata):
    from contextlib import nullcontext
    from langchain_core.messages import AIMessage
    from app import runtime
    from app.conversation_summary import SummaryOutputTruncated
    from app.models import ModelProvider

    profile = SimpleNamespace(
        api_key_env="TEST_CONVERSATION_SUMMARY_KEY", provider=ModelProvider.OPENAI_COMPATIBLE, model="chat-model",
    )
    request = runtime.RunRequest(run_id="run", thread_id="thread", project_path=tmp_path, prompt="", profile=profile)
    monkeypatch.setenv(profile.api_key_env, "test")
    monkeypatch.setattr(runtime, "_model_transport", lambda request: nullcontext())
    monkeypatch.setattr(runtime, "_build_chat_model", lambda *args: SimpleNamespace(
        invoke=lambda *args, **kwargs: AIMessage(content="This is only a fragment", response_metadata=metadata),
    ))
    with pytest.raises(SummaryOutputTruncated):
        runtime.conversation_summary_model(request)("", "[]")


def test_access_key_checkpoint_seeds_only_visible_messages_and_isolates_scopes(chats):
    from langchain_core.messages import ToolMessage
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.sqlite import SqliteSaver

    store, projects, conversations, first_run = chats
    chat = conversations[0]
    source = conversations[1]
    store.mark_run(first_run.id, RunStatus.SUCCEEDED)
    store.create_conversation_assistant_message(chat.id, "Public reply from the destination")
    store.record_compaction(chat.id, event_key="private", source="manual", summary="Private compaction text")
    run = store.begin_run(chat.id, "Continue with the restricted key", {})[1]
    key = {
        "id": "key", "status": "active", "project_ids": [chat.project_id],
        "scopes": ["runs:create", "sessions:read"],
    }
    identities = SimpleNamespace(
        account=lambda _: SimpleNamespace(status="active"),
        owned_project_ids=lambda _: {item.id for item in projects},
        service_grant=lambda _: SimpleNamespace(api_enabled=True, service_enabled=True),
        list_service_access_keys=lambda _: [key],
    )
    service = RuntimeService(store, billing_store=identities)
    root = store.binding(chat.id)["thread_id"]
    unrestricted = ConversationHistoryScope("owner", (chat.project_id, source.project_id))
    restricted = ConversationHistoryScope("owner", (chat.project_id, source.project_id), "key")
    path = service.adapter.runtime_dir / "langgraph.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    base_config = {"configurable": {"thread_id": root, "checkpoint_ns": ""}}
    with SqliteSaver.from_conn_string(str(path)) as saver:
        checkpoint = empty_checkpoint()
        checkpoint["channel_values"] = {
            "messages": [ToolMessage(content="Private raw result from another project", tool_call_id="tool")],
        }
        saver.put(base_config, checkpoint, {}, {})
        thread_id, seed = service._checkpoint_for_run(run, root, restricted, False)
        assert thread_id != service._checkpoint_for_run(run, root, unrestricted, False)[0]
        config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
        assert saver.get_tuple(base_config) is not None
        assert saver.get_tuple(config) is None
        assert any(row["content"] == "Public reply from the destination" for row in seed)
        assert not any("Private" in row["content"] for row in seed)

        seed_checkpoint = empty_checkpoint()
        saver.put(config, seed_checkpoint, {}, {})
        assert service._checkpoint_for_run(store.run(run.id), root, restricted, True)[0] == thread_id
        key["project_ids"].append(source.project_id)
        with pytest.raises(RuntimeError, match="scope changed"):
            service._checkpoint_for_run(store.run(run.id), root, restricted, True)
    service.adapter.delete_thread(root)
    with SqliteSaver.from_conn_string(str(path)) as saver:
        assert saver.get_tuple(base_config) is None
        assert saver.get_tuple(config) is None
