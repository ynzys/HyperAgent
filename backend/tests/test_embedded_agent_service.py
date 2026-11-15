import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


def _admin_headers(main):
    return {main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}


def _legacy_client(main, monkeypatch):
    middleware = [item for item in main.app.user_middleware
                  if getattr(item.kwargs.get("dispatch"), "__name__", "") != "gate_web_profile_until_authorized"]
    monkeypatch.setattr(main.app, "user_middleware", middleware)
    monkeypatch.setattr(main.app, "middleware_stack", None)
    return TestClient(main.app)


def test_legacy_agent_key_and_app_routes_are_disabled_in_web_mode(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    client = TestClient(main.app)
    for method, path in (
        ("get", "/admin/agent-service-apps"),
        ("post", "/admin/agent-service-apps"),
        ("get", "/admin/agent-service-apps/visibility"),
        ("delete", "/admin/agent-service-apps/app_test"),
        ("get", "/agent/v1/app"),
        ("post", "/agent/v1/sessions"),
        ("get", "/agent/v1/runs/run_test"),
    ):
        assert getattr(client, method)(path).status_code == 404
    client.close()


def test_web_startup_skips_legacy_sessions_for_deleted_apps(tmp_path):
    from app.store import Store

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    project_path = tmp_path / "projects" / "legacy"
    project_path.mkdir(parents=True)
    database = data_dir / "foundation.sqlite3"
    store = Store(database)
    store.create_agent_service_app("geotech-webapp", "Deleted legacy app")
    store.delete_agent_service_app("geotech-webapp")
    deleted_at = store.conn.execute(
        "SELECT deleted_at FROM agent_service_apps WHERE id = ?", ("geotech-webapp",)
    ).fetchone()["deleted_at"]
    project = store.open_project(str(project_path))
    conversation = store.create_conversation(project.id)
    store.conn.close()
    legacy_session = {
        "conversation_id": conversation.id,
        "project_id": project.id,
        "agent_name": "specialized-geotech-assistant",
        "context": "historical context",
    }
    (data_dir / "embedded_agent_sessions.json").write_text(json.dumps({
        "geotech:deleted": {**legacy_session, "session_id": "deleted-session"},
        "other:valid": {**legacy_session, "session_id": "valid-session"},
    }), encoding="utf-8")
    child_env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("HYDROAGENT_", "HYPERAGENT_"))
    }
    child_env.update({
        "HYDROAGENT_MODE": "web",
        "HYDROAGENT_WEB_DATA_DIR": str(data_dir),
        "HYDROAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYDROAGENT_WEB_PUBLIC_ORIGIN": "https://hydroagent.example",
        "HYDROAGENT_WEB_SMTP_HOST": "mail.example",
        "HYDROAGENT_WEB_SMTP_FROM": "noreply@hydroagent.example",
        "PYTHONIOENCODING": "utf-8",
    })
    startup = subprocess.run(
        [sys.executable, "-c", "from app import main; assert main.WEB_MODE"],
        cwd=Path(__file__).resolve().parents[1],
        env=child_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert startup.returncode == 0, startup.stderr

    restored = Store(database)
    deleted_app = restored.conn.execute(
        "SELECT status, deleted_at FROM agent_service_apps WHERE id = ?", ("geotech-webapp",)
    ).fetchone()
    assert deleted_app["status"] == "revoked"
    assert deleted_app["deleted_at"] == deleted_at
    with pytest.raises(KeyError):
        restored.agent_service_app("geotech-webapp")
    assert restored.embedded_agent_session("deleted-session") is None
    assert restored.embedded_agent_session("valid-session", "legacy-import")["context"] == "historical context"
    restored.conn.close()


def test_embedded_agent_sessions_are_owned_by_registered_app_keys(monkeypatch, tmp_path):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_CONFIG", SimpleNamespace(project_root=tmp_path / "web-projects"))
    client = _legacy_client(main, monkeypatch)
    admin_headers = _admin_headers(main)

    denied_admin_list = client.get(
        "/admin/agent-service-apps",
        headers={main.RUNTIME_WRITE_TOKEN_HEADER: "invalid-admin-token"},
    )
    assert denied_admin_list.status_code == 403
    app_created = client.post(
        "/admin/agent-service-apps",
        headers=admin_headers,
        json={"name": "Integration Geotech App"},
    )
    assert app_created.status_code == 200
    app_record = app_created.json()["app"]
    app_key = app_created.json()["api_key"]
    assert app_record["status"] == "active"
    assert "credential_hash" not in app_record
    assert app_key.startswith(app_record["credential_prefix"])
    assert app_record["credential_prefix"] == app_key[:32]

    external_key = "geotech-test-private-resume"
    denied = client.post("/agent/v1/sessions", json={"external_key": external_key})
    assert denied.status_code == 401

    headers = {"X-HydroAgent-App-Key": app_key}
    created = client.post(
        "/agent/v1/sessions",
        headers=headers,
        json={"external_key": external_key, "context": "project facts v1"},
    )
    assert created.status_code == 200
    first = created.json()
    assert first["app_id"] == app_record["id"]
    assert first["resumed"] is False

    resumed = client.post(
        "/agent/v1/sessions",
        headers=headers,
        json={"external_key": external_key, "context": "project facts v2"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["session_id"] == first["session_id"]
    assert resumed.json()["resumed"] is True

    detail = client.get(f"/agent/v1/sessions/{first['session_id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["context"] == "project facts v2"
    assert detail.json()["conversation"]["messages"] == []

    listed = client.get("/agent/v1/sessions?external_key_prefix=geotech-test", headers=headers)
    assert listed.status_code == 200
    assert [item["session_id"] for item in listed.json()["items"]] == [first["session_id"]]

    second_session = client.post(
        "/agent/v1/sessions",
        headers=headers,
        json={"external_key": "geotech-test-another-session", "context": "another conversation"},
    )
    assert second_session.status_code == 200
    assert second_session.json()["project_id"] == first["project_id"]

    second_app = client.post(
        "/admin/agent-service-apps",
        headers=admin_headers,
        json={"name": "Another Authorized App"},
    ).json()
    other_headers = {"X-HydroAgent-App-Key": second_app["api_key"]}
    same_external_key = client.post(
        "/agent/v1/sessions",
        headers=other_headers,
        json={"external_key": external_key, "context": "another app's independent context"},
    )
    assert same_external_key.status_code == 200
    assert same_external_key.json()["session_id"] != first["session_id"]
    assert same_external_key.json()["app_id"] == second_app["app"]["id"]
    assert same_external_key.json()["project_id"] != first["project_id"]
    assert client.get(f"/agent/v1/sessions/{first['session_id']}", headers=other_headers).status_code == 404
    assert client.get("/agent/v1/runs/not-a-run", headers=headers).status_code == 404


def test_embedded_agent_sessions_can_be_deleted_only_by_their_owner(monkeypatch, tmp_path):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_CONFIG", SimpleNamespace(project_root=tmp_path / "web-projects"))
    client = _legacy_client(main, monkeypatch)
    admin_headers = _admin_headers(main)
    registered = client.post(
        "/admin/agent-service-apps", headers=admin_headers, json={"name": "Session Delete Test"}
    ).json()
    session_headers = {"X-HydroAgent-App-Key": registered["api_key"]}
    created = client.post(
        "/agent/v1/sessions",
        headers=session_headers,
        json={"external_key": "session-delete-test"},
    ).json()
    other_app = client.post(
        "/admin/agent-service-apps", headers=admin_headers, json={"name": "Different Session Owner"}
    ).json()
    other_headers = {"X-HydroAgent-App-Key": other_app["api_key"]}

    async def delete_conversation(conversation_id: str):
        main.store.delete_conversation(conversation_id)

    monkeypatch.setattr(main.service, "delete_conversation", delete_conversation)
    denied = client.delete(f"/agent/v1/sessions/{created['session_id']}", headers=other_headers)
    assert denied.status_code == 404
    deleted = client.delete(f"/agent/v1/sessions/{created['session_id']}", headers=session_headers)
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert client.get("/agent/v1/sessions", headers=session_headers).json()["items"] == []
    assert client.get(f"/agent/v1/sessions/{created['session_id']}", headers=session_headers).status_code == 404

def test_agent_service_app_keys_are_one_time_and_rotation_invalidates_old_key(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    client = _legacy_client(main, monkeypatch)
    headers = _admin_headers(main)
    app_record = client.post(
        "/admin/agent-service-apps", headers=headers, json={"name": "Key Rotation Test"}
    ).json()
    old_key = app_record["api_key"]
    assert old_key.startswith(app_record["app"]["credential_prefix"])
    rotated = client.post(
        f"/admin/agent-service-apps/{app_record['app']['id']}/credential", headers=headers
    ).json()
    assert rotated["app"]["credential_prefix"] != app_record["app"]["credential_prefix"]
    assert rotated["api_key"].startswith(rotated["app"]["credential_prefix"])
    assert client.post(
        "/agent/v1/sessions",
        headers={"X-HydroAgent-App-Key": old_key},
        json={"external_key": "rotation-test"},
    ).status_code == 401


def test_deleting_app_revokes_key_hides_app_and_preserves_sessions(tmp_path):
    from app.store import Store

    store = Store(tmp_path / "delete-app.sqlite3")
    app = store.create_agent_service_app("delete-test", "Delete Test")
    store.save_agent_service_app_credential("delete-test", "credential-hash", "ha1.delete-test.prefix")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = store.open_project(str(project_path))
    conversation = store.create_conversation(project.id)
    store.upsert_embedded_agent_session({
        "session_id": "session-to-preserve",
        "app_id": app["id"],
        "external_key": "external-history-key",
        "conversation_id": conversation.id,
        "project_id": project.id,
        "agent_name": "specialized-geotech-assistant",
        "context": "historical context",
    })

    assert store.delete_agent_service_app(app["id"]) == {"id": app["id"], "deleted": True}
    assert store.list_agent_service_apps() == []
    assert store.agent_service_app_credential(app["id"]) is None
    assert store.embedded_agent_session("session-to-preserve", app["id"])["context"] == "historical context"
    with pytest.raises(KeyError):
        store.delete_agent_service_app(app["id"])


def test_delete_app_admin_route(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main.store, "delete_agent_service_app", lambda app_id: {"id": app_id, "deleted": True})
    client = _legacy_client(main, monkeypatch)
    headers = _admin_headers(main)

    denied = client.delete("/admin/agent-service-apps/app_test", headers={main.RUNTIME_WRITE_TOKEN_HEADER: "invalid"})
    assert denied.status_code == 403
    deleted = client.delete("/admin/agent-service-apps/app_test", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json() == {"id": "app_test", "deleted": True}


def test_agent_service_and_admin_cors_preflights_reach_cors_middleware(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    origin = "http://localhost:7173"
    client = _legacy_client(main, monkeypatch)

    for path, requested_headers, method in (
        ("/admin/agent-service-apps", "x-hydroagent-runtime-token", "GET"),
        ("/agent/v1/sessions", "x-hydroagent-app-key,content-type", "POST"),
    ):
        response = client.options(
            path,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": requested_headers,
                main.RUNTIME_WRITE_TOKEN_HEADER: "invalid-admin-token",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


def test_external_projects_remain_hidden_from_workspace_without_legacy_global_toggle(monkeypatch, tmp_path):
    from app import main

    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_CONFIG", SimpleNamespace(project_root=tmp_path / "web-projects", data_dir=tmp_path / "web-data"))
    client = _legacy_client(main, monkeypatch)
    admin_headers = _admin_headers(main)

    app_record = client.post("/admin/agent-service-apps", headers=admin_headers, json={"name": "Visibility Test"}).json()["app"]
    project = main._embedded_agent_project(app_record["id"])

    assert main._agent_service_projects_visible() is False
    assert project.id not in {item["id"] for item in client.get("/projects?state=active").json()}
    assert project.id not in {item["id"] for item in client.get("/projects?state=archived").json()}

    main.store.archive_project(project.id)
    assert project.id not in {item["id"] for item in client.get("/projects?state=archived").json()}

@pytest.mark.asyncio
async def test_embedded_billing_shares_subscription_cycle_limits_and_other_projects(monkeypatch, tmp_path):
    from app import main
    from app.web_identity import WebIdentityStore
    identity = WebIdentityStore(tmp_path / 'billing.sqlite3')
    try:
        account, token = identity.create_pending_account(login='shared-billing', email='shared@example.test', display_name='Shared', password='shared-password-123')
        identity.verify_email(token)
        plan = identity.save_subscription_plan(plan_id=None, name='Daily', price_fen=100, monthly_quota_fen=1000, period_kind='day', period_quota_fen=100, active=True, actor_account_id=account.id)
        identity.assign_account_subscription(account.id, plan['id'], actor_account_id=account.id)
        identity.adjust_account_balance(account.id, 1000, actor_account_id=account.id, note='test balance')
        grant = identity.service_grant(account.id)
        identity.reserve_run_quota(account.id, reservation_id='other-reservation', conversation_id='other-chat', month_key=grant.subscription_cycle_key, monthly_quota_fen=1000, subscription_period_kind='day', subscription_period_quota_fen=100, concurrency_limit=3, used_tokens=0, active_run_ids=set(), active_conversation_ids=set(), run_usage={}, estimated_input_tokens=1_000_000, input_price_fen_per_million=100, output_price_fen_per_million=200)
        identity.bind_run_quota_reservation('other-reservation', 'other-running')
        monkeypatch.setattr(identity, 'owned_project_ids', lambda _: ['other-project', 'embedded-project'])
        monkeypatch.setattr(main, 'WEB_IDENTITY_STORE', identity)
        record = {'project_id':'embedded-project','conversation_id':'embedded-chat','agent_name':'test','context':''}
        runtime = SimpleNamespace(
            embedded_agent_session=lambda *_: record,
            agent_service_app=lambda _: {'billing_account_id':account.id},
            project=lambda _: SimpleNamespace(),
            conversations=lambda project, state: [SimpleNamespace(id='other-chat')] if project=='other-project' and state=='active' else [],
            conversation_detail=lambda _: SimpleNamespace(runs=[SimpleNamespace(id='other-running',status='running',started_at=None)]),
            events_after=lambda *_: [],
        )
        monkeypatch.setattr(main, 'store', runtime)
        monkeypatch.setattr(main, 'agent_manager', SimpleNamespace(resolve=lambda *_: SimpleNamespace(scope='project')))
        monkeypatch.setattr(main, 'app_integration_manager', SimpleNamespace(status=lambda _: False))
        monkeypatch.setattr(main, 'service', SimpleNamespace(context_usage=lambda *_: SimpleNamespace(estimated_prompt_tokens=1)))
        async def start(*args, **kwargs):
            raise RuntimeError('stop before model invocation')
        monkeypatch.setattr(main, 'conversation_ingress', SimpleNamespace(start_desktop=start))
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            await main.send_embedded_agent_message('session',main.AgentServiceMessageRequest(content='test'),SimpleNamespace(state=SimpleNamespace(agent_service_app_id='app')))
        assert exc.value.status_code == 409
        other = identity._conn.execute("SELECT * FROM web_run_quota_reservations WHERE id='other-reservation'").fetchone()
        assert other['status'] == 'reserved'
        row = identity._conn.execute("SELECT * FROM web_run_quota_reservations WHERE id!='other-reservation'").fetchone()
        assert row['month_key'] == grant.subscription_cycle_key
        assert row['subscription_period_key'].startswith('day:')
        assert row['subscription_period_quota_units'] == 100_000_000
        assert row['reserved_subscription_amount_units'] == 0
        assert identity.settle_run_quota_reservation('other-running',1_000_000)
        assert identity.billing_account(account.id)['monthly_subscription']['used_units'] == 100_000_000
    finally:
        identity.close()
