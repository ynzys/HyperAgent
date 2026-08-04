from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

from fastapi.testclient import TestClient
from app.models import ApprovalDecision, PermissionDecision, RunStatus, RuntimeEvent
from app.service import RuntimeService
from app.store import Store


class RecordingAdapter:
    def __init__(self) -> None:
        self.requests = []

    def effective_context(self, _thread_id: str):
        return None

    async def start(self, request):
        self.requests.append(request)
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "Read-only workspace attached."})
        yield RuntimeEvent(kind="completed")


async def wait_for(predicate) -> None:
    for _ in range(100):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not met")


def tool_runtime(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store)
    adapter = RecordingAdapter()
    service.adapter = adapter
    return service, store, project, conversation, adapter


def test_controlled_workspace_read_waits_for_approval_then_binds_only_the_captured_tool(tmp_path: Path):
    async def scenario() -> None:
        service, store, project, conversation, adapter = tool_runtime(tmp_path)

        _message, run, queued = await service.start(conversation.id, "Read the project", ["workspace.read"])
        assert queued is False
        assert run.status is RunStatus.WAITING_APPROVAL
        assert run.capability_snapshot["requested_tools"] == ["workspace.read"]
        assert run.capability_snapshot["resolved_tools"] == []
        assert run.permission_policy is not None
        assert run.permission_policy.workspace_read is PermissionDecision.APPROVAL
        approval = store.conversation_detail(conversation.id).approvals[0]
        assert [kind for kind, _payload in store.events_for_run(run.id)] == ["approval_required"]

        decided, resumed = await service.decide_approval(approval.id, ApprovalDecision.RUN)
        assert decided.decision == "run"
        assert resumed.status in {RunStatus.QUEUED, RunStatus.RESOLVING, RunStatus.RUNNING, RunStatus.SUCCEEDED}
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        completed = store.run(run.id)
        assert completed.capability_snapshot["resolved_tools"] == ["workspace.read"]
        assert completed.permission_policy is not None
        assert completed.permission_policy.workspace_read is PermissionDecision.APPROVAL
        assert store.project_permission_policy(project.id).workspace_read is PermissionDecision.APPROVAL
        assert adapter.requests[0].tool_ids == ("workspace.read",)
        assert [kind for kind, _payload in store.events_for_run(run.id)] == [
            "approval_required",
            "approval_approved",
            "assistant_delta",
            "completed",
        ]

    asyncio.run(scenario())


def test_project_approval_updates_only_future_project_policy_and_rejection_never_starts_a_tool_run(tmp_path: Path):
    async def scenario() -> None:
        service, store, project, conversation, adapter = tool_runtime(tmp_path)

        _message, first_run, _queued = await service.start(conversation.id, "Read the project", ["workspace.read"])
        first_approval = store.conversation_detail(conversation.id).approvals[0]
        await service.decide_approval(first_approval.id, ApprovalDecision.PROJECT)
        await wait_for(lambda: store.run(first_run.id).status is RunStatus.SUCCEEDED)
        assert store.project_permission_policy(project.id).workspace_read is PermissionDecision.ALLOW

        _message, second_run, _queued = await service.start(conversation.id, "Read again", ["workspace.read"])
        await wait_for(lambda: store.run(second_run.id).status is RunStatus.SUCCEEDED)
        assert second_run.capability_snapshot["resolved_tools"] == ["workspace.read"]
        assert len(adapter.requests) == 2

        other = store.create_conversation(project.id)
        store.save_project_permission_policy(
            project.id,
            store.project_permission_policy(project.id).model_copy(update={"workspace_read": PermissionDecision.APPROVAL}),
        )
        _message, rejected_run, _queued = await service.start(other.id, "Do not read", ["workspace.read"])
        rejected_approval = store.conversation_detail(other.id).approvals[0]
        await service.decide_approval(rejected_approval.id, ApprovalDecision.REJECT)
        assert store.run(rejected_run.id).status is RunStatus.CANCELLED
        assert len(adapter.requests) == 2
        assert [kind for kind, _payload in store.events_for_run(rejected_run.id)] == ["approval_required", "approval_rejected"]

    asyncio.run(scenario())


def test_message_api_persists_a_pending_project_read_approval(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(f"/projects/{project['id']}/conversations").json()

    response = client.post(
        f"/conversations/{conversation['id']}/messages",
        json={"content": "Read the project", "tool_ids": ["workspace.read"]},
    )
    assert response.status_code == 200
    assert response.json()["run"]["status"] == "waiting_approval"

    detail = client.get(f"/conversations/{conversation['id']}").json()
    approval = detail["approvals"][0]
    assert approval["action_payload"]["path"] == str(workspace.resolve())
    assert client.post(f"/approvals/{approval['id']}/decision", json={"decision": "reject"}).json()["run"]["status"] == "cancelled"
