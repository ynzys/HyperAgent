from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agent_integration import AppIntegrationManager
from app.mcp_adapter import McpAdapter, McpConnectionError, McpDiscoveryResult, McpToolDescriptor


PROFILE = """---
schema_version: 2
name: specialized-geotech-assistant
version: 0.4.0
description: App integration test
capabilities:
  inherit: parent
  native:
    allow: []
    deny: [ls, read_file, glob, grep, write_file, edit_file, delete_file, execute, task, write_todos]
  builtin:
    allow: []
  mcp:
    requires:
      - server: geotech-workbench
        scope: project
        tools: [get_project_context, submit_analysis_proposal]
max_turns: 16
---
Use only actual project facts.
"""


@pytest.fixture
def integration(monkeypatch, tmp_path):
    from app import main
    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_CONFIG", SimpleNamespace(project_root=tmp_path / "projects"))
    monkeypatch.setattr(main, "app_integration_manager", AppIntegrationManager(main.STATE_ROOT))
    client = _legacy_client(main, monkeypatch)
    admin = {main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    record = client.post("/admin/agent-service-apps", headers=admin, json={"name": "Scoped tools"}).json()
    headers = {"X-HyperAgent-App-Key": record["api_key"], main.RUNTIME_WRITE_TOKEN_HEADER: "not-admin"}
    payload = {"agent_name": "specialized-geotech-assistant", "agent_content": PROFILE,
               "server_id": "geotech-workbench", "mcp_url": "https://geo.example/mcp", "mcp_bearer": "private-mcp-secret"}
    calls = []
    async def discover(self, scope, server_id, project_path=None):
        config = self.manager.server_config(scope, server_id, project_path)
        assert scope == "project"
        assert config["headers"]["Authorization"] == "Bearer private-mcp-secret"
        calls.append(config["url"])
        return McpDiscoveryResult(tools=[McpToolDescriptor(name=t) for t in ["get_project_context", "submit_analysis_proposal"]])
    monkeypatch.setattr(McpAdapter, "discover", discover)
    return main, client, admin, record, headers, payload, calls


def _legacy_client(main, monkeypatch):
    # Exercise legacy route handlers behind the app's Web-profile 404 gate.
    middleware = [item for item in main.app.user_middleware
                  if getattr(item.kwargs.get("dispatch"), "__name__", "") != "gate_web_profile_until_authorized"]
    monkeypatch.setattr(main.app, "user_middleware", middleware)
    monkeypatch.setattr(main.app, "middleware_stack", None)
    return TestClient(main.app)


def enable(integration):
    main, client, admin, record, headers, payload, calls = integration
    response = client.put(f"/admin/agent-service-apps/{record['app']['id']}/permissions", headers=admin, json={"manage_integration": True})
    assert response.status_code == 200
    return client.put("/agent/v1/integration", headers=headers, json=payload)


def test_app_permission_is_explicit_and_not_self_grantable(integration):
    main, client, admin, record, headers, payload, calls = integration
    assert record["app"]["manage_integration"] is False
    assert client.put("/agent/v1/integration", headers=headers, json=payload).status_code == 403
    assert client.put(f"/admin/agent-service-apps/{record['app']['id']}/permissions", headers=headers, json={"manage_integration": True}).status_code == 403
    assert not calls
    assert enable(integration).status_code == 200
    client.put(f"/admin/agent-service-apps/{record['app']['id']}/permissions", headers=admin, json={"manage_integration": False})
    assert client.put("/agent/v1/integration", headers=headers, json=payload).status_code == 403
    # Revoking management preserves session use and the existing configuration.
    assert client.get("/agent/v1/integration", headers=headers).json()["integration"]["status"] == "ready"


def test_app_identity_requires_key_and_exposes_only_own_public_fields(integration):
    main, client, admin, record, headers, payload, calls = integration
    assert client.get("/agent/v1/app").status_code == 401
    response = client.get("/agent/v1/app", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"app": {"id": record["app"]["id"], "name": "Scoped tools",
        "status": "active", "manage_integration": False}}
    assert record["api_key"] not in response.text
    assert enable(integration).status_code == 200
    assert client.get("/agent/v1/app", headers=headers).json()["app"]["manage_integration"] is True
    other = client.post("/admin/agent-service-apps", headers=admin, json={"name": "Other identity"}).json()
    assert client.get("/agent/v1/app", headers={"X-HyperAgent-App-Key": other["api_key"]}).json()["app"]["id"] == other["app"]["id"]
    client.post(f"/admin/agent-service-apps/{record['app']['id']}/revoke", headers=admin)
    assert client.get("/agent/v1/app", headers=headers).status_code == 401


def test_install_is_app_owned_repeatable_and_used_by_existing_sessions(integration):
    main, client, admin, record, headers, payload, calls = integration
    session = client.post("/agent/v1/sessions", headers=headers, json={"external_key": "before-install"}).json()
    first = enable(integration)
    assert first.status_code == 200, first.text
    result = first.json()
    project = main.store.project(session["project_id"])
    assert result["project_id"] == project.id
    assert "private-mcp-secret" not in first.text
    assert main.agent_manager.resolve(payload["agent_name"], project).scope == "project"
    profile = main.agent_manager.resolve(payload["agent_name"], project)
    snapshot = main.service._agent_snapshot(profile, mode="direct", project=project,
        skill_sources=main.skill_manager.sources_for_runtime(project))
    assert snapshot["resolved_mcp_refs"] == ["mcp:project:geotech-workbench"]
    assert snapshot["resolved_mcp_tool_filters"]["mcp:project:geotech-workbench"] == payload_tools()
    assert main.store.project_permission_policy(project.id).execute.value == "allow"
    config = main.mcp_manager.server_config("project", payload["server_id"], Path(project.canonical_path))
    assert config["toolAllowlist"] == ["get_project_context", "submit_analysis_proposal"]
    assert client.put("/agent/v1/integration", headers=headers, json=payload).json() == result
    updated = {**payload, "agent_content": PROFILE.replace("0.4.0", "0.5.0"), "mcp_url": "https://new.example/mcp"}
    assert client.put("/agent/v1/integration", headers=headers, json=updated).json()["agent_version"] == "0.5.0"
    assert main.agent_manager.resolve(payload["agent_name"], project).version == "0.5.0"
    other = client.post("/admin/agent-service-apps", headers=admin, json={"name": "Other app", "manage_integration": True}).json()
    other_headers = {"X-HyperAgent-App-Key": other["api_key"]}
    assert client.get("/agent/v1/integration", headers=other_headers).json()["integration"] is None
    assert client.put("/agent/v1/integration", headers=other_headers, json=payload).json()["project_id"] != project.id
    assert main.mcp_manager.server_config("project", payload["server_id"], Path(project.canonical_path))["url"] == "https://new.example/mcp"


@pytest.mark.parametrize("change", [
    {"agent_content": PROFILE.replace("scope: project", "scope: global")},
    {"agent_content": PROFILE.replace("allow: []", "allow: [execute]", 1)},
    {"agent_content": PROFILE.replace("deny: [ls, read_file, glob, grep, write_file, edit_file, delete_file, execute, task, write_todos]", "deny: []")},
    {"agent_content": PROFILE.replace("server: geotech-workbench", "server: another-app")},
    {"project_id": "foreign-project"},
    {"scope": "global"},
    {"mcp_url": "https://geo.example/${RUNTIME_SECRET}"},
    {"mcp_bearer": "${RUNTIME_SECRET}"},
    {"agent_content": PROFILE.replace("deny: [ls, read_file, glob, grep, write_file, edit_file, delete_file, execute, task, write_todos]", "deny: [{}]")},
])
def test_provisioning_rejects_cross_scope_and_native_escalation(integration, change):
    main, client, admin, record, headers, payload, calls = integration
    assert enable(integration).status_code == 200
    original = client.get("/agent/v1/integration", headers=headers).json()
    denied = client.put("/agent/v1/integration", headers=headers, json={**payload, **change})
    assert denied.status_code == 422
    assert "private-mcp-secret" not in denied.text
    assert client.get("/agent/v1/integration", headers=headers).json() == original


def test_failed_discovery_preserves_working_config(integration, monkeypatch):
    main, client, admin, record, headers, payload, calls = integration
    result = enable(integration).json()
    project = main.store.project(result["project_id"])
    original = main.agent_manager.read_agent("project", payload["agent_name"], project)
    async def failed(*args):
        raise McpConnectionError("unreachable")
    monkeypatch.setattr(McpAdapter, "discover", failed)
    response = client.put("/agent/v1/integration", headers=headers, json={**payload, "agent_content": PROFILE.replace("0.4.0", "0.5.0")})
    assert response.status_code == 422
    assert main.agent_manager.read_agent("project", payload["agent_name"], project) == original


def test_permission_revoked_during_discovery_prevents_write(integration, monkeypatch):
    main, client, admin, record, headers, payload, calls = integration
    assert enable(integration).status_code == 200
    async def revoke(*args):
        main.store.save_agent_service_app_permissions(record["app"]["id"], manage_integration=False)
        return McpDiscoveryResult(tools=[McpToolDescriptor(name=t) for t in ["get_project_context", "submit_analysis_proposal"]])
    monkeypatch.setattr(McpAdapter, "discover", revoke)
    response = client.put("/agent/v1/integration", headers=headers, json={**payload, "agent_content": PROFILE.replace("0.4.0", "0.5.0")})
    assert response.status_code == 403
    assert client.get("/agent/v1/integration", headers=headers).json()["integration"]["agent_version"] == "0.4.0"


def payload_tools():
    return ["get_project_context", "submit_analysis_proposal"]


@pytest.mark.parametrize("action", ["credential", "revoke", "delete"])
def test_key_invalidated_during_discovery_prevents_write(integration, monkeypatch, action):
    main, client, admin, record, headers, payload, calls = integration
    result = enable(integration).json()
    project = main.store.project(result["project_id"])
    async def invalidate(*args):
        path = f"/admin/agent-service-apps/{record['app']['id']}"
        response = client.delete(path, headers=admin) if action == "delete" else client.post(path + "/" + action, headers=admin)
        assert response.status_code == 200
        return McpDiscoveryResult(tools=[McpToolDescriptor(name=t) for t in payload_tools()])
    monkeypatch.setattr(McpAdapter, "discover", invalidate)
    response = client.put("/agent/v1/integration", headers=headers,
        json={**payload, "agent_content": PROFILE.replace("0.4.0", "0.5.0")})
    assert response.status_code == 401
    assert main.app_integration_manager.status(project)["agent_version"] == "0.4.0"


def test_missing_required_tool_preserves_configuration(integration, monkeypatch):
    main, client, admin, record, headers, payload, calls = integration
    result = enable(integration).json()
    async def incomplete(*args):
        return McpDiscoveryResult(tools=[McpToolDescriptor(name="get_project_context")])
    monkeypatch.setattr(McpAdapter, "discover", incomplete)
    response = client.put("/agent/v1/integration", headers=headers,
        json={**payload, "agent_content": PROFILE.replace("0.4.0", "0.5.0")})
    assert response.status_code == 422
    assert client.get("/agent/v1/integration", headers=headers).json()["integration"] == result


def test_failed_policy_activation_rolls_back_all_files(integration, monkeypatch):
    main, client, admin, record, headers, payload, calls = integration
    result = enable(integration).json()
    project = main.store.project(result["project_id"])
    original = main.agent_manager.read_agent("project", payload["agent_name"], project)
    config = main.mcp_manager.server_config("project", payload["server_id"], Path(project.canonical_path))
    def failed(*args):
        raise OSError("injected activation failure")
    monkeypatch.setattr(main.store, "save_project_permission_preset", failed)
    response = client.put("/agent/v1/integration", headers=headers,
        json={**payload, "agent_content": PROFILE.replace("0.4.0", "0.5.0"), "mcp_url": "https://changed.example/mcp"})
    assert response.status_code == 422
    assert main.agent_manager.read_agent("project", payload["agent_name"], project) == original
    assert main.mcp_manager.server_config("project", payload["server_id"], Path(project.canonical_path)) == config
    assert client.get("/agent/v1/integration", headers=headers).json()["integration"] == result


def test_upgrade_preserves_old_key_and_requires_explicit_permission(tmp_path):
    from app.store import Store
    path = tmp_path / "legacy.sqlite3"
    old = Store(path)
    old.create_agent_service_app("legacy-app", "Legacy app")
    old.save_agent_service_app_credential("legacy-app", "saved-hash", "prefix")
    old.conn.execute("ALTER TABLE agent_service_apps DROP COLUMN manage_integration")
    old.conn.execute("PRAGMA user_version = 28")
    old.conn.commit()
    old.close()
    upgraded = Store(path)
    try:
        assert upgraded.agent_service_app("legacy-app")["manage_integration"] is False
        assert upgraded.agent_service_app_credential("legacy-app")["credential_hash"] == "saved-hash"
        assert list(tmp_path.rglob("*.v28.*.sqlite3"))
    finally:
        upgraded.close()


def test_embedded_agent_runs_reserve_usage_against_app_billing_account(monkeypatch, tmp_path):
    from app import main
    from app.web_identity import WebIdentityStore

    identity_store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    admin = identity_store.bootstrap_admin(
        login="billing-admin", email="billing-admin@example.test", display_name="Billing Admin",
        password="billing-admin-password",
    )
    assert admin is not None
    identity_store.set_token_prices_fen_per_million(100, 200, actor_account_id=admin.id)
    identity_store.adjust_account_balance(admin.id, 100, actor_account_id=admin.id, note="Agent Service test funds")
    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_CONFIG", SimpleNamespace(project_root=tmp_path / "web-projects"))
    monkeypatch.setattr(main, "WEB_IDENTITY_STORE", identity_store)
    client = _legacy_client(main, monkeypatch)
    admin_headers = {main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    try:
        created = client.post("/admin/agent-service-apps", headers=admin_headers, json={"name": "Billable app"})
        assert created.status_code == 200, created.text
        app = created.json()["app"]
        assert app["billing_account_id"] == admin.id
        headers = {"X-HyperAgent-App-Key": created.json()["api_key"]}
        session_response = client.post("/agent/v1/sessions", headers=headers, json={"external_key": "billable"})
        assert session_response.status_code == 200, session_response.text
        session = session_response.json()

        async def fake_start_desktop(*_args, **_kwargs):
            return SimpleNamespace(id="message-billable"), SimpleNamespace(id="run-billable"), False

        monkeypatch.setattr(main.conversation_ingress, "start_desktop", fake_start_desktop)
        monkeypatch.setattr(main.service, "context_usage", lambda *_args: SimpleNamespace(estimated_prompt_tokens=100))
        monkeypatch.setattr(main, "run_summary_response", lambda run: {"id": run.id})
        response = client.post(
            f"/agent/v1/sessions/{session['session_id']}/messages",
            headers=headers,
            json={"content": "billable request"},
        )
        assert response.status_code == 200, response.text
        reservation = identity_store._conn.execute(
            "SELECT account_id,run_id,status FROM web_run_quota_reservations WHERE run_id='run-billable'"
        ).fetchone()
        assert tuple(reservation) == (admin.id, "run-billable", "reserved")
        assert identity_store.project_owner_account_id(session["project_id"]) == admin.id
    finally:
        identity_store.close()


def test_management_permission_endpoint_is_web_only(integration, monkeypatch):
    main, client, admin, record, headers, payload, calls = integration
    monkeypatch.setattr(main, "WEB_MODE", False)
    response = client.put(f"/admin/agent-service-apps/{record['app']['id']}/permissions",
        headers=admin, json={"manage_integration": True})
    assert response.status_code == 404


@pytest.mark.parametrize("fallback", ["missing", "global"])
def test_missing_app_profile_never_falls_back_to_other_scope(integration, monkeypatch, fallback):
    main, client, admin, record, headers, payload, calls = integration
    assert enable(integration).status_code == 200
    session = client.post("/agent/v1/sessions", headers=headers, json={"external_key": "fail-closed"}).json()
    def unavailable(*args):
        if fallback == "missing":
            raise ValueError("Profile not found")
        return SimpleNamespace(scope="global")
    monkeypatch.setattr(main.agent_manager, "resolve", unavailable)
    response = client.post(f"/agent/v1/sessions/{session['session_id']}/messages", headers=headers, json={"content": "test"})
    assert response.status_code == 409


def test_app_cannot_select_another_project_profile(integration):
    main, client, admin, record, headers, payload, calls = integration
    result = enable(integration).json()
    project = main.store.project(result["project_id"])
    main.agent_manager.save_agent("project", "another-profile", PROFILE.replace("name: specialized-geotech-assistant", "name: another-profile"), project)
    response = client.post("/agent/v1/sessions", headers=headers,
        json={"external_key": "other-profile", "agent_name": "another-profile"})
    assert response.status_code == 400
