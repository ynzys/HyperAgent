import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import app.service as service_module
from app.models import ApprovalDecision, RunStatus, RuntimeEvent
from test_tool_run_lifecycle import tool_runtime, wait_for


@pytest.mark.parametrize("terminal", ["tool.completed", "tool.failed"])
def test_delegate_logs_survive_approval_resume(tmp_path, monkeypatch, terminal):
    current_time = datetime(2026, 9, 8, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current_time

    monkeypatch.setattr(service_module, "datetime", Clock)
    service, store, _, conversation, _ = tool_runtime(tmp_path)

    class Adapter:
        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            yield RuntimeEvent(kind="runtime", payload={"phase": "building"})
            for _ in range(2):
                yield RuntimeEvent(kind="runtime", payload={"phase": "agent_loaded", "name": "designer", "mode": "delegate"})
            yield RuntimeEvent(kind="tool.started", payload={"tool_call_id": "task-1", "tool": {"name": "task"}})
            if request.resume is None:
                yield RuntimeEvent(kind="tool_interrupt", payload={"interrupt_id": "approval-1", "interrupt": {
                    "action_requests": [{"name": "write_file", "args": {"file_path": "/index.html", "content": "html"}}],
                }})
                return
            yield RuntimeEvent(kind=terminal, payload={"tool_call_id": "task-1", "tool": {"name": "task"}, "duration_ms": 6})
            # A new delegation in the same Run must retain its own start and timing.
            yield RuntimeEvent(kind="runtime", payload={"phase": "agent_loaded", "name": "reviewer", "mode": "delegate"})
            yield RuntimeEvent(kind="tool.started", payload={"tool_call_id": "task-2", "tool": {"name": "task"}})
            yield RuntimeEvent(kind="tool.completed", payload={"tool_call_id": "task-2", "tool": {"name": "task"}})
            yield RuntimeEvent(kind="completed")

    service.adapter = Adapter()

    async def scenario():
        nonlocal current_time
        _, run, _ = await service.start(conversation.id, "Create a page")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        current_time += timedelta(seconds=100)
        approval = store.conversation_detail(conversation.id).approvals[0]
        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)
        events = store.events_for_run(run.id)
        loaded = [p["name"] for k, p in events if k == "runtime" and p.get("phase") == "agent_loaded"]
        assert loaded == ["designer", "reviewer"]
        starts = [p for k, p in events if k == "tool.started"]
        assert [p["tool_call_id"] for p in starts] == ["task-1", "task-2"]
        end = next(p for k, p in events if k == terminal and p["tool_call_id"] == "task-1")
        assert end["duration_ms"] == 100_000
        assert end["duration_includes_approval_wait"] is True
        second_end = next(p for k, p in events if k == "tool.completed" and p["tool_call_id"] == "task-2")
        assert second_end["duration_ms"] == 0

    asyncio.run(scenario())
