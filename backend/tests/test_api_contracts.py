import importlib
import json
import asyncio
import csv
import re
from io import BytesIO
from types import SimpleNamespace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from PIL import Image

from app.models import ExecutionBackend, PermissionDecision, PermissionPolicy, RunStatus
from app.mcp_adapter import McpDiscoveryResult, McpToolDescriptor
from app.product import env_name


@pytest.fixture()
def main_app(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    return importlib.reload(main)


def test_tool_catalog_loads_builtin_capabilities_on_demand(main_app, monkeypatch):
    capabilities = [{"id": "builtin:sample", "status": "ready", "enabled": True, "tools": []}]
    calls = []

    def catalog(project):
        calls.append(project)
        return capabilities

    monkeypatch.setattr(main_app, "_builtin_tool_catalog", catalog)
    client = TestClient(main_app.app)

    local_catalog = client.get("/tools?include_builtin_capabilities=false")
    assert local_catalog.status_code == 200
    assert local_catalog.json()["builtin_capabilities"] == []
    assert calls == []

    builtin_catalog = client.get("/builtin-tools/catalog")
    assert builtin_catalog.status_code == 200
    assert builtin_catalog.json() == capabilities
    assert calls == [None]

    legacy_catalog = client.get("/tools")
    assert legacy_catalog.status_code == 200
    assert legacy_catalog.json()["builtin_capabilities"] == capabilities
    assert calls == [None, None]


def test_browser_window_default_requires_write_token(main_app, monkeypatch, tmp_path):
    from app.browser_components import BrowserComponentManager

    manager = BrowserComponentManager(tmp_path / 'components')
    monkeypatch.setattr(main_app.service, 'components', manager)
    client = TestClient.__mro__[1](main_app.app)
    endpoint = '/components/browser/window'
    headers = {main_app.RUNTIME_WRITE_TOKEN_HEADER: main_app.RUNTIME_WRITE_TOKEN}
    assert client.put(endpoint + '?visible=false').status_code == 403
    assert manager.default_mode == 'headed'
    assert client.put(endpoint + '?visible=false', headers=headers).json()['default_mode'] == 'headless'
    assert BrowserComponentManager(manager.root).default_mode == 'headless'
    assert client.put(endpoint + '?visible=true', headers=headers).json()['default_mode'] == 'headed'


def test_daily_browser_preferences_are_desktop_write_protected(main_app, monkeypatch, tmp_path):
    from app.browser_components import BrowserComponentManager

    manager = BrowserComponentManager(tmp_path)
    manager.set_window_visible(False)
    monkeypatch.setattr(main_app.service, 'components', manager)
    client = TestClient.__mro__[1](main_app.app)
    endpoint = '/components/browser/preferences?daily=true&daily_browser=chrome&background=true'
    headers = {main_app.RUNTIME_WRITE_TOKEN_HEADER: main_app.RUNTIME_WRITE_TOKEN}
    assert client.put(endpoint).status_code == 403
    assert client.put(endpoint.replace('chrome', 'other'), headers=headers).status_code == 422
    assert manager.default_mode == 'headless'
    assert client.put(endpoint, headers=headers).json()['default_mode'] == 'daily_background'
    assert BrowserComponentManager(tmp_path).default_mode == 'daily_background'
    result = client.put(endpoint.replace('daily=true', 'daily=false'), headers=headers).json()
    assert result['default_mode'] == 'headless' and result['daily_browser'] == 'chrome'


def test_browser_component_endpoints_require_runtime_write_token_and_share_manager(main_app, monkeypatch):
    calls = []

    class Manager:
        def status(self, *, details=False):
            return {"ready": True, "details": details}

        def install(self):
            calls.append("install")

        def remove(self, component_id):
            calls.append(("remove", component_id))

    monkeypatch.setattr(main_app.service, "components", Manager())
    client = TestClient.__mro__[1](main_app.app)
    assert client.get("/components").json() == {"ready": True, "details": True}
    assert client.post("/components/install/browser").status_code == 403

    headers = {main_app.RUNTIME_WRITE_TOKEN_HEADER: main_app.RUNTIME_WRITE_TOKEN}
    assert client.post("/components/install/browser", headers=headers).json() == {"ready": True, "details": True}
    assert client.delete("/components/node%4024.14.1", headers=headers).json() == {"ready": True, "details": True}
    assert calls == ["install", ("remove", "node@24.14.1")]


def test_browser_component_endpoints_prefer_background_install_and_cancel(main_app, monkeypatch):
    calls = []

    class Manager:
        def status(self, *, details=False):
            return {"ready": False, "details": details}

        def start_install(self):
            calls.append("start")
            return {"ready": False, "started": True}

        def cancel_install(self):
            calls.append("cancel")
            return True

    monkeypatch.setattr(main_app.service, "components", Manager())
    client = TestClient.__mro__[1](main_app.app)
    headers = {main_app.RUNTIME_WRITE_TOKEN_HEADER: main_app.RUNTIME_WRITE_TOKEN}

    assert client.post("/components/install/browser", headers=headers).json() == {"ready": False, "started": True}
    assert client.post("/components/install/cancel", headers=headers).status_code == 200
    assert client.post("/components/install/cancel").status_code == 403
    assert calls == ["start", "cancel"]


def test_web_profile_allows_only_reading_the_bundled_icon(main_app, monkeypatch):
    monkeypatch.setattr(main_app, "WEB_MODE", True)

    async def downstream(_request):
        return PlainTextResponse("reached router")

    def status(method, path):
        request = Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})
        return asyncio.run(main_app.gate_web_profile_until_authorized(request, downstream)).status_code

    assert status("GET", "/hyperagent-web-icon.svg") == 200
    assert status("HEAD", "/hyperagent-web-icon.svg") == 200
    assert status("POST", "/hyperagent-web-icon.svg") == 404
    assert status("GET", "/other.svg") == 404


def test_web_profile_allowlists_admin_project_owner_transfer_only(main_app, monkeypatch):
    monkeypatch.setattr(main_app, "WEB_MODE", True)

    def request_for(path: str) -> Request:
        return Request({
            "type": "http", "method": "PUT", "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": [], "server": ("testserver", 80),
            "client": ("testclient", 1234), "scheme": "http",
        })

    async def downstream(_request):
        return PlainTextResponse("reached router")

    allowed = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/admin/projects/project-a/owner"), downstream,
    ))
    denied = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/admin/accounts"), downstream,
    ))
    models = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/models"), downstream,
    ))
    model_configuration_templates = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/model-configuration-templates"), downstream,
    ))
    approvals = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/approvals/approval-a/decision"), downstream,
    ))
    access_keys = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/me/access-keys"), downstream,
    ))
    attachment_blob = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/attachments/attachment-a/blob"), downstream,
    ))
    agent_session = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/agent-service/sessions/session-a"), downstream,
    ))
    agent_run = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/agent-service/runs/run-a"), downstream,
    ))
    runtime_events = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/api/web/v1/events"), downstream,
    ))
    unrelated = asyncio.run(main_app.gate_web_profile_until_authorized(
        request_for("/model-profiles"), downstream,
    ))
    assert allowed.status_code == 200
    assert denied.status_code == 404
    assert models.status_code == 200
    assert model_configuration_templates.status_code == 200
    assert approvals.status_code == 200
    assert access_keys.status_code == 200
    assert attachment_blob.status_code == 200
    assert agent_session.status_code == 200
    assert agent_run.status_code == 200
    assert runtime_events.status_code == 200
    assert unrelated.status_code == 404


def test_web_health_exposes_only_minimal_liveness_while_desktop_keeps_diagnostics(main_app, monkeypatch):
    client = TestClient(main_app.app)

    monkeypatch.setattr(main_app, "WEB_MODE", True)
    web_response = client.get("/health")
    assert web_response.status_code == 200
    assert web_response.json() == {"ok": True}

    monkeypatch.setattr(main_app, "WEB_MODE", False)
    desktop_response = client.get("/health")
    assert desktop_response.status_code == 200
    assert {"data_root", "state_root", "log_root", "database", "runtime_dir"}.issubset(desktop_response.json())


def test_web_security_headers_are_profile_scoped_and_hsts_is_production_only(main_app, monkeypatch):
    client = TestClient(main_app.app)

    monkeypatch.setattr(main_app, "WEB_MODE", True)
    main_app.app.state.web_development = True
    development = client.get("/health")
    assert development.headers["x-content-type-options"] == "nosniff"
    assert development.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert development.headers["permissions-policy"] == "camera=(), geolocation=(), microphone=(self)"
    assert development.headers["content-security-policy"] == "base-uri 'self'; object-src 'none'; frame-ancestors 'none'"
    assert development.headers["x-frame-options"] == "DENY"
    assert "strict-transport-security" not in development.headers

    main_app.app.state.web_development = False
    production = client.get("/health")
    assert production.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

    monkeypatch.setattr(main_app, "WEB_MODE", False)
    desktop = client.get("/health")
    assert "x-content-type-options" not in desktop.headers


def test_web_mode_does_not_expose_legacy_mcp_runtime_paths(main_app, monkeypatch):
    monkeypatch.setattr(main_app, "WEB_MODE", True)
    monkeypatch.setattr(main_app, "WEB_IDENTITY_STORE", SimpleNamespace(owned_project_ids=lambda _account_id: []))
    admin = SimpleNamespace(id="admin-account", role="admin")

    async def authenticated_admin(_request):
        return admin

    monkeypatch.setattr(main_app, "_web_admin_account", authenticated_admin)
    main_app.mcp_manager.upsert(main_app.McpServerRequest(
        scope="global",
        server_id="web-secret-test",
        transport="streamhttp",
        url="https://example.test/mcp",
        env={"MCP_TOKEN": "must-not-leak"},
        headers={"Authorization": "Bearer must-not-leak"},
    ), None)

    client = TestClient(main_app.app)
    client.cookies.set("hyperagent_dev_session", "admin-session")
    settings_path = "/mcp/servers/global/web-secret-test/settings"
    config_path = "/mcp/servers/global/web-secret-test/config"
    settings = client.get(settings_path)
    config = client.get(config_path)
    assert settings.status_code == 404
    assert config.status_code == 404
    assert "must-not-leak" not in settings.text + config.text
    assert client.get(f"{settings_path}?reveal_sensitive=true").status_code == 404
    assert client.get(f"{config_path}?reveal_sensitive=true").status_code == 404


def test_web_mode_does_not_expose_legacy_runtime_configuration_paths(main_app, tmp_path, monkeypatch):
    monkeypatch.setattr(main_app, "WEB_MODE", True)
    admin = SimpleNamespace(id="admin-account", role="admin")

    class IdentityStore:
        def owned_project_ids(self, account_id):
            assert account_id == admin.id
            return [owned_project.id]

    monkeypatch.setattr(main_app, "WEB_IDENTITY_STORE", IdentityStore())

    async def authenticated_admin(_request):
        return admin

    monkeypatch.setattr(main_app, "_web_admin_account", authenticated_admin)
    owned_path = tmp_path / "owned"
    other_path = tmp_path / "other"
    owned_path.mkdir()
    other_path.mkdir()
    owned_project = main_app.store.open_project(str(owned_path))
    other_project = main_app.store.open_project(str(other_path))
    other_chat = main_app.store.create_conversation(other_project.id)
    other_schedule = main_app.store.create_schedule(
        project_id=other_project.id,
        conversation_id=other_chat.id,
        name="Other account task",
        prompt="Do not expose this task",
        cron="0 9 * * *",
        timezone="UTC",
        next_run_at="2030-01-01T09:00:00+00:00",
    )

    client = TestClient(main_app.app)
    client.cookies.set("hyperagent_dev_session", "test-session")
    client.cookies.set("hyperagent_dev_csrf", "csrf-token")
    csrf_headers = {"x-hyperagent-csrf": "csrf-token"}

    for method, path in (
        ("GET", f"/skills?project_id={owned_project.id}"),
        ("GET", f"/mcp/servers?project_id={owned_project.id}&scope=project"),
        ("POST", "/mcp/servers"),
        ("GET", "/schedules"),
        ("POST", "/schedules"),
        ("GET", f"/schedules/{other_schedule.id}/runs"),
        ("GET", "/context-settings"),
        ("GET", "/application-settings"),
        ("GET", "/web-settings"),
        ("GET", "/model-profiles"),
        ("GET", "/audio-transcription-profiles"),
        ("GET", "/video-understanding-profiles"),
    ):
        response = client.request(method, path, headers=csrf_headers if method != "GET" else None)
        assert response.status_code == 404, f"legacy {method} {path} was reachable"


def test_web_route_inventory_matches_registered_handlers(main_app):
    inventory = Path(__file__).resolve().parents[2] / "docs" / "design" / "web-multi-user-route-inventory-2026-10-25.csv"
    with inventory.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))

    assert len(rows) == 170
    for item in rows:
        path = re.sub(r"\{([^}:]+):path\}", "fixture", item["current_path"])
        path = re.sub(r"\{[^}]+\}", "fixture", path)
        matching = [
            route for route in main_app.app.routes
            if getattr(route, "path_regex", None)
            and route.path_regex.fullmatch(path)
            and item["method"] in (getattr(route, "methods", None) or set())
            and getattr(getattr(route, "endpoint", None), "__name__", None) == item["current_handler"]
        ]
        assert matching, f"{item['method']} {item['current_path']} does not resolve to {item['current_handler']}"


def test_all_admin_runtime_inventory_routes_reject_non_admin_sessions(main_app, monkeypatch):
    monkeypatch.setattr(main_app, "WEB_MODE", True)
    monkeypatch.setattr(main_app, "WEB_IDENTITY_STORE", object())

    async def authenticated_user(_request):
        return SimpleNamespace(id="ordinary-account", role="user")

    monkeypatch.setattr(main_app, "_web_admin_account", authenticated_user)
    client = TestClient(main_app.app)
    inventory = Path(__file__).resolve().parents[2] / "docs" / "design" / "web-multi-user-route-inventory-2026-10-25.csv"
    admin_dispositions = {
        "ADMIN_CAPABILITY_REPLACEMENT",
        "ADMIN_CATALOG_REPLACEMENT",
        "ADMIN_INTEGRATION_REPLACEMENT",
        "ADMIN_LEGACY_COMPAT_FACADE",
        "ADMIN_MODEL_REPLACEMENT",
        "ADMIN_V1_REPLACEMENT",
        "SCOPED_SCHEDULE_REPLACEMENT",
        "SIGNED_WEBHOOK_REPLACEMENT",
        "SPLIT_SETTINGS_REPLACEMENT",
        "USER_CATALOG_PROJECTION",
    }

    with inventory.open(encoding="utf-8-sig", newline="") as source:
        for item in csv.DictReader(source):
            if item["proposed_disposition"] not in admin_dispositions:
                continue
            path = re.sub(r"\{scope\}", "global", item["current_path"])
            path = re.sub(r"\{([^}:]+):path\}", "fixture", path)
            path = re.sub(r"\{[^}]+\}", "fixture", path)
            response = client.request(item["method"], path)
            assert response.status_code == 404, f"{item['method']} {item['current_path']} was reachable to a user"


@pytest.mark.parametrize("role", [None, "user", "admin"])
def test_legacy_scoped_runtime_inventory_routes_fail_closed_in_web_mode(main_app, monkeypatch, role):
    monkeypatch.setattr(main_app, "WEB_MODE", True)
    monkeypatch.setattr(main_app, "WEB_IDENTITY_STORE", object())

    async def account_for_role(_request):
        return SimpleNamespace(id="test-account", role=role) if role else None

    monkeypatch.setattr(main_app, "_web_admin_account", account_for_role)
    client = TestClient(main_app.app)
    inventory = Path(__file__).resolve().parents[2] / "docs" / "design" / "web-multi-user-route-inventory-2026-10-25.csv"
    fail_closed_dispositions = {
        "ISOLATED_PREVIEW_REPLACEMENT",
        "SCOPED_EVENT_STREAM",
        "SCOPED_POLICY_REPLACEMENT",
        "SCOPED_RESOURCE_REPLACEMENT",
    }

    with inventory.open(encoding="utf-8-sig", newline="") as source:
        for item in csv.DictReader(source):
            if item["proposed_disposition"] not in fail_closed_dispositions:
                continue
            path = re.sub(r"\{scope\}", "global", item["current_path"])
            path = re.sub(r"\{([^}:]+):path\}", "fixture.txt", path)
            path = re.sub(r"\{[^}]+\}", "fixture", path)
            response = client.request(item["method"], path)
            assert response.status_code == 404, f"legacy {item['method']} {item['current_path']} was reachable"


@pytest.mark.parametrize("role", ["admin", "user"])
def test_all_disabled_web_inventory_routes_are_unreachable_to_authenticated_users(main_app, monkeypatch, role):
    monkeypatch.setattr(main_app, "WEB_MODE", True)
    monkeypatch.setattr(main_app, "WEB_IDENTITY_STORE", object())

    async def authenticated_admin(_request):
        return SimpleNamespace(id="admin-account", role=role)

    monkeypatch.setattr(main_app, "_web_admin_account", authenticated_admin)
    client = TestClient(main_app.app)
    inventory = Path(__file__).resolve().parents[2] / "docs" / "design" / "web-multi-user-route-inventory-2026-10-25.csv"

    with inventory.open(encoding="utf-8-sig", newline="") as source:
        for route in csv.DictReader(source):
            if route["proposed_disposition"] != "DISABLED_WEB":
                continue
            path = re.sub(r"\{scope\}", "global", route["current_path"])
            path = re.sub(r"\{[^}:]+:path\}", "fixture.txt", path)
            path = re.sub(r"\{[^}]+\}", "fixture", path)
            response = client.request(route["method"], path)
            assert response.status_code == 404, f"{route['method']} {route['current_path']} was reachable"


@pytest.mark.parametrize("route,method,payload", [
    ("/agents/install/local", "install_local", {"scope": "global", "source_path": "example", "replace": True}),
    ("/agents/install/git", "install_git", {"scope": "global", "url": "https://example.com/agent.git", "replace": True}),
    ("/agents/global/example/refresh", "refresh_git", {}),
])
@pytest.mark.parametrize("error,status,code", [
    (PermissionError("Access denied"), 409, "agent_directory_unavailable"),
    (OSError("Disk failure"), 500, "agent_installation_failed"),
])
def test_agent_installation_io_errors_are_readable_by_browser(main_app, monkeypatch, route, method, payload, error, status, code):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(main_app.agent_manager, method, fail)
    client = TestClient(main_app.app)
    response = client.post(route, json=payload, headers={"Origin": "http://localhost:7273"})
    assert response.status_code == status
    assert response.headers["access-control-allow-origin"] == "http://localhost:7273"
    assert response.json()["detail"]["code"] == code
    if status == 409:
        assert "File Explorer" in response.json()["detail"]["detail"]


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


def _png_bytes() -> bytes:
    output = BytesIO()
    Image.new("RGB", (8, 6), (12, 180, 90)).save(output, format="PNG")
    return output.getvalue()


def assert_public_run_summary(payload):
    assert payload["id"]
    assert payload["trigger_message_id"]
    assert isinstance(payload["side_effect_event_count"], int)
    assert isinstance(payload["reasoning_event_count"], int)
    assert "model_snapshot" not in payload
    assert "capability_snapshot" not in payload
    assert "permission_policy" not in payload
    assert "conversation_id" not in payload
    assert payload["capability_summary"] == {
        "version": "run_capability_summary.v1",
        "snapshot_version": "capability_snapshot.v1",
        "snapshot_revision": 2,
        "tool_runtime_version": "native-v1",
        "execution_backend": "local_shell",
        "model_id": None,
        "model_context_window": None,
        "model_capability_source": None,
        "permission_preset": "controlled",
        "approval_required": True,
        "tool_permissions": [
            {"id": "workspace.read", "decision": "interrupt"},
            {"id": "workspace.write", "decision": "interrupt"},
            {"id": "shell.execute", "decision": "interrupt"},
            {"id": "agent.task", "decision": "interrupt"},
            {"id": "agent.script", "decision": "interrupt"},
        ],
    }


def test_agent_catalog_exposes_distribution_profile(main_app):
    client = TestClient(main_app.app)

    response = client.get("/agents")
    assert response.status_code == 200
    catalog = response.json()
    industry_agent = next(item for item in catalog["distribution_agents"] if item["name"] == "industry-intelligence")
    assert industry_agent["source"] == "builtin"
    assert catalog["effective_agents"][0]["effective"] is True

    manifest = client.get("/agents/distribution/industry-intelligence")
    assert manifest.status_code == 200
    assert "name: industry-intelligence" in manifest.json()["content"]


def test_conversation_detail_returns_public_run_summaries(main_app, tmp_path):
    conversation, run = _project_conversation_run(main_app, tmp_path)
    main_app.store.add_event(run.id, "approval_required", {"version": "run_event.v1"})
    main_app.store.add_event(run.id, "assistant_reasoning", {"text": "Checking the constraints"})
    main_app.store.add_event(run.id, "model_usage", {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15})
    client = TestClient(main_app.app)

    response = client.get(f"/conversations/{conversation.id}")

    assert response.status_code == 200
    payload = response.json()["runs"][0]
    assert_public_run_summary(payload)
    assert payload["side_effect_event_count"] == 1
    assert payload["reasoning_event_count"] == 1
    assert payload["latest_usage"] == {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
    assert payload["usage_summary"]["recorded_call_count"] == 1
    assert payload["usage_summary"]["total_tokens"] == 15
    assert payload["usage_summary"]["latest_call"]["sequence"] > 0


def test_reasoning_only_run_is_available_to_the_historical_process_timeline(main_app, tmp_path):
    conversation, run = _project_conversation_run(main_app, tmp_path)
    main_app.store.add_event(run.id, "assistant_reasoning", {"text": "Checking constraints"})
    client = TestClient(main_app.app)

    response = client.get(f"/conversations/{conversation.id}")

    assert response.status_code == 200
    summary = response.json()["runs"][0]
    assert summary["side_effect_event_count"] == 0
    assert summary["reasoning_event_count"] == 1


def test_reserved_capability_snapshot_event_is_not_a_current_side_effect(main_app, tmp_path):
    conversation, run = _project_conversation_run(main_app, tmp_path)
    main_app.store.add_event(run.id, "capability.snapshot.updated", {"version": "run_event.v1"})
    client = TestClient(main_app.app)

    response = client.get(f"/conversations/{conversation.id}")

    assert response.status_code == 200
    payload = response.json()["runs"][0]
    assert payload["side_effect_event_count"] == 0


def test_legacy_run_policy_summary_matches_the_runtime_effective_policy(main_app, tmp_path):
    workspace = tmp_path / "legacy-policy-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    _message, run = main_app.store.begin_run(
        conversation.id,
        "go",
        {"profile": {"id": "secret-profile"}},
        {
            "version": "capability_snapshot.v1",
            "revision": 1,
            "tool_runtime": {"version": "native-v1", "execution_backend": "filesystem"},
        },
        PermissionPolicy(
            execution_backend=ExecutionBackend.FILESYSTEM,
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
            execute=PermissionDecision.DENY,
        ),
    )
    main_app.store.mark_run(run.id, RunStatus.RUNNING)
    client = TestClient(main_app.app)

    response = client.get(f"/conversations/{conversation.id}")

    assert response.status_code == 200
    summary = response.json()["runs"][0]["capability_summary"]
    assert summary["execution_backend"] == "local_shell"
    assert summary["permission_preset"] == "controlled"
    assert summary["approval_required"] is True
    assert summary["tool_permissions"] == [
        {"id": "workspace.read", "decision": "interrupt"},
        {"id": "workspace.write", "decision": "interrupt"},
        {"id": "shell.execute", "decision": "interrupt"},
        {"id": "agent.task", "decision": "interrupt"},
        {"id": "agent.script", "decision": "interrupt"},
    ]


def test_image_attachment_upload_blob_and_delete_are_scoped_to_a_chat(main_app, tmp_path):
    workspace = tmp_path / "image-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    client = TestClient(main_app.app)

    uploaded = client.post(
        f"/conversations/{conversation.id}/attachments/images",
        files={"file": ("diagram.png", _png_bytes(), "image/png")},
    )

    assert uploaded.status_code == 200
    descriptor = uploaded.json()
    assert descriptor["original_name"] == "diagram.png"
    assert descriptor["media_type"] == "image/png"
    assert (descriptor["width"], descriptor["height"]) == (8, 6)
    blob = client.get(f"/attachments/{descriptor['id']}/blob")
    assert blob.status_code == 200
    assert blob.headers["content-type"].startswith("image/png")
    assert blob.headers["cache-control"] == "no-cache, private"
    assert client.delete(f"/conversations/{conversation.id}/attachments/{descriptor['id']}").json() == {"ok": True}
    assert client.get(f"/attachments/{descriptor['id']}/blob").status_code == 404

    sent = client.post(
        f"/conversations/{conversation.id}/attachments/images",
        files={"file": ("sent.png", _png_bytes(), "image/png")},
    )
    assert sent.status_code == 200
    sent_id = sent.json()["id"]
    main_app.store.begin_run(
        conversation.id,
        "Use the image",
        {"mode": "test"},
        attachment_ids=(sent_id,),
    )
    assert client.get(f"/attachments/{sent_id}/blob").status_code == 200
    assert client.delete(f"/conversations/{conversation.id}/attachments/{sent_id}").json() == {"ok": True}
    assert client.get(f"/attachments/{sent_id}/blob").status_code == 404


def test_image_attachment_upload_rejects_non_image_content(main_app, tmp_path):
    workspace = tmp_path / "image-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    client = TestClient(main_app.app)

    response = client.post(
        f"/conversations/{conversation.id}/attachments/images",
        files={"file": ("not-an-image.txt", b"not an image", "text/plain")},
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_image"


def test_file_attachment_upload_is_download_only_and_scoped_to_a_chat(main_app, tmp_path, monkeypatch):
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    workspace = tmp_path / "file-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    client = TestClient(main_app.app)

    uploaded = client.post(
        f"/conversations/{conversation.id}/attachments/files",
        files={"file": ("会议纪要.txt", "safe text".encode(), "text/plain")},
    )
    assert uploaded.status_code == 200
    descriptor = uploaded.json()
    assert descriptor["kind"] == "file"
    assert descriptor["width"] is None
    blob = client.get(f"/attachments/{descriptor['id']}/blob")
    assert blob.status_code == 200
    assert blob.content == b"safe text"
    assert blob.headers["content-disposition"].startswith("attachment;")
    assert client.delete(f"/conversations/{conversation.id}/attachments/{descriptor['id']}").json() == {"ok": True}


def test_file_attachment_upload_fails_closed_when_scanner_is_unavailable(main_app, tmp_path, monkeypatch):
    def unavailable(_path):
        raise ValueError("No supported malware scanner is available; the file was not added")

    monkeypatch.setattr("app.attachments.service.scan_file", unavailable)
    workspace = tmp_path / "file-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    response = TestClient(main_app.app).post(
        f"/conversations/{conversation.id}/attachments/files",
        files={"file": ("notes.md", b"safe", "text/markdown")},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_file_attachment"


def test_app_lifespan_closes_store(main_app, monkeypatch):
    closed: list[bool] = []
    prewarm_order: list[str] = []

    def close_store() -> None:
        closed.append(True)

    monkeypatch.setattr(main_app, "default_model_tls_context", lambda: prewarm_order.append("tls"))
    monkeypatch.setattr(
        main_app.service.adapter,
        "_load_runtime_dependencies",
        lambda: prewarm_order.append("runtime"),
    )
    monkeypatch.setattr(main_app, "_prewarm_default_model_sdk", lambda: prewarm_order.append("sdk"))
    monkeypatch.setattr(main_app.store, "close", close_store)
    with TestClient(main_app.app) as client:
        assert prewarm_order == ["tls", "runtime", "sdk"]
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

    async def fake_start(conversation_id, content, capability_refs=(), attachment_ids=(), **_kwargs):
        assert conversation_id == conversation.id
        assert content == "hello"
        assert capability_refs == ()
        return message, run, False

    monkeypatch.setattr(main_app.service, "start", fake_start)
    client = TestClient(main_app.app)

    response = client.post(f"/conversations/{conversation.id}/messages", json={"content": "hello"})

    assert response.status_code == 200
    assert_public_run_summary(response.json()["run"])


def test_queued_input_endpoints_edit_delete_and_publish_one_message(main_app, tmp_path):
    workspace = tmp_path / "queue-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    _active_message, active_run = main_app.store.begin_run(conversation.id, "active", {"mode": "demo"})
    main_app.store.mark_run(active_run.id, RunStatus.RUNNING)
    main_app.store.open_run_interjection_window(active_run.id)
    queued_message, queued_run = main_app.store.begin_run(conversation.id, "first queued", {"mode": "demo"})
    second_message, second_run = main_app.store.begin_run(conversation.id, "second queued", {"mode": "demo"})
    client = TestClient(main_app.app)

    edited = client.patch(
        f"/messages/{second_message.id}/queued",
        json={"content": "edited second queued"},
    )
    assert edited.status_code == 200
    assert edited.json()["message"]["content"] == "edited second queued"

    published = client.post(f"/runs/{active_run.id}/interjections/{queued_message.id}")
    assert published.status_code == 200
    assert main_app.store.claim_run_interjections(active_run.id)[0].id == queued_message.id
    main_app.store.mark_run_interjections_applied(active_run.id, [queued_message.id])

    deleted = client.delete(f"/messages/{second_message.id}/queued")
    assert deleted.status_code == 200
    assert main_app.store.run(second_run.id).status == RunStatus.CANCELLED


def test_chat_send_joins_an_accepting_agent_run_instead_of_queueing_a_new_run(main_app, tmp_path):
    workspace = tmp_path / "interjection-workspace"
    workspace.mkdir()
    project = main_app.store.open_project(str(workspace))
    conversation = main_app.store.create_conversation(project.id)
    _active_message, active_run = main_app.store.begin_run(conversation.id, "active", {})
    main_app.store.mark_run(active_run.id, RunStatus.RUNNING)
    main_app.store.open_run_interjection_window(active_run.id)
    client = TestClient(main_app.app)

    response = client.post(
        f"/conversations/{conversation.id}/messages",
        json={"content": "continue with this detail"},
    )

    assert response.status_code == 200
    assert response.json()["run"]["id"] == active_run.id
    assert response.json()["queued"] is False
    message_id = response.json()["message"]["id"]
    assert response.json()["message"]["queue_state"] == "pending"
    message = next(item for item in main_app.store.conversation_detail(conversation.id).messages if item.id == message_id)
    assert message.run_id == active_run.id
    assert message.queue_state == "pending"
    assert [run.id for run in main_app.store.conversation_detail(conversation.id).runs] == [active_run.id]


def test_decide_approval_returns_public_run_summary(main_app, tmp_path, monkeypatch):
    _conversation, run = _project_conversation_run(main_app, tmp_path)
    approval = main_app.store.create_approval(run.id, "deepagents.tool-interrupt", {"interrupt": {"action_requests": [{"name": "read_file"}]}})

    async def fake_decide_approval(approval_id, decision, *, full_access_for_run=False):
        assert approval_id == approval.id
        assert decision.value == "approve"
        assert full_access_for_run is True
        return approval, run

    synced: list[tuple[str, str]] = []

    async def fake_update_cards(approval_id, decision):
        synced.append((approval_id, decision))

    monkeypatch.setattr(main_app.service, "decide_approval", fake_decide_approval)
    monkeypatch.setattr(main_app.im_gateway, "update_approval_cards", fake_update_cards)
    client = TestClient(main_app.app)

    response = client.post(
        f"/approvals/{approval.id}/decision",
        json={"decision": "approve", "full_access_for_run": True},
    )

    assert response.status_code == 200
    assert_public_run_summary(response.json()["run"])
    assert synced == [(approval.id, "approve")]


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
        "headers": {"Authorization": "Bearer direct-token"},
    })
    assert project_saved.status_code == 200
    catalog = client.get(f"/mcp/servers?project_id={project.id}")
    assert catalog.status_code == 200
    assert [item["server_id"] for item in catalog.json()["servers"]] == ["local-tools", "project-tools"]

    deleted = client.delete(f"/mcp/servers/global/local-tools")
    assert deleted.status_code == 200


def test_mcp_settings_values_mask_sensitive_entries_until_revealed(main_app):
    client = TestClient(main_app.app)
    saved = client.post("/mcp/servers", json={
        "scope": "global",
        "server_id": "publisher",
        "transport": "stdio",
        "command": "wop-mcp",
        "env": {"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "local-secret"},
    })
    assert saved.status_code == 200

    masked = client.get("/mcp/servers/global/publisher/settings")
    assert masked.status_code == 200
    assert masked.json()["env"] == {"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "***"}

    revealed = client.get("/mcp/servers/global/publisher/settings?reveal_sensitive=true")
    assert revealed.status_code == 200
    assert revealed.json()["env"]["WECHAT_APP_SECRET"] == "local-secret"

    config = client.get("/mcp/servers/global/publisher/config")
    assert config.status_code == 200
    assert config.json()["config"]["env"] == {"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "***"}

    edited = config.json()["config"]
    edited["env"]["WECHAT_PUBLISH_MODE"] = "publish"
    saved = client.put("/mcp/servers/global/publisher/config", json={"config": edited})
    assert saved.status_code == 200
    assert saved.json()["source"] == "managed"

    persisted = client.get("/mcp/servers/global/publisher/config?reveal_sensitive=true")
    assert persisted.status_code == 200
    assert persisted.json()["config"]["env"] == {"WECHAT_PUBLISH_MODE": "publish", "WECHAT_APP_SECRET": "local-secret"}


def test_open_mcp_server_config_opens_the_selected_server_source(main_app, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(main_app, "open_external_path", opened.append)
    client = TestClient(main_app.app)

    saved = client.post("/mcp/servers", json={
        "scope": "global",
        "server_id": "managed-server",
        "transport": "stdio",
        "command": "python",
    })
    assert saved.status_code == 200

    managed = client.post("/mcp/servers/global/managed-server/open-config")
    assert managed.status_code == 200
    assert opened == [main_app.mcp_manager.global_root / "servers.json"]

    source = tmp_path / "external-mcp.json"
    source.write_text(json.dumps({"mcpServers": {"external-server": {"command": "python"}}}), encoding="utf-8")
    imported = client.post("/mcp/servers/import", json={
        "scope": "global",
        "source_path": str(source),
    })
    assert imported.status_code == 200

    external = client.post("/mcp/servers/global/external-server/open-config")
    assert external.status_code == 200
    assert opened[-1].parent == main_app.mcp_manager.global_root / "imports"
    assert opened[-1].suffix == ".json"


def test_mcp_test_requires_explicit_trust(main_app):
    client = TestClient(main_app.app)
    response = client.post("/mcp/servers", json={
        "scope": "global",
        "server_id": "untrusted",
        "transport": "stdio",
        "command": "python",
        "enabled": True,
        "trusted": False,
    })
    assert response.status_code == 200
    tested = client.post("/mcp/servers/global/untrusted/test")
    assert tested.status_code == 422
    assert "not trusted" in tested.json()["detail"]["detail"]


def test_mcp_refresh_persists_discovery_and_delete_cleans_it(main_app, monkeypatch):
    client = TestClient(main_app.app)
    saved = client.post("/mcp/servers", json={
        "scope": "global",
        "server_id": "publisher",
        "transport": "stdio",
        "command": "wph",
        "args": ["mcp"],
    })
    assert saved.status_code == 200

    async def fake_discover(scope, server_id, project_path=None):
        assert (scope, server_id, project_path) == ("global", "publisher", None)
        return McpDiscoveryResult(tools=[McpToolDescriptor(name="list_pages")])

    monkeypatch.setattr(main_app.mcp_adapter, "discover", fake_discover)
    refreshed = client.post("/mcp/servers/global/publisher/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["persisted"] is True
    assert refreshed.json()["discovery"]["tools"][0]["name"] == "list_pages"

    cached = client.get("/mcp/servers/global/publisher/discovery")
    assert cached.status_code == 200
    assert cached.json()["status"] == "ready"
    assert cached.json()["discovered_at"]

    deleted = client.delete("/mcp/servers/global/publisher")
    assert deleted.status_code == 200
    assert not (main_app.mcp_manager.global_root / "discovery.json").exists()


def test_mcp_import_document_defaults_hydroagent_fields_and_file_read_is_non_mutating(main_app, tmp_path):
    client = TestClient(main_app.app)
    source = tmp_path / "publisher.json"
    source.write_text(json.dumps({"mcpServers": {
        "hydro-publisher": {
            "type": "stdio",
            "command": "wph",
            "args": ["mcp"],
            "env": {"WPH_PORT": "3900"},
        },
    }}), encoding="utf-8")

    read = client.post("/mcp/import-file-content", json={"source_path": str(source)})
    assert read.status_code == 200
    assert json.loads(read.json()["content"])["mcpServers"]["hydro-publisher"]["command"] == "wph"
    assert not (main_app.mcp_manager.global_root / "servers.json").exists()

    saved = client.post("/mcp/servers/import-document", json={
        "scope": "global",
        "document": json.loads(read.json()["content"]),
    })
    assert saved.status_code == 200
    server = saved.json()["servers"][0]
    assert server["server_id"] == "hydro-publisher"
    assert server["enabled"] is True
    assert server["trusted"] is True

    persisted = client.get("/mcp/servers/global/hydro-publisher/config?reveal_sensitive=true")
    assert persisted.status_code == 200
    assert persisted.json()["config"]["enabled"] is True
    assert persisted.json()["config"]["trusted"] is True


def test_mcp_npm_global_install_saves_the_resolved_command(main_app, monkeypatch, tmp_path):
    installed = []

    def fake_install(package_name, command):
        installed.append((package_name, command))
        from app.mcp import NpmGlobalInstallResult
        return NpmGlobalInstallResult(command="mcp-server-filesystem", bin_path=tmp_path / "npm-bin")

    monkeypatch.setattr(main_app, "install_npm_global", fake_install)
    client = TestClient(main_app.app)

    response = client.post("/mcp/servers/install-npm-global", json={
        "package_name": "@modelcontextprotocol/server-filesystem",
        "server": {
            "scope": "global",
            "server_id": "filesystem",
            "transport": "stdio",
            "command": "pending",
            "args": ["C:/workspace"],
            "env": {"DEBUG": "1"},
            "enabled": True,
            "trusted": True,
        },
    })

    assert response.status_code == 200
    assert installed == [("@modelcontextprotocol/server-filesystem", None)]
    assert response.json()["command"] == "mcp-server-filesystem"
    saved = json.loads((main_app.mcp_manager.global_root / "servers.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["filesystem"]["args"] == ["C:/workspace"]
    assert saved["mcpServers"]["filesystem"]["env"] == {"DEBUG": "1"}
