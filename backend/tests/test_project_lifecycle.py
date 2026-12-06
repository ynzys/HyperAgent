import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.models import RunStatus
from app.product import env_name


def runtime_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    return TestClient(importlib.reload(main).app)


def test_projects_can_be_renamed_archived_restored_and_reopened(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    first_project = client.post("/projects/open", json={"path": str(first)}).json()["project"]
    second_project = client.post("/projects/open", json={"path": str(second)}).json()["project"]

    renamed = client.patch(f"/projects/{first_project['id']}", json={"display_name": "Planning"})
    assert renamed.status_code == 200
    assert renamed.json()["display_name"] == "Planning"

    archived = client.post(f"/projects/{first_project['id']}/archive")
    assert archived.status_code == 200
    assert archived.json()["archived"] is True
    assert [project["id"] for project in client.get("/projects").json()] == [second_project["id"]]
    assert [project["id"] for project in client.get("/projects", params={"archived": True}).json()] == [first_project["id"]]
    assert client.post(f"/projects/{first_project['id']}/conversations").status_code == 409

    existing_conversation = client.post(f"/projects/{second_project['id']}/conversations").json()
    assert client.post(f"/projects/{second_project['id']}/archive").status_code == 200
    import app.main as main
    with pytest.raises(RuntimeError, match="Archived projects"):
        main.store.begin_run(existing_conversation["id"], "Do not run", {})

    restored = client.post(f"/projects/{first_project['id']}/restore")
    assert restored.status_code == 200
    assert restored.json()["archived"] is False
    assert client.post(f"/projects/{first_project['id']}/conversations").status_code == 200

    assert client.post(f"/projects/{first_project['id']}/archive").status_code == 200
    reopened = client.post("/projects/open", json={"path": str(first)})
    assert reopened.status_code == 200
    assert reopened.json()["project"]["archived"] is False


def test_project_list_order_is_persistent_and_scoped_to_each_list_state(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    paths = [tmp_path / name for name in ("first", "second", "third")]
    for path in paths:
        path.mkdir()
    projects = [client.post("/projects/open", json={"path": str(path)}).json()["project"] for path in paths]

    response = client.put("/projects/order", json={"state": "active", "project_ids": [projects[2]["id"], projects[0]["id"], projects[1]["id"]]})
    assert response.status_code == 200
    assert [project["id"] for project in response.json()] == [projects[2]["id"], projects[0]["id"], projects[1]["id"]]
    assert client.post(f"/projects/{projects[0]['id']}/archive").status_code == 200
    assert client.put("/projects/order", json={"state": "active", "project_ids": [projects[1]["id"], projects[2]["id"]]}).status_code == 200

    reopened = runtime_client(tmp_path, monkeypatch)
    assert [project["id"] for project in reopened.get("/projects").json()] == [projects[1]["id"], projects[2]["id"]]
    assert [project["id"] for project in reopened.get("/projects", params={"state": "archived"}).json()] == [projects[0]["id"]]
    assert reopened.put("/projects/order", json={"state": "active", "project_ids": [projects[1]["id"]]}).status_code == 400


def test_project_directory_can_be_opened_from_a_registered_project(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]

    import app.main as main
    opened_commands: list[list[str]] = []
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(main.subprocess, "Popen", opened_commands.append)

    response = client.post(f"/projects/{project['id']}/open-directory")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert opened_commands == [["explorer.exe", str(workspace.resolve())]]
    assert client.post("/projects/missing/open-directory").status_code == 404


def test_project_permission_policy_can_be_read_and_updated(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]

    initial = client.get(f"/projects/{project['id']}/permission-policy")
    assert initial.status_code == 200
    assert initial.json()["execution_backend"] == "local_shell"
    assert initial.json()["filesystem_read"] == "interrupt"
    assert initial.json()["execute"] == "interrupt"

    updated = client.put(
        f"/projects/{project['id']}/permission-policy",
        json={"preset": "full_access"},
    )
    assert updated.status_code == 200
    assert updated.json()["filesystem_read"] == "allow"
    assert updated.json()["execution_backend"] == "local_shell"
    assert updated.json()["execute"] == "allow"
    assert client.get(f"/projects/{project['id']}/permission-policy").json()["filesystem_read"] == "allow"
    assert client.get("/projects/missing/permission-policy").status_code == 404

    controlled = client.put(
        f"/projects/{project['id']}/permission-policy",
        json={"preset": "controlled"},
    )
    assert controlled.status_code == 200
    assert controlled.json() == {
        "execution_backend": "local_shell",
        "filesystem_read": "interrupt",
        "filesystem_write": "interrupt",
        "execute": "interrupt",
        "task": "interrupt",
        "run_agent_script": "interrupt",
    }

    assert client.put(f"/projects/{project['id']}/permission-policy", json={}).status_code == 422
    assert client.put(
        f"/projects/{project['id']}/permission-policy",
        json={"filesystem_read": "deny"},
    ).status_code == 422


def test_conversation_creation_uses_the_draft_permission_preset_atomically(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    client.put(f"/projects/{project['id']}/permission-policy", json={"preset": "full_access"})

    response = client.post(
        f"/projects/{project['id']}/conversations",
        json={"title": "Draft-selected chat", "permission_preset": "controlled"},
    )

    assert response.status_code == 200
    policy = client.get(f"/conversations/{response.json()['id']}/permission-policy")
    assert policy.status_code == 200
    assert policy.json()["filesystem_read"] == "interrupt"
    assert client.get(f"/projects/{project['id']}/permission-policy").json()["filesystem_read"] == "allow"


def test_project_removal_is_separate_from_archiving_and_deletion_keeps_workspace(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "keep.txt").write_text("the folder stays", encoding="utf-8")
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(f"/projects/{project['id']}/conversations").json()
    import app.main as main
    thread_id = main.store.binding(conversation["id"])["thread_id"]
    deleted_thread_ids: list[str] = []
    monkeypatch.setattr(main.service.adapter, "delete_thread", deleted_thread_ids.append)
    _message, run = main.store.begin_run(conversation["id"], "remove this project", {"mode": "demo"})
    assistant = main.store.create_assistant_message(run.id)
    main.store.append_message(assistant.id, "completed", complete=True)
    main.store.add_event(run.id, "completed", {})
    main.store.create_approval(run.id, "test", {"value": True})
    with main.store.transaction() as conn:
        conn.execute(
            "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("artifact-1", run.id, "test", "artifact", "local://artifact", "{}", "2026-01-01T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO run_capability_snapshots VALUES (?, ?, ?, ?, ?)",
            (run.id, 2, '{"mode":"demo"}', "snapshot-hash", "2026-01-01T00:00:00+00:00"),
        )
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)

    removed = client.post(f"/projects/{project['id']}/remove")
    assert removed.status_code == 200
    assert removed.json()["removed"] is True
    assert removed.json()["archived"] is False
    assert client.get("/projects").json() == []
    assert [item["id"] for item in client.get("/projects", params={"state": "removed"}).json()] == [project["id"]]
    assert client.post(f"/projects/{project['id']}/archive").status_code == 409
    assert client.post(f"/projects/{project['id']}/conversations").status_code == 409

    restored = client.post(f"/projects/{project['id']}/restore-to-list")
    assert restored.status_code == 200
    assert restored.json()["removed"] is False
    assert client.get(f"/conversations/{conversation['id']}").status_code == 200

    deleted = client.delete(f"/projects/{project['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert deleted_thread_ids == [thread_id]
    assert client.get(f"/projects/{project['id']}").status_code == 404
    assert client.get(f"/conversations/{conversation['id']}").status_code == 404
    assert main.store.conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (conversation["id"],)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM runs WHERE conversation_id = ?", (conversation["id"],)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM events WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM approvals WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM artifacts WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM run_capability_snapshots WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM runtime_bindings WHERE conversation_id = ?", (conversation["id"],)).fetchone()[0] == 0
    assert main.store.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert workspace.is_dir()
    assert (workspace / "keep.txt").read_text(encoding="utf-8") == "the folder stays"


def test_project_removal_and_deletion_reject_active_runs(tmp_path: Path, monkeypatch):
    client = runtime_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(f"/projects/{project['id']}/conversations").json()
    import app.main as main

    main.store.begin_run(conversation["id"], "pending", {"mode": "demo"})
    assert client.post(f"/projects/{project['id']}/remove").status_code == 409
    assert client.delete(f"/projects/{project['id']}").status_code == 409
    assert client.get(f"/projects/{project['id']}").status_code == 200
