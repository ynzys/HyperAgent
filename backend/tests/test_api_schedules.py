"""HTTP contract for scheduled tasks (see docs/HyperAgent-定时任务设计说明.md)."""

from __future__ import annotations

import asyncio
import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.models import RunStatus
from app.product import env_name


def runtime_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, object]:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    return TestClient(importlib.reload(main).app), importlib.import_module("app.main")


def project_and_schedule(client: TestClient, tmp_path: Path, **overrides):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    payload = {
        "project_id": project["id"],
        "name": "Daily report",
        "cron": "0 9 * * *",
        "prompt": "Summarize yesterday and list what is still open.",
        "timezone": "Asia/Shanghai",
    }
    payload.update(overrides)
    return project, client.post("/schedules", json=payload)


def test_create_schedule_creates_the_task_and_its_own_chat(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    project, response = project_and_schedule(client, tmp_path)

    assert response.status_code == 200
    schedule = response.json()
    assert schedule["name"] == "Daily report"
    assert schedule["timezone"] == "Asia/Shanghai"
    assert schedule["enabled"] is True
    assert schedule["catch_up"] is True
    assert schedule["capability_refs"] == []
    assert schedule["conversation_id"]
    # The task's chat is its landing place, titled after the task.
    conversation = client.get(f"/conversations/{schedule['conversation_id']}").json()["conversation"]
    assert conversation["title"] == "Daily report"
    assert conversation["project_id"] == project["id"]
    # 09:00 Shanghai is 01:00 UTC.
    assert schedule["next_run_at"].endswith("T01:00:00Z")
    assert len(schedule["next_runs"]) == 3
    assert all(run.endswith("T01:00:00Z") for run in schedule["next_runs"])

    listed = client.get("/schedules").json()["schedules"]
    assert [item["id"] for item in listed] == [schedule["id"]]
    assert [item["id"] for item in client.get("/schedules", params={"project_id": project["id"]}).json()["schedules"]] == [schedule["id"]]


def test_create_schedule_rejects_a_bad_expression_and_names_the_field(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, response = project_and_schedule(client, tmp_path, cron="0 9 * * MONDAY")

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_schedule"
    assert "day of week" in response.json()["detail"]["detail"]


def test_create_schedule_rejects_an_impossible_expression(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, response = project_and_schedule(client, tmp_path, cron="0 0 31 2 *")

    assert response.status_code == 400
    assert "no occurrence within 50 years" in response.json()["detail"]["detail"]


def test_create_schedule_rejects_an_unknown_time_zone(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, response = project_and_schedule(client, tmp_path, timezone="Mars/Olympus")

    assert response.status_code == 400
    assert "Unknown time zone" in response.json()["detail"]["detail"]


def test_create_schedule_for_an_unknown_project_leaves_no_chat_behind(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client.post("/projects/open", json={"path": str(workspace)})
    before = client.get("/schedules").json()["schedules"]

    response = client.post(
        "/schedules",
        json={
            "project_id": "missing-project",
            "name": "Ghost",
            "cron": "0 9 * * *",
            "prompt": "Never runs",
            "timezone": "UTC",
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "project_not_found"
    assert client.get("/schedules").json()["schedules"] == before
    assert _conversation_count(client) == 0


def test_create_schedule_rejects_a_bad_field_before_creating_a_chat(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]

    response = client.post(
        "/schedules",
        json={
            "project_id": project["id"],
            "name": "   ",
            "cron": "0 9 * * *",
            "prompt": "Never runs",
            "timezone": "UTC",
        },
    )

    assert response.status_code == 400
    assert _conversation_count(client) == 0


def test_patch_recomputes_the_next_run_and_can_disable(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()

    renamed = client.patch(f"/schedules/{schedule['id']}", json={"name": "Morning digest", "cron": "30 7 * * *"})
    assert renamed.status_code == 200
    patched = renamed.json()
    assert patched["name"] == "Morning digest"
    assert patched["next_run_at"].endswith("T23:30:00Z")  # 07:30 Shanghai
    assert patched["next_run_at"] != schedule["next_run_at"]

    disabled = client.patch(f"/schedules/{schedule['id']}", json={"enabled": False})
    assert disabled.json()["enabled"] is False
    assert client.get("/schedules").json()["schedules"][0]["enabled"] is False


def test_re_enabling_a_task_schedules_it_from_now(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule_id = created.json()["id"]
    main.store.update_schedule(schedule_id, enabled=False, next_run_at="2020-01-01T00:00:00+00:00")

    re_enabled = client.patch(f"/schedules/{schedule_id}", json={"enabled": True})
    assert re_enabled.status_code == 200
    # Not the long-past occurrence it was parked on.
    assert re_enabled.json()["next_run_at"] > datetime.now(UTC).isoformat()
    assert re_enabled.json()["enabled"] is True


def test_patch_rejects_an_invalid_change(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)

    response = client.patch(f"/schedules/{created.json()['id']}", json={"cron": "not a cron"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_schedule"

    assert client.patch("/schedules/missing", json={"enabled": False}).status_code == 404


def test_delete_removes_the_task_but_keeps_its_chat(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()

    assert client.delete(f"/schedules/{schedule['id']}").status_code == 200
    assert client.get("/schedules").json()["schedules"] == []
    assert client.get(f"/conversations/{schedule['conversation_id']}").status_code == 200
    assert client.delete(f"/schedules/{schedule['id']}").status_code == 404


def test_run_now_starts_one_extra_round_without_moving_the_schedule(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    calls: list[tuple[str, str, tuple[str, ...]]] = []

    async def fake_start(conversation_id: str, content: str, capability_refs: tuple[str, ...] = ()):
        calls.append((conversation_id, content, capability_refs))
        message, run = main.store.begin_run(conversation_id, content, {})
        return message, run, False

    monkeypatch.setattr(main.service, "start", fake_start)

    response = client.post(f"/schedules/{schedule['id']}/run")

    assert response.status_code == 200
    assert calls == [(schedule["conversation_id"], "Summarize yesterday and list what is still open.", ())]
    assert response.json()["queued"] is False
    assert main.store.active_run_for_conversation(schedule["conversation_id"]) is not None
    # A manual run is not an occurrence: the schedule itself is untouched.
    after = client.get("/schedules").json()["schedules"][0]
    assert after["next_run_at"] == schedule["next_run_at"]
    assert after["last_status"] is None
    assert client.post("/schedules/missing/run").status_code == 404


def test_capability_refs_are_limited_to_the_scheduled_set(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, accepted = project_and_schedule(client, tmp_path, capability_refs=["builtin:web-access"])
    assert accepted.status_code == 200
    assert accepted.json()["capability_refs"] == ["builtin:web-access"]

    _project2, rejected_image = project_and_schedule(client, tmp_path, name="Image", capability_refs=["builtin:image-generation"])
    assert rejected_image.status_code == 400
    assert "Unsupported scheduled task capability" in rejected_image.json()["detail"]["detail"]

    _project3, rejected = project_and_schedule(client, tmp_path, name="Second", capability_refs=["unsupported:capability"])
    assert rejected.status_code == 400
    assert "Unsupported scheduled task capability" in rejected.json()["detail"]["detail"]


def test_schedule_execution_settings_are_persisted_and_used_by_run_now(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(
        client,
        tmp_path,
        prompt="Ask @writer to summarize yesterday and list what is still open.",
        capability_refs=["agent:writer", "builtin:web-research"],
        agent_mode="delegate",
        skill_ref="project/daily-summary",
    )
    assert created.status_code == 200
    schedule = created.json()
    assert schedule["agent_mode"] == "delegate"
    assert schedule["skill_ref"] == "project/daily-summary"

    calls = []

    async def fake_start(conversation_id, content, capability_refs=(), attachment_ids=(), **kwargs):
        calls.append((conversation_id, content, capability_refs, kwargs))
        message, run = main.store.begin_run(conversation_id, content, {})
        return message, run, False

    monkeypatch.setattr(main.service, "start", fake_start)
    response = client.post(f"/schedules/{schedule['id']}/run")

    assert response.status_code == 200
    assert calls == [(
        schedule["conversation_id"],
        "/skill project/daily-summary\nAsk @writer to summarize yesterday and list what is still open.",
        ("agent:writer", "builtin:web-research"),
        {"agent_mode": "delegate", "explicit_agent": "writer"},
    )]


def test_preview_validates_before_saving(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)

    previewed = client.get("/schedules/preview", params={"cron": "0 9 * * 1-5", "timezone": "Asia/Shanghai"})
    assert previewed.status_code == 200
    runs = previewed.json()["next_runs"]
    assert len(runs) == 3
    assert all(run.endswith("T01:00:00Z") for run in runs)

    bad_cron = client.get("/schedules/preview", params={"cron": "0 9 * * MONDAY", "timezone": "UTC"})
    assert bad_cron.status_code == 400
    assert "day of week" in bad_cron.json()["detail"]["detail"]

    bad_zone = client.get("/schedules/preview", params={"cron": "0 9 * * *", "timezone": "Mars/Olympus"})
    assert bad_zone.status_code == 400
    assert "Unknown time zone" in bad_zone.json()["detail"]["detail"]


def test_outcome_reports_an_unattended_run_that_needs_the_user(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    assert schedule["outcome"] is None

    _message, run = main.store.begin_run(schedule["conversation_id"], "round one", {})
    main.store.mark_run(run.id, RunStatus.RUNNING)
    assert client.get("/schedules").json()["schedules"][0]["outcome"] == "running"

    # A Controlled access project stops the Run on its first tool interrupt.
    main.store.mark_run(run.id, RunStatus.WAITING_APPROVAL)
    waiting = client.get("/schedules").json()["schedules"][0]
    assert waiting["outcome"] == "needs_approval"

    main.store.mark_run(run.id, RunStatus.FAILED)
    main.store.complete_schedule_run(schedule["id"], run_id=run.id, status="started")
    assert client.get("/schedules").json()["schedules"][0]["outcome"] == "failed"

    main.store.mark_run(run.id, RunStatus.SUCCEEDED)
    assert client.get("/schedules").json()["schedules"][0]["outcome"] == "ok"


def test_run_now_is_refused_while_a_run_is_going(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()

    # A Run in the task's chat, as the scheduler or a message would leave it.
    _message, run = main.store.begin_run(schedule["conversation_id"], "round 1", {})
    main.store.mark_run(run.id, RunStatus.RUNNING)
    assert client.get("/schedules").json()["schedules"][0]["outcome"] == "running"

    refused = client.post(f"/schedules/{schedule['id']}/run")
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "schedule_unavailable"
    assert "already going" in refused.json()["detail"]["detail"]

    # Nothing was queued behind it: still the one Run.
    assert len(main.store.schedule_runs(schedule["conversation_id"])) == 1

    # Once it is out of the way, "Run now" works again.
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)
    assert client.post(f"/schedules/{schedule['id']}/run").status_code == 200
    assert len(main.store.schedule_runs(schedule["conversation_id"])) == 2


def test_run_record_lists_the_tasks_recent_runs(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    assert client.get(f"/schedules/{schedule['id']}/runs").json()["runs"] == []

    for index in range(3):
        _message, run = main.store.begin_run(schedule["conversation_id"], f"round {index}", {})
        main.store.mark_run(run.id, RunStatus.SUCCEEDED)
    # A run in someone else's chat must not show up here.
    other = main.store.create_conversation(schedule["project_id"])
    main.store.begin_run(other.id, "unrelated", {})

    listed = client.get(f"/schedules/{schedule['id']}/runs").json()["runs"]
    assert [run["status"] for run in listed] == ["succeeded"] * 3
    assert len({run["id"] for run in listed}) == 3
    assert len(client.get(f"/schedules/{schedule['id']}/runs", params={"limit": 2}).json()["runs"]) == 2
    assert client.get("/schedules/missing/runs").status_code == 404


def test_a_task_can_be_attached_to_a_chat_the_user_already_has(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    project, created = project_and_schedule(client, tmp_path)
    chat = client.post(f"/projects/{project['id']}/conversations").json()
    client.patch(f"/conversations/{chat['id']}", json={"title": "Release checklist"})

    attached = client.post("/schedules", json={
        "project_id": project["id"],
        "conversation_id": chat["id"],
        "name": "Nightly check",
        "cron": "0 22 * * *",
        "prompt": "Check the nightly build.",
        "timezone": "UTC",
    })

    assert attached.status_code == 200
    assert attached.json()["conversation_id"] == chat["id"]
    # The chat keeps its own title and keeps its history: it was not made for this task.
    assert client.get(f"/conversations/{chat['id']}").json()["conversation"]["title"] == "Release checklist"
    # Both tasks now exist, each on its own chat.
    listed = client.get("/schedules").json()["schedules"]
    assert sorted(item["conversation_id"] for item in listed) == sorted([created.json()["conversation_id"], chat["id"]])


def test_a_chat_holds_at_most_one_task(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    chat_id = created.json()["conversation_id"]

    again = client.post("/schedules", json={
        "project_id": created.json()["project_id"],
        "conversation_id": chat_id,
        "name": "Another one",
        "cron": "0 9 * * *",
        "prompt": "Never runs",
        "timezone": "UTC",
    })

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "schedule_unavailable"
    assert "already has a scheduled task" in again.json()["detail"]["detail"]
    assert len(client.get("/schedules").json()["schedules"]) == 1


def test_attaching_to_a_chat_rejects_the_wrong_places(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    project, created = project_and_schedule(client, tmp_path)
    other_workspace = tmp_path / "other"
    other_workspace.mkdir()
    other_project = client.post("/projects/open", json={"path": str(other_workspace)}).json()["project"]

    def attach(**overrides):
        payload = {
            "project_id": project["id"],
            "conversation_id": created.json()["conversation_id"],
            "name": "Attached",
            "cron": "0 9 * * *",
            "prompt": "Do the thing.",
            "timezone": "UTC",
        }
        payload.update(overrides)
        return client.post("/schedules", json=payload)

    assert attach(conversation_id="missing-chat").status_code == 404
    assert attach(project_id=other_project["id"]).status_code == 400
    archive_target = client.post(f"/projects/{project['id']}/conversations").json()
    client.post(f"/conversations/{archive_target['id']}/archive")
    client.post(f"/conversations/{archive_target['id']}/archive")
    archived = attach(conversation_id=archive_target["id"])
    assert archived.status_code == 409
    assert "archived" in archived.json()["detail"]["detail"]


def test_a_task_name_and_its_chat_title_are_independent(tmp_path: Path, monkeypatch):
    """The chat is named after the task at creation; after that they never touch each other."""

    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    chat_id = schedule["conversation_id"]

    def chat_title() -> str:
        return client.get(f"/conversations/{chat_id}").json()["conversation"]["title"]

    def task_name() -> str:
        return client.get("/schedules").json()["schedules"][0]["name"]

    assert chat_title() == "Daily report"

    # Renaming the task leaves the chat title alone...
    assert client.patch(f"/schedules/{schedule['id']}", json={"name": "Morning report"}).json()["name"] == "Morning report"
    assert chat_title() == "Daily report"

    # ...and renaming the chat leaves the task name alone.
    client.patch(f"/conversations/{chat_id}", json={"title": "My own title"})
    assert task_name() == "Morning report"

    # Editing anything else touches neither.
    client.patch(f"/schedules/{schedule['id']}", json={"enabled": False})
    assert chat_title() == "My own title"
    assert task_name() == "Morning report"


def test_a_project_cannot_accumulate_unbounded_tasks(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    from app.store import MAX_SCHEDULES_PER_PROJECT

    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    main_store = _main.store
    # One task per chat, so each one gets its own.
    for index in range(MAX_SCHEDULES_PER_PROJECT - 1):
        main_store.create_schedule(
            project_id=schedule["project_id"],
            conversation_id=main_store.create_conversation(schedule["project_id"]).id,
            name=f"Task {index}",
            prompt="Later",
            cron="0 9 * * *",
            timezone="UTC",
            next_run_at="2026-09-23T09:00:00Z",
        )

    chats_before = client.get(f"/projects/{schedule['project_id']}/conversations").json()
    rejected = client.post("/schedules", json={
        "project_id": schedule["project_id"],
        "name": "One too many",
        "cron": "0 9 * * *",
        "prompt": "Never runs",
        "timezone": "UTC",
    })
    assert rejected.status_code == 400
    assert "at most 50 scheduled tasks" in rejected.json()["detail"]["detail"]
    assert len(client.get("/schedules").json()["schedules"]) == MAX_SCHEDULES_PER_PROJECT
    # And the rejected create must not leave its chat behind: capacity is checked before
    # the chat exists, not only inside the insert.
    chats_after = client.get(f"/projects/{schedule['project_id']}/conversations").json()
    assert [chat["id"] for chat in chats_after] == [chat["id"] for chat in chats_before]
    assert "One too many" not in [chat["title"] for chat in chats_after]


def test_runtime_event_bus_hands_run_lifecycle_to_subscribers(tmp_path: Path, monkeypatch):
    async def scenario():
        _client, main = runtime_client(tmp_path, monkeypatch)
        queue = main.service.subscribe_runtime_events()
        try:
            main.service._publish_run_event("run.started", "conversation-1", "run-1", "resolving")
            started = queue.get_nowait()
            assert started["kind"] == "run.started"
            assert started["conversation_id"] == "conversation-1"
            assert started["run_id"] == "run-1"
            assert started["status"] == "resolving"
            assert started["occurred_at"]
            main.service.publish_workspace_event(
                "workspace.conversation.created",
                project_id="project-1",
                conversation_id="conversation-2",
            )
            workspace_event = queue.get_nowait()
            assert workspace_event == {
                "kind": "workspace.conversation.created",
                "project_id": "project-1",
                "conversation_id": "conversation-2",
                "source": "im",
                "occurred_at": workspace_event["occurred_at"],
            }
            main.service.publish_account_event("billing.updated", account_id="account-1")
            account_event = queue.get_nowait()
            assert account_event == {
                "kind": "billing.updated",
                "account_id": "account-1",
                "occurred_at": account_event["occurred_at"],
            }
        finally:
            main.service.unsubscribe_runtime_events(queue)
        assert main.service._event_subscribers == set()
        main.service._publish_run_event("run.finished", "conversation-1", "run-1", "succeeded")

    asyncio.run(scenario())


def test_runtime_event_stream_route_is_registered(tmp_path: Path, monkeypatch):
    """`/events` is an endless stream, so a blocking test client can never drain it.

    Delivery of published events is covered above; this only pins that the route the
    client opens is actually registered.
    """

    _client, main = runtime_client(tmp_path, monkeypatch)
    registered = {getattr(route, "path", None) for route in main.app.routes}
    assert "/events" in registered


def test_desktop_runtime_event_stream_drops_account_billing_events(tmp_path: Path, monkeypatch):
    _client, main = runtime_client(tmp_path, monkeypatch)

    class Queue:
        def __init__(self):
            self.events = [
                {"kind": "billing.updated", "account_id": "private-account"},
                {"kind": "run.finished", "conversation_id": "chat-1", "run_id": "run-1"},
                None,
            ]

        async def get(self):
            return self.events.pop(0)

    queue = Queue()
    monkeypatch.setattr(main.service, "subscribe_runtime_events", lambda: queue)
    monkeypatch.setattr(main.service, "unsubscribe_runtime_events", lambda _queue: None)
    with _client.stream("GET", "/events") as response:
        body = "".join(response.iter_text())

    assert response.status_code == 200
    assert "billing.updated" not in body
    assert "private-account" not in body
    assert '"kind": "run.finished"' in body


def test_scheduler_runs_with_the_app_lifespan(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    assert main.schedule_scheduler.is_running is False
    with client:
        assert main.schedule_scheduler.is_running is True
    assert main.schedule_scheduler.is_running is False


def _conversation_count(client: TestClient) -> int:
    projects = client.get("/projects").json()
    return sum(len(client.get(f"/projects/{project['id']}").json()["conversations"]) for project in projects)


def test_an_archived_chat_pauses_its_task_and_refuses_to_enable_it(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    assert schedule["chat_active"] is True

    archived = client.post(f"/conversations/{schedule['conversation_id']}/archive")
    assert archived.status_code == 200

    paused = client.get("/schedules").json()["schedules"][0]
    assert paused["enabled"] is False
    assert paused["chat_active"] is False

    # The task list drives the switch and "run now" from `chat_active`, and the API
    # refuses both instead of accepting a state that would never fire.
    enable = client.patch(f"/schedules/{schedule['id']}", json={"enabled": True})
    assert enable.status_code == 409
    assert enable.json()["detail"]["code"] == "schedule_unavailable"
    assert client.post(f"/schedules/{schedule['id']}/run").status_code == 409

    restored = client.post(f"/conversations/{schedule['conversation_id']}/restore")
    assert restored.status_code == 200
    listed = client.get("/schedules").json()["schedules"][0]
    assert listed["chat_active"] is True
    # Restoring the chat does not turn the task back on by itself.
    assert listed["enabled"] is False

    enabled = client.patch(f"/schedules/{schedule['id']}", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True
    assert enabled.json()["next_run_at"] > datetime.now(UTC).isoformat().replace("+00:00", "Z")


def test_deleting_a_scheduled_chat_takes_its_task_with_it(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()

    assert client.request("DELETE", f"/conversations/{schedule['conversation_id']}").status_code == 200

    assert client.get("/schedules").json()["schedules"] == []
    assert client.get(f"/schedules/{schedule['id']}/runs").status_code == 404
