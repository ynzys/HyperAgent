from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.models import ApprovalDecision, RunStatus
from app.runtime_sdk_adapter import DesktopRuntimeAdapter
from hyperagent_runtime.contracts import ApprovalDecisionRequest, CreateSessionRequest, StartRunRequest
from hyperagent_runtime.errors import ConflictError


def _run(run_id: str = "run-1", conversation_id: str = "conversation-1", status: RunStatus = RunStatus.QUEUED):
    return SimpleNamespace(
        id=run_id,
        conversation_id=conversation_id,
        status=status,
        error_code=None,
        started_at=None,
        finished_at=None,
    )


class FakeStore:
    def __init__(self):
        self.approvals = {"approval-1": object()}
        self.runs = {}

    def create_conversation(self, project_id: str):
        assert project_id == "project-1"
        return SimpleNamespace(id="conversation-1")

    def run(self, run_id: str):
        if run_id not in self.runs:
            raise KeyError(run_id)
        return self.runs[run_id]

    def approval(self, approval_id: str):
        if approval_id not in self.approvals:
            raise KeyError(approval_id)
        return self.approvals[approval_id]


class FakeService:
    def __init__(self, store: FakeStore):
        self.store = store
        self.starts = []
        self.decisions = []

    async def start(self, conversation_id, prompt, capability_refs, attachment_ids, **kwargs):
        self.starts.append((conversation_id, prompt, capability_refs, attachment_ids, kwargs))
        run = _run()
        self.store.runs[run.id] = run
        return SimpleNamespace(id="message-1"), run, False

    async def events(self, run_id: str, after_sequence: int = 0):
        yield SimpleNamespace(sequence=after_sequence + 1, kind="tool.completed", payload={"path": r"C:\private\file.txt", "safe": "ok"})
        self.store.runs[run_id].status = RunStatus.SUCCEEDED

    async def cancel(self, run_id: str):
        run = self.store.run(run_id)
        if run.status is RunStatus.CANCELLED:
            raise RuntimeError("Run is no longer active")
        run.status = RunStatus.CANCELLED
        return run

    async def decide_approval(self, approval_id, decision):
        self.decisions.append((approval_id, decision))


@pytest.mark.asyncio
async def test_desktop_adapter_projects_sessions_runs_and_redacts_events():
    store = FakeStore()
    service = FakeService(store)
    adapter = DesktopRuntimeAdapter(store, service, project_id="project-1")

    session = await adapter.create_session(CreateSessionRequest(metadata={"project_id": "project-1", "ui": "web"}))
    run = await adapter.start_run(
        StartRunRequest(
            session_id=session.session_id,
            prompt="hello",
            agent_id="specialist",
            input={"attachment_ids": ["attachment-1"], "capability_refs": ["builtin:web-access"]},
            idempotency_key="request-1",
        )
    )
    assert run.session_id == session.session_id
    assert service.starts[0][0] == "conversation-1"
    assert "agent:specialist" in service.starts[0][2]
    assert service.starts[0][3] == ("attachment-1",)

    events = [event async for event in adapter.subscribe_events(run.run_id)]
    assert events[0].data == {"safe": "ok"}

    duplicate = await adapter.start_run(
        StartRunRequest(session_id=session.session_id, prompt="ignored", agent_id="specialist", idempotency_key="request-1")
    )
    assert duplicate.run_id == run.run_id
    assert len(service.starts) == 1


@pytest.mark.asyncio
async def test_desktop_adapter_maps_cancel_and_approval_errors():
    store = FakeStore()
    service = FakeService(store)
    adapter = DesktopRuntimeAdapter(store, service, project_id="project-1")
    session = await adapter.create_session(CreateSessionRequest())
    run = await adapter.start_run(StartRunRequest(session.session_id, "hello", "specialist"))

    await adapter.cancel_run(run.run_id)
    assert (await adapter.get_run(run.run_id)).status == "cancelled"
    await adapter.decide_approval(ApprovalDecisionRequest("approval-1", True))
    assert service.decisions == [("approval-1", ApprovalDecision.APPROVE)]

    with pytest.raises(ConflictError):
        await adapter.cancel_run(run.run_id)
