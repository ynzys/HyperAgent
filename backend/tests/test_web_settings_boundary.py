"""Exercise Web settings through the production middleware, not just the router."""
from __future__ import annotations

import pytest

from test_runtime_security import client as runtime_client  # noqa: F401
from test_web_settings import PREFIX, csrf, login, settings_client  # noqa: F401


@pytest.fixture
def boundary_client(runtime_client, settings_client, monkeypatch):
    client, main = runtime_client
    router_client, identity, runtime = settings_client
    # Use the real app's complete middleware stack with isolated Web stores.
    main.app.router.routes.extend(router_client.app.router.routes)
    main.app.state.web_public_origin = "http://testserver"
    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_IDENTITY_STORE", identity)
    return client, identity, runtime


def test_new_settings_endpoints_reach_authentication_through_web_boundary(boundary_client):
    client, _, _ = boundary_client
    for path in (
        "/skills", "/mcp/servers", "/agents",
        "/admin/accounts/example/projects",
        "/models/example/api-key",
        "/admin/settings/web/tavily-api-key",
        "/admin/settings/audio-profiles/example/api-key",
        "/admin/settings/video-profiles/example/api-key",
    ):
        response = client.get(f"{PREFIX}{path}")
        assert response.status_code == 401, (path, response.text)
    for path in ("/skills", "/mcp/servers", "/environment-settings", "/api/web/v1/unknown"):
        assert client.get(path).status_code == 404


def test_use_catalogs_and_account_projects_work_through_web_boundary(boundary_client, tmp_path):
    client, identity, runtime = boundary_client
    admin_id = login(client, identity)
    workspace = tmp_path / "owned-workspace"
    workspace.mkdir()
    project = runtime.open_project(str(workspace))
    identity.set_project_owner(project.id, admin_id)
    for path, key in (("/skills", "effective_skills"), ("/mcp/servers", "servers")):
        response = client.get(f"{PREFIX}{path}", params={"project_id": project.id})
        assert response.status_code == 200, response.text
        assert isinstance(response.json()[key], list)
    projects_url = f"{PREFIX}/admin/accounts/{admin_id}/projects"
    response = client.get(projects_url)
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["display_name"] == "owned-workspace"

    user_id = login(client, identity, "user")
    assert client.get(projects_url).status_code == 403
    identity.set_service_grant(
        user_id, api_enabled=True, service_enabled=True, allowed_agents=[],
        allowed_models=["profile:v1:test:model"], monthly_quota=0, concurrency_limit=1, actor_account_id=admin_id,
    )
    for path in ("/skills", "/mcp/servers"):
        assert client.get(f"{PREFIX}{path}", params={"project_id": project.id}).status_code == 404
    identity.set_project_owner(project.id, user_id)
    for path in ("/skills", "/mcp/servers"):
        assert client.get(f"{PREFIX}{path}", params={"project_id": project.id}).status_code == 200
    assert client.put(f"{PREFIX}/skills/global/unexpected", headers=csrf(client), json={"content": "changed"}).status_code == 404
