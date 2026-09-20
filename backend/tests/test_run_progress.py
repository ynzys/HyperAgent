from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.models import ApprovalDecision, RunStatus, RuntimeEvent
from app.service import RuntimeService
from app.store import Store
from test_tool_run_lifecycle import tool_runtime, wait_for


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
