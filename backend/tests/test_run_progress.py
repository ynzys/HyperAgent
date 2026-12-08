from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.models import ApprovalDecision, RunStatus, RuntimeEvent
from app.service import RuntimeService
from app.store import Store
from test_tool_run_lifecycle import tool_runtime, wait_for


def _running_run_for_events(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store)
    _, run = store.begin_run(conversation.id, "hello", {}, {})
    store.mark_run(run.id, RunStatus.RUNNING)
    store.add_event(run.id, "run.status", {"status": "running"})
    return store, service, run


@pytest.mark.parametrize("first_kind", ["assistant_delta", "assistant_reasoning", "tool.started"])
def test_running_status_is_durable_before_adapter_output(tmp_path: Path, first_kind: str):
    async def scenario():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(tmp_path / "state.sqlite3")
        project = store.open_project(str(workspace))
        conversation = store.create_conversation(project.id)
        service = RuntimeService(store)
        release = asyncio.Event()
        entered = asyncio.Event()

        class Adapter:
            def effective_context(self, _thread_id):
                return None

            async def start(self, request):
                entered.set()
                await release.wait()
                yield RuntimeEvent(kind=first_kind, payload={"text": "hello"})
                yield RuntimeEvent(kind="completed")

        service.adapter = Adapter()
        _, run, _ = await service.start(conversation.id, "hello")
        await asyncio.wait_for(entered.wait(), timeout=5)
        try:
            rows = store.events_after(run.id, 0)
            assert rows[0][1:] == ("run.status", {
                "version": "run_event.v1", "run_id": run.id, "status": "running",
            })
            assert store.run(run.id).status == RunStatus.RUNNING
            stream = service.events(run.id)
            event = await anext(stream)
            assert event.kind == "run.status"
            assert event.sequence == rows[0][0]
            await stream.aclose()
        finally:
            release.set()
        await wait_for(lambda: store.run(run.id).status == RunStatus.SUCCEEDED)
        replay = [event async for event in service.events(run.id, after_sequence=rows[0][0])]
        assert replay[0].kind == first_kind
        assert all(event.kind != "run.status" for event in replay)
        reopened = Store(tmp_path / "state.sqlite3")
        assert reopened.events_after(run.id, 0)[0] == rows[0]

    asyncio.run(scenario())


def test_approval_resume_emits_a_new_ordered_running_status(tmp_path: Path):
    async def scenario():
        service, store, _, conversation, _ = tool_runtime(tmp_path)
        _, run, _ = await service.start(conversation.id, "Read the project")
        await wait_for(lambda: store.run(run.id).status == RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]
        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status == RunStatus.SUCCEEDED)
        kinds = [kind for kind, _ in store.events_for_run(run.id)]
        status_indices = [i for i, kind in enumerate(kinds) if kind == "run.status"]
        assert len(status_indices) == 2
        assert status_indices[0] < kinds.index("approval_required")
        assert kinds.index("approval_resolved") < status_indices[1] < kinds.index("completed")

    asyncio.run(scenario())


def test_run_event_notifications_wake_all_subscribers_after_commit(tmp_path: Path):
    async def scenario():
        store, service, run = _running_run_for_events(tmp_path)
        streams = [service.events(run.id), service.events(run.id)]
        try:
            first = await asyncio.gather(*(anext(stream) for stream in streams))
            assert all(event.kind == "run.status" for event in first)
            pending = [asyncio.create_task(anext(stream)) for stream in streams]
            await asyncio.sleep(0)

            await asyncio.to_thread(store.add_event, run.id, "assistant_delta", {"text": "hello"})

            received = await asyncio.wait_for(asyncio.gather(*pending), timeout=0.2)
            assert all(event.kind == "assistant_delta" for event in received)
            assert all(event.sequence == received[0].sequence for event in received)
        finally:
            for stream in streams:
                await stream.aclose()
            await service.shutdown()
            store.close()

    asyncio.run(scenario())


def test_run_event_notification_is_not_lost_between_read_and_wait(tmp_path: Path, monkeypatch):
    async def scenario():
        store, service, run = _running_run_for_events(tmp_path)
        stream = service.events(run.id)
        try:
            first = await anext(stream)
            assert first.kind == "run.status"

            original_events_after = store.events_after
            injected = False
            read_completed = asyncio.Event()

            def add_event_after_empty_read(run_id: str, after_sequence: int):
                nonlocal injected
                rows = original_events_after(run_id, after_sequence)
                if run_id == run.id and after_sequence == first.sequence and not rows and not injected:
                    injected = True
                    store.add_event(run.id, "assistant_delta", {"text": "hello"})
                    read_completed.set()
                return rows

            monkeypatch.setattr(store, "events_after", add_event_after_empty_read)
            pending = asyncio.create_task(anext(stream))
            await asyncio.sleep(0)
            store._wake_run_event_waiters(run.id)
            await asyncio.wait_for(read_completed.wait(), timeout=0.2)
            assert injected
            event = await asyncio.wait_for(pending, timeout=0.2)
            assert event.kind == "assistant_delta"
            assert event.sequence == first.sequence + 1
        finally:
            await stream.aclose()
            await service.shutdown()
            store.close()

    asyncio.run(scenario())
