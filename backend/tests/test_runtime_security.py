import importlib

import pytest
from fastapi import FastAPI, HTTPException
from app.product import RUNTIME_WRITE_TOKEN_HEADER, env_name
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    return TestClient(main.app), main


def test_unknown_host_write_is_rejected(client):
    c, _ = client
    response = c.post("/projects/open", json={"path": "C:/tmp/x"}, headers={"host": "evil.example:8865"})
    assert response.status_code == 404


def test_unknown_host_read_is_rejected(client):
    c, _ = client
    assert c.get("/health", headers={"host": "evil.example"}).status_code == 404


def test_write_without_token_is_forbidden(client):
    c, _ = client
    response = c.post(
        "/projects/open",
        json={"path": "C:/tmp/x"},
        headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"},
    )
    assert response.status_code == 403


def test_write_with_token_passes_security_gates(client, tmp_path):
    c, main = client
    target = tmp_path / "proj"
    target.mkdir()
    response = c.post(
        "/projects/open",
        json={"path": str(target)},
        headers={RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN},
    )
    assert response.status_code == 200


def test_publication_settings_runtime_routes_use_local_publisher(client, monkeypatch):
    c, main = client

    class Publisher:
        def publication_settings(self):
            return {"mode": "local", "base_url": ""}

        def save_publication_settings(self, mode, base_url):
            return {"mode": mode, "base_url": base_url}

    monkeypatch.setattr(main, "get_local_publisher", lambda _root: Publisher())
    token = {RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}

    assert c.get("/publication-settings").json() == {"mode": "local", "base_url": ""}
    assert c.put(
        "/publication-settings",
        json={"mode": "ip", "base_url": "http://192.168.1.20"},
        headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"},
    ).status_code == 403
    saved = c.put(
        "/publication-settings",
        json={"mode": "ip", "base_url": "http://192.168.1.20"},
        headers=token,
    )
    assert saved.status_code == 200
    assert saved.json() == {"mode": "ip", "base_url": "http://192.168.1.20"}


def test_publication_addresses_only_include_active_non_loopback_ipv4(client, monkeypatch):
    c, main = client
    import socket
    from types import SimpleNamespace

    monkeypatch.setattr(main.psutil, "net_if_stats", lambda: {
        "Ethernet": SimpleNamespace(isup=True),
        "Wi-Fi": SimpleNamespace(isup=False),
    })
    monkeypatch.setattr(main.psutil, "net_if_addrs", lambda: {
        "Ethernet": [
            SimpleNamespace(family=socket.AF_INET, address="192.168.1.20"),
            SimpleNamespace(family=socket.AF_INET, address="127.0.0.1"),
            SimpleNamespace(family=socket.AF_INET, address="0.0.0.0"),
            SimpleNamespace(family=socket.AF_INET6, address="2001:db8::1"),
        ],
        "Wi-Fi": [SimpleNamespace(family=socket.AF_INET, address="10.0.0.2")],
    })

    response = c.get("/publication-settings/addresses")
    assert response.status_code == 200
    assert response.json() == {"addresses": [{"interface": "Ethernet", "address": "192.168.1.20"}]}


def test_web_catalog_mutations_use_session_csrf_instead_of_desktop_token(client, monkeypatch):
    c, main = client
    monkeypatch.setattr(main, "WEB_MODE", True)
    web_app = FastAPI()

    @web_app.middleware("http")
    async def runtime_token_gate(request, call_next):
        return await main.require_runtime_write_token(request, call_next)

    @web_app.post("/api/web/v1/projects")
    async def web_project_create():
        raise HTTPException(401, "Web session required")

    # An unauthenticated Web request must reach the Web route's session check;
    # the desktop Runtime-token middleware must not intercept it first.
    response = TestClient(web_app).post("/api/web/v1/projects", json={"name": "Example"})
    assert response.status_code == 401
    assert response.json()["detail"] != "Runtime request token is required"


def test_request_token_rejects_foreign_origin(client):
    c, _ = client
    response = c.get("/runtime/request-token", headers={"origin": "http://evil.example:7273"})
    assert response.status_code == 403


def test_request_token_allows_known_origin_and_absent_origin(client):
    c, _ = client
    assert c.get("/runtime/request-token", headers={"origin": "http://127.0.0.1:7273"}).status_code == 200
    assert c.get("/runtime/request-token").status_code == 200


def test_api_key_reveal_requires_token(client):
    c, main = client
    token = {RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    created = c.post(
        "/model-profiles",
        json={"name": "p", "base_url": "https://api.example/v1", "model": "m", "api_key": "sk-test"},
        headers=token,
    )
    assert created.status_code == 200
    profile_id = created.json()["id"]
    missing = c.get(
        f"/model-profiles/{profile_id}/api-key",
        headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"},
    )
    assert missing.status_code == 403
    revealed = c.get(f"/model-profiles/{profile_id}/api-key", headers=token)
    assert revealed.status_code == 200
    assert revealed.json()["api_key"] == "sk-test"


def test_environment_variable_reveal_requires_token_and_excludes_dedicated_values(client):
    c, main = client
    token = {RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    saved = c.put("/environment-settings", json={"name": "MCP_TOKEN", "value": "mcp-secret"}, headers=token)
    assert saved.status_code == 200

    missing = c.get("/environment-settings/MCP_TOKEN/value", headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"})
    assert missing.status_code == 403
    revealed = c.get("/environment-settings/MCP_TOKEN/value", headers=token)
    assert revealed.status_code == 200
    assert revealed.json() == {"value": "mcp-secret"}
    assert revealed.headers["cache-control"] == "no-store"
    assert c.get("/environment-settings/MISSING/value", headers=token).status_code == 404

    main.local_env.set("TAVILY_API_KEY", "tavily-secret")
    assert c.get("/environment-settings/TAVILY_API_KEY/value", headers=token).status_code == 409


def test_tavily_api_key_reveal_requires_token_and_is_not_cached(client):
    c, main = client
    token = {RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    main.local_env.set("TAVILY_API_KEY", "tavily-secret")

    assert c.get("/web-settings/tavily-api-key", headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"}).status_code == 403
    revealed = c.get("/web-settings/tavily-api-key", headers=token)
    assert revealed.status_code == 200
    assert revealed.json() == {"api_key": "tavily-secret"}
    assert revealed.headers["cache-control"] == "no-store"


def test_deepseek_api_key_reveal_requires_token_and_is_not_cached(client):
    c, main = client
    token = {RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    main.local_env.set("DEEPSEEK_API_KEY", "deepseek-secret")

    assert c.get("/web-settings/deepseek-api-key", headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"}).status_code == 403
    revealed = c.get("/web-settings/deepseek-api-key", headers=token)
    assert revealed.status_code == 200
    assert revealed.json() == {"api_key": "deepseek-secret"}
    assert revealed.headers["cache-control"] == "no-store"


def test_mcp_sensitive_values_require_token_and_are_not_cached(client):
    c, main = client
    token = {RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}
    saved = c.post(
        "/mcp/servers",
        json={
            "scope": "global",
            "server_id": "publisher",
            "transport": "streamhttp",
            "url": "https://example.test/mcp",
            "env": {"MCP_TOKEN": "mcp-secret"},
            "headers": {"Authorization": "Bearer header-secret"},
        },
        headers=token,
    )
    assert saved.status_code == 200

    settings_path = "/mcp/servers/global/publisher/settings?reveal_sensitive=true"
    config_path = "/mcp/servers/global/publisher/config?reveal_sensitive=true"
    assert c.get(settings_path, headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"}).status_code == 403
    assert c.get(config_path, headers={RUNTIME_WRITE_TOKEN_HEADER: "wrong-token"}).status_code == 403

    revealed_settings = c.get(settings_path, headers=token)
    revealed_config = c.get(config_path, headers=token)
    assert revealed_settings.json()["env"] == {"MCP_TOKEN": "mcp-secret"}
    assert revealed_config.json()["config"]["headers"] == {"Authorization": "Bearer header-secret"}
    assert revealed_settings.headers["cache-control"] == "no-store"
    assert revealed_config.headers["cache-control"] == "no-store"


def test_web_environment_and_secret_reveal_routes_are_disabled(client, tmp_path, monkeypatch):
    c, main = client
    from app.web_auth import create_web_auth_router
    from app.web_identity import WebIdentityStore

    identity = WebIdentityStore(tmp_path / "web-identities.sqlite3")
    admin = identity.bootstrap_admin(
        login="admin", email="admin@example.com", display_name="Admin", password="a-long-test-password"
    )
    user, verification = identity.create_pending_account(
        login="user", email="user@example.com", display_name="User", password="a-long-test-password"
    )
    identity.verify_email(verification)
    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_IDENTITY_STORE", identity)

    auth_app = FastAPI()
    auth_app.state.web_public_origin = "http://testserver"
    auth_app.include_router(create_web_auth_router(
        identity, public_origin="http://testserver", secure_cookies=False, admin_token="test-admin-token"
    ))

    def credentials(login: str) -> tuple[str, str]:
        auth = TestClient(auth_app)
        csrf = auth.get("/api/web/v1/auth/csrf").json()["csrf_token"]
        response = auth.post(
            "/api/web/v1/auth/login",
            headers={"origin": "http://testserver", "x-hyperagent-csrf": csrf},
            json={"login": login, "password": "a-long-test-password"},
        )
        assert response.status_code == 200
        return auth.cookies.get("hyperagent_dev_session"), auth.cookies.get("hyperagent_dev_csrf")

    admin_session, admin_csrf = credentials("admin")
    user_session, user_csrf = credentials("user")
    del admin, user

    main.local_env.set("MCP_TOKEN", "web-secret")
    main.local_env.set(main.TAVILY_API_KEY_ENV, "web-tavily-secret")
    assert c.get("/environment-settings/MCP_TOKEN/value").status_code == 404

    c.cookies.set("hyperagent_dev_session", user_session)
    c.cookies.set("hyperagent_dev_csrf", user_csrf)
    assert c.get("/environment-settings/MCP_TOKEN/value").status_code == 404

    c.cookies.set("hyperagent_dev_session", admin_session)
    c.cookies.set("hyperagent_dev_csrf", admin_csrf)
    for path in (
        "/environment-settings",
        "/environment-settings/MCP_TOKEN/value",
        "/web-settings/tavily-api-key",
    ):
        assert c.get(path).status_code == 404
    assert c.put(
        "/environment-settings",
        headers={"x-hyperagent-csrf": admin_csrf},
        json={"name": "MCP_TOKEN", "value": "changed"},
    ).status_code == 404

    settings = c.put(
        "/web-settings",
        headers={"x-hyperagent-csrf": admin_csrf},
        json={"provider": "tavily", "max_search_calls_per_run": 5, "tavily_api_key": "replacement"},
    )
    assert settings.status_code == 404
    assert "tavily_api_key" not in settings.json()
