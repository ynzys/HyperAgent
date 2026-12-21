import asyncio
import importlib
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.models import RunStatus, RuntimeEvent
from app.runtime import EffectiveThreadContext, ManualCompactionResult
from app.service import RuntimeService
from app.store import Store
from app.product import env_name


class BlockingAdapter:
    """A deterministic stream that only ends when RuntimeService cancels its task."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled_run_ids: list[str] = []

    async def start(self, _request):
        self.started.set()
        yield RuntimeEvent(kind="runtime", payload={"phase": "waiting"})
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "Partial reply"})
        await asyncio.Event().wait()

    def cancel_run(self, run_id: str) -> None:
        self.cancelled_run_ids.append(run_id)


class BlockingCancelAdapter:
    """cancel_run blocks in a thread, matching a stuck HTTP/tool close."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancel_entered = threading.Event()
        self.release_cancel = threading.Event()
        self.cancelled_run_ids: list[str] = []

    async def start(self, _request):
        self.started.set()
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "Partial reply"})
        await asyncio.Event().wait()

    def cancel_run(self, run_id: str) -> None:
        self.cancelled_run_ids.append(run_id)
        self.cancel_entered.set()
        self.release_cancel.wait(timeout=30)


class SequencedAdapter:
    """Keep the first Run open long enough to persist and verify a second queued Run."""

    def __init__(self) -> None:
        self.first_started = asyncio.Event()
        self.release_first = asyncio.Event()
        self.prompts: list[str] = []
        self.profiles = []
        self.capability_refs: list[tuple[str, ...]] = []

    async def start(self, request):
        self.prompts.append(request.prompt)
        self.profiles.append(request.profile)
        self.capability_refs.append(request.mcp_capability_refs)
        if request.prompt == "first":
            self.first_started.set()
            await self.release_first.wait()
        yield RuntimeEvent(kind="assistant_delta", payload={"text": f"reply: {request.prompt}"})
        yield RuntimeEvent(kind="completed")


class ErrorThenCompletedAdapter:
    async def start(self, _request):
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "partial reply"})
        yield RuntimeEvent(kind="error", payload={"code": "provider_error", "message": "provider failed"})
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "must not be appended"})
        yield RuntimeEvent(kind="completed")


class CompactingAdapter:
    async def start(self, _request):
        yield RuntimeEvent(kind="context_compacted", payload={"message": "Context compacted automatically. Full chat history is retained."})
        yield RuntimeEvent(kind="context_summary", payload={"summary": "The earlier conversation in one concise summary."})
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "reply after compaction"})
        yield RuntimeEvent(kind="completed")


class DegradedCompactingAdapter:
    async def start(self, _request):
        yield RuntimeEvent(kind="context_compacted", payload={"message": "Context compacted automatically. Full chat history is retained."})
        yield RuntimeEvent(kind="context_summary", payload={"summary": "Previous conversation was too long to summarize."})
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "reply after a degraded compaction"})
        yield RuntimeEvent(kind="completed")


class ManualCompactingAdapter:
    def __init__(self) -> None:
        self.requests = []

    async def compact(self, request):
        self.requests.append(request)
        return ManualCompactionResult(compacted=True, summarized_message_count=3, summary="A concise record of the earlier discussion.")

    async def start(self, _request):
        yield RuntimeEvent(kind="completed")


class EmptySummaryManualCompactingAdapter:
    async def compact(self, _request):
        return ManualCompactionResult(compacted=True, summarized_message_count=3, summary=None)

    async def start(self, _request):
        yield RuntimeEvent(kind="completed")


class CheckpointCompactionAdapter:
    def effective_context(self, _thread_id: str) -> EffectiveThreadContext:
        summary = SimpleNamespace(content="<summary>Recovered checkpoint summary.</summary>")
        return EffectiveThreadContext(
            messages=(summary,),
            message_texts=(summary.content,),
            summarized_message_count=2,
            event_fingerprint=(2, summary.content),
        )


class ThreadDeletingAdapter:
    def __init__(self) -> None:
        self.deleted_thread_ids: list[str] = []

    def delete_thread(self, thread_id: str) -> None:
        self.deleted_thread_ids.append(thread_id)


async def wait_for(predicate, *, timeout: float = 1.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("condition was not reached")
        await asyncio.sleep(0.01)


def runtime_service(tmp_path: Path) -> tuple[RuntimeService, Store, str]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    return RuntimeService(store), store, conversation.id


def test_manual_compaction_persists_a_summary_and_clears_a_legacy_notice_after_the_next_run(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = ManualCompactingAdapter()
        service.adapter = adapter

        result = await service.compact(conversation_id)

        assert result == ManualCompactionResult(
            compacted=True,
            summarized_message_count=3,
            summary="A concise record of the earlier discussion.",
        )
        assert adapter.requests[0].thread_id == store.binding(conversation_id)["thread_id"]
        messages = store.conversation_detail(conversation_id).messages
        notices = [
            message
            for message in messages
            if message.role == "system" and message.content == "Context compacted manually. Full chat history is retained."
        ]
        summaries = [message for message in messages if message.role == "assistant" and message.run_id is None]
        assert len(notices) == 1
        assert [message.content for message in summaries] == ["Conversation summary\n\nA concise record of the earlier discussion."]
        reopened = Store(store.path).conversation_detail(conversation_id)
        assert [message.content for message in reopened.messages if message.role == "system"] == [
            "Context compacted manually. Full chat history is retained."
        ]

        store.create_conversation_system_message(conversation_id, "Context compacted manually. Full chat history is retained.")
        legacy_run = store.begin_run(conversation_id, "legacy auto notice", {"mode": "demo"})[1]
        store.create_system_message(legacy_run.id, "Context compacted. Full chat history is retained.")
        store.mark_run(legacy_run.id, RunStatus.SUCCEEDED)
        _message, run, queued = await service.start(conversation_id, "Continue the discussion")
        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        notices_after_run = [
            message
            for message in store.conversation_detail(conversation_id).messages
            if message.role == "system" and message.content in {
                "Context compacted manually. Full chat history is retained.",
                "Context compacted. Full chat history is retained.",
            }
        ]
        assert notices_after_run == []

    asyncio.run(scenario())


def test_checkpoint_compaction_is_reconciled_after_a_foundation_write_failure(tmp_path: Path, monkeypatch):
    service, store, conversation_id = runtime_service(tmp_path)
    service.adapter = CheckpointCompactionAdapter()
    original_record_compaction = store.record_compaction

    def fail_record_compaction(*_args, **_kwargs):
        raise sqlite3.OperationalError("Foundation SQLite is temporarily unavailable")

    monkeypatch.setattr(store, "record_compaction", fail_record_compaction)
    with pytest.raises(sqlite3.OperationalError, match="temporarily unavailable"):
        service._record_checkpoint_compaction(
            conversation_id,
            store.binding(conversation_id)["thread_id"],
            source="recovered",
        )

    monkeypatch.setattr(store, "record_compaction", original_record_compaction)
    service._reconcile_checkpoint_compactions()
    service._reconcile_checkpoint_compactions()

    summaries = [
        message.content
        for message in store.conversation_detail(conversation_id).messages
        if message.role == "assistant"
    ]
    assert summaries == ["Conversation summary\n\nRecovered checkpoint summary."]


def test_deleting_a_conversation_releases_its_runtime_locks(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = ThreadDeletingAdapter()
        service.adapter = adapter
        thread_id = store.binding(conversation_id)["thread_id"]
        service._locks[conversation_id] = asyncio.Lock()
        service._lifecycle_lock(conversation_id)

        await service.delete_conversation(conversation_id)

        assert adapter.deleted_thread_ids == [thread_id]
        assert conversation_id not in service._locks
        assert conversation_id not in service._lifecycle_locks

    asyncio.run(scenario())


def test_manual_compaction_rejects_a_conversation_with_an_active_run(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = ManualCompactingAdapter()
        service.adapter = adapter
        store.begin_run(conversation_id, "active input", {"mode": "demo"})

        with pytest.raises(RuntimeError, match="active Run"):
            await service.compact(conversation_id)

        assert adapter.requests == []

    asyncio.run(scenario())


def test_cancelled_run_completes_partial_reply_and_stream(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = BlockingAdapter()
        service.adapter = adapter

        _message, run, _queued = await service.start(conversation_id, "keep working")
        await adapter.started.wait()
        await wait_for(
            lambda: any(
                message.run_id == run.id and message.content == "Partial reply"
                for message in store.conversation_detail(conversation_id).messages
            )
        )

        cancelled = await service.cancel(run.id)
        assert cancelled.status == RunStatus.CANCELLED
        await asyncio.sleep(0)

        detail = store.conversation_detail(conversation_id)
        assistant = next(message for message in detail.messages if message.run_id == run.id and message.role == "assistant")
        assert assistant.state == "complete"
        assert assistant.content == "Partial reply\n\nThe Run was cancelled by the user"
        assert adapter.cancelled_run_ids == [run.id]
        assert [event.kind async for event in service.events(run.id)] == ["run.status", "runtime", "assistant_delta", "cancelled"]
        assert run.id not in service._tasks

    asyncio.run(scenario())


def test_cancelling_before_a_task_starts_still_terminates_the_run(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = BlockingAdapter()
        service.adapter = adapter

        _message, run, _queued = await service.start(conversation_id, "cancel immediately")
        cancelled = await service.cancel(run.id)

        assert cancelled.status == RunStatus.CANCELLED
        assert not adapter.started.is_set()
        detail = store.conversation_detail(conversation_id)
        assert not [message for message in detail.messages if message.run_id == run.id and message.role == "assistant"]
        assert [event.kind async for event in service.events(run.id)] == ["cancelled"]

    asyncio.run(scenario())


def test_second_message_is_persisted_and_runs_after_the_active_run(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter

        first_message, first_run, first_queued = await service.start(conversation_id, "first")
        second_message, second_run, second_queued = await service.start(
            conversation_id,
            "second",
            ("mcp:global:publisher",),
        )
        third_message, third_run, third_queued = await service.start(
            conversation_id,
            "third",
            ("mcp:project:ontology", "mcp:global:publisher"),
        )
        await adapter.first_started.wait()

        assert not first_queued
        assert second_queued
        assert third_queued
        assert [message.content for message in store.conversation_detail(conversation_id).messages if message.role == "user"] == ["first", "second", "third"]
        assert (first_run.trigger_message_id, second_run.trigger_message_id) == (first_message.id, second_message.id)
        assert third_run.id != second_run.id
        assert [message.id for message in store.run_input_messages(second_run.id)] == [second_message.id]
        assert [message.id for message in store.run_input_messages(third_run.id)] == [third_message.id]
        assert store.run(second_run.id).status == RunStatus.QUEUED
        assert store.run(second_run.id).capability_snapshot["mcp"]["refs"] == [
            "mcp:global:publisher",
        ]

        adapter.release_first.set()
        await wait_for(lambda: store.run(third_run.id).status == RunStatus.SUCCEEDED)

        detail = store.conversation_detail(conversation_id)
        assert adapter.prompts == ["first", "second", "third"]
        assert adapter.capability_refs[:2] == [(), ("mcp:global:publisher",)]
        assert set(adapter.capability_refs[2]) == {"mcp:project:ontology", "mcp:global:publisher"}
        assert [message.content for message in detail.messages] == ["first", "reply: first", "second", "reply: second", "third", "reply: third"]
        assert [event.kind async for event in service.events(first_run.id)] == ["run.status", "assistant_delta", "completed"]
        assert [event.kind async for event in service.events(second_run.id)] == ["run.status", "assistant_delta", "completed"]

    asyncio.run(scenario())


def test_explicit_cancel_removes_following_queued_messages(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter

        first_message, first_run, _ = await service.start(conversation_id, "first")
        second_message, second_run, second_queued = await service.start(conversation_id, "second")
        third_message, third_run, third_queued = await service.start(conversation_id, "third")
        await adapter.first_started.wait()

        assert second_queued and third_queued
        await service.cancel(first_run.id)
        await asyncio.sleep(0.05)

        assert store.run(first_run.id).status == RunStatus.CANCELLED
        assert store.run(second_run.id).status == RunStatus.CANCELLED
        assert store.run(third_run.id).status == RunStatus.CANCELLED
        assert store.run(second_run.id).error_code == "queued_input_deleted"
        assert store.run(third_run.id).error_code == "queued_input_deleted"
        detail = store.conversation_detail(conversation_id)
        assert [message.content for message in detail.messages if message.role == "user"] == [first_message.content]
        assert second_message.id not in {message.id for message in detail.messages}
        assert third_message.id not in {message.id for message in detail.messages}
        assert adapter.prompts == ["first"]

    asyncio.run(scenario())


def test_failed_queued_run_start_does_not_block_the_following_run(tmp_path: Path, monkeypatch):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter
        _message, first, _queued = await service.start(conversation_id, "first")
        await adapter.first_started.wait()
        second = store.begin_run(conversation_id, "second", service._snapshot(None))[1]
        third = store.begin_run(conversation_id, "third", service._snapshot(None))[1]

        resolve_profile = service._profile_for_run

        def fail_second(run):
            if run.id == second.id:
                raise RuntimeError("profile snapshot is invalid")
            return resolve_profile(run)

        monkeypatch.setattr(service, "_profile_for_run", fail_second)
        adapter.release_first.set()

        await wait_for(lambda: store.run(third.id).status is RunStatus.SUCCEEDED)
        assert store.run(first.id).status is RunStatus.SUCCEEDED
        assert store.run(second.id).status is RunStatus.FAILED
        assert store.run(second.id).error_code == "run_start_failed"
        assert store.run(third.id).status is RunStatus.SUCCEEDED

    asyncio.run(scenario())


def test_worker_initialization_failure_is_terminal_and_next_run_can_start(tmp_path: Path, monkeypatch):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter
        original_threshold = service._auto_compact_threshold_for_run
        failed_run_id: str | None = None

        def fail_first_threshold(run):
            if run.id == failed_run_id:
                raise RuntimeError("failed while preparing worker state")
            return original_threshold(run)

        monkeypatch.setattr(service, "_auto_compact_threshold_for_run", fail_first_threshold)
        _message, failed, _queued = await service.start(conversation_id, "will fail before adapter")
        failed_run_id = failed.id
        await wait_for(lambda: store.run(failed.id).status is RunStatus.FAILED)

        _message, next_run, queued = await service.start(conversation_id, "next run")
        assert not queued
        await wait_for(lambda: store.run(next_run.id).status is RunStatus.SUCCEEDED)
        assert store.run(failed.id).error_code == "service_error"

    asyncio.run(scenario())


def test_error_event_stops_consuming_later_run_events(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        service.adapter = ErrorThenCompletedAdapter()

        _message, run, _queued = await service.start(conversation_id, "fail mid-stream")
        await wait_for(lambda: store.run(run.id).status is RunStatus.FAILED)

        detail = store.conversation_detail(conversation_id)
        assistant = next(message for message in detail.messages if message.run_id == run.id and message.role == "assistant")
        assert assistant.state == "complete"
        assert assistant.content == "partial reply\n\nUnable to continue: provider failed"
        assert "must not be appended" not in assistant.content
        assert [kind for kind, _payload in store.events_for_run(run.id)] == [
            "run.status", "assistant_delta", "error",
        ]

    asyncio.run(scenario())


def test_run_finished_publish_failure_does_not_block_queued_run(tmp_path: Path, monkeypatch):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter
        original_publish = service._publish_run_event
        original_advance = service._start_next_queued_run
        first_run_id: str | None = None
        advance_failures = 0

        def fail_first_finished(kind, event_conversation_id, run_id, status=None):
            if kind == "run.finished" and run_id == first_run_id:
                raise RuntimeError("event subscriber unavailable")
            return original_publish(kind, event_conversation_id, run_id, status)

        async def fail_first_queue_advance(conversation_id):
            nonlocal advance_failures
            if advance_failures == 0:
                advance_failures += 1
                raise RuntimeError("temporary lifecycle lock failure")
            await original_advance(conversation_id)

        monkeypatch.setattr(service, "_publish_run_event", fail_first_finished)
        monkeypatch.setattr(service, "_start_next_queued_run", fail_first_queue_advance)
        _message, first, _queued = await service.start(conversation_id, "first")
        first_run_id = first.id
        await adapter.first_started.wait()
        _message, second, queued = await service.start(conversation_id, "second")
        assert queued

        adapter.release_first.set()
        await asyncio.sleep(0.15)
        await wait_for(lambda: store.run(second.id).status is RunStatus.SUCCEEDED)
        assert store.run(first.id).status is RunStatus.SUCCEEDED

    asyncio.run(scenario())


def test_controlled_access_accepts_mcp_capability_selection(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        _message, run, queued = await service.start(conversation_id, "Use the publisher", ("mcp:global:publisher",))

        assert queued is False
        assert run.capability_snapshot["mcp"] == {
            "version": "mcp_capability_refs.v1",
            "refs": ["mcp:global:publisher"],
        }

    asyncio.run(scenario())


def test_automatic_compaction_persists_its_summary_but_not_a_system_notice(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        service.adapter = CompactingAdapter()

        _message, run, _queued = await service.start(conversation_id, "compact this chat")
        await wait_for(lambda: store.run(run.id).status == RunStatus.SUCCEEDED)
        _next_message, next_run, _next_queued = await service.start(conversation_id, "continue after compaction")
        await wait_for(lambda: store.run(next_run.id).status == RunStatus.SUCCEEDED)

        detail = store.conversation_detail(conversation_id)
        assert not [message for message in detail.messages if message.role == "system"]
        assert [message.content for message in detail.messages] == [
            "compact this chat",
            "Conversation summary\n\nThe earlier conversation in one concise summary.",
            "reply after compaction",
            "continue after compaction",
            "Conversation summary\n\nThe earlier conversation in one concise summary.",
            "reply after compaction",
        ]
        assert [event.kind async for event in service.events(run.id)] == ["run.status", "context_compacted", "context_summary", "assistant_delta", "completed"]

    asyncio.run(scenario())


def test_degraded_automatic_compaction_preserves_the_raw_summary_and_diagnostic_metadata(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        profile = store.save_profile({"name": "Diagnostic", "model": "diagnostic-model"})
        store.set_conversation_model_profile(conversation_id, profile.id, "diagnostic-model")
        store.save_model_capability(profile.id, "diagnostic-model", context_window=64_000)
        store.save_context_settings(0.8)
        service.adapter = DegradedCompactingAdapter()

        _message, run, _queued = await service.start(conversation_id, "compact this chat")
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        detail = store.conversation_detail(conversation_id)
        assert [message.content for message in detail.messages] == [
            "compact this chat",
            "Context compacted automatically, but the summary needs review. Full chat history is retained.",
            "Conversation summary\n\nPrevious conversation was too long to summarize.",
            "reply after a degraded compaction",
        ]
        row = store.conn.execute(
            """SELECT source, summary, summary_status, summary_issue, model_id, context_window, auto_compact_threshold
               FROM compactions WHERE conversation_id = ?""",
            (conversation_id,),
        ).fetchone()
        assert tuple(row) == (
            "automatic",
            "Previous conversation was too long to summarize.",
            "degraded",
            "model_reported_unavailable",
            "diagnostic-model",
            64_000,
            0.8,
        )

    asyncio.run(scenario())


def test_failed_manual_compaction_preserves_its_diagnostic_after_the_next_run(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        service.adapter = EmptySummaryManualCompactingAdapter()

        result = await service.compact(conversation_id)
        assert result.compacted is True
        detail = store.conversation_detail(conversation_id)
        assert [message.content for message in detail.messages] == [
            "Context compacted manually, but no usable summary was produced. Full chat history is retained.",
            "Conversation summary unavailable\n\nNo usable summary was produced.",
        ]
        row = store.conn.execute(
            "SELECT summary, summary_status, summary_issue FROM compactions WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        assert tuple(row) == ("", "failed", "missing_summary")

        _message, run, _queued = await service.start(conversation_id, "continue after the failed compaction")
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)
        system_messages = [message.content for message in store.conversation_detail(conversation_id).messages if message.role == "system"]
        assert system_messages == ["Context compacted manually, but no usable summary was produced. Full chat history is retained."]

    asyncio.run(scenario())
def test_events_wait_for_a_queued_run_to_start(tmp_path: Path):
    async def scenario() -> None:
        service, _store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter

        _first_message, _first_run, _first_queued = await service.start(conversation_id, "first")
        await adapter.first_started.wait()
        _second_message, second_run, second_queued = await service.start(conversation_id, "second")
        assert second_queued

        events_task = asyncio.create_task(_collect_event_kinds(service.events(second_run.id)))
        await asyncio.sleep(0)
        assert not events_task.done()

        adapter.release_first.set()
        assert await asyncio.wait_for(events_task, timeout=1) == ["run.status", "assistant_delta", "completed"]

    asyncio.run(scenario())


def test_multiple_event_subscribers_receive_the_same_persisted_stream(tmp_path: Path):
    async def scenario() -> None:
        service, _store, conversation_id = runtime_service(tmp_path)
        adapter = SequencedAdapter()
        service.adapter = adapter

        _message, run, _queued = await service.start(conversation_id, "first")
        await adapter.first_started.wait()
        first = asyncio.create_task(_collect_event_kinds(service.events(run.id)))
        second = asyncio.create_task(_collect_event_kinds(service.events(run.id)))

        await asyncio.sleep(0.1)
        adapter.release_first.set()

        assert await asyncio.wait_for(first, timeout=1) == ["run.status", "assistant_delta", "completed"]
        assert await asyncio.wait_for(second, timeout=1) == ["run.status", "assistant_delta", "completed"]

    asyncio.run(scenario())


def test_queued_run_keeps_its_profile_after_profile_changes(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        profile = store.save_profile(
            {
                "name": "Original",
                "model": "original-model",
                "base_url": "https://original.example.test/v1",
                "temperature": 0.7,
                "request_protocol": "responses",
                "transport_mode": "proxy",
                "proxy_url": "http://proxy.example.test:8080",
            }
        )
        store.set_conversation_model_profile(conversation_id, profile.id, "bound-model")
        adapter = SequencedAdapter()
        service.adapter = adapter

        _first_message, _first_run, _first_queued = await service.start(conversation_id, "first")
        await adapter.first_started.wait()
        _second_message, second_run, second_queued = await service.start(conversation_id, "second")
        assert second_queued

        store.save_profile(
            {
                "id": profile.id,
                "name": "Changed",
                "model": "changed-model",
                "base_url": "https://changed.example.test/v1",
                "temperature": 0.1,
                "request_protocol": "chat_completions",
                "transport_mode": "direct",
            }
        )
        with pytest.raises(RuntimeError, match="active Run"):
            store.delete_profile(profile.id)

        adapter.release_first.set()
        await wait_for(lambda: store.run(second_run.id).status == RunStatus.SUCCEEDED)

        queued_profile = adapter.profiles[1]
        assert queued_profile.name == "Original"
        assert queued_profile.model == "bound-model"
        assert queued_profile.base_url == "https://original.example.test/v1"
        assert queued_profile.temperature == 0.7
        assert queued_profile.request_protocol.value == "responses"
        assert queued_profile.proxy_url == "http://proxy.example.test:8080"

    asyncio.run(scenario())


async def _collect_event_kinds(events) -> list[str]:
    return [event.kind async for event in events]


def test_cancel_endpoint_rejects_missing_and_finished_runs(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(f"/projects/{project['id']}/conversations").json()
    _message, run = main.store.begin_run(conversation["id"], "already done", {"mode": "demo"})
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)

    assert client.post("/runs/missing/cancel").status_code == 404
    assert client.post(f"/runs/{run.id}/cancel").status_code == 409
    assert client.get("/runs/missing/events").status_code == 404


def test_cancel_returns_when_adapter_close_blocks(tmp_path: Path):
    async def scenario() -> None:
        service, store, conversation_id = runtime_service(tmp_path)
        adapter = BlockingCancelAdapter()
        service.adapter = adapter
        service._CANCEL_JOIN_TIMEOUT_SECONDS = 0.05

        _message, run, _queued = await service.start(conversation_id, "keep working")
        await adapter.started.wait()
        await wait_for(
            lambda: any(
                message.run_id == run.id and message.content == "Partial reply"
                for message in store.conversation_detail(conversation_id).messages
            )
        )

        started = time.perf_counter()
        cancelled = await service.cancel(run.id)
        elapsed = time.perf_counter() - started
        adapter.release_cancel.set()

        assert cancelled.status == RunStatus.CANCELLED
        assert elapsed < 1.0
        assert adapter.cancel_entered.wait(timeout=1)
        assert adapter.cancelled_run_ids == [run.id]
        assert store.run(run.id).status == RunStatus.CANCELLED

    asyncio.run(scenario())
