from __future__ import annotations

import os

import pytest

from app.skills import SkillManager
from test_agents import write_agent
from app.web_identity import digest_token
from test_web_settings import PREFIX, csrf, login, settings_client  # noqa: F401


def grant(identity, account_id, *, agents=()):
    identity.set_service_grant(
        account_id, api_enabled=True, service_enabled=True, allowed_agents=list(agents),
        allowed_models=["profile:v1:test:model"], monthly_quota=0, concurrency_limit=1, actor_account_id=account_id,
    )


def test_user_use_catalogs_are_read_only_private_and_project_scoped(settings_client, tmp_path):
    client, identity, runtime = settings_client
    admin_id = login(client, identity)
    project_path = tmp_path / "private-project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, admin_id)
    for root, name in [(tmp_path / "skills", "shared"), (SkillManager.project_root(project), "private")]:
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Use {name}\n---\nPrivate instructions", encoding="utf-8")
    for server_id, enabled in [("available", True), ("disabled", False)]:
        response = client.post(f"{PREFIX}/admin/catalog/mcp/servers", headers=csrf(client), json={
            "scope": "global", "server_id": server_id, "transport": "streamable_http",
            "url": "https://private.example/mcp?token=private-value", "enabled": enabled,
            "env": {"SECRET_KEY": "private-value"}, "headers": {"Authorization": "private-value"},
        })
        assert response.status_code == 200, response.text
    user_id = login(client, identity, "user")
    for route in ("/skills", "/agents", "/mcp/servers"):
        assert client.get(f"{PREFIX}{route}").status_code == 403
    grant(identity, user_id)
    for route in ("/skills", "/agents", "/mcp/servers"):
        assert client.get(f"{PREFIX}{route}?project_id={project.id}").status_code == 404
    shared = client.get(f"{PREFIX}/skills")
    assert shared.status_code == 200, shared.text
    assert [item["name"] for item in shared.json()["effective_skills"]] == ["shared"]
    assert "Private instructions" not in shared.text
    identity.set_project_owner(project.id, user_id)
    owned = client.get(f"{PREFIX}/skills?project_id={project.id}")
    assert {item["name"] for item in owned.json()["effective_skills"]} == {"shared", "private"}
    servers = client.get(f"{PREFIX}/mcp/servers?project_id={project.id}")
    assert servers.status_code == 200, servers.text
    assert [item["server_id"] for item in servers.json()["servers"]] == ["available"]
    for forbidden in ("private-value", "private.example", "SECRET_KEY", "Authorization", "command", "origin"):
        assert forbidden not in servers.text
    for route in ("/admin/catalog/skills", "/admin/catalog/agents", "/admin/catalog/mcp/servers"):
        assert client.get(f"{PREFIX}{route}").status_code == 403
    assert client.put(f"{PREFIX}/skills/global/shared", headers=csrf(client), json={"content": "changed"}).status_code in {404, 405}


def test_user_agent_catalog_and_api_key_preserve_agent_scope(settings_client, tmp_path):
    client, identity, runtime = settings_client
    write_agent(tmp_path / "agents", "authorized")
    write_agent(tmp_path / "agents", "ungranted")
    user_id = login(client, identity, "user")
    # Distribution Agents are present, but an empty grant must not expose them.
    grant(identity, user_id)
    catalog = client.get(f"{PREFIX}/agents")
    assert catalog.status_code == 200
    assert catalog.json()["effective_agents"] == []
    grant(identity, user_id, agents=["authorized"])
    visible = client.get(f"{PREFIX}/agents")
    assert [item["name"] for item in visible.json()["effective_agents"]] == ["authorized"]
    assert "git_url" not in visible.text
    raw_key = "ha.test_catalog.scope-secret"
    identity.create_service_access_key(
        user_id, key_id="test_catalog", secret_hash=digest_token(raw_key), display_prefix="ha.test_catalog.",
        name="Catalog", scopes=["catalog:read"], allowed_agents=[], project_ids=None,
        expires_at=None, created_by=user_id,
    )
    headers = {"Authorization": f"Bearer {raw_key}"}
    client.cookies.clear()
    for route in ("/skills", "/mcp/servers"):
        response = client.get(f"{PREFIX}{route}", headers=headers)
        assert response.status_code == 200, response.text
    assert client.get(f"{PREFIX}/agents", headers=headers).json()["effective_agents"] == []
    assert client.get(f"{PREFIX}/admin/settings/web/tavily-api-key", headers=headers).status_code == 403


@pytest.mark.parametrize("kind", ["model", "audio", "video", "tavily", "deepseek"])
def test_saved_provider_secrets_are_admin_only_and_never_cached(settings_client, monkeypatch, kind):
    client, identity, runtime = settings_client
    monkeypatch.setattr(os, "environ", dict(os.environ))
    admin_id = login(client, identity)
    if kind in {"tavily", "deepseek"}:
        provider_key = "deepseek" if kind == "deepseek" else "tavily"
        key_field = f"{provider_key}_api_key"
        response = client.put(f"{PREFIX}/admin/settings/web", headers=csrf(client), json={
            "provider": provider_key, "max_search_calls_per_run": 8, key_field: "saved-private-key",
        })
        path = f"/admin/settings/web/{provider_key}-api-key"
    else:
        root = "/models" if kind == "model" else f"/admin/settings/{kind}-profiles"
        response = client.post(f"{PREFIX}{root}", headers=csrf(client), json={
            "name": "Provider", "base_url": "https://provider.example/v1", "model": "model-1",
            "api_key": "saved-private-key", "api_key_env": f"TEST_EXTENSION_{kind.upper()}_KEY",
        })
        assert response.status_code == 200, response.text
        path = f"{root}/{response.json()['id']}/api-key"
    assert response.status_code == 200, response.text
    assert "saved-private-key" not in response.text
    secret = client.get(f"{PREFIX}{path}")
    assert secret.status_code == 200, secret.text
    assert secret.json() == {"api_key": "saved-private-key"}
    assert secret.headers["cache-control"] == "private, no-store"
    if kind not in {"tavily", "deepseek"}:
        assert client.get(f"{PREFIX}{root}/missing/api-key").status_code == 404
    login(client, identity, "user")
    denied = client.get(f"{PREFIX}{path}")
    assert denied.status_code == 403
    assert "saved-private-key" not in denied.text
    client.cookies.clear()
    assert client.get(f"{PREFIX}{path}").status_code == 401


def test_admin_account_project_directory_and_transfer(settings_client, tmp_path):
    client, identity, runtime = settings_client
    admin_id = login(client, identity)
    user_id = login(client, identity, "user")
    project_path = tmp_path / "named-project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    identity.set_project_owner(project.id, user_id)
    path = f"{PREFIX}/admin/accounts/{user_id}/projects"
    assert client.get(path).status_code == 403
    assert client.post(f"{PREFIX}/auth/login", headers=csrf(client), json={"login": "admin", "password": "long-test-password"}).status_code == 200
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["display_name"] == "named-project"
    assert "canonical_path" not in response.text
    assert client.get(f"{PREFIX}/admin/accounts/missing/projects").status_code == 404
    assert client.put(f"{PREFIX}/admin/projects/{project.id}/owner", json={"account_id": admin_id}).status_code == 403
    moved = client.put(f"{PREFIX}/admin/projects/{project.id}/owner", headers=csrf(client), json={"account_id": admin_id})
    assert moved.status_code == 200, moved.text
    assert client.get(path).json() == {"items": []}
    assert client.get(f"{PREFIX}/admin/accounts/{admin_id}/projects").json()["items"][0]["id"] == project.id
