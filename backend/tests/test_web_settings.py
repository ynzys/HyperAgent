from __future__ import annotations

import asyncio
import csv
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.agents import AgentManager
from app.env_store import LocalEnvStore
from app.mcp import McpManager
from app.models import RunStatus, ScheduleRunStatus
from app.skills import SkillManager
from app.store import Store
from app.web_auth import create_web_auth_router
from app.web_identity import WebIdentityStore
from app.web_model_scopes import model_scope_key

ORIGIN = "http://testserver"
PREFIX = "/api/web/v1"


@pytest.fixture
def settings_client(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.state.web_public_origin = ORIGIN
    schedule_runner = {}
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, env_store=env_store,
        skill_manager=SkillManager(tmp_path), agent_manager=AgentManager(tmp_path),
        mcp_manager=McpManager(tmp_path), runtime_service=SimpleNamespace(),
        register_schedule_runner=lambda callback: schedule_runner.update(callback=callback),
    ))
    app.state.schedule_runner = schedule_runner
    with TestClient(app) as client:
        yield client, identity, runtime
    identity.close()
    runtime.close()


def csrf(client):
    return {"origin": ORIGIN, "x-hyperagent-csrf": client.get(f"{PREFIX}/auth/csrf").json()["csrf_token"]}


def login(client, identity, role="admin"):
    account, token = identity.create_pending_account(
        login=role, email=f"{role}@example.test", display_name=role, password="long-test-password",
    )
    identity.verify_email(token)
    if role == "admin":
        with identity._lock:
            identity._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account.id,))
            identity._conn.commit()
    response = client.post(f"{PREFIX}/auth/login", headers=csrf(client), json={"login": role, "password": "long-test-password"})
    assert response.status_code == 200
    return account.id


@pytest.mark.parametrize("method,path,body", [
    ("PUT", "/context-settings", {"auto_compact_threshold": 0.8}),
    ("PUT", "/admin/settings/application", {"default_web_url": "https://example.test"}),
    ("PUT", "/admin/settings/web", {"provider": "duckduckgo", "max_search_calls_per_run": 9}),
    ("PUT", "/admin/settings/publishing", {"mode": "domain", "base_url": "https://pages.example.test"}),
    ("POST", "/admin/settings/audio-profiles", {"name": "ASR", "base_url": "https://example.test", "model": "asr", "api_key_env": "ASR_TEST"}),
    ("POST", "/admin/settings/video-profiles", {"name": "Video", "base_url": "https://example.test", "model": "vision", "api_key_env": "VIDEO_TEST"}),
    ("PUT", "/admin/catalog/skills/global/test", {"content": "test"}),
    ("PUT", "/admin/catalog/agents/global/test", {"content": "test"}),
    ("POST", "/admin/catalog/mcp/servers", {"scope": "global", "server_id": "test", "command": "node"}),
    ("POST", "/admin/catalog/mcp/servers/global/test/test", None),
    ("POST", "/admin/catalog/mcp/servers/global/test/refresh", None),
    ("DELETE", "/models/profile/capabilities?model_id=model", None),
    ("POST", "/admin/settings/im/channels/feishu", {"name": "test", "app_id": "test"}),
])
def test_settings_mutations_require_admin_and_csrf(settings_client, method, path, body):
    client, identity, _ = settings_client
    assert client.request(method, PREFIX + path, json=body).status_code == 401
    login(client, identity)
    rejected = client.request(method, PREFIX + path, json=body)
    assert rejected.status_code == 403, rejected.text
    assert "CSRF" in rejected.text
    login(client, identity, "user")
    rejected = client.request(method, PREFIX + path, headers=csrf(client), json=body)
    assert rejected.status_code == 403, rejected.text
    assert "Administrator" in rejected.text


def test_web_publication_settings_are_admin_only_and_round_trip(tmp_path):
    import socket
    from unittest.mock import Mock, patch

    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    publisher = Mock()
    publisher.publication_settings.return_value = {"mode": "local", "base_url": ""}
    publisher.save_publication_settings.return_value = {"mode": "domain", "base_url": "https://pages.example.test"}
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(identity, public_origin=ORIGIN, secure_cookies=False,
                                              runtime_store=runtime, publisher_client=publisher))
    client = TestClient(app)
    try:
        assert client.get(f"{PREFIX}/admin/settings/publishing").status_code == 401
        assert client.get(f"{PREFIX}/admin/settings/publishing/addresses").status_code == 401
        login(client, identity)
        assert client.get(f"{PREFIX}/admin/settings/publishing").json() == {"mode": "local", "base_url": ""}
        with patch("app.web_auth.psutil.net_if_stats", return_value={"eth0": SimpleNamespace(isup=True), "lo": SimpleNamespace(isup=True)}), \
             patch("app.web_auth.psutil.net_if_addrs", return_value={
                 "eth0": [SimpleNamespace(family=socket.AF_INET, address="192.168.1.20")],
                 "lo": [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1")],
             }):
            addresses = client.get(f"{PREFIX}/admin/settings/publishing/addresses")
        assert addresses.status_code == 200, addresses.text
        assert addresses.json() == {"addresses": [{"interface": "eth0", "address": "192.168.1.20"}]}
        saved = client.put(f"{PREFIX}/admin/settings/publishing", headers=csrf(client),
                           json={"mode": "domain", "base_url": "https://pages.example.test"})
        assert saved.status_code == 200, saved.text
        assert saved.json() == {"mode": "domain", "base_url": "https://pages.example.test"}
        publisher.save_publication_settings.assert_called_once_with("domain", "https://pages.example.test")
        invalid = client.put(f"{PREFIX}/admin/settings/publishing", headers=csrf(client),
                             json={"mode": "bad", "base_url": ""})
        assert invalid.status_code == 422
    finally:
        client.close()
        identity.close()
        runtime.close()


@pytest.mark.parametrize("catalog,content", [
    ("skills", "---\nname: test\ndescription: Test skill\n---\nUse this skill.\n"),
    ("agents", "---\nschema_version: 2\nname: test\nversion: 1.0.0\ndescription: Test agent\ncapabilities:\n  inherit: parent\n---\nFollow instructions.\n"),
])
def test_web_catalog_content_round_trip(settings_client, tmp_path, catalog, content):
    client, identity, _ = settings_client
    login(client, identity)
    if catalog == "skills":
        directory = tmp_path / "skills" / "test"
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(content, encoding="utf-8")
        content += "Updated instructions.\n"
    path = f"{PREFIX}/admin/catalog/{catalog}/global/test"
    saved = client.put(path, headers=csrf(client), json={"content": content})
    assert saved.status_code == 200, saved.text
    assert client.get(path).json()["content"] == content
    assert client.get(f"{PREFIX}/admin/catalog/{catalog}").status_code == 200
    assert client.delete(path, headers=csrf(client)).status_code == 200
    assert client.get(path).status_code == 422


def test_web_mcp_saved_credentials_are_masked_on_all_reads(settings_client):
    client, identity, _ = settings_client
    login(client, identity)
    root = f"{PREFIX}/admin/catalog/mcp/servers"
    saved = client.post(root, headers=csrf(client), json={
        "scope": "global", "server_id": "test", "transport": "stdio", "command": "node",
        "env": {"API_KEY": "private-mcp-secret"},
    })
    assert saved.status_code == 200, saved.text
    for path in (root, root + "/global/test/settings", root + "/global/test/config"):
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert "private-mcp-secret" not in response.text
    assert client.delete(root + "/global/test", headers=csrf(client)).status_code == 200


def test_project_catalog_management_is_owner_scoped_for_ordinary_users(settings_client, tmp_path):
    client, identity, runtime = settings_client
    alice_id = login(client, identity, "alice")
    identity.set_service_grant(alice_id, api_enabled=False, service_enabled=True, allowed_agents=[],
                               allowed_models=[], monthly_quota=0, concurrency_limit=2, actor_account_id=alice_id)
    projects = {}
    for owner, name in ((alice_id, "alice"),):
        root = tmp_path / name
        root.mkdir()
        project = runtime.open_project(str(root))
        identity.set_project_owner(project.id, owner)
        projects[name] = project

    project_id = projects["alice"].id
    state_root = Path(projects["alice"].canonical_path) / ".hyperagent"
    skill_root = state_root / "skills" / "team-skill"
    skill_root.mkdir(parents=True)
    (skill_root / "SKILL.md").write_text(
        "---\nname: team-skill\ndescription: Team skill\n---\nInstructions.\n", encoding="utf-8",
    )
    agent_root = state_root / "agents" / "team-agent"
    agent_root.mkdir(parents=True)
    (agent_root / "AGENT.md").write_text(
        "---\nschema_version: 2\nname: team-agent\nversion: 1.0.0\ndescription: Team agent\ncapabilities:\n  inherit: parent\n---\nInstructions.\n",
        encoding="utf-8",
    )
    headers = csrf(client)
    skill_path = f"{PREFIX}/admin/catalog/skills/project/team-skill"
    saved_skill = client.put(skill_path, headers=headers, json={
        "content": "---\nname: team-skill\ndescription: Team skill\n---\nInstructions.\n",
        "project_id": project_id,
    })
    assert saved_skill.status_code == 200, saved_skill.text
    assert client.get(f"{PREFIX}/admin/catalog/skills", params={"project_id": project_id}).status_code == 200

    agent_path = f"{PREFIX}/admin/catalog/agents/project/team-agent"
    saved_agent = client.put(agent_path, headers=headers, json={
        "content": "---\nschema_version: 2\nname: team-agent\nversion: 1.0.0\ndescription: Team agent\ncapabilities:\n  inherit: parent\n---\nInstructions.\n",
        "project_id": project_id,
    })
    assert saved_agent.status_code == 200, saved_agent.text

    mcp_path = f"{PREFIX}/admin/catalog/mcp/servers"
    saved_mcp = client.post(mcp_path, headers=headers, json={
        "scope": "project", "project_id": project_id, "server_id": "team-tools",
        "transport": "stdio", "command": "node",
    })
    assert saved_mcp.status_code == 200, saved_mcp.text
    listed_mcp = client.get(mcp_path, params={"project_id": project_id})
    assert listed_mcp.status_code == 200, listed_mcp.text
    assert [item["server_id"] for item in listed_mcp.json()["servers"]] == ["team-tools"]

    bob_id = login(client, identity, "bob")
    identity.set_service_grant(bob_id, api_enabled=False, service_enabled=True, allowed_agents=[],
                               allowed_models=[], monthly_quota=0, concurrency_limit=2, actor_account_id=bob_id)
    assert client.get(f"{PREFIX}/admin/catalog/skills", params={"project_id": project_id}).status_code == 404
    assert client.get(f"{PREFIX}/admin/catalog/agents", params={"project_id": project_id}).status_code == 404
    assert client.get(mcp_path, params={"project_id": project_id}).status_code == 404
    assert client.put(skill_path, headers=csrf(client), json={"content": "changed", "project_id": project_id}).status_code == 404
    assert client.delete(f"{PREFIX}/admin/catalog/agents/project/team-agent", headers=csrf(client), params={"project_id": project_id}).status_code == 404
    assert client.delete(f"{mcp_path}/project/team-tools", headers=csrf(client), params={"project_id": project_id}).status_code == 404


@pytest.mark.parametrize("document", ["settings", "config"])
@pytest.mark.parametrize("scope", ["global", "project"])
def test_web_mcp_credentials_reveal_requires_admin_and_owned_project(settings_client, tmp_path, document, scope):
    client, identity, runtime = settings_client
    root = f"{PREFIX}/admin/catalog/mcp/servers"
    path = f"{root}/{scope}/test/{document}"
    assert client.get(path, params={"reveal_sensitive": "true"}).status_code == 401
    admin_id = login(client, identity)
    project_root = tmp_path / "project"
    project_root.mkdir()
    project = runtime.open_project(str(project_root))
    identity.set_project_owner(project.id, admin_id)
    params = {"project_id": project.id} if scope == "project" else {}
    saved = client.post(root, headers=csrf(client), json={
        "scope": scope, "server_id": "test", **params,
        "transport": "streamable_http", "url": "https://example.test/mcp",
        "env": {"API_KEY": "private-env-secret"},
        "headers": {"Authorization": "Bearer private-header-secret"},
    })
    assert saved.status_code == 200, saved.text
    assert "private-env-secret" not in saved.text
    assert "private-header-secret" not in saved.text
    for reveal in (False, True, False):
        response = client.get(path, params={**params, "reveal_sensitive": str(reveal).lower()})
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        assert ("private-env-secret" in response.text) is reveal
        assert ("private-header-secret" in response.text) is reveal
        values = response.json()["config"] if document == "config" else response.json()
        assert values["env"]["API_KEY"] == ("private-env-secret" if reveal else "***")
        assert values["headers"]["Authorization"] == ("Bearer private-header-secret" if reveal else "***")

    reveal_params = {**params, "reveal_sensitive": "true"}
    if scope == "project":
        other, token = identity.create_pending_account(
            login="other", email="other@example.test", display_name="other", password="long-test-password",
        )
        identity.verify_email(token)
        identity.set_project_owner(project.id, other.id)
        denied = client.get(path, params=reveal_params)
        assert denied.status_code == 404
        assert "private-env-secret" not in denied.text
        identity.set_project_owner(project.id, admin_id)
    login(client, identity, "user")
    denied = client.get(path, params=reveal_params)
    assert denied.status_code == 403
    assert "private-env-secret" not in denied.text
    assert "private-header-secret" not in denied.text


def test_web_schedule_configuration_and_run_use_owner_and_service_grant(settings_client, tmp_path):
    client, identity, runtime = settings_client
    admin_id = login(client, identity)
    profile = runtime.save_profile({
        "name": "Admin default", "base_url": "https://default.example.test/v1",
        "model": "admin-model", "is_default": True,
    })
    runtime.replace_models_for_profile(profile.id, ["admin-model"])
    identity.set_default_model(admin_id, profile.id, "admin-model")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, admin_id)
    body = {"project_id": project.id, "name": "Test", "prompt": "hello", "cron": "0 9 * * *", "timezone": "UTC"}
    saved = client.post(f"{PREFIX}/schedules", headers=csrf(client), json=body)
    assert saved.status_code == 200, saved.text
    schedule_id = saved.json()["id"]
    assert saved.json()["outcome"] is None
    assert client.get(f"{PREFIX}/schedules").json()["schedules"][0]["id"] == schedule_id
    invalid = client.patch(f"{PREFIX}/schedules/{schedule_id}", headers=csrf(client), json={"timezone": "Not/AZone"})
    assert invalid.status_code == 400, invalid.text
    assert client.get(f"{PREFIX}/schedules").json()["schedules"][0]["timezone"] == "UTC"
    user_id = login(client, identity, "user")
    assert client.get(f"{PREFIX}/schedules").json()["schedules"] == []
    assert client.patch(f"{PREFIX}/schedules/{schedule_id}", headers=csrf(client), json={"enabled": False}).status_code == 404
    identity.set_project_owner(project.id, user_id)
    denied = client.post(f"{PREFIX}/schedules/{schedule_id}/run", headers=csrf(client))
    assert denied.status_code == 403, denied.text
    assert "Service access" in denied.text
    assert client.patch(f"{PREFIX}/schedules/{schedule_id}", headers=csrf(client), json={"enabled": False}).status_code == 200
    assert client.delete(f"{PREFIX}/schedules/{schedule_id}", headers=csrf(client)).status_code == 200


def test_web_im_channel_settings_are_read_only_until_web_setup_is_enabled(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False, runtime_store=runtime,
        im_channels_callback=lambda: {"channels": []},
    ))
    client = TestClient(app)
    try:
        login(client, identity)
        assert client.get(f"{PREFIX}/admin/settings/im/channels").json() == {"channels": []}
        headers = csrf(client)
        assert client.post(
            f"{PREFIX}/admin/settings/im/channels/feishu", headers=headers,
            json={"name": "test", "app_id": "app", "enabled": False},
        ).status_code == 503
        assert client.patch(
            f"{PREFIX}/admin/settings/im/channels/feishu/channel-1", headers=headers,
            json={"name": "test", "app_id": "app", "enabled": False},
        ).status_code == 503
        assert client.patch(
            f"{PREFIX}/admin/settings/im/channels/feishu/channel-1/enabled", headers=headers,
            json={"enabled": False},
        ).status_code == 503
        assert client.delete(
            f"{PREFIX}/admin/settings/im/channels/feishu/channel-1", headers=headers,
        ).status_code == 503
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_automatic_web_schedule_run_uses_current_project_owner_grant(settings_client, tmp_path):
    client, identity, runtime = settings_client
    account_id = login(client, identity, "user")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, account_id)
    conversation = runtime.create_conversation(project.id)
    start = client.app.state.schedule_runner["callback"]

    with pytest.raises(HTTPException) as denied:
        asyncio.run(start(conversation.id, "hello"))

    assert denied.value.status_code == 403
    assert denied.value.detail == "Service access is not enabled"


def test_web_schedule_run_now_rejects_an_active_task_run(settings_client, tmp_path):
    client, identity, runtime = settings_client
    account_id = login(client, identity, "user")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, account_id)
    identity.set_service_grant(
        account_id, api_enabled=False, service_enabled=True, allowed_agents=[],
        allowed_models=[], monthly_quota=0, concurrency_limit=2, actor_account_id=account_id,
    )
    conversation = runtime.create_conversation(project.id)
    schedule = runtime.create_schedule(
        project_id=project.id,
        conversation_id=conversation.id,
        name="Active task",
        prompt="hello",
        cron="0 9 * * *",
        timezone="UTC",
        next_run_at="2030-01-01T09:00:00+00:00",
    )
    runtime.begin_run(conversation.id, "already running", {})

    response = client.post(f"{PREFIX}/schedules/{schedule.id}/run", headers=csrf(client))

    assert response.status_code == 409
    assert "already going" in response.text


def test_ordinary_user_schedule_uses_an_authorized_model_for_its_new_chat(settings_client, tmp_path):
    client, identity, runtime = settings_client
    account_id = login(client, identity, "user")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, account_id)
    default_profile = runtime.save_profile({
        "name": "Platform default", "base_url": "https://default.example.test/v1",
        "model": "restricted-model", "is_default": True,
    })
    authorized_profile = runtime.save_profile({
        "name": "User model", "base_url": "https://authorized.example.test/v1",
        "model": "authorized-model",
    })
    identity.set_service_grant(
        account_id, api_enabled=False, service_enabled=True, allowed_agents=[],
        allowed_models=[model_scope_key(authorized_profile.id, "authorized-model")], monthly_quota=0, concurrency_limit=1,
        actor_account_id=account_id,
    )

    saved = client.post(f"{PREFIX}/schedules", headers=csrf(client), json={
        "project_id": project.id, "name": "User task", "prompt": "hello",
        "cron": "0 9 * * *", "timezone": "UTC", "conversation_id": None,
        "capability_refs": ["builtin:web-research"], "skill_ref": "project/daily-summary",
    })

    assert saved.status_code == 200, saved.text
    assert saved.json()["capability_refs"] == ["builtin:web-research"]
    assert saved.json()["skill_ref"] == "project/daily-summary"
    conversation = runtime.conversation_summary(saved.json()["conversation_id"])
    assert conversation.model_profile_id == authorized_profile.id
    assert conversation.model_id == "authorized-model"
    assert conversation.model_profile_id != default_profile.id

    existing_authorized_chat = runtime.create_conversation(project.id, authorized_profile.id, "authorized-model")
    attached = client.post(f"{PREFIX}/schedules", headers=csrf(client), json={
        "project_id": project.id, "name": "Attached task", "prompt": "hello",
        "cron": "0 9 * * *", "timezone": "UTC", "conversation_id": existing_authorized_chat.id,
    })
    assert attached.status_code == 200, attached.text
    assert attached.json()["conversation_id"] == existing_authorized_chat.id

    restricted_conversation = runtime.create_conversation(project.id, default_profile.id, "restricted-model")
    rejected = client.post(f"{PREFIX}/schedules", headers=csrf(client), json={
        "project_id": project.id, "name": "Restricted task", "prompt": "hello",
        "cron": "0 9 * * *", "timezone": "UTC", "conversation_id": restricted_conversation.id,
    })
    assert rejected.status_code == 403
    assert rejected.json()["detail"] == "Conversation model is outside the authorized scope"


def test_web_schedule_outcomes_match_the_existing_task_ui(settings_client, tmp_path):
    client, identity, runtime = settings_client
    account_id = login(client, identity)
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, account_id)
    conversation = runtime.create_conversation(project.id)
    schedule = runtime.create_schedule(project_id=project.id, conversation_id=conversation.id,
        name="Test", prompt="hello", cron="0 9 * * *", timezone="UTC", next_run_at="2030-01-01T09:00:00+00:00")
    _, run = runtime.begin_run(conversation.id, "hello", {})
    runtime.complete_schedule_run(schedule.id, status=ScheduleRunStatus.STARTED, run_id=run.id)
    for status, outcome in [
        (RunStatus.QUEUED, "running"), (RunStatus.RUNNING, "running"),
        (RunStatus.WAITING_APPROVAL, "needs_approval"), (RunStatus.RESUMING, "running"),
        (RunStatus.SUCCEEDED, "ok"), (RunStatus.FAILED, "failed"),
        (RunStatus.CANCELLED, "failed"),
    ]:
        runtime.mark_run(run.id, status)
        response = client.get(f"{PREFIX}/schedules")
        assert response.status_code == 200, response.text
        assert response.json()["schedules"][0]["outcome"] == outcome


def test_all_legacy_inventory_routes_are_closed_in_web_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "runtime"))
    import app.main as main

    monkeypatch.setattr(main, "WEB_MODE", True)
    inventory = Path(__file__).resolve().parents[2] / "docs/design/web-multi-user-route-inventory-2026-10-25.csv"
    with inventory.open(encoding="utf-8-sig", newline="") as source, TestClient(main.app) as client:
        for item in csv.DictReader(source):
            if item["current_path"] == "/health":
                continue
            path = re.sub(r"\{[^}]+\}", "fixture", item["current_path"])
            response = client.request(item["method"], path)
            assert response.status_code == 404, f"{item['method']} {path}: {response.status_code}"


def test_web_startup_shares_credentials_between_im_and_settings_without_touching_desktop(tmp_path):
    desktop = tmp_path / "desktop"
    desktop.mkdir()
    desktop_env = desktop / ".env"
    desktop_env.write_text('DESKTOP_TEST="untouched"\n', encoding="utf-8")
    child_env = {k: v for k, v in os.environ.items() if not k.startswith(("HYPERAGENT_", "HYPERAGENT_"))}
    child_env.update({
        "HYPERAGENT_MODE": "web", "HYPERAGENT_DATA_DIR": str(desktop),
        "HYPERAGENT_WEB_DATA_DIR": str(tmp_path / "web"),
        "HYPERAGENT_WEB_PROJECT_ROOT": str(tmp_path / "projects"),
        "HYPERAGENT_WEB_PUBLIC_ORIGIN": ORIGIN, "HYPERAGENT_ENVIRONMENT": "development",
    })
    code = """
import asyncio
from app import main
from app.env_store import LocalEnvStore
assert main.local_env is main.WEB_ENV_STORE
asyncio.run(main._save_im_feishu_channel('test', main.ImFeishuChannelRequest(
    name='Test', app_id='test-app', app_secret='im-test-secret', enabled=False)))
main.WEB_ENV_STORE.set('HYPERAGENT_TEST_MODEL_KEY', 'model-test-secret')
main.WEB_ENV_STORE.set('HYPERAGENT_WEB_SMTP_PASSWORD', 'smtp-test-secret')
main.local_env.set('HYPERAGENT_TEST_IM_TOKEN', 'im-test-token')
reloaded = LocalEnvStore(main.local_env.path)
assert reloaded.value(main._feishu_secret_env_name('test')) == 'im-test-secret'
assert reloaded.value('HYPERAGENT_TEST_MODEL_KEY') == 'model-test-secret'
assert reloaded.value('HYPERAGENT_WEB_SMTP_PASSWORD') == 'smtp-test-secret'
assert reloaded.value('HYPERAGENT_TEST_IM_TOKEN') == 'im-test-token'
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                            env=child_env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert desktop_env.read_text(encoding="utf-8") == 'DESKTOP_TEST="untouched"\n'
    assert not (desktop / "foundation.sqlite3").exists()
