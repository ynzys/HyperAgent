import asyncio
import importlib

import pytest
from fastapi.testclient import TestClient

from app.models import ApprovalDecision, RunStatus, RuntimeEvent
from app.service import RuntimeService
from app.store import Store
from app.product import env_name


@pytest.fixture()
def main_app(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    return main


def _new_run(main, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    _message, run = main.store.begin_run(conversation.id, "go", {"mode": "demo"})
    return run


def test_late_terminal_write_cannot_overwrite_cancelled(main_app, tmp_path):
    from app.service import _TERMINAL_FROM_STATUSES

    store = main_app.store
    run = _new_run(main_app, tmp_path)
    store.mark_run(run.id, RunStatus.CANCELLED)

    late = store.mark_run(run.id, RunStatus.SUCCEEDED, from_statuses=_TERMINAL_FROM_STATUSES)
    assert late.status is RunStatus.CANCELLED


def test_record_cancellation_after_success_is_ignored(main_app, tmp_path):
    store = main_app.store
    run = _new_run(main_app, tmp_path)
    from app.service import _TERMINAL_FROM_STATUSES

    store.mark_run(run.id, RunStatus.SUCCEEDED, from_statuses=_TERMINAL_FROM_STATUSES)

    assert main_app.service._record_cancellation(run.id) is False
    assert store.run(run.id).status is RunStatus.SUCCEEDED


def test_sse_emits_ids_and_resumes_from_last_event_id(main_app, tmp_path):
    store = main_app.store
    run = _new_run(main_app, tmp_path)
    store.add_event(run.id, "assistant_delta", {"text": "alpha"})
    store.add_event(run.id, "assistant_delta", {"text": "beta"})
    store.mark_run(run.id, RunStatus.SUCCEEDED)
    client = TestClient(main_app.app)

    full = client.get(f"/runs/{run.id}/events")
    assert full.status_code == 200
    assert "id: 1" in full.text and "id: 2" in full.text
    assert '"text": "alpha"' in full.text

    resumed = client.get(f"/runs/{run.id}/events", headers={"last-event-id": "1"})
    assert resumed.status_code == 200
    assert '"text": "alpha"' not in resumed.text
    assert '"text": "beta"' in resumed.text

    after_param = client.get(f"/runs/{run.id}/events", params={"after": "2"})
    assert '"text": "beta"' not in after_param.text


def test_event_log_returns_persisted_events_as_json(main_app, tmp_path):
    store = main_app.store
    run = _new_run(main_app, tmp_path)
    store.add_event(run.id, "tool.started", {"tool_call_id": "c1", "tool": {"name": "read"}})
    store.add_event(run.id, "tool.completed", {"tool_call_id": "c1", "tool": {"name": "read"}, "duration_ms": 12})
    store.mark_run(run.id, RunStatus.SUCCEEDED)
    client = TestClient(main_app.app)

    response = client.get(f"/runs/{run.id}/event-log")
    assert response.status_code == 200
    body = response.json()
    assert [event["kind"] for event in body["events"]] == ["tool.started", "tool.completed"]
    assert body["events"][0]["sequence"] == 1
    assert body["events"][1]["payload"]["duration_ms"] == 12

    assert client.get("/runs/missing/event-log").status_code == 404


class ApprovalWaitingAdapter:
    """First start parks the Run in WAITING_APPROVAL; a resume blocks until released."""

    def __init__(self) -> None:
        self.resume_started = asyncio.Event()
        self.release_resume = asyncio.Event()

    async def start(self, request):
        if request.resume is None:
            yield RuntimeEvent(
                kind="tool_interrupt",
                payload={"interrupt": {"action_requests": [{"name": "shell", "args": {"command": "ls"}}]}},
            )
            return
        self.resume_started.set()
        await self.release_resume.wait()
        yield RuntimeEvent(kind="completed")


def _approval_service(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    service = RuntimeService(store)
    return service, store, project.id


async def _wait_for_status(store, run_id, status) -> None:
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        if store.run(run_id).status is status:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"run never reached {status}")


def test_cancel_then_approve_keeps_cancelled(tmp_path):
    async def scenario() -> None:
        service, store, project_id = _approval_service(tmp_path)
        service.adapter = ApprovalWaitingAdapter()
        conversation = store.create_conversation(project_id)
        _message, run, _queued = await service.start(conversation.id, "go")
        await _wait_for_status(store, run.id, RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]

        cancelled = await service.cancel(run.id)
        assert cancelled.status is RunStatus.CANCELLED

        with pytest.raises(RuntimeError):
            await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        assert store.run(run.id).status is RunStatus.CANCELLED

    asyncio.run(scenario())


def test_approve_then_cancel_never_revives_the_run(tmp_path):
    async def scenario() -> None:
        service, store, project_id = _approval_service(tmp_path)
        adapter = ApprovalWaitingAdapter()
        service.adapter = adapter
        conversation = store.create_conversation(project_id)
        _message, run, _queued = await service.start(conversation.id, "go")
        await _wait_for_status(store, run.id, RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]

        _decided, resumed = await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await adapter.resume_started.wait()

        cancelled = await service.cancel(run.id)
        assert cancelled.status is RunStatus.CANCELLED
        adapter.release_resume.set()
        await asyncio.sleep(0.05)
        assert store.run(run.id).status is RunStatus.CANCELLED

    asyncio.run(scenario())


def test_concurrent_cancel_and_approve_keep_terminal_monotonic(tmp_path):
    async def scenario() -> None:
        service, store, project_id = _approval_service(tmp_path)
        for _ in range(5):
            adapter = ApprovalWaitingAdapter()
            service.adapter = adapter
            conversation = store.create_conversation(project_id)
            _message, run, _queued = await service.start(conversation.id, "go")
            await _wait_for_status(store, run.id, RunStatus.WAITING_APPROVAL)
            approval = store.conversation_detail(conversation.id).approvals[0]

            results = await asyncio.gather(
                service.cancel(run.id),
                service.decide_approval(approval.id, ApprovalDecision.APPROVE),
                return_exceptions=True,
            )
            failures = [item for item in results if isinstance(item, Exception)]
            assert len(failures) <= 1
            adapter.release_resume.set()
            await asyncio.sleep(0.05)
            assert store.run(run.id).status is RunStatus.CANCELLED

    asyncio.run(scenario())
