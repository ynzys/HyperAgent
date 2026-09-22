"""HTTP contract for scheduled tasks (see docs/HydroAgent-定时任务设计说明.md)."""

from __future__ import annotations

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

    _project2, rejected = project_and_schedule(client, tmp_path, name="Second", capability_refs=["mcp:project:server"])
    assert rejected.status_code == 400
    assert "Unsupported scheduled task capability" in rejected.json()["detail"]["detail"]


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


def test_renaming_a_task_renames_its_chat_until_that_chat_is_named_by_hand(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    chat_id = schedule["conversation_id"]

    def chat_title() -> str:
        return client.get(f"/conversations/{chat_id}").json()["conversation"]["title"]

    # The chat is named after the task at creation and follows it from then on.
    assert chat_title() == "Daily report"
    assert client.patch(f"/schedules/{schedule['id']}", json={"name": "Morning report"}).json()["name"] == "Morning report"
    assert chat_title() == "Morning report"

    # Once the user titles the chat themselves, the task leaves it alone.
    client.patch(f"/conversations/{chat_id}", json={"title": "My own title"})
    client.patch(f"/schedules/{schedule['id']}", json={"name": "Evening report"})
    assert chat_title() == "My own title"

    # Renaming the chat never renames the task: the name belongs to the schedule.
    client.patch(f"/conversations/{chat_id}", json={"title": "Another title"})
    assert client.get("/schedules").json()["schedules"][0]["name"] == "Evening report"

    # Editing anything else does not touch the chat either.
    client.patch(f"/schedules/{schedule['id']}", json={"enabled": False})
    assert chat_title() == "Another title"


def test_a_project_cannot_accumulate_unbounded_tasks(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    from app.store import MAX_SCHEDULES_PER_PROJECT

    _project, created = project_and_schedule(client, tmp_path)
    schedule = created.json()
    main_store = _main.store
    for index in range(MAX_SCHEDULES_PER_PROJECT - 1):
        main_store.create_schedule(
            project_id=schedule["project_id"],
            conversation_id=schedule["conversation_id"],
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
    finally:
        main.service.unsubscribe_runtime_events(queue)
    # A client that has gone away must not be left holding a queue.
    assert main.service._event_subscribers == set()
    main.service._publish_run_event("run.finished", "conversation-1", "run-1", "succeeded")


def test_runtime_event_stream_route_is_registered(tmp_path: Path, monkeypatch):
    """`/events` is an endless stream, so a blocking test client can never drain it.

    Delivery of published events is covered above; this only pins that the route the
    client opens is actually registered.
    """

    _client, main = runtime_client(tmp_path, monkeypatch)
    registered = {getattr(route, "path", None) for route in main.app.routes}
    assert "/events" in registered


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
