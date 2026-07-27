import asyncio
import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.models import RunStatus, RuntimeEvent
from app.service import RuntimeService
from app.store import Store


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


class SequencedAdapter:
    """Keep the first Run open long enough to persist and verify a second queued Run."""

    def __init__(self) -> None:
        self.first_started = asyncio.Event()
        self.release_first = asyncio.Event()
        self.prompts: list[str] = []
        self.profiles = []

    async def start(self, request):
        self.prompts.append(request.prompt)
        self.profiles.append(request.profile)
        if request.prompt == "first":
            self.first_started.set()
            await self.release_first.wait()
        yield RuntimeEvent(kind="assistant_delta", payload={"text": f"reply: {request.prompt}"})
        yield RuntimeEvent(kind="completed")


async def wait_for(predicate) -> None:
    for _ in range(50):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition was not reached")


def runtime_service(tmp_path: Path) -> tuple[RuntimeService, Store, str]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    return RuntimeService(store), store, conversation.id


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
        assert assistant.content == "Partial reply\n\nThe Run was cancelled before it completed."
        assert adapter.cancelled_run_ids == [run.id]
        assert [event.kind async for event in service.events(run.id)] == ["runtime", "assistant_delta", "cancelled"]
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
        second_message, second_run, second_queued = await service.start(conversation_id, "second")
        third_message, third_run, third_queued = await service.start(conversation_id, "third")
        await adapter.first_started.wait()

        assert not first_queued
        assert second_queued
        assert third_queued
        assert [message.content for message in store.conversation_detail(conversation_id).messages if message.role == "user"] == ["first", "second", "third"]
        assert (first_run.trigger_message_id, second_run.trigger_message_id) == (first_message.id, second_message.id)
        assert third_run.id == second_run.id
        assert [message.id for message in store.run_input_messages(second_run.id)] == [second_message.id, third_message.id]
        assert store.run(second_run.id).status == RunStatus.QUEUED

        adapter.release_first.set()
        await wait_for(lambda: store.run(second_run.id).status == RunStatus.SUCCEEDED)

        detail = store.conversation_detail(conversation_id)
        merged_prompt = (
            "The following messages were sent consecutively as additions to one request. "
            "Treat later messages as clarifications and answer them together.\n\n"
            "Message 1:\nsecond\n\nMessage 2:\nthird"
        )
        assert adapter.prompts == ["first", merged_prompt]
        assert [message.content for message in detail.messages] == ["first", "reply: first", "second", "third", f"reply: {merged_prompt}"]
        assert [event.kind async for event in service.events(first_run.id)] == ["assistant_delta", "completed"]
        assert [event.kind async for event in service.events(second_run.id)] == ["assistant_delta", "completed"]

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
        assert await asyncio.wait_for(events_task, timeout=1) == ["assistant_delta", "completed"]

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

        assert await asyncio.wait_for(first, timeout=1) == ["assistant_delta", "completed"]
        assert await asyncio.wait_for(second, timeout=1) == ["assistant_delta", "completed"]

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
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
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
