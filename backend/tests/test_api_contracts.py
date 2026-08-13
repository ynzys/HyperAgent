import importlib

import pytest
from fastapi.testclient import TestClient

from app.models import RunStatus


@pytest.fixture()
def main_app(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
    import app.main as main

    return importlib.reload(main)


def _project_conversation_run(main_app, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    _message, run = main_app.store.begin_run(
        conversation.id,
        "go",
        {"profile": {"id": "secret-profile"}},
        {
            "version": "capability_snapshot.v1",
            "revision": 2,
            "tool_runtime": {"version": "native-v1", "execution_backend": "filesystem"},
            # Deliberately divergent from the Run's permission_policy_json.
            # The public summary must use the dedicated per-Run policy snapshot.
            "permission_policy": {
                "execution_backend": "local_shell",
                "filesystem_read": "allow",
                "filesystem_write": "allow",
                "execute": "allow",
            },
        },
        main_app.store.project_permission_policy(project.id),
    )
    main_app.store.mark_run(run.id, RunStatus.RUNNING)
    return conversation, main_app.store.run(run.id)


def assert_public_run_summary(payload):
    assert payload["id"]
    assert payload["trigger_message_id"]
    assert isinstance(payload["side_effect_event_count"], int)
    assert "model_snapshot" not in payload
    assert "capability_snapshot" not in payload
    assert "permission_policy" not in payload
    assert "conversation_id" not in payload
    assert payload["capability_summary"] == {
        "version": "run_capability_summary.v1",
        "snapshot_version": "capability_snapshot.v1",
        "snapshot_revision": 2,
        "tool_runtime_version": "native-v1",
        "execution_backend": "filesystem",
        "model_id": None,
        "model_context_window": None,
        "model_capability_source": None,
        "permission_preset": "controlled",
        "approval_required": True,
        "tool_permissions": [
            {"id": "workspace.read", "decision": "interrupt"},
            {"id": "workspace.write", "decision": "interrupt"},
            {"id": "shell.execute", "decision": "deny"},
        ],
    }


def test_conversation_detail_returns_public_run_summaries(main_app, tmp_path):
    conversation, run = _project_conversation_run(main_app, tmp_path)
    main_app.store.add_event(run.id, "approval_required", {"version": "run_event.v1"})
    client = TestClient(main_app.app)

    response = client.get(f"/conversations/{conversation.id}")

    assert response.status_code == 200
    payload = response.json()["runs"][0]
    assert_public_run_summary(payload)
    assert payload["side_effect_event_count"] == 1


def test_reserved_capability_snapshot_event_is_not_a_current_side_effect(main_app, tmp_path):
    conversation, run = _project_conversation_run(main_app, tmp_path)
    main_app.store.add_event(run.id, "capability.snapshot.updated", {"version": "run_event.v1"})
    client = TestClient(main_app.app)

    response = client.get(f"/conversations/{conversation.id}")

    assert response.status_code == 200
    payload = response.json()["runs"][0]
    assert payload["side_effect_event_count"] == 0


def test_app_lifespan_closes_store(main_app, monkeypatch):
    closed: list[bool] = []

    def close_store() -> None:
        closed.append(True)

    monkeypatch.setattr(main_app.store, "close", close_store)
    with TestClient(main_app.app) as client:
        assert client.get("/health").status_code == 200

    assert closed == [True]


def test_health_reports_runtime_paths(main_app):
    client = TestClient(main_app.app)

    payload = client.get("/health").json()

    assert payload["ok"] is True
    assert payload["data_root"]
    assert payload["state_root"]
    assert payload["log_root"]
    assert payload["database"].endswith("foundation.sqlite3")
    assert payload["runtime_dir"].endswith("runtime")


def test_data_dir_is_the_exact_runtime_state_root(main_app, tmp_path):
    expected = tmp_path / "data"

    assert main_app.DATA_ROOT == expected
    assert main_app.STATE_ROOT == expected
    assert main_app.LOG_ROOT == expected / "logs"
    assert main_app.store.path == expected / "foundation.sqlite3"


def test_send_message_returns_public_run_summary(main_app, tmp_path, monkeypatch):
    conversation, run = _project_conversation_run(main_app, tmp_path)
    message = main_app.store.create_completed_assistant_message(run.id, "queued")

    async def fake_start(conversation_id, content):
        assert conversation_id == conversation.id
        assert content == "hello"
        return message, run, False

    monkeypatch.setattr(main_app.service, "start", fake_start)
    client = TestClient(main_app.app)

    response = client.post(f"/conversations/{conversation.id}/messages", json={"content": "hello"})

    assert response.status_code == 200
    assert_public_run_summary(response.json()["run"])


def test_decide_approval_returns_public_run_summary(main_app, tmp_path, monkeypatch):
    _conversation, run = _project_conversation_run(main_app, tmp_path)
    approval = main_app.store.create_approval(run.id, "deepagents.tool-interrupt", {"interrupt": {"action_requests": [{"name": "read_file"}]}})

    async def fake_decide_approval(approval_id, decision):
        assert approval_id == approval.id
        assert decision.value == "approve"
        return approval, run

    monkeypatch.setattr(main_app.service, "decide_approval", fake_decide_approval)
    client = TestClient(main_app.app)

    response = client.post(f"/approvals/{approval.id}/decision", json={"decision": "approve"})

    assert response.status_code == 200
    assert_public_run_summary(response.json()["run"])


def test_run_errors_use_stable_structured_detail(main_app):
    client = TestClient(main_app.app)

    response = client.get("/runs/missing/events")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "run_not_found"


def test_mcp_crud_and_catalog_are_scoped_to_global_and_project(main_app, tmp_path):
    workspace = tmp_path / "mcp-project"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    client = TestClient(main_app.app)

    saved = client.post("/mcp/servers", json={
        "scope": "global",
        "server_id": "local-tools",
        "transport": "stdio",
        "command": "python",
        "enabled": True,
        "args": ["server.py"],
        "enabled": True,
        "trusted": False,
    })
    assert saved.status_code == 200
    assert saved.json()["transport"] == "stdio"
    assert saved.json()["trusted"] is False

    project_saved = client.post("/mcp/servers", json={
        "scope": "project",
        "server_id": "project-tools",
        "project_id": project.id,
        "transport": "streamhttp",
        "url": "https://example.test/mcp",
        "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
    })
    assert project_saved.status_code == 200
    catalog = client.get(f"/mcp/servers?project_id={project.id}")
    assert catalog.status_code == 200
    assert [item["server_id"] for item in catalog.json()["servers"]] == ["local-tools", "project-tools"]

    deleted = client.delete(f"/mcp/servers/global/local-tools")
    assert deleted.status_code == 200


def test_mcp_test_requires_explicit_trust(main_app):
    client = TestClient(main_app.app)
    response = client.post("/mcp/servers", json={
        "scope": "global",
        "server_id": "untrusted",
        "transport": "stdio",
        "command": "python",
        "enabled": True,
    })
    assert response.status_code == 200
    tested = client.post("/mcp/servers/global/untrusted/test")
    assert tested.status_code == 422
    assert "not trusted" in tested.json()["detail"]["detail"]
