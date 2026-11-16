from __future__ import annotations

import threading
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.store import Store
from app.web_auth import create_web_auth_router
from app.web_identity import WebIdentityStore, digest_token
from app.web_model_scopes import model_scope_key


ORIGIN = "http://testserver"


def test_first_project_agent_integration_sync_does_not_resolve_agent_before_install(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    profile = runtime.save_profile({
        "id": "profile-a", "name": "Provider A", "provider": "openai_compatible",
        "base_url": "https://models.example/v1", "model": "model-a", "api_key_env": "KEY_A",
        "temperature": 0.2, "is_default": True,
    })
    runtime.replace_models_for_profile(profile.id, ["model-a"])
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    installs = []

    class _AgentManager:
        def resolve(self, *_args, **_kwargs):
            raise AssertionError("A new project Agent must not be resolved before installation")

    class _IntegrationManager:
        lock = threading.RLock()

        def install(self, body, target_project, _agents, _mcp, *, authorize, **_kwargs):
            authorize()
            installs.append((body.agent_name, target_project.id))
            return {
                "status": "ready", "scope": "project", "project_id": target_project.id,
                "agent_name": body.agent_name,
            }

    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False, runtime_store=runtime,
        agent_manager=_AgentManager(), mcp_manager=object(),
        app_integration_manager=_IntegrationManager(),
    ))

    account, verification_token = identity.create_pending_account(
        login="alice", email="alice@example.test", display_name="Alice", password="a-long-test-password",
    )
    identity.verify_email(verification_token)
    identity.set_project_owner(project.id, account.id)
    identity.set_service_grant(
        account.id, api_enabled=True, service_enabled=True, allowed_agents=[],
        allowed_models=[model_scope_key(profile.id, "model-a")], monthly_quota=0,
        concurrency_limit=1, actor_account_id=account.id,
    )
    raw_key = "ha.key_project_sync.test-secret"
    identity.create_service_access_key(
        account.id, key_id="key_project_sync", secret_hash=digest_token(raw_key),
        display_prefix="ha.key_project_sync.", name="project sync test",
        scopes=["agent-service:sync"], allowed_agents=None, project_ids=[project.id],
        expires_at=None, created_by=account.id,
    )

    try:
        with TestClient(app) as client:
            response = client.put(
                f"/api/web/v1/projects/{project.id}/agent-service/integration",
                headers={"Authorization": f"Bearer {raw_key}"},
                json={
                    "agent_name": "first-project-agent",
                    "agent_content": "---\nschema_version: 2\nname: first-project-agent\nversion: 1.0.0\n---\n",
                    "server_id": "project-tools", "mcp_url": "http://127.0.0.1:9801/mcp",
                    "mcp_bearer": "test-mcp-key", "model_ids": ["model-a"],
                },
            )

        assert response.status_code == 200, response.text
        assert response.json()["integration"]["status"] == "ready"
        assert installs == [("first-project-agent", project.id)]
    finally:
        identity.close()
        runtime.close()
