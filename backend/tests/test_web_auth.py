from __future__ import annotations

import asyncio
import json
from io import BytesIO
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from PIL import Image
import pytest

from app.agents import AgentCatalogResponse, AgentDescriptor
from app.attachments.service import AttachmentService
from app.web_auth import (
    RegistrationEmailSender,
    SlidingWindowLimiter,
    SmtpDeliveryError,
    WebModelConfigurationTemplate,
    _csrf_valid,
    _platform_agents_from_snapshot,
    _service_access_key_scope,
    create_web_auth_router,
)
from app.web_identity import WebIdentityStore, digest_token
from app.web_model_scopes import model_scope_key
from app.web_mode import WebModeConfig
from app.env_store import LocalEnvStore
from app.store import Store
from app.service import RuntimeService
from app.web_authorization import WebAuthorizationService
from app.model_catalog import DiscoveredModel
from app.models import Run, RunStatus


ORIGIN = "http://testserver"


def test_reasoning_effort_is_only_valid_for_openai_compatible_templates():
    with pytest.raises(ValueError, match="only supported for OpenAI-compatible"):
        WebModelConfigurationTemplate(
            id="gemini-with-effort",
            name="Gemini",
            name_en="Gemini",
            provider="google_genai",
            base_url="https://generativelanguage.googleapis.com",
            api_key_signup_url="https://aistudio.google.com/apikey",
            request_protocol="provider_native",
            default_model="gemini-test",
            models=["gemini-test"],
            reasoning_effort="high",
        )


def test_csrf_origin_allows_only_public_and_explicitly_configured_origins():
    def request(origin, allowed_origins=None):
        state = SimpleNamespace(web_public_origin=ORIGIN)
        if allowed_origins is not None:
            state.web_csrf_origins = allowed_origins
        return SimpleNamespace(
            app=SimpleNamespace(state=state),
            cookies={"csrf": "token"},
            headers={"origin": origin, "x-hyperagent-csrf": "token"},
            state=SimpleNamespace(web_service_access_key=None),
        )

    assert _csrf_valid(request(ORIGIN), "csrf")
    assert not _csrf_valid(request("http://10.0.2.2"), "csrf")
    assert _csrf_valid(request("http://10.0.2.2", {ORIGIN, "http://10.0.2.2"}), "csrf")
    assert _csrf_valid(request("capacitor://localhost", {ORIGIN, "capacitor://localhost"}), "csrf")
    assert not _csrf_valid(request("http://attacker.test", {ORIGIN, "http://10.0.2.2"}), "csrf")
    native_without_cookie = request("capacitor://localhost", {ORIGIN, "capacitor://localhost"})
    native_without_cookie.cookies = {}
    assert _csrf_valid(native_without_cookie, "csrf")
    native_without_cookie.headers["origin"] = "http://attacker.test"
    assert not _csrf_valid(native_without_cookie, "csrf")
    native_header = request(None, {ORIGIN, "capacitor://localhost"})
    native_header.headers.pop("origin")
    native_header.headers["x-hyperagent-native-origin"] = "capacitor://localhost"
    assert _csrf_valid(native_header, "csrf")
    native_header.cookies = {}
    assert _csrf_valid(native_header, "csrf")
    native_header.headers["origin"] = "http://attacker.test"
    assert not _csrf_valid(native_header, "csrf")
    missing_origin = request(None)
    missing_origin.headers.pop("origin")
    assert not _csrf_valid(missing_origin, "csrf")


def test_ios_capacitor_auth_uses_cross_site_cookies(tmp_path):
    native_origin = "capacitor://localhost"
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.state.web_csrf_origins = {ORIGIN, native_origin}
    app.include_router(create_web_auth_router(store, public_origin=ORIGIN, secure_cookies=True))
    client = TestClient(app, base_url="https://testserver")

    csrf = client.get("/api/web/v1/auth/csrf", headers={"origin": native_origin})
    assert csrf.status_code == 200
    assert "SameSite=none" in csrf.headers["set-cookie"]
    client.cookies.clear()

    account, verification_token = store.create_pending_account(
        login="ios-user", email="ios-user@example.com", display_name="iOS User",
        password="a-long-test-password",
    )
    store.verify_email(verification_token)
    login = client.post(
        "/api/web/v1/auth/login",
        headers={"origin": native_origin, "x-hyperagent-csrf": csrf.json()["csrf_token"]},
        json={"login": account.login_key, "password": "a-long-test-password"},
    )
    assert login.status_code == 200, login.text
    assert all("SameSite=none" in value for value in login.headers.get_list("set-cookie"))


def test_ios_native_http_auth_uses_marker_when_origin_header_is_missing(tmp_path):
    native_marker = {"x-hyperagent-native-origin": "capacitor://localhost"}
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.state.web_csrf_origins = {ORIGIN, "capacitor://localhost"}
    app.include_router(create_web_auth_router(store, public_origin=ORIGIN, secure_cookies=True))
    client = TestClient(app, base_url="https://testserver")

    csrf = client.get("/api/web/v1/auth/csrf", headers=native_marker)
    assert csrf.status_code == 200
    assert "SameSite=none" in csrf.headers["set-cookie"]

    account, verification_token = store.create_pending_account(
        login="ios-native-user", email="ios-native-user@example.com", display_name="iOS Native User",
        password="a-long-test-password",
    )
    store.verify_email(verification_token)
    login = client.post(
        "/api/web/v1/auth/login",
        headers={**native_marker, "x-hyperagent-csrf": csrf.json()["csrf_token"]},
        json={"login": account.login_key, "password": "a-long-test-password"},
    )
    assert login.status_code == 200, login.text
    assert all("SameSite=none" in value for value in login.headers.get_list("set-cookie"))
    assert client.get("/api/web/v1/auth/me", headers=native_marker).status_code == 200


def test_platform_agent_authorization_uses_frozen_profile_scopes():
    assert _platform_agents_from_snapshot({
        "profiles": [
            {"name": "project-writer", "scope": "project"},
            {"name": "global-reviewer", "scope": "global"},
            {"name": "built-in", "scope": "distribution"},
        ],
    }) == {"global-reviewer", "built-in"}
    assert _platform_agents_from_snapshot({"refs": ["agent:legacy"]}) == {"legacy"}


def test_access_key_scope_maps_conversation_attachment_upload_routes():
    for attachment_type in ("images", "files"):
        path = f"/api/web/v1/conversations/chat-a/attachments/{attachment_type}"
        assert _service_access_key_scope(path, "POST") == "attachments:write"
        assert _service_access_key_scope(path, "GET") is None
    assert _service_access_key_scope(
        "/api/web/v1/projects/project-a/resources/from-attachment", "POST",
    ) == "workspace:write"
    assert _service_access_key_scope(
        "/api/web/v1/projects/project-a/resources/upload", "POST",
    ) == "workspace:write"
    assert _service_access_key_scope(
        "/api/web/v1/projects/project-a/resources/upload", "GET",
    ) == "catalog:read"
    assert _service_access_key_scope(
        "/api/web/v1/projects/project-a/resources/content", "PUT",
    ) is None


def test_access_key_scope_maps_model_profile_catalog_reads():
    assert _service_access_key_scope("/api/web/v1/models/profile-a/catalog", "GET") == "catalog:read"
    assert _service_access_key_scope("/api/web/v1/models/profile-a/catalog", "POST") is None


def _client(tmp_path, *, mailer=None, **kwargs):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store,
        public_origin=ORIGIN,
        secure_cookies=False,
        admin_token="test-admin-token",
        send_email=mailer,
        **kwargs,
    ))
    return store, TestClient(app)


def test_persistent_login_keeps_mobile_sessions_alive_for_30_days(tmp_path):
    store, client = _client(tmp_path)
    try:
        _pending, verification_token = store.create_pending_account(
            login="mobile-persistent", email="mobile-persistent@example.com", display_name="Mobile User",
            password="mobile-persistent-password",
        )
        store.verify_email(verification_token)

        response = client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": "mobile-persistent", "password": "mobile-persistent-password", "remember_me": True,
        })

        assert response.status_code == 200, response.text
        assert all("Max-Age=2592000" in value for value in response.headers.get_list("set-cookie"))
        session_token = client.cookies.get("hyperagent_dev_session")
        row = store._conn.execute(
            "SELECT persistent,last_interaction_at FROM auth_sessions WHERE token_hash=?",
            (digest_token(session_token),),
        ).fetchone()
        assert row["persistent"] == 1
        assert store.account_for_session(session_token) is not None

        with store._lock:
            store._conn.execute(
                "UPDATE auth_sessions SET last_interaction_at=? WHERE token_hash=?",
                ((datetime.now(UTC) - timedelta(minutes=31)).isoformat(), digest_token(session_token)),
            )
        assert store.account_for_session(session_token) is not None

        with store._lock:
            store._conn.execute(
                "UPDATE auth_sessions SET last_interaction_at=? WHERE token_hash=?",
                ((datetime.now(UTC) - timedelta(days=31)).isoformat(), digest_token(session_token)),
            )
        assert store.account_for_session(session_token) is None
    finally:
        client.close()
        store.close()


def _register(client, store, headers, body):
    payload = dict(body)
    invitation = None
    admin_id = None
    if "invite_code" not in payload:
        admin = store._conn.execute("SELECT id FROM web_accounts WHERE role='admin' AND status='active' LIMIT 1").fetchone()
        if admin is None:
            admin_account = store.bootstrap_admin(
                login="invite-admin", email="invite-admin@example.test", display_name="Invite Admin",
                password="invite-admin-password-123",
            )
            admin_id = admin_account.id
        else:
            admin_id = admin["id"]
        invitation = store.create_invitation(actor_account_id=admin_id, expires_in_hours=72)
        payload["invite_code"] = invitation["code"]
    response = client.post("/api/web/v1/auth/register", headers=headers, json=payload)
    if invitation is not None and admin_id is not None:
        account = store._conn.execute("SELECT id FROM web_accounts WHERE login_key=?", (payload["login"].strip().casefold(),)).fetchone()
        with store._lock:
            if account is not None:
                store._conn.execute("UPDATE web_invitations SET created_by=? WHERE id=?", (account["id"], invitation["id"]))
            else:
                store._conn.execute("DELETE FROM web_invitations WHERE id=?", (invitation["id"],))
            store._conn.execute("DELETE FROM web_accounts WHERE id=?", (admin_id,))
    return response


def _revoke_registration_default(store, account_id):
    store.set_service_grant(
        account_id,
        api_enabled=False,
        service_enabled=False,
        all_agents=False,
        allowed_agents=[],
        allowed_models=[],
        monthly_quota=0,
        concurrency_limit=1,
        actor_account_id=account_id,
    )


class _CatalogItem(BaseModel):
    id: str
    project_id: str = ""
    model_profile_id: str | None = "profile-a"
    model_id: str | None = "model-a"
    canonical_path: str = ""
    display_name: str = ""
    archived: bool = False
    removed: bool = False
    title: str = "Chat"
    lifecycle_state: str = "active"
    updated_at: str | None = None
    active_run_status: str | None = None
    messages: list[object] = []


class _ProjectCatalog:
    def __init__(self):
        self.items = [_CatalogItem(id="project-a", display_name="A")]
        self.permission_preset = "controlled"
        self.conversation_permission_presets = {"chat-a": "controlled"}
        self.chat = _CatalogItem(id="chat-a", project_id="project-a")

    def project_permission_policy(self, project_id):
        self.project(project_id)
        preset = self.permission_preset
        return SimpleNamespace(model_dump=lambda mode="json": {
            "execution_backend": "local_shell",
            "filesystem_read": "interrupt" if preset == "controlled" else "allow",
            "filesystem_write": "interrupt" if preset == "controlled" else "allow",
            "execute": "interrupt" if preset == "controlled" else "allow",
        })

    def save_project_permission_preset(self, project_id, preset):
        self.project(project_id)
        self.permission_preset = preset
        return self.project_permission_policy(project_id)

    def conversation_permission_policy(self, conversation_id):
        self.conversation_summary(conversation_id)
        preset = self.conversation_permission_presets[conversation_id]
        return SimpleNamespace(model_dump=lambda mode="json": {
            "execution_backend": "local_shell",
            "filesystem_read": "interrupt" if preset == "controlled" else "allow",
            "filesystem_write": "interrupt" if preset == "controlled" else "allow",
            "execute": "interrupt" if preset == "controlled" else "allow",
        })

    def save_conversation_permission_preset(self, conversation_id, preset):
        self.conversation_summary(conversation_id)
        self.conversation_permission_presets[conversation_id] = preset
        return self.conversation_permission_policy(conversation_id)

    def projects(self, state="active"):
        return list(self.items)

    def project(self, project_id):
        for item in self.items:
            if item.id == project_id:
                return item
        raise KeyError(project_id)

    def rename_project(self, project_id, name):
        item = self.project(project_id)
        item.display_name = name
        return item

    def archive_project(self, project_id):
        item = self.project(project_id)
        item.archived = True
        return item

    def restore_project(self, project_id):
        item = self.project(project_id)
        item.archived = False
        return item

    def conversations(self, project_id, state="active"):
        return [_CatalogItem(id="chat-a", project_id=project_id)]

    def create_conversation(self, project_id, model_profile_id=None, model_id=None, title="New chat", permission_preset=None):
        return _CatalogItem(id="chat-new", project_id=project_id)

    def default_profile(self):
        return None

    def models_for_profile(self, _profile_id):
        return ["model-a"]

    def model_profiles(self):
        return [SimpleNamespace(id="profile-a", model="model-a", is_default=True)]

    def conversation_summary(self, conversation_id):
        if conversation_id != "chat-a":
            raise KeyError(conversation_id)
        return self.chat

    def set_conversation_model_profile(self, conversation_id, model_profile_id, model_id=None):
        conversation = self.conversation_summary(conversation_id)
        conversation.model_profile_id = model_profile_id
        conversation.model_id = model_id
        return conversation

    def conversation_detail(self, conversation_id):
        return SimpleNamespace(
            conversation=self.conversation_summary(conversation_id),
            messages=[SimpleNamespace(id="message-a", conversation_id=conversation_id, run_id=None, role="user", content="hello", state="complete", created_at=None, completed_at=None, attachments=[], source={"provider": "private"})],
            runs=[SimpleNamespace(id="run-a", trigger_message_id="m", sequence=1, status="completed", started_at=None, finished_at=None, error_code=None, error_message=None, side_effect_event_count=3, latest_usage=SimpleNamespace(model_dump=lambda mode="json": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}), capability_summary=SimpleNamespace(model_dump=lambda mode="json": {"version": "run_capability_summary.v1", "snapshot_version": "capability_snapshot.v1", "snapshot_revision": 2, "tool_runtime_version": "native-v1", "execution_backend": "filesystem", "model_id": "model-a", "model_context_window": 32768, "model_capability_source": "manual", "permission_preset": "controlled", "approval_required": True, "tool_permissions": [{"id": "workspace.read", "decision": "interrupt"}]}), capability_snapshot={"secret": True})],
            approvals=[SimpleNamespace(id="approval-a", run_id="run-a", status="pending", action_kind="tool", decision=None, requested_at=None, decided_at=None, action_payload={"interrupt": {"action_requests": [{"name": "read_file", "args": {"file_path": "C:/private.txt", "api_key": "never expose"}, "private": "never expose"}]}, "checkpoint": "never expose"})],
            artifacts=[SimpleNamespace(id="artifact-a", run_id="run-a", kind="file", display_name="result", created_at=None, locator="private-path", metadata={"secret": True})],
        )

    def run(self, run_id):
        if run_id != "run-a":
            raise KeyError(run_id)
        return SimpleNamespace(id=run_id, conversation_id="chat-a", capability_snapshot={"model_capability": {"model_id": "model-a"}}, model_snapshot={})

    def approval(self, approval_id):
        if approval_id != "approval-a":
            raise KeyError(approval_id)
        return self.conversation_detail("chat-a").approvals[0]

    def side_effect_event_count_for_run(self, _run_id):
        return 0

    def reasoning_event_count_for_run(self, _run_id):
        return 0

    def events_after(self, run_id, sequence):
        return [(1, "completed", {"ok": True})] if run_id == "run-a" else []


class _RunService:
    async def events(self, run_id, after_sequence=0):
        yield SimpleNamespace(sequence=1, kind="completed", model_dump=lambda: {"sequence": 1, "kind": "completed", "payload": {"ok": True}})

    async def cancel(self, run_id):
        return SimpleNamespace(id=run_id, conversation_id="chat-a", status="cancelled", model_snapshot={"secret": "never expose"})

    def context_usage(self, conversation_id, draft):
        return SimpleNamespace(model_dump=lambda mode="json": {"conversation_id": conversation_id, "draft": draft})

    async def compact(self, conversation_id):
        return SimpleNamespace(compacted=True, summarized_message_count=3)


class _RuntimeEventService(_RunService):
    def __init__(self, events):
        self.events_to_publish = events
        self.subscriber = None

    def subscribe_runtime_events(self):
        self.subscriber = asyncio.Queue()
        for event in self.events_to_publish:
            self.subscriber.put_nowait(event)
        return self.subscriber

    def unsubscribe_runtime_events(self, queue):
        assert queue is self.subscriber
        self.subscriber = None


class _DelayedRunService:
    async def events(self, run_id, after_sequence=0):
        events = [
            (1, "assistant_delta", {"text": "Visible before completion"}),
            (2, "model_usage", {"output_tokens": 3}),
            (3, "completed", {}),
        ]
        for sequence, kind, payload in events:
            await asyncio.sleep(0.7)
            frame = {"sequence": sequence, "kind": kind, "payload": payload}
            yield SimpleNamespace(sequence=sequence, kind=kind, model_dump=lambda frame=frame: frame)


def _csrf(client: TestClient) -> dict[str, str]:
    response = client.get("/api/web/v1/auth/csrf")
    assert response.status_code == 200
    return {
        "origin": ORIGIN,
        "x-hyperagent-csrf": response.json()["csrf_token"],
    }


def _active_account(store, client, *, login="alice", role="user"):
    account, token = store.create_pending_account(
        login=login, email=f"{login}@example.com", display_name=login.title(), password="a-long-test-password"
    )
    store.verify_email(token)
    if role == "admin":
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account.id,))
    headers = _csrf(client)
    response = client.post("/api/web/v1/auth/login", headers=headers, json={"login": login, "password": "a-long-test-password"})
    assert response.status_code == 200
    return account.id


def test_web_agent_service_session_list_uses_runtime_store(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    manager = SimpleNamespace(status=lambda _project: {"status": "ready", "agent_name": "geotech-workbench"})
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False, runtime_store=runtime,
        app_integration_manager=manager,
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(identity, client)
        identity.set_project_owner(project.id, account_id)
        runtime.ensure_agent_service_app(account_id, "Web account: alice")
        conversation = runtime.create_conversation(project.id)
        runtime.upsert_embedded_agent_session({
            "session_id": "session-a", "app_id": account_id, "external_key": "geotech:session-a",
            "conversation_id": conversation.id, "project_id": project.id,
            "agent_name": "geotech-workbench", "context": "",
        })

        response = client.get(f"/api/web/v1/projects/{project.id}/agent-service/sessions")

        assert response.status_code == 200
        assert [item["session_id"] for item in response.json()["items"]] == ["session-a"]
    finally:
        client.close()


def test_web_model_profiles_are_admin_managed_and_scoped_to_granted_models(tmp_path, monkeypatch):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(identity, public_origin=ORIGIN, secure_cookies=False,
        admin_token="test-admin-token", runtime_store=runtime, env_store=env_store))
    client = TestClient(app)
    try:
        admin_id = _active_account(identity, client, login="admin", role="admin")
        templates = client.get("/api/web/v1/reasoning-templates")
        assert templates.status_code == 200
        assert len(templates.json()["templates"]) == 12
        assert all(template["is_builtin"] for template in templates.json()["templates"])
        csrf = {**_csrf(client), "x-hyperagent-runtime-token": "test-admin-token"}
        saved = client.post("/api/web/v1/models", headers=csrf, json={
            "name": "Primary", "provider": "openai_compatible", "base_url": "https://models.example/v1",
            "model": "model-a", "api_key": "secret-model-key", "is_default": True,
            "discovered_models": [{"model_id": "model-a", "context_window": 32000, "vision_input": True}],
        })
        assert saved.status_code == 200
        profile = saved.json()
        assert profile["api_key_configured"] is True
        assert "api_key" not in profile
        assert env_store.value(profile["api_key_env"]) == "secret-model-key"
        assert "secret-model-key" not in (tmp_path / "runtime.sqlite3").read_bytes().decode("latin1")
        assert runtime.models_for_profile(profile["id"]) == ["model-a"]

        catalog_saved = client.put(f"/api/web/v1/models/{profile['id']}/catalog", headers=csrf, json={"models": [
            {"model_id": "model-a", "context_window": 32000},
            {"model_id": "model-b", "context_window": 64000},
        ]})
        assert catalog_saved.status_code == 200
        parameters_saved = client.put(f"/api/web/v1/models/{profile['id']}/parameters", headers=csrf, json={
            "temperature": 0.6,
            "model_parameter_config": {
                "temperature_supported": True,
                "temperature_min": 0,
                "temperature_max": 1,
                "temperature_step": 0.1,
                "reasoning_levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
            },
        })
        assert parameters_saved.status_code == 200
        capability_saved = client.put(f"/api/web/v1/models/{profile['id']}/capabilities", headers=csrf, json={
            "model_id": "model-a",
            "manual_output_limit": 65536,
            "max_output_tokens": 32768,
            "reasoning_level_exclusions": ["high"],
        })
        assert capability_saved.status_code == 200
        assert capability_saved.json()["max_output_tokens"] == 32768
        assert capability_saved.json()["manual_output_limit"] == 65536
        limit_url = f"/api/web/v1/models/{profile['id']}/capabilities"
        assert client.put(limit_url, headers=csrf, json={"model_id": "model-a", "manual_output_limit": 8192}).status_code == 400
        monkeypatch.setattr("app.web_auth.fetch_provider_model_catalog",
                            lambda *args, **kwargs: [DiscoveredModel("model-a", provider_output_limit=64000)])
        detected = client.post(f"/api/web/v1/models/{profile['id']}/capabilities/auto",
                               headers=csrf, json={"model_id": "model-a"})
        assert detected.status_code == 200
        assert detected.json()["provider_output_limit"] == 64000
        assert client.put(limit_url, headers=csrf, json={"model_id": "model-a", "max_output_tokens": 65000}).status_code == 400
        assert client.put(limit_url, headers=csrf, json={"model_id": "model-a", "manual_output_limit": None}).status_code == 400
        assert detected.json()["max_output_tokens"] == 32768
        assert capability_saved.json()["reasoning_level_exclusions"] == ["high"]
        updated_basic = client.post("/api/web/v1/models", headers=csrf, json={
            "id": profile["id"], "name": "Primary renamed", "provider": "openai_compatible",
            "base_url": "https://models.example/v1", "model": "model-a", "is_default": True,
        })
        assert updated_basic.status_code == 200
        assert updated_basic.json()["temperature"] == 0.6
        assert updated_basic.json()["model_parameter_config"]["reasoning_levels_by_protocol"]["chat_completions"][0]["id"] == "high"

        assert client.get("/api/web/v1/models").json()[0]["id"] == profile["id"]
        catalog = client.get(f"/api/web/v1/models/{profile['id']}/catalog").json()
        assert catalog["models"] == ["model-a", "model-b"]
        assert [item["max_output_tokens"] for item in catalog["capabilities"]] == [32768, None]

        duplicate = client.post("/api/web/v1/models", headers=csrf, json={
            "name": "Secondary provider", "provider": "anthropic", "base_url": "https://secondary.example/v1",
            "model": "model-b", "api_key": "secondary-secret", "is_default": False,
        })
        assert duplicate.status_code == 200
        duplicate_profile = duplicate.json()
        assert client.put(f"/api/web/v1/models/{duplicate_profile['id']}/catalog", headers=csrf, json={
            "models": [{"model_id": "model-b", "context_window": 32000}],
        }).status_code == 200

        user_id = _active_account(identity, client, login="alice")
        identity.set_service_grant(user_id, api_enabled=True, service_enabled=True,
            allowed_agents=[], allowed_models=[model_scope_key(profile["id"], "model-b")], monthly_quota=0, concurrency_limit=1,
            actor_account_id=admin_id)
        visible_profiles = client.get("/api/web/v1/models")
        assert visible_profiles.status_code == 200
        assert len(visible_profiles.json()) == 1
        assert visible_profiles.json()[0]["model"] == "model-b"
        visible_catalog = client.get(f"/api/web/v1/models/{profile['id']}/catalog")
        assert visible_catalog.json()["models"] == ["model-b"]
        assert client.put(f"/api/web/v1/models/{profile['id']}/capabilities", headers=csrf, json={
            "model_id": "model-b", "max_output_tokens": 1024,
        }).status_code == 403
        assert len(client.get("/api/web/v1/models").json()) == 1
        assert client.get(f"/api/web/v1/models/{duplicate_profile['id']}/catalog").status_code == 404

        key_id = "key_model_catalog"
        raw_key = f"ha.{key_id}.test-secret"
        identity.create_service_access_key(
            user_id, key_id=key_id, secret_hash=digest_token(raw_key),
            display_prefix=f"ha.{key_id}.", name="model catalog client",
            scopes=["catalog:read"], allowed_agents=None, project_ids=None,
            expires_at=None, created_by=admin_id,
        )
        with TestClient(app) as bearer_client:
            key_catalog = bearer_client.get(
                f"/api/web/v1/models/{profile['id']}/catalog",
                headers={"Authorization": f"Bearer {raw_key}"},
            )
            assert key_catalog.status_code == 200
            assert key_catalog.json()["models"] == ["model-b"]

        denied_write = client.post("/api/web/v1/models", headers=_csrf(client), json={"name": "No", "model": "model-x"})
        assert denied_write.status_code == 403
        assert client.get(f"/api/web/v1/models/{profile['id']}/api-key").status_code == 403
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_default_model_controls_new_chats_and_new_schedule_chats_but_attached_task_keeps_chat_model(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_MODE", "web")
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    profile_a = runtime.save_profile({
        "id": "profile-a", "name": "Provider A", "provider": "openai_compatible",
        "base_url": "https://a.example/v1", "model": "model-a", "api_key_env": "KEY_A",
        "temperature": 0.2, "is_default": True,
    })
    runtime.replace_models_for_profile(profile_a.id, ["model-a", "model-a2"])
    profile_b = runtime.save_profile({
        "id": "profile-b", "name": "Provider B", "provider": "openai_compatible",
        "base_url": "https://b.example/v1", "model": "model-b", "api_key_env": "KEY_B",
        "temperature": 0.2,
    })
    runtime.replace_models_for_profile(profile_b.id, ["model-b"])
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False, runtime_store=runtime,
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(identity, client, login="alice")
        identity.set_project_owner(project.id, account_id)
        identity.set_service_grant(
            account_id, api_enabled=False, service_enabled=True, allowed_agents=[],
            allowed_models=[model_scope_key(profile_a.id, "model-a2"), model_scope_key(profile_b.id, "model-b")],
            monthly_quota=0, concurrency_limit=1, actor_account_id=account_id,
        )

        saved_default = client.put(
            "/api/web/v1/auth/me/default-model", headers=_csrf(client),
            json={"model_profile_id": profile_a.id, "model_id": "model-a2"},
        )
        assert saved_default.status_code == 200
        assert client.get("/api/web/v1/auth/me/default-model").json()["default_model"] == {
            "model_profile_id": profile_a.id, "model_id": "model-a2",
        }

        new_chat = client.post(f"/api/web/v1/projects/{project.id}/conversations", headers=_csrf(client), json={"title": "新对话"})
        assert new_chat.status_code == 200, new_chat.text
        assert (new_chat.json()["conversation"]["model_profile_id"], new_chat.json()["conversation"]["model_id"]) == (profile_a.id, "model-a2")
        assert new_chat.json()["conversation"]["title"] == "新对话"

        runtime.save_project_permission_preset(project.id, "full_access")
        draft_permission_chat = client.post(
            f"/api/web/v1/projects/{project.id}/conversations",
            headers=_csrf(client),
            json={"title": "受控访问草稿", "permission_preset": "controlled"},
        )
        assert draft_permission_chat.status_code == 200, draft_permission_chat.text
        draft_permission_id = draft_permission_chat.json()["conversation"]["id"]
        draft_permission = client.get(f"/api/web/v1/conversations/{draft_permission_id}/permission-policy")
        assert draft_permission.status_code == 200
        assert draft_permission.json()["filesystem_read"] == "interrupt"
        assert runtime.project_permission_policy(project.id).filesystem_read.value == "allow"

        chat_with_override = client.post(
            f"/api/web/v1/projects/{project.id}/conversations", headers=_csrf(client),
            json={"model_profile_id": profile_b.id, "model_id": "model-b"},
        )
        assert chat_with_override.status_code == 200, chat_with_override.text
        override_chat_id = chat_with_override.json()["conversation"]["id"]
        attached_task = client.post("/api/web/v1/schedules", headers=_csrf(client), json={
            "project_id": project.id, "conversation_id": override_chat_id, "name": "Attached",
            "cron": "0 9 * * *", "prompt": "Use this chat's current model.", "timezone": "UTC",
        })
        assert attached_task.status_code == 200, attached_task.text
        assert attached_task.json()["conversation_id"] == override_chat_id
        assert runtime.conversation_summary(override_chat_id).model_profile_id == profile_b.id

        profile_default_chat = runtime.create_conversation(project.id, profile_b.id)
        default_model_task = client.post("/api/web/v1/schedules", headers=_csrf(client), json={
            "project_id": project.id, "conversation_id": profile_default_chat.id, "name": "Profile default",
            "cron": "0 11 * * *", "prompt": "Use the chat profile's configured model.", "timezone": "UTC",
        })
        assert default_model_task.status_code == 200, default_model_task.text
        assert default_model_task.json()["conversation_id"] == profile_default_chat.id
        assert runtime.conversation_summary(profile_default_chat.id).model_id is None

        unauthorized_profile = runtime.save_profile({
            "id": "profile-ungranted", "name": "Unapproved provider", "provider": "openai_compatible",
            "base_url": "https://unapproved.example/v1", "model": "model-ungranted",
            "api_key_env": "KEY_UNGRANTED", "temperature": 0.2,
        })
        runtime.replace_models_for_profile(unauthorized_profile.id, ["model-ungranted"])
        ungranted_chat = runtime.create_conversation(project.id, unauthorized_profile.id)
        refused_task = client.post("/api/web/v1/schedules", headers=_csrf(client), json={
            "project_id": project.id, "conversation_id": ungranted_chat.id, "name": "Unapproved profile",
            "cron": "0 12 * * *", "prompt": "This must remain denied.", "timezone": "UTC",
        })
        assert refused_task.status_code == 403
        assert "Conversation model is outside the authorized scope" in refused_task.text

        standalone_task = client.post("/api/web/v1/schedules", headers=_csrf(client), json={
            "project_id": project.id, "name": "Standalone", "cron": "0 10 * * *",
            "prompt": "Use the account default model.", "timezone": "UTC",
        })
        assert standalone_task.status_code == 200, standalone_task.text
        standalone_chat = runtime.conversation_summary(standalone_task.json()["conversation_id"])
        assert (standalone_chat.model_profile_id, standalone_chat.model_id) == (profile_a.id, "model-a2")

        identity.set_service_grant(
            account_id, api_enabled=False, service_enabled=True, allowed_agents=[],
            allowed_models=[model_scope_key(profile_b.id, "model-b")],
            monthly_quota=0, concurrency_limit=1, actor_account_id=account_id,
        )
        effective_default = client.get("/api/web/v1/auth/me/default-model")
        assert effective_default.status_code == 200
        assert effective_default.json()["default_model"] == {
            "model_profile_id": profile_b.id, "model_id": "model-b",
        }
        # A temporary authorization change should affect the effective default without
        # destroying the user's saved preference.
        assert identity.default_model(account_id) == (profile_a.id, "model-a2")
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_web_context_settings_use_admin_scoped_catalog_routes(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(identity, public_origin=ORIGIN, secure_cookies=False, runtime_store=runtime))
    client = TestClient(app)
    try:
        _active_account(identity, client, login="admin", role="admin")
        loaded = client.get("/api/web/v1/context-settings")
        assert loaded.status_code == 200
        assert loaded.json()["auto_compact_threshold"] == 0.85
        assert loaded.json()["office_document_max_size_mib"] == 100

        saved = client.put(
            "/api/web/v1/context-settings", headers=_csrf(client),
            json={"auto_compact_threshold": 0.8, "office_document_max_size_mib": 72},
        )
        assert saved.status_code == 200
        assert saved.json()["auto_compact_threshold"] == 0.8
        assert saved.json()["office_document_max_size_mib"] == 72
        assert runtime.context_settings().auto_compact_threshold == 0.8
        assert runtime.context_settings().office_document_max_size_mib == 72

        _active_account(identity, client, login="ordinary")
        assert client.get("/api/web/v1/context-settings").status_code == 403
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_web_admin_settings_use_web_catalog_routes_for_runtime_configuration(tmp_path, monkeypatch):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    env_store = LocalEnvStore(tmp_path / ".env")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, env_store=env_store,
    ))
    client = TestClient(app)
    try:
        admin_id = _active_account(identity, client, login="admin", role="admin")
        for path in (
            "/api/web/v1/admin/settings/application",
            "/api/web/v1/admin/settings/web",
            "/api/web/v1/admin/settings/audio-profiles",
            "/api/web/v1/admin/settings/realtime-speech",
            "/api/web/v1/admin/settings/video-profiles",
            "/api/web/v1/admin/settings/ocr-profiles",
        ):
            assert client.get(path).status_code == 200

        saved_application = client.put(
            "/api/web/v1/admin/settings/application",
            headers=_csrf(client), json={"default_web_url": "https://example.test"},
        )
        assert saved_application.status_code == 200
        assert saved_application.json()["default_web_url"] == "https://example.test"

        saved_voice_reminder = client.put(
            "/api/web/v1/admin/settings/application",
            headers=_csrf(client), json={
                "enable_run_completion_voice_reminder": False,
                "run_completion_voice_reminder_text_zh": "任务{status}",
                "run_completion_voice_reminder_text_en": "Job {status}",
            },
        )
        assert saved_voice_reminder.status_code == 200
        assert saved_voice_reminder.json()["enable_run_completion_voice_reminder"] is False
        persisted_voice_reminder = client.get("/api/web/v1/admin/settings/application").json()
        assert persisted_voice_reminder["enable_run_completion_voice_reminder"] is False
        assert persisted_voice_reminder["run_completion_voice_reminder_text_zh"] == "任务{status}"
        assert persisted_voice_reminder["run_completion_voice_reminder_text_en"] == "Job {status}"

        saved_web = client.put(
            "/api/web/v1/admin/settings/web",
            headers=_csrf(client), json={"provider": "duckduckgo", "max_search_calls_per_run": 9},
        )
        assert saved_web.status_code == 200
        assert saved_web.json()["max_search_calls_per_run"] == 9

        gemini_template = next(template for template in runtime.reasoning_templates() if template["id"] == "builtin-gemini")
        gemini_template["shared_parameters"] = {"include_thoughts": False}
        shared_templates = [gemini_template, {
            "id": "template-1",
            "name": "OpenAI Chat",
            "provider": "openai_compatible",
            "request_protocol": "chat_completions",
            "levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
        }]
        saved_templates = client.put(
            "/api/web/v1/admin/settings/reasoning-templates",
            headers=_csrf(client), json={"templates": shared_templates},
        )
        assert saved_templates.status_code == 200
        persisted_templates = saved_templates.json()["templates"]
        assert len(persisted_templates) == 13
        assert next(template for template in persisted_templates if template["id"] == "template-1") == shared_templates[1]
        saved_gemini = next(template for template in persisted_templates if template["id"] == "builtin-gemini")
        assert saved_gemini["shared_parameters"] == {"include_thoughts": False}
        assert saved_gemini["builtin_modified"] is True
        assert client.get("/api/web/v1/reasoning-templates").json() == {"templates": persisted_templates}
        restored_gemini = client.post(
            "/api/web/v1/admin/settings/reasoning-templates/builtin-gemini/restore",
            headers=_csrf(client),
        )
        assert restored_gemini.status_code == 200
        assert restored_gemini.json()["template"]["shared_parameters"] == {"include_thoughts": True}
        assert restored_gemini.json()["template"]["builtin_modified"] is False
        persisted_templates = client.get("/api/web/v1/reasoning-templates").json()["templates"]

        model_templates = client.get("/api/web/v1/model-configuration-templates")
        assert model_templates.status_code == 200
        persisted_model_templates = model_templates.json()["templates"]
        assert len(persisted_model_templates) == 9
        glm_chat = next(template for template in persisted_model_templates if template["id"] == "glm-chat-completions")
        glm_responses = next(template for template in persisted_model_templates if template["id"] == "glm-responses")
        assert glm_chat["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
        assert glm_chat["request_protocol"] == "chat_completions"
        assert glm_chat["request_protocol_locked"] is True
        assert glm_responses["base_url"] == "https://open.bigmodel.cn/api/v1"
        assert glm_responses["request_protocol"] == "responses"
        assert glm_responses["request_protocol_locked"] is True
        qwen_plan = next(template for template in persisted_model_templates if template["id"] == "qwen-token-plan")
        qwen_metered = next(template for template in persisted_model_templates if template["id"] == "qwen-pay-as-you-go")
        assert qwen_plan["models"] == qwen_metered["models"]
        gemini_model_template = next(template for template in persisted_model_templates if template["id"] == "gemini-official")
        gemini_model_template["base_url"] = "https://gateway.example.test/gemini"
        saved_model_templates = client.put(
            "/api/web/v1/admin/settings/model-configuration-templates",
            headers=_csrf(client), json={"templates": persisted_model_templates},
        )
        assert saved_model_templates.status_code == 200
        saved_gemini_model_template = next(template for template in saved_model_templates.json()["templates"] if template["id"] == "gemini-official")
        assert saved_gemini_model_template["base_url"] == "https://gateway.example.test/gemini"
        assert saved_gemini_model_template["builtin_modified"] is True
        assert client.get("/api/web/v1/model-configuration-templates").json() == saved_model_templates.json()

        monkeypatch.setenv("DEEPSEEK_API_KEY", "process-deepseek-secret")
        web_settings = client.get("/api/web/v1/admin/settings/web")
        assert web_settings.status_code == 200
        assert web_settings.json()["deepseek_api_key_configured"] is True
        assert web_settings.json()["deepseek_api_key_length"] == len("process-deepseek-secret")
        selected_deepseek = client.put(
            "/api/web/v1/admin/settings/web",
            headers=_csrf(client),
            json={"provider": "deepseek", "max_search_calls_per_run": 9},
        )
        assert selected_deepseek.status_code == 200
        assert selected_deepseek.json()["provider"] == "deepseek"

        audio = client.post(
            "/api/web/v1/admin/settings/audio-profiles",
            headers=_csrf(client),
            json={"name": "ASR", "base_url": "https://maas.qianwenaiapi.com/v1", "model": "qwen-audio-3.1-asr-flash-filetrans", "api_key_env": "ASR_KEY", "api_key": "secret", "protocol": "qianwen_filetrans"},
        )
        assert audio.status_code == 200
        assert audio.json()["api_key_configured"] is True
        audio_id = audio.json()["id"]
        assert client.delete(f"/api/web/v1/admin/settings/audio-profiles/{audio_id}", headers=_csrf(client)).status_code == 200
        realtime = client.put(
            "/api/web/v1/admin/settings/realtime-speech",
            headers=_csrf(client), json={
                "provider": "qianwen_cloud", "api_key": "qwen-realtime-secret",
                "model": "qwen3-asr-flash-realtime", "region": "cn-beijing",
                "vad_silence_duration_ms": 1200, "audio_chunk_size_samples": 2048, "is_active": True,
            },
        )
        assert realtime.status_code == 200, realtime.text
        assert realtime.json()["is_active"] is True
        assert realtime.json()["api_key_configured"] is True
        assert realtime.json()["endpoint"] == "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime"
        assert realtime.json()["vad_silence_duration_ms"] == 1200
        assert realtime.json()["audio_chunk_size_samples"] == 2048
        assert "qwen-realtime-secret" not in realtime.text
        realtime_key = client.get("/api/web/v1/admin/settings/realtime-speech/api-key")
        assert realtime_key.status_code == 200
        assert realtime_key.json() == {"api_key": "qwen-realtime-secret"}
        project_path = tmp_path / "realtime-project"
        project_path.mkdir()
        owned_project = runtime.open_project(str(project_path))
        identity.set_project_owner(owned_project.id, admin_id)
        conversation = runtime.create_conversation(owned_project.id)
        app_origin = "https://mobile.hyperagent.example"
        api_host = "api.hyperagent.example"
        app.state.web_csrf_origins = {ORIGIN, app_origin}
        session_route = f"/api/web/v1/conversations/{conversation.id}/realtime-speech-session"
        realtime_session = client.post(
            session_route,
            headers={**_csrf(client), "origin": app_origin, "host": api_host},
        )
        assert realtime_session.status_code == 200, realtime_session.text
        websocket_url = realtime_session.json()["websocket_url"]
        assert realtime_session.json()["vad_silence_duration_ms"] == 1200
        assert realtime_session.json()["audio_chunk_size_samples"] == 2048
        assert websocket_url == f"wss://{api_host}/api/web/v1/conversations/{conversation.id}/realtime-speech"
        draft_route = f"/api/web/v1/projects/{owned_project.id}/realtime-speech-draft-sessions/draft-1"
        draft_session = client.post(
            draft_route,
            headers={**_csrf(client), "origin": app_origin, "host": api_host},
        )
        assert draft_session.status_code == 200, draft_session.text
        assert draft_session.json()["audio_chunk_size_samples"] == 2048
        assert draft_session.json()["websocket_url"] == (
            f"wss://{api_host}/api/web/v1/projects/{owned_project.id}/realtime-speech-drafts/draft-1/realtime-speech"
        )
        assert len(runtime.conversations(owned_project.id)) == 1
        denied_draft_session = client.post(
            f"/api/web/v1/projects/missing/realtime-speech-draft-sessions/draft-1",
            headers=_csrf(client),
        )
        assert denied_draft_session.status_code == 404
        identity.adjust_account_balance(admin_id, 100, actor_account_id=admin_id, note="test realtime speech credit")
        web_dev_origin = "http://127.0.0.1:7274"
        app.state.web_csrf_origins.add(web_dev_origin)
        dev_session = client.post(
            session_route,
            headers={**_csrf(client), "origin": web_dev_origin, "host": "127.0.0.1:8868"},
        )
        assert dev_session.status_code == 200, dev_session.text
        assert dev_session.json()["vad_silence_duration_ms"] == 1200
        assert dev_session.json()["websocket_url"] == (
            f"ws://127.0.0.1:8868/api/web/v1/conversations/{conversation.id}/realtime-speech"
        )
        native_origin = "capacitor://localhost"
        app.state.web_csrf_origins.add(native_origin)
        native_csrf = client.get(
            "/api/web/v1/auth/csrf", headers={"x-hyperagent-native-origin": native_origin},
        ).json()["csrf_token"]
        native_session = client.post(
            session_route,
            headers={"x-hyperagent-native-origin": native_origin, "x-hyperagent-csrf": native_csrf, "host": api_host},
        )
        assert native_session.status_code == 200, native_session.text
        native_ws_url = native_session.json()["websocket_url"]
        assert native_ws_url.startswith(f"wss://{api_host}/api/web/v1/conversations/{conversation.id}/realtime-speech?ticket=")
        native_ticket = native_ws_url.split("?ticket=", 1)[1]
        native_draft_session = client.post(
            f"/api/web/v1/projects/{owned_project.id}/realtime-speech-draft-sessions/draft-2",
            headers={"x-hyperagent-native-origin": native_origin, "x-hyperagent-csrf": native_csrf, "host": api_host},
        )
        assert native_draft_session.status_code == 200, native_draft_session.text
        native_draft_ws_url = native_draft_session.json()["websocket_url"]
        assert native_draft_ws_url.startswith(
            f"wss://{api_host}/api/web/v1/projects/{owned_project.id}/realtime-speech-drafts/draft-2/realtime-speech?ticket="
        )
        native_draft_ticket = native_draft_ws_url.split("?ticket=", 1)[1]

        async def proxy_test_websocket(websocket, *, on_audio_bytes, **_kwargs):
            await websocket.accept()
            await on_audio_bytes(32_000)
            await websocket.send_text("proxy connected")

        from app import speech_providers
        monkeypatch.setattr(speech_providers, "proxy_qwencloud_realtime", proxy_test_websocket)
        with client.websocket_connect(
            f"/api/web/v1/conversations/{conversation.id}/realtime-speech",
            headers={"origin": app_origin},
        ) as websocket:
            assert websocket.receive_text() == "proxy connected"

        with client.websocket_connect(
            f"/api/web/v1/conversations/{conversation.id}/realtime-speech?ticket={native_ticket}",
            headers={"origin": native_origin},
        ) as websocket:
            assert websocket.receive_text() == "proxy connected"

        with client.websocket_connect(
            f"/api/web/v1/projects/{owned_project.id}/realtime-speech-drafts/draft-2/realtime-speech?ticket={native_draft_ticket}",
            headers={"origin": native_origin},
        ) as websocket:
            assert websocket.receive_text() == "proxy connected"
        assert len(runtime.conversations(owned_project.id)) == 1

        audio_usage = [
            item for item in identity.billing_account(admin_id)["transactions"]
            if item["service_category"] == "audio"
        ]
        assert len(audio_usage) == 3
        assert all(item["meter_quantity"] == 1000 for item in audio_usage)
        assert all(item["meter_unit"] == "millisecond" for item in audio_usage)
        assert all(item["provider"] == "qianwen_cloud" for item in audio_usage)
        assert all(item["model"] == "qwen3-asr-flash-realtime" for item in audio_usage)

        speech_status = client.get(f"/api/web/v1/conversations/{conversation.id}/realtime-speech-status")
        assert speech_status.status_code == 200
        assert speech_status.json() == {"enabled": True}

        video = client.post(
            "/api/web/v1/admin/settings/video-profiles",
            headers=_csrf(client),
            json={"name": "Video", "base_url": "https://example.test/v1", "model": "vision-1", "api_key_env": "VIDEO_KEY", "api_key": "secret"},
        )
        assert video.status_code == 200
        assert video.json()["api_key_configured"] is True

        ocr = client.post(
            "/api/web/v1/admin/settings/ocr-profiles",
            headers=_csrf(client),
            json={"name": "Qwen OCR", "base_url": "https://example.test/v1", "model": "qwen3.5-ocr", "api_key_env": "OCR_KEY", "api_key": "secret"},
        )
        assert ocr.status_code == 200
        assert ocr.json()["api_key_configured"] is True
        ocr_id = ocr.json()["id"]
        assert client.post(f"/api/web/v1/admin/settings/ocr-profiles/{ocr_id}/activate", headers=_csrf(client)).status_code == 200
        assert client.get(f"/api/web/v1/admin/settings/ocr-profiles/{ocr_id}/api-key").json()["api_key"] == "secret"
        assert client.delete(f"/api/web/v1/admin/settings/ocr-profiles/{ocr_id}", headers=_csrf(client)).status_code == 200

        _active_account(identity, client, login="ordinary")
        assert client.get("/api/web/v1/reasoning-templates").json() == {"templates": persisted_templates}
        assert client.put(
            "/api/web/v1/admin/settings/reasoning-templates",
            headers=_csrf(client), json={"templates": []},
        ).status_code == 403
        assert client.get("/api/web/v1/admin/settings/application").status_code == 403
        assert client.get("/api/web/v1/admin/settings/audio-profiles").status_code == 403
        assert client.get("/api/web/v1/admin/settings/realtime-speech").status_code == 403
        assert client.get("/api/web/v1/admin/settings/realtime-speech/api-key").status_code == 403
        assert client.get("/api/web/v1/admin/settings/ocr-profiles").status_code == 403
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_web_project_and_conversation_catalog_is_scoped_to_owner(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(store, public_origin=ORIGIN, secure_cookies=False, runtime_store=catalog, runtime_service=_RunService()))
    client = TestClient(app)
    try:
        alice_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", alice_id)
        project_list = client.get("/api/web/v1/projects").json()["items"]
        assert [item["id"] for item in project_list] == ["project-a"]
        assert "canonical_path" not in project_list[0]
        policy = client.get("/api/web/v1/projects/project-a/permission-policy")
        assert policy.status_code == 200
        assert policy.json()["filesystem_write"] == "interrupt"
        changed_policy = client.put("/api/web/v1/projects/project-a/permission-policy", headers=_csrf(client), json={"preset": "full_access"})
        assert changed_policy.status_code == 200
        assert changed_policy.json()["filesystem_write"] == "allow"
        assert client.get("/api/web/v1/conversations/chat-a/permission-policy").json()["filesystem_write"] == "interrupt"
        changed_conversation_policy = client.put("/api/web/v1/conversations/chat-a/permission-policy", headers=_csrf(client), json={"preset": "full_access"})
        assert changed_conversation_policy.status_code == 200
        assert changed_conversation_policy.json()["filesystem_write"] == "allow"
        assert client.get("/api/web/v1/projects/project-a/permission-policy").json()["filesystem_write"] == "allow"
        assert client.get("/api/web/v1/projects/project-a/conversations").json()["items"][0]["id"] == "chat-a"
        detail = client.get("/api/web/v1/conversations/chat-a").json()
        assert detail["conversation"]["model_profile_id"] == "profile-a"
        assert detail["conversation"]["model_id"] == "model-a"
        assert "source" not in detail["messages"][0]
        assert "capability_snapshot" not in detail["runs"][0]
        assert detail["runs"][0]["side_effect_event_count"] == 3
        assert detail["runs"][0]["latest_usage"] == {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
        assert detail["runs"][0]["capability_summary"]["model_id"] == "model-a"
        assert "capability_snapshot" not in detail["runs"][0]
        safe_payload = detail["approvals"][0]["action_payload"]
        assert safe_payload["tool_summaries"][0]["name"] == "read_file"
        assert "C:/private.txt" in str(safe_payload)
        assert "never expose" not in str(safe_payload)
        assert "locator" not in detail["artifacts"][0]
        usage = client.post("/api/web/v1/conversations/chat-a/context-usage", json={"draft": "hello"})
        assert usage.status_code == 200
        assert usage.json() == {"conversation_id": "chat-a", "draft": "hello"}
        created = client.post("/api/web/v1/projects/project-a/conversations", headers=_csrf(client), json={})
        assert created.status_code == 403
        assert client.get("/api/web/v1/runs/run-a/event-log").json()["events"][0]["kind"] == "completed"
        stream = client.get("/api/web/v1/runs/run-a/events")
        assert stream.status_code == 200
        assert "event: completed" in stream.text
        cancelled = client.post("/api/web/v1/runs/run-a/cancel", headers=_csrf(client))
        assert cancelled.status_code == 200
        assert cancelled.json()["run"]["status"] == "cancelled"
        assert "model_snapshot" not in cancelled.json()["run"]
        renamed = client.patch("/api/web/v1/projects/project-a", headers=_csrf(client), json={"name": "Renamed"})
        assert renamed.status_code == 200
        assert renamed.json()["display_name"] == "Renamed"
        assert client.post("/api/web/v1/projects/project-a/archive", headers=_csrf(client)).json()["archived"] is True
        assert client.post("/api/web/v1/projects/project-a/restore", headers=_csrf(client)).json()["archived"] is False

        bob_id = _active_account(store, client, login="bob")
        assert bob_id != alice_id
        assert client.get("/api/web/v1/projects").json()["items"] == []
        assert client.get("/api/web/v1/projects/project-a/permission-policy").status_code == 404
        assert client.put("/api/web/v1/projects/project-a/permission-policy", headers=_csrf(client), json={"preset": "controlled"}).status_code == 404
        assert client.get("/api/web/v1/projects/project-a").status_code == 404
        assert client.get("/api/web/v1/projects/project-a/conversations").status_code == 404
        assert client.get("/api/web/v1/conversations/chat-a").status_code == 404
        assert client.get("/api/web/v1/conversations/chat-a/permission-policy").status_code == 404
        assert client.put("/api/web/v1/conversations/chat-a/permission-policy", headers=_csrf(client), json={"preset": "controlled"}).status_code == 404
        assert client.post("/api/web/v1/conversations/chat-a/context-usage", json={"draft": "private"}).status_code == 404
        assert client.post("/api/web/v1/projects/project-a/conversations", headers=_csrf(client), json={}).status_code == 404
        assert client.patch("/api/web/v1/projects/project-a", headers=_csrf(client), json={"name": "intrusion"}).status_code == 404
        assert client.post("/api/web/v1/projects/project-a/archive", headers=_csrf(client)).status_code == 404
        assert client.get("/api/web/v1/runs/run-a/event-log").status_code == 404
        assert client.get("/api/web/v1/runs/run-a/events").status_code == 404
        assert client.post("/api/web/v1/runs/run-a/cancel", headers=_csrf(client)).status_code == 404
    finally:
        client.close()
        store.close()


def test_web_approval_decision_and_compaction_use_owner_scoped_routes(tmp_path):
    from app.models import Run, RunStatus

    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    decisions = []
    compacted = []

    class _Service(_RunService):
        def context_usage(self, conversation_id, draft):
            return SimpleNamespace(
                estimated_prompt_tokens=100,
                model_dump=lambda mode="json": {"conversation_id": conversation_id, "draft": draft},
            )

        async def decide_approval(self, approval_id, decision, *, full_access_for_run=False):
            decisions.append((approval_id, decision.value, full_access_for_run))
            approval = catalog.approval(approval_id)
            decided = SimpleNamespace(**(vars(approval) | {"status": "approved", "decision": decision.value}))
            run = Run(id="run-a", conversation_id="chat-a", trigger_message_id="message-a", sequence=1,
                      status=RunStatus.QUEUED, capability_snapshot={"model_capability": {"model_id": "model-a"}})
            return decided, run

        async def compact(self, conversation_id):
            compacted.append(conversation_id)
            return SimpleNamespace(compacted=True, summarized_message_count=3)

    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store, public_origin=ORIGIN, secure_cookies=False, runtime_store=catalog, runtime_service=_Service(),
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", alice_id)
        store.set_service_grant(
            alice_id, api_enabled=False, service_enabled=True, allowed_agents=[], allowed_models=[model_scope_key("profile-a", "model-a")],
            monthly_quota=0, concurrency_limit=1, actor_account_id=alice_id,
        )
        store.set_token_price_fen_per_million(100, actor_account_id=alice_id)
        store.adjust_account_balance(alice_id, 100, actor_account_id=alice_id, note="test credit")
        headers = _csrf(client)
        approved = client.post(
            "/api/web/v1/approvals/approval-a/decision",
            headers=headers,
            json={"decision": "approve", "full_access_for_run": True},
        )
        assert approved.status_code == 200
        assert approved.json()["approval"]["status"] == "approved"
        assert approved.json()["run"]["status"] == "queued"
        assert "never expose" not in approved.text
        assert decisions == [("approval-a", "approve", True)]

        compacted_response = client.post("/api/web/v1/conversations/chat-a/compact", headers=headers)
        assert compacted_response.status_code == 200
        assert compacted_response.json() == {"compacted": True, "summarized_message_count": 3}
        assert compacted == ["chat-a"]
        billing = store.billing_account(alice_id)
        assert billing["balance_units"] == 100_000_000 - 100 * 100 - 512 * 100
        assert billing["transactions"][0]["tokens"] == 612
        assert billing["transactions"][0]["input_tokens"] == 100
        assert billing["transactions"][0]["output_tokens"] == 512
        assert billing["transactions"][0]["input_amount_units"] == 10_000
        assert billing["transactions"][0]["output_amount_units"] == 51_200
        assert billing["transactions"][0]["note"] == "上下文压缩估算用量"

        _active_account(store, client, login="bob")
        foreign_approval = client.post("/api/web/v1/approvals/approval-a/decision", headers=_csrf(client), json={"decision": "reject"})
        foreign_compaction = client.post("/api/web/v1/conversations/chat-a/compact", headers=_csrf(client))
        assert foreign_approval.status_code == 404
        assert foreign_compaction.status_code == 404
        assert decisions == [("approval-a", "approve", True)]
        assert compacted == ["chat-a"]
    finally:
        client.close()
        store.close()


def test_web_access_keys_are_one_time_scoped_hashed_and_owner_managed(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store, public_origin=ORIGIN, secure_cookies=False, runtime_store=catalog, runtime_service=_RunService(),
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", alice_id)
        store.set_service_grant(
            alice_id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=["model-a"], monthly_quota=1000, concurrency_limit=1,
            actor_account_id=alice_id,
        )
        payload = {
            "name": " CI client ", "password": "a-long-test-password", "scopes": ["catalog:read", "sessions:read", "runs:create"],
            "allowed_agents": ["writer"], "project_ids": ["project-a"], "expires_in_days": 30,
        }
        created = client.post("/api/web/v1/me/access-keys", headers=_csrf(client), json=payload)
        assert created.status_code == 200
        result = created.json()
        plaintext = result["access_key"]
        item = result["item"]
        assert plaintext.startswith(f"ha.{item['id']}.")
        assert item["name"] == "CI client"
        assert item["status"] == "active"
        assert item["scopes"] == ["catalog:read", "runs:create", "sessions:read"]
        assert item["allowed_agents"] == ["writer"]
        assert item["project_ids"] == ["project-a"]
        assert "access_key" not in item and plaintext not in str(item)
        blocked_archive = client.post("/api/web/v1/projects/project-a/archive", headers=_csrf(client))
        blocked_remove = client.post("/api/web/v1/projects/project-a/remove", headers=_csrf(client))
        assert blocked_archive.status_code == 409
        assert blocked_remove.status_code == 409
        blocked_delete = client.delete("/api/web/v1/projects/project-a", headers=_csrf(client))
        assert blocked_delete.status_code == 409
        assert "CI client" in blocked_delete.json()["detail"]
        assert "Revoke the project permission" in blocked_delete.json()["detail"]
        row = store._conn.execute("SELECT secret_hash,display_prefix FROM service_access_keys WHERE id=?", (item["id"],)).fetchone()
        assert row["secret_hash"] == digest_token(plaintext)
        assert row["secret_hash"] != plaintext
        assert row["display_prefix"] == f"ha.{item['id']}."
        assert plaintext.removeprefix(row["display_prefix"]) not in str(item)

        listed = client.get("/api/web/v1/me/access-keys")
        assert listed.headers["cache-control"] == "no-store"
        assert listed.json()["items"] == [item]
        assert plaintext not in listed.text

        bearer_client = TestClient(app)
        try:
            bearer = {"Authorization": f"Bearer {plaintext}"}
            projects = bearer_client.get("/api/web/v1/projects", headers=bearer)
            assert projects.status_code == 200
            assert [item["id"] for item in projects.json()["items"]] == ["project-a"]
            assert bearer_client.get("/api/web/v1/conversations/chat-a", headers=bearer).status_code == 200
            assert bearer_client.get("/api/web/v1/projects/project-b", headers=bearer).status_code == 404
            assert bearer_client.post("/api/web/v1/projects/project-a/conversations", headers=bearer).status_code == 403
            assert bearer_client.get("/api/web/v1/auth/me", headers=bearer).status_code == 403
            assert bearer_client.get("/api/web/v1/me/access-keys", headers=bearer).status_code == 403
            assert bearer_client.get("/api/web/v1/projects", headers={"Authorization": "Bearer ha.invalid.value"}).status_code == 401
            assert client.get("/api/web/v1/projects", headers=bearer).status_code == 400
        finally:
            bearer_client.close()

        bad_password = client.post("/api/web/v1/me/access-keys", headers=_csrf(client), json={**payload, "password": "wrong-password"})
        assert bad_password.status_code == 403
        invalid_scope = client.post("/api/web/v1/me/access-keys", headers=_csrf(client), json={**payload, "scopes": ["admin:all"]})
        assert invalid_scope.status_code == 422
        foreign_project = client.post("/api/web/v1/me/access-keys", headers=_csrf(client), json={**payload, "project_ids": ["project-b"]})
        assert foreign_project.status_code == 404

        bad_update_password = client.put(
            f"/api/web/v1/me/access-keys/{item['id']}", headers=_csrf(client),
            json={"password": "wrong-password", "scopes": ["sessions:read"]},
        )
        assert bad_update_password.status_code == 403
        invalid_update_scope = client.put(
            f"/api/web/v1/me/access-keys/{item['id']}", headers=_csrf(client),
            json={"password": "a-long-test-password", "scopes": ["admin:all"]},
        )
        assert invalid_update_scope.status_code == 422
        excessive_update_agent = client.put(
            f"/api/web/v1/me/access-keys/{item['id']}", headers=_csrf(client),
            json={"password": "a-long-test-password", "scopes": ["sessions:read"], "allowed_agents": ["admin-agent"]},
        )
        assert excessive_update_agent.status_code == 409
        updated = client.put(
            f"/api/web/v1/me/access-keys/{item['id']}", headers=_csrf(client),
            json={"password": "a-long-test-password", "scopes": ["sessions:read"], "allowed_agents": ["writer"], "project_ids": ["project-a"]},
        )
        assert updated.status_code == 200
        assert updated.json()["item"]["scopes"] == ["sessions:read"]
        assert store.authenticate_service_access_key(plaintext)["scopes"] == ["sessions:read"]
        updated_bearer_client = TestClient(app)
        try:
            assert updated_bearer_client.get("/api/web/v1/projects", headers={"Authorization": f"Bearer {plaintext}"}).status_code == 403
            assert updated_bearer_client.get("/api/web/v1/conversations/chat-a", headers={"Authorization": f"Bearer {plaintext}"}).status_code == 200
        finally:
            updated_bearer_client.close()
        assert "access_key.permissions_updated" in [
            row["action"] for row in store._conn.execute(
                "SELECT action FROM web_audit_events WHERE account_id=?", (alice_id,),
            ).fetchall()
        ]

        permanent_payload = {key: value for key, value in payload.items() if key != "expires_in_days"}
        permanent = client.post("/api/web/v1/me/access-keys", headers=_csrf(client), json=permanent_payload)
        assert permanent.status_code == 200
        assert permanent.json()["item"]["expires_at"] is None
        assert store.authenticate_service_access_key(permanent.json()["access_key"])["expires_at"] is None

        second_key = "ha.key_second.second-secret"
        store.create_service_access_key(
            alice_id, key_id="key_second", secret_hash=digest_token(second_key),
            display_prefix="ha.key_second.", name="session client", scopes=["sessions:read"],
            allowed_agents=["writer"], project_ids=["project-a"], expires_at=None, created_by=alice_id,
        )
        second_client = TestClient(app)
        try:
            second_bearer = {"Authorization": f"Bearer {second_key}"}
            assert second_client.get("/api/web/v1/projects", headers=second_bearer).status_code == 403
            assert second_client.get("/api/web/v1/conversations/chat-a", headers=second_bearer).status_code == 200
            first_identity = store.authenticate_service_access_key(plaintext)
            second_identity = store.authenticate_service_access_key(second_key)
            assert first_identity["account_id"] == second_identity["account_id"] == alice_id
            assert first_identity["allowed_agents"] == second_identity["allowed_agents"] == ["writer"]
        finally:
            second_client.close()

        revoked = client.post(f"/api/web/v1/me/access-keys/{item['id']}/revoke", headers=_csrf(client))
        assert revoked.status_code == 200
        assert revoked.json()["item"]["status"] == "revoked"
        assert client.post(f"/api/web/v1/me/access-keys/{item['id']}/revoke", headers=_csrf(client)).json()["item"]["status"] == "revoked"
        assert store.authenticate_service_access_key(plaintext) is None
        assert store.authenticate_service_access_key(second_key)["account_id"] == alice_id
        _active_account(store, client, login="bob")
        assert client.post(f"/api/web/v1/me/access-keys/{item['id']}/revoke", headers=_csrf(client)).status_code == 404
    finally:
        client.close()
        store.close()


def test_web_access_keys_require_current_api_and_service_grants(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(store, public_origin=ORIGIN, secure_cookies=False))
    client = TestClient(app)
    try:
        account_id = _active_account(store, client, login="alice")
        store.set_service_grant(
            account_id, api_enabled=False, service_enabled=True, allowed_agents=[], allowed_models=["model-a"],
            monthly_quota=1000, concurrency_limit=1, actor_account_id=account_id,
        )
        response = client.post("/api/web/v1/me/access-keys", headers=_csrf(client), json={
            "name": "automation", "password": "a-long-test-password", "scopes": ["catalog:read"],
        })
        assert response.status_code == 403
        assert store.list_service_access_keys(account_id) == []
    finally:
        client.close()
        store.close()


def test_scoped_project_query_reads_only_owned_projects_and_keeps_runtime_order(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first = runtime.open_project(str(first_root))
    second = runtime.open_project(str(second_root))
    alice, alice_token = identity.create_pending_account(
        login="alice", email="alice@example.com", display_name="Alice", password="a-long-test-password"
    )
    identity.verify_email(alice_token)
    identity.set_project_owner(first.id, alice.id)

    try:
        assert [project.id for project in WebAuthorizationService(identity, runtime).projects(alice.id, "active")] == [first.id]
        assert [project.id for project in runtime.projects_for_ids({first.id, second.id}, "active")] == [first.id, second.id]
    finally:
        identity.close()
        runtime.close()


def test_web_runtime_event_stream_is_authenticated_and_owner_scoped(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-events.sqlite3")
    runtime = _ProjectCatalog()
    runtime_service = _RuntimeEventService([
        {"kind": "run.finished", "conversation_id": "other-chat", "run_id": "private-run", "status": "succeeded", "secret": "never expose"},
        {"kind": "run.finished", "conversation_id": "chat-a", "run_id": "run-a", "status": "succeeded", "secret": "never expose"},
        None,
    ])
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        runtime_store=runtime,
        runtime_service=runtime_service,
    ))
    client = TestClient(app)
    try:
        assert client.get("/api/web/v1/events").status_code == 401
        alice_id = _active_account(identity, client, login="alice")
        identity.set_project_owner("project-a", alice_id)

        runtime_service.events_to_publish[-1:-1] = [
            {"kind": "workspace.catalog.changed", "account_id": "someone-else", "project_id": "deleted-private-project"},
            {"kind": "workspace.catalog.changed", "account_id": alice_id, "project_id": "deleted-project", "conversation_id": "deleted-chat", "secret": "never expose"},
            {"kind": "billing.updated", "account_id": "someone-else", "secret": "never expose"},
            {"kind": "billing.updated", "account_id": alice_id, "secret": "never expose"},
        ]

        response = client.get("/api/web/v1/events")
        assert response.status_code == 200
        frames = [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line.startswith("data: ")]

        assert frames == [{
            "kind": "run.finished",
            "conversation_id": "chat-a",
            "run_id": "run-a",
            "status": "succeeded",
        }, {"kind": "workspace.catalog.changed", "project_id": "deleted-project", "conversation_id": "deleted-chat"}, {
            "kind": "billing.updated",
        }]
        assert runtime_service.subscriber is None
    finally:
        client.close()
        identity.close()


def test_web_project_creation_assigns_owner_and_hides_it_from_other_accounts(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "web-projects"
    config = WebModeConfig(data_dir=tmp_path / "web-data", project_root=project_root)
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        runtime_store=runtime,
        web_config=config,
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(identity, client, login="alice")
        created = client.post("/api/web/v1/projects", headers=_csrf(client), json={"name": "Alice workspace"})
        assert created.status_code == 200, created.text
        project_id = created.json()["project"]["id"]
        assert identity.owned_project_ids(alice_id) == [project_id]
        assert runtime.project(project_id).canonical_path.startswith(str(project_root.resolve()))

        bob_id = _active_account(identity, client, login="bob")
        assert bob_id != alice_id
        assert client.get(f"/api/web/v1/projects/{project_id}").status_code == 404
        assert client.get("/api/web/v1/projects").json()["items"] == []
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_web_project_and_conversation_lifecycle_is_owner_scoped(tmp_path):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "web-projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    second_root = tmp_path / "web-projects" / "alice-second"
    second_root.mkdir(parents=True)
    second_project = runtime.open_project(str(second_root))
    first = runtime.create_conversation(project.id)
    second = runtime.create_conversation(project.id)

    published = []

    class _LifecycleService:
        def publish_workspace_event(self, kind, **payload):
            published.append({"kind": kind, **payload})

        async def rename_conversation(self, conversation_id, title):
            return runtime.rename_conversation(conversation_id, title)

        async def archive_conversation(self, conversation_id):
            return runtime.archive_conversation(conversation_id)

        async def restore_conversation(self, conversation_id):
            return runtime.restore_conversation(conversation_id)

        async def delete_conversation(self, conversation_id):
            runtime.delete_conversation(conversation_id)

        async def remove_project(self, project_id):
            return runtime.remove_project(project_id)

        async def delete_project(self, project_id):
            runtime.delete_project(project_id)

    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        runtime_store=runtime,
        runtime_service=_LifecycleService(),
        web_config=SimpleNamespace(project_root=tmp_path / "web-projects"),
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(identity, client, login="alice")
        identity.set_project_owner(project.id, alice_id)
        identity.set_project_owner(second_project.id, alice_id)
        alice_session = client.cookies.get("hyperagent_dev_session")
        alice_csrf = client.cookies.get("hyperagent_dev_csrf")

        bob_id = _active_account(identity, client, login="bob")
        assert bob_id != alice_id
        assert client.put(
            "/api/web/v1/projects/order",
            headers=_csrf(client),
            json={"state": "active", "project_ids": [project.id, second_project.id]},
        ).status_code == 400
        assert client.post(f"/api/web/v1/projects/{project.id}/archive", headers=_csrf(client)).status_code == 404
        assert client.patch(
            f"/api/web/v1/conversations/{first.id}", headers=_csrf(client), json={"title": "intrusion"},
        ).status_code == 404
        assert runtime.project(project.id).archived is False
        assert published == []

        client.cookies.clear()
        client.cookies.set("hyperagent_dev_session", alice_session)
        client.cookies.set("hyperagent_dev_csrf", alice_csrf)
        without_csrf = client.put(
            "/api/web/v1/projects/order",
            json={"state": "active", "project_ids": [second_project.id, project.id]},
        )
        assert without_csrf.status_code == 403
        reordered_projects = client.put(
            "/api/web/v1/projects/order",
            headers=_csrf(client),
            json={"state": "active", "project_ids": [second_project.id, project.id]},
        )
        assert reordered_projects.status_code == 200
        assert [item["id"] for item in client.get("/api/web/v1/projects?state=active").json()["items"]] == [second_project.id, project.id]
        invalid_project_order = client.put(
            "/api/web/v1/projects/order",
            headers=_csrf(client),
            json={"state": "active", "project_ids": [project.id]},
        )
        assert invalid_project_order.status_code == 400
        archived_project = client.post(f"/api/web/v1/projects/{project.id}/archive", headers=_csrf(client))
        assert archived_project.status_code == 200
        assert archived_project.json()["archived"] is True
        restored_project = client.post(f"/api/web/v1/projects/{project.id}/restore", headers=_csrf(client))
        assert restored_project.status_code == 200
        removed_project = client.post(f"/api/web/v1/projects/{project.id}/remove", headers=_csrf(client))
        assert removed_project.status_code == 200
        assert removed_project.json()["removed"] is True
        restored_to_list = client.post(f"/api/web/v1/projects/{project.id}/restore-to-list", headers=_csrf(client))
        assert restored_to_list.status_code == 200
        assert restored_to_list.json()["removed"] is False

        renamed = client.patch(
            f"/api/web/v1/conversations/{first.id}", headers=_csrf(client), json={"title": "Renamed chat"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Renamed chat"
        archived_chat = client.post(f"/api/web/v1/conversations/{first.id}/archive", headers=_csrf(client))
        assert archived_chat.status_code == 200
        assert archived_chat.json()["lifecycle_state"] == "archived"
        restored_chat = client.post(f"/api/web/v1/conversations/{first.id}/restore", headers=_csrf(client))
        assert restored_chat.status_code == 200
        ordered = client.put(
            f"/api/web/v1/projects/{project.id}/conversations/order",
            headers=_csrf(client),
            json={"state": "active", "conversation_ids": [second.id, first.id]},
        )
        assert ordered.status_code == 200
        assert [item["id"] for item in ordered.json()] == [second.id, first.id]

        deleted_chat = client.delete(f"/api/web/v1/conversations/{first.id}", headers=_csrf(client))
        assert deleted_chat.status_code == 200
        assert client.get(f"/api/web/v1/conversations/{first.id}").status_code == 404
        deleted_project = client.delete(f"/api/web/v1/projects/{project.id}", headers=_csrf(client))
        assert deleted_project.status_code == 200
        assert project.id not in identity.owned_project_ids(alice_id)
        assert client.get(f"/api/web/v1/projects/{project.id}").status_code == 404
        assert len(published) == 9
        assert all(event["account_id"] == alice_id and event["kind"] == "workspace.catalog.changed" for event in published)
        assert published[-2]["conversation_id"] == first.id
        assert published[-1]["project_id"] == project.id
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_web_attachments_are_scoped_to_the_owned_conversation(tmp_path, monkeypatch):
    identity = WebIdentityStore(tmp_path / "web-security.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "web-projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    conversation = runtime.create_conversation(project.id)
    attachments = AttachmentService(runtime, tmp_path / "runtime-files")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        runtime_store=runtime,
        runtime_service=SimpleNamespace(attachments=attachments),
        web_config=SimpleNamespace(project_root=tmp_path / "web-projects"),
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(identity, client, login="alice")
        identity.set_project_owner(project.id, alice_id)
        alice_session = client.cookies.get("hyperagent_dev_session")
        alice_csrf = client.cookies.get("hyperagent_dev_csrf")
        headers = _csrf(client)

        image = BytesIO()
        Image.new("RGB", (4, 3), (20, 120, 180)).save(image, format="PNG")
        uploaded_image = client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/images",
            headers=headers,
            files={"file": ("pixel.png", image.getvalue(), "image/png")},
        )
        assert uploaded_image.status_code == 200, uploaded_image.text
        image_id = uploaded_image.json()["id"]
        assert uploaded_image.json()["kind"] == "image"
        runtime.begin_run(
            conversation.id,
            "Use the uploaded image",
            {"mode": "test"},
            attachment_ids=(image_id,),
        )
        image_blob = client.get(f"/api/web/v1/attachments/{image_id}/blob")
        assert image_blob.status_code == 200
        assert image_blob.headers["content-type"] == "image/png"
        assert image_blob.headers["cache-control"] == "private, no-store"
        assert image_blob.headers["x-content-type-options"] == "nosniff"

        project_image = project_root / "project-image.png"
        project_image.write_bytes(image.getvalue())
        snapshot = client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/from-project-image",
            headers=headers,
            json={"project_id": project.id, "path": "project-image.png"},
        )
        assert snapshot.status_code == 200, snapshot.text
        snapshot_id = snapshot.json()["id"]
        assert client.get(f"/api/web/v1/attachments/{snapshot_id}/blob").status_code == 200
        other_project_root = tmp_path / "web-projects" / "alice-other"
        other_project_root.mkdir(parents=True)
        other_project = runtime.open_project(str(other_project_root))
        identity.set_project_owner(other_project.id, alice_id)
        (other_project_root / "other.png").write_bytes(image.getvalue())
        mismatched_snapshot = client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/from-project-image",
            headers=headers,
            json={"project_id": other_project.id, "path": "other.png"},
        )
        assert mismatched_snapshot.status_code == 400
        assert all(item.original_name != "other.png" for item in runtime.attachments_for_conversation(conversation.id))

        monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
        uploaded_file = client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/files",
            headers=headers,
            files={"file": ("notes.txt", b"private note", "text/plain")},
        )
        assert uploaded_file.status_code == 200, uploaded_file.text
        file_id = uploaded_file.json()["id"]
        file_blob = client.get(f"/api/web/v1/attachments/{file_id}/blob")
        assert file_blob.status_code == 200
        assert file_blob.content == b"private note"
        assert file_blob.headers["content-disposition"].startswith("attachment;")
        file_preview = client.get(f"/api/web/v1/attachments/{file_id}/preview")
        assert file_preview.status_code == 200
        assert file_preview.content == b"private note"
        assert file_preview.headers["content-disposition"].startswith("inline;")
        assert "sandbox" in file_preview.headers["content-security-policy"]

        saved_to_project = client.post(
            f"/api/web/v1/projects/{project.id}/resources/from-attachment",
            headers=headers,
            json={"conversation_id": conversation.id, "attachment_id": file_id},
        )
        assert saved_to_project.status_code == 200, saved_to_project.text
        assert saved_to_project.json()["path"] == "notes.txt"
        assert (project_root / "notes.txt").read_bytes() == b"private note"
        duplicate_save = client.post(
            f"/api/web/v1/projects/{project.id}/resources/from-attachment",
            headers=headers,
            json={"conversation_id": conversation.id, "attachment_id": file_id},
        )
        assert duplicate_save.status_code == 409
        assert (project_root / "notes.txt").read_bytes() == b"private note"
        invalid_source_project = client.post(
            f"/api/web/v1/projects/{other_project.id}/resources/from-attachment",
            headers=headers,
            json={"conversation_id": conversation.id, "attachment_id": file_id},
        )
        assert invalid_source_project.status_code == 404

        bob_id = _active_account(identity, client, login="bob")
        assert bob_id != alice_id
        assert client.get(f"/api/web/v1/conversations/{conversation.id}").status_code == 404
        assert client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/images",
            headers=_csrf(client),
            files={"file": ("intrusion.png", image.getvalue(), "image/png")},
        ).status_code == 404
        assert client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/from-project-image",
            headers=_csrf(client),
            json={"project_id": project.id, "path": "project-image.png"},
        ).status_code == 404
        assert client.get(f"/api/web/v1/attachments/{image_id}/blob").status_code == 404
        assert client.get(f"/api/web/v1/attachments/{file_id}/blob").status_code == 404
        assert client.get(f"/api/web/v1/attachments/{file_id}/preview").status_code == 404
        assert client.get(f"/api/web/v1/attachments/{snapshot_id}/blob").status_code == 404
        assert client.get(f"/api/web/v1/attachments/{snapshot_id}/preview").status_code == 404
        assert client.post(
            f"/api/web/v1/projects/{project.id}/resources/from-attachment",
            headers=_csrf(client),
            json={"conversation_id": conversation.id, "attachment_id": file_id},
        ).status_code == 404
        assert client.delete(
            f"/api/web/v1/conversations/{conversation.id}/attachments/{image_id}", headers=_csrf(client),
        ).status_code == 404
        assert runtime.attachment(image_id).conversation_id == conversation.id

        client.cookies.set("hyperagent_dev_session", alice_session)
        client.cookies.set("hyperagent_dev_csrf", alice_csrf)
        deleted = client.delete(
            f"/api/web/v1/conversations/{conversation.id}/attachments/{image_id}", headers=_csrf(client),
        )
        assert deleted.status_code == 200
        assert client.get(f"/api/web/v1/attachments/{image_id}/blob").status_code == 404
    finally:
        client.close()
        identity.close()
        runtime.close()


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("content", ["", "Review these files"])
def test_web_send_keeps_uploaded_attachments_visible_before_run_finishes(tmp_path, monkeypatch, queued, content):
    from datetime import datetime

    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    conversation = runtime.create_conversation(project.id)
    attachments = AttachmentService(runtime, tmp_path / "attachment-storage")

    class PendingService:
        async def start(self, conversation_id, submitted_content, capability_refs, attachment_ids, **kwargs):
            message, run = runtime.begin_run(conversation_id, submitted_content, {}, attachment_ids=attachment_ids)
            if not queued:
                runtime.mark_run(run.id, RunStatus.RUNNING)
            return message, runtime.run(run.id), queued

    service = PendingService()
    service.attachments = attachments
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, runtime_service=service,
        web_config=SimpleNamespace(project_root=tmp_path / "projects"),
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(identity, client, role="admin")
        identity.set_project_owner(project.id, account_id)
        identity.adjust_account_balance(account_id, 100, actor_account_id=account_id, note="test balance")
        headers = _csrf(client)
        monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
        uploaded_file = client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/files",
            headers=headers, files={"file": ("notes.txt", b"test notes", "text/plain")},
        )
        assert uploaded_file.status_code == 200, uploaded_file.text
        image = BytesIO()
        Image.new("RGB", (4, 3)).save(image, format="PNG")
        uploaded_image = client.post(
            f"/api/web/v1/conversations/{conversation.id}/attachments/images",
            headers=headers, files={"file": ("pixel.png", image.getvalue(), "image/png")},
        )
        assert uploaded_image.status_code == 200, uploaded_image.text
        expected = [uploaded_file.json(), uploaded_image.json()]
        for item in expected:
            item["created_at"] = datetime.fromisoformat(item["created_at"]).isoformat()

        sent = client.post(
            f"/api/web/v1/conversations/{conversation.id}/messages",
            headers=headers, json={"content": content, "attachment_ids": [item["id"] for item in expected]},
        )
        assert sent.status_code == 200, sent.text
        payload = sent.json()
        assert payload["queued"] is queued
        assert payload["run"]["status"] == ("queued" if queued else "running")
        assert payload["message"]["content"] == content
        public_attachments = payload["message"]["attachments"]
        assert {item["id"]: item for item in public_attachments} == {item["id"]: item for item in expected}
        for attachment in public_attachments:
            assert set(attachment) == {"id", "original_name", "media_type", "byte_size", "kind", "width", "height", "created_at"}
        detail = client.get(f"/api/web/v1/conversations/{conversation.id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["messages"] == [payload["message"]]
        assert str(tmp_path) not in sent.text
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_web_message_interjects_only_into_current_account_run(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    conversation = runtime.create_conversation(project.id)
    attachments = AttachmentService(runtime, tmp_path / "attachment-storage")
    service = RuntimeService(runtime, attachment_service=attachments)
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, runtime_service=service,
        web_config=SimpleNamespace(project_root=tmp_path / "projects"),
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(identity, client, login="alice", role="admin")
        identity.set_project_owner(project.id, alice_id)
        _, active_run = runtime.begin_run(
            conversation.id,
            "Initial request",
            {},
            {"billing_context": {"account_id": alice_id}},
        )
        runtime.mark_run(active_run.id, RunStatus.RUNNING)
        runtime.open_run_interjection_window(active_run.id)

        response = client.post(
            f"/api/web/v1/conversations/{conversation.id}/messages",
            headers=_csrf(client),
            json={"content": "Please check this while you work"},
        )

        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["queued"] is False
        assert payload["run"]["id"] == active_run.id
        assert payload["message"]["run_id"] == active_run.id
        assert len(runtime.conversation_detail(conversation.id).runs) == 1

        _active_account(identity, client, login="bob")
        denied = client.post(
            f"/api/web/v1/conversations/{conversation.id}/messages",
            headers=_csrf(client),
            json={"content": "This must not reach Alice's Run"},
        )
        assert denied.status_code == 404
        assert len(runtime.conversation_detail(conversation.id).messages) == 2
    finally:
        client.close()
        asyncio.run(service.shutdown())
        identity.close()
        runtime.close()


def test_web_queued_draft_is_consumed_when_interjected_into_active_run(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    conversation = runtime.create_conversation(project.id)
    service = RuntimeService(runtime, attachment_service=AttachmentService(runtime, tmp_path / "attachment-storage"))
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, runtime_service=service,
        web_config=SimpleNamespace(project_root=tmp_path / "projects"),
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(identity, client, login="alice", role="admin")
        identity.set_project_owner(project.id, account_id)
        _, active_run = runtime.begin_run(
            conversation.id,
            "Initial request",
            {},
            {"billing_context": {"account_id": account_id}},
        )
        runtime.mark_run(active_run.id, RunStatus.RUNNING)
        runtime.open_run_interjection_window(active_run.id)
        draft = runtime.create_queued_input_draft(conversation.id, {
            "content": "Send this staged detail once",
            "capability_refs": [],
            "attachment_ids": [],
            "agent_mode": None,
            "explicit_agent": None,
            "reasoning_level": None,
            "use_model_default": False,
        })
        endpoint = f"/api/web/v1/conversations/{conversation.id}/queued-drafts/{draft.id}/send"

        response = client.post(endpoint, headers=_csrf(client))

        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["queued"] is False
        assert payload["run"]["id"] == active_run.id
        assert payload["message"]["content"] == "Send this staged detail once"
        assert payload["message"]["queue_state"] == "pending"
        assert runtime.queued_input_drafts(conversation.id) == []
        assert len(runtime.conversation_detail(conversation.id).messages) == 2

        repeated = client.post(endpoint, headers=_csrf(client))

        assert repeated.status_code == 404
        assert len(runtime.conversation_detail(conversation.id).messages) == 2
    finally:
        client.close()
        asyncio.run(service.shutdown())
        identity.close()
        runtime.close()


def test_web_owner_can_withdraw_one_queued_run_message(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    conversation = runtime.create_conversation(project.id)
    service = RuntimeService(runtime, attachment_service=AttachmentService(runtime, tmp_path / "attachment-storage"))
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, runtime_service=service,
        web_config=SimpleNamespace(project_root=tmp_path / "projects"),
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(identity, client, login="alice", role="admin")
        identity.set_project_owner(project.id, account_id)
        _, active_run = runtime.begin_run(conversation.id, "Active request", {})
        runtime.mark_run(active_run.id, RunStatus.RUNNING)
        runtime.open_run_interjection_window(active_run.id)
        queued_message, queued_run = runtime.begin_run(conversation.id, "Remove just this follow-up", {})

        response = client.delete(
            f"/api/web/v1/conversations/{conversation.id}/queued-messages/{queued_message.id}",
            headers=_csrf(client),
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"ok": True}
        assert runtime.run(active_run.id).status is RunStatus.RUNNING
        assert runtime.run(queued_run.id).status is RunStatus.CANCELLED
        assert queued_message.id not in {message.id for message in runtime.conversation_detail(conversation.id).messages}
    finally:
        client.close()
        asyncio.run(service.shutdown())
        identity.close()
        runtime.close()


def test_web_run_event_stream_survives_idle_interval_before_first_delta(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store,
        public_origin=ORIGIN,
        secure_cookies=False,
        admin_token="test-admin-token",
        runtime_store=catalog,
        runtime_service=_DelayedRunService(),
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", account_id)

        response = client.get("/api/web/v1/runs/run-a/events")

        assert response.status_code == 200
        assert "event: assistant_delta" in response.text
        assert "Visible before completion" in response.text
        assert "event: model_usage" in response.text
        assert "event: completed" in response.text
        assert response.text.index("event: assistant_delta") < response.text.index("event: model_usage") < response.text.index("event: completed")
    finally:
        client.close()
        store.close()


def test_web_agent_catalog_is_scoped_to_service_grant_and_project_owner(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")

    class _AgentManager:
        def catalog(self, project=None):
            writer = AgentDescriptor(name="writer", version="1", description="Writer", scope="distribution", source="builtin", content_hash="a", capability_hash="b", resource_count=0, effective=True)
            analyst = AgentDescriptor(name="analyst", version="1", description="Analyst", scope="distribution", source="builtin", content_hash="c", capability_hash="d", resource_count=0, effective=True)
            project_agent = AgentDescriptor(name="project-agent", version="1", description="Project Agent", scope="project", source="local", content_hash="e", capability_hash="f", resource_count=0, effective=True)
            return AgentCatalogResponse(
                distribution_agents=[writer, analyst],
                project_agents=[project_agent] if project else [],
                effective_agents=[writer, analyst, *([project_agent] if project else [])],
                catalog_hash="catalog",
            )

    catalog = _ProjectCatalog()
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(store, public_origin=ORIGIN, secure_cookies=False,
                                               runtime_store=catalog, agent_manager=_AgentManager()))
    client = TestClient(app)
    try:
        alice_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", alice_id)
        assert client.get("/api/web/v1/agents").status_code == 403
        store.set_service_grant(alice_id, api_enabled=False, service_enabled=True, allowed_agents=["writer"],
                                allowed_models=[], monthly_quota=0, concurrency_limit=1, actor_account_id=alice_id)
        response = client.get("/api/web/v1/agents")
        assert response.status_code == 200
        assert [item["name"] for item in response.json()["effective_agents"]] == ["writer"]
        assert [item["name"] for item in response.json()["distribution_agents"]] == ["writer"]
        project_response = client.get("/api/web/v1/agents", params={"project_id": "project-a"})
        assert project_response.status_code == 200
        assert [item["name"] for item in project_response.json()["effective_agents"]] == ["writer", "project-agent"]
        assert [item["name"] for item in project_response.json()["project_agents"]] == ["project-agent"]
        assert client.get("/api/web/v1/agents", params={"project_id": "foreign-project"}).status_code == 404

        bob_id = _active_account(store, client, login="bob")
        assert bob_id != alice_id
        assert client.get("/api/web/v1/agents").status_code == 403
    finally:
        client.close()
        store.close()


def test_web_message_run_requires_owner_service_grant_and_authorized_agent(tmp_path):
    from datetime import UTC, datetime

    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    calls = []

    class _Service(_RunService):
        async def start(self, conversation_id, content, capability_refs=(), attachment_ids=(), **kwargs):
            calls.append((conversation_id, content, capability_refs, kwargs))
            run_id = f"run-{len(calls)}"
            return (
                SimpleNamespace(id=f"message-{len(calls)}", conversation_id=conversation_id, run_id=run_id, role="user", content=content, state="complete", created_at=None, completed_at=None),
                Run(
                    id=run_id, conversation_id=conversation_id, trigger_message_id=f"message-{len(calls)}", sequence=len(calls) + 1,
                    status=RunStatus.RUNNING,
                    capability_snapshot={
                        "version": "capability_snapshot.v1", "revision": 2,
                        "tool_runtime": {"version": "native-v1", "execution_backend": "filesystem"},
                        "model_capability": {"model_id": "model-a", "context_window": 32768, "source": "manual"},
                    },
                ),
                False,
            )

    class _AgentManager:
        def resolve(self, name, _project=None):
            return SimpleNamespace(scope="project" if name == "writer" and project_override[0] else "distribution")

    project_override = [True]

    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=catalog, runtime_service=_Service(), agent_manager=_AgentManager(),
    ))
    client = TestClient(app)
    try:
        account_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", account_id)
        store.set_default_model(account_id, "profile-a", "model-a")
        catalog.chat.model_profile_id = None
        catalog.chat.model_id = None
        store.set_service_grant(
            account_id, api_enabled=False, service_enabled=True, allowed_agents=[],
            allowed_models=[model_scope_key("profile-a", "model-a")], monthly_quota=0, concurrency_limit=1, actor_account_id=account_id,
        )
        store.adjust_account_balance(account_id, 100, actor_account_id=account_id, note="test balance")
        headers = _csrf(client)
        project_allowed = client.post("/api/web/v1/conversations/chat-a/messages", headers=headers,
                                      json={"content": "project agent", "capability_refs": ["agent:writer"]})
        assert project_allowed.status_code == 200
        assert catalog.chat.model_profile_id == "profile-a"
        assert catalog.chat.model_id == "model-a"
        assert calls[-1][2] == ("agent:writer",)
        assert calls[-1][3]["web_catalog_admin_id"] is None
        project_override[0] = False
        denied = client.post("/api/web/v1/conversations/chat-a/messages", headers=headers,
                             json={"content": "hello", "capability_refs": ["agent:analyst"]})
        assert denied.status_code == 403
        assert len(calls) == 1

        denied_platform_writer = client.post("/api/web/v1/conversations/chat-a/messages", headers=headers,
                                             json={"content": "platform agent", "capability_refs": ["agent:writer"]})
        assert denied_platform_writer.status_code == 403
        # Complete the previous mock run explicitly; an absent runtime snapshot
        # must not be treated as proof that it finished with zero usage.
        assert store.settle_run_quota_reservation("run-1", 0)
        store.set_service_grant(
            account_id, api_enabled=False, service_enabled=True, allowed_agents=["writer"],
            allowed_models=[model_scope_key("profile-a", "model-a")], monthly_quota=0, concurrency_limit=1, actor_account_id=account_id,
        )

        allowed = client.post("/api/web/v1/conversations/chat-a/messages", headers=headers,
                              json={"content": "hello", "capability_refs": ["agent:writer"]})
        assert allowed.status_code == 200
        assert allowed.json()["run"]["id"] == "run-2"
        assert allowed.json()["run"]["sequence"] == 3
        assert allowed.json()["run"]["capability_summary"]["model_id"] == "model-a"
        assert "capability_snapshot" not in allowed.json()["run"]
        assert calls[1][2] == ("agent:writer",)
        reservation = store._conn.execute(
            "SELECT status,run_id FROM web_run_quota_reservations WHERE account_id=? AND run_id='run-2'",
            (account_id,),
        ).fetchone()
        assert tuple(reservation) == ("reserved", "run-2")

        store.set_service_grant(
            account_id, api_enabled=False, service_enabled=True, allowed_agents=["writer"],
                allowed_models=[model_scope_key("profile-a", "model-a")], monthly_quota=50, concurrency_limit=1, actor_account_id=account_id,
        )
        original_detail = catalog.conversation_detail

        def detail_with_current_run(conversation_id):
            detail = original_detail(conversation_id)
            detail.runs[0].started_at = datetime.now(UTC).isoformat()
            return detail

        catalog.conversation_detail = detail_with_current_run
        catalog.events_after = lambda _run_id, _sequence: [(1, "model_usage", {"total_tokens": 50})]
        assert store.settle_run_quota_reservation("run-2", 0)
        over_legacy_quota = client.post("/api/web/v1/conversations/chat-a/messages", headers=headers,
                                        json={"content": "allowed", "capability_refs": ["agent:writer"]})
        assert over_legacy_quota.status_code == 200
        assert over_legacy_quota.json()["run"]["id"] == "run-3"
        assert len(calls) == 3

        _active_account(store, client, login="bob")
        foreign = client.post("/api/web/v1/conversations/chat-a/messages", headers=_csrf(client),
                              json={"content": "hello"})
        assert foreign.status_code == 404
    finally:
        client.close()
        store.close()


@pytest.mark.parametrize("provide_token", [False, True])
def test_web_admin_message_can_authorize_global_catalog_tools(tmp_path, provide_token):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    calls = []

    class _Service(_RunService):
        async def start(self, conversation_id, content, *_args, **kwargs):
            calls.append((kwargs["web_catalog_admin_id"], _args[0] if _args else ()))
            return (
                SimpleNamespace(id="message", conversation_id=conversation_id, run_id="run",
                                role="user", content=content, state="complete", created_at=None, completed_at=None),
                Run(id="run", conversation_id=conversation_id, trigger_message_id="message",
                    sequence=1, status=RunStatus.RUNNING),
                False,
            )

    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store, public_origin=ORIGIN, secure_cookies=False, admin_token="catalog-test-token",
        runtime_store=catalog, runtime_service=_Service(),
    ))
    try:
        with TestClient(app) as client:
            admin_id = _active_account(store, client, login="admin", role="admin")
            store.set_project_owner("project-a", admin_id)
            store.adjust_account_balance(admin_id, 100, actor_account_id=admin_id, note="test balance")
            headers = _csrf(client)
            if provide_token:
                headers["x-hyperagent-runtime-token"] = "catalog-test-token"
            response = client.post(
                "/api/web/v1/conversations/chat-a/messages",
                headers=headers,
                json={
                    "content": "List global Skills",
                    "capability_refs": ["builtin:skill-management"],
                },
            )
            assert response.status_code == 200, response.text
            assert calls == [(
                admin_id if provide_token else None,
                ("builtin:skill-management",),
            )]
    finally:
        store.close()


def test_web_admin_message_run_obeys_configured_concurrency_limit(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()

    class _Service(_RunService):
        async def start(self, *args, **kwargs):
            raise AssertionError("A run must not start after the account reaches its concurrency limit")

    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=catalog, runtime_service=_Service(),
    ))
    client = TestClient(app)
    try:
        admin_id = _active_account(store, client, login="admin", role="admin")
        store.set_project_owner("project-a", admin_id)
        assert store.service_grant(admin_id).concurrency_limit == 3
        store.set_service_grant(
            admin_id, api_enabled=False, service_enabled=False, allowed_agents=[],
            allowed_models=[], monthly_quota=0, concurrency_limit=1, actor_account_id=admin_id,
        )
        original_detail = catalog.conversation_detail

        def detail_with_active_run(conversation_id):
            detail = original_detail(conversation_id)
            detail.runs[0].status = "running"
            return detail

        catalog.conversation_detail = detail_with_active_run
        response = client.post(
            "/api/web/v1/conversations/chat-a/messages", headers=_csrf(client),
            json={"content": "This must be blocked"},
        )
        assert response.status_code == 409
        assert "concurrency" in response.json()["detail"].lower()
    finally:
        client.close()
        store.close()


def test_web_project_resources_are_owner_scoped_with_safe_writes(tmp_path):
    web_root = tmp_path / "web-projects"
    project_root = web_root / "project-a"
    project_root.mkdir(parents=True)
    (project_root / "notes.txt").write_text("hello from the project", encoding="utf-8")
    (project_root / "nested").mkdir()
    (project_root / "nested" / "data.json").write_text('{"ok": true}', encoding="utf-8")
    (project_root / "preview.html").write_text("<h1>Preview</h1>", encoding="utf-8")
    (project_root / "pixel.png").write_bytes(b"\x89PNG\r\n\x1a\nweb-image")
    (project_root / "document.pdf").write_bytes(b"%PDF-1.4\n% test PDF\n")
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("outside", encoding="utf-8")
    outside_link = project_root / "outside-link.txt"
    try:
        outside_link.symlink_to(outside_file)
    except (OSError, NotImplementedError):
        outside_link = None

    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    catalog = _ProjectCatalog()
    catalog.items[0].canonical_path = str(project_root)
    preview_origin = "http://web-ui.test:5173"
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        store,
        public_origin=preview_origin,
        secure_cookies=False,
        runtime_store=catalog,
        web_config=SimpleNamespace(project_root=web_root),
    ))
    client = TestClient(app)
    try:
        alice_id = _active_account(store, client, login="alice")
        store.set_project_owner("project-a", alice_id)
        store.set_service_grant(
            alice_id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=[], monthly_quota=1000, concurrency_limit=1, actor_account_id=alice_id,
        )
        read_only_key = "ha.directory-host.test-secret"
        store.create_service_access_key(
            alice_id, key_id="directory-host", secret_hash=digest_token(read_only_key), display_prefix="ha.directory-host.",
            name="Directory host", scopes=["catalog:read"], allowed_agents=["writer"],
            project_ids=["project-a"], expires_at=None, created_by=alice_id,
        )
        workspace_key = "ha.workspace-writer.test-secret"
        store.create_service_access_key(
            alice_id, key_id="workspace-writer", secret_hash=digest_token(workspace_key), display_prefix="ha.workspace-writer.",
            name="Workspace writer", scopes=["workspace:write"], allowed_agents=["writer"],
            project_ids=["project-a"], expires_at=None, created_by=alice_id,
        )
        protected_directory = project_root / "protected-directory"
        protected_directory.mkdir()

        tree = client.get("/api/web/v1/projects/project-a/tree")
        assert tree.status_code == 200
        assert {item["path"] for item in tree.json()["items"]} == {
            "document.pdf", "nested", "notes.txt", "pixel.png", "preview.html", "protected-directory",
        }
        metadata = client.get("/api/web/v1/projects/project-a/resources/metadata", params={"path": "notes.txt"})
        assert metadata.status_code == 200
        assert metadata.json() == {"name": "notes.txt", "path": "notes.txt", "kind": "file"}
        assert str(project_root) not in metadata.text

        content = client.get("/api/web/v1/projects/project-a/resources/content", params={"path": "nested/data.json"})
        assert content.status_code == 200
        assert content.json()["content"] == '{"ok": true}'
        assert str(project_root) not in content.text

        uploaded = client.post(
            "/api/web/v1/projects/project-a/resources/upload",
            headers=_csrf(client),
            data={"directory": "nested"},
            files={"file": ("sample.mp3", b"web-audio", "audio/mpeg")},
        )
        duplicate_upload = client.post(
            "/api/web/v1/projects/project-a/resources/upload",
            headers=_csrf(client),
            data={"directory": "nested"},
            files={"file": ("sample.mp3", b"replacement", "audio/mpeg")},
        )
        assert uploaded.status_code == 200, uploaded.text
        assert uploaded.json()["path"] == "nested/sample.mp3"
        assert (project_root / "nested" / "sample.mp3").read_bytes() == b"web-audio"
        assert duplicate_upload.status_code == 409
        assert (project_root / "nested" / "sample.mp3").read_bytes() == b"web-audio"
        with TestClient(app) as bearer_client:
            read_only_key_upload = bearer_client.post(
                "/api/web/v1/projects/project-a/resources/upload",
                headers={"Authorization": f"Bearer {read_only_key}"},
                data={"directory": "nested"},
                files={"file": ("read-only.mp3", b"denied", "audio/mpeg")},
            )
            workspace_key_upload = bearer_client.post(
                "/api/web/v1/projects/project-a/resources/upload",
                headers={"Authorization": f"Bearer {workspace_key}"},
                data={"directory": "nested"},
                files={"file": ("key-upload.mp3", b"key-audio", "audio/mpeg")},
            )
        assert read_only_key_upload.status_code == 403
        assert not (project_root / "nested" / "read-only.mp3").exists()
        assert workspace_key_upload.status_code == 200, workspace_key_upload.text
        assert workspace_key_upload.json()["path"] == "nested/key-upload.mp3"
        assert (project_root / "nested" / "key-upload.mp3").read_bytes() == b"key-audio"
        store.revoke_service_access_key(
            alice_id, "workspace-writer", actor_account_id=alice_id,
        )

        export_content = b"# Web answer\n"
        saved_export = client.put(
            "/api/web/v1/projects/project-a/message-exports",
            headers={**_csrf(client), "Content-Type": "text/markdown; charset=utf-8"},
            params={"message_id": "web-message-1", "file_kind": "md"},
            content=export_content,
        )
        assert saved_export.status_code == 200
        assert saved_export.json() == {"path": "hydrogen-expert/hyperagent-message-web-message-1.md", "name": "hyperagent-message-web-message-1.md"}
        assert (project_root / saved_export.json()["path"]).read_bytes() == export_content
        export_preview = client.get(
            "/api/web/v1/projects/project-a/resources/content",
            params={"path": saved_export.json()["path"]},
        )
        assert export_preview.status_code == 200
        assert export_preview.json()["content"] == "# Web answer\n"

        blocked_directory_delete = client.delete(
            "/api/web/v1/projects/project-a/resources", headers=_csrf(client),
            params={"path": "protected-directory"},
        )
        assert blocked_directory_delete.status_code == 409
        assert "Directory host" in blocked_directory_delete.json()["detail"]
        assert protected_directory.is_dir()
        store.revoke_service_access_key(alice_id, "directory-host", actor_account_id=alice_id)
        allowed_directory_delete = client.delete(
            "/api/web/v1/projects/project-a/resources", headers=_csrf(client),
            params={"path": "protected-directory"},
        )
        assert allowed_directory_delete.status_code == 200
        assert not protected_directory.exists()

        blob = client.get("/api/web/v1/projects/project-a/resources/blob", params={"path": "pixel.png"})
        assert blob.status_code == 200
        assert blob.headers["content-type"] == "image/png"
        assert blob.headers["cache-control"] == "private, no-store"
        assert blob.headers["x-content-type-options"] == "nosniff"
        assert blob.content == b"\x89PNG\r\n\x1a\nweb-image"
        assert "x-frame-options" not in blob.headers
        pdf = client.get("/api/web/v1/projects/project-a/resources/blob", params={"path": "document.pdf"})
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.headers["content-security-policy"] == f"base-uri 'self'; object-src 'none'; frame-ancestors 'self' {preview_origin}"
        assert "x-frame-options" not in pdf.headers
        assert pdf.content.startswith(b"%PDF-")
        preview = client.get("/api/web/v1/projects/project-a/resources/preview/preview.html")
        assert preview.status_code == 200
        assert preview.headers["content-type"].startswith("text/html")
        assert preview.headers["cache-control"] == "private, no-store"
        assert preview.headers["x-content-type-options"] == "nosniff"
        assert preview.headers["content-security-policy"] == f"sandbox; default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self'; frame-ancestors 'self' {preview_origin}"
        assert "x-frame-options" not in preview.headers

        assert client.get("/api/web/v1/projects/project-a/tree", params={"path": "../"}).status_code == 404
        assert client.get("/api/web/v1/projects/project-a/resources/content", params={"path": "../outside.txt"}).status_code == 404
        if outside_link is not None:
            assert "outside-link.txt" not in {item["name"] for item in tree.json()["items"]}
            assert client.get(
                "/api/web/v1/projects/project-a/resources/content", params={"path": "outside-link.txt"}
            ).status_code == 404
        notes_content = client.get("/api/web/v1/projects/project-a/resources/content", params={"path": "notes.txt"})
        original_revision = notes_content.json()["revision"]
        saved = client.put(
            "/api/web/v1/projects/project-a/resources/content",
            headers=_csrf(client),
            json={"path": "notes.txt", "content": "updated\r\nline", "expected_revision": original_revision},
        )
        assert saved.status_code == 200, saved.text
        assert (project_root / "notes.txt").read_bytes() == b"updated\nline"
        canvas_content = '{"type":"excalidraw","version":2,"elements":[]}'
        created_canvas = client.post(
            "/api/web/v1/projects/project-a/resources/create",
            headers=_csrf(client),
            json={"name": "excalidraw/sketch.excalidraw", "content": canvas_content},
        )
        assert created_canvas.status_code == 200, created_canvas.text
        assert (project_root / "excalidraw" / "sketch.excalidraw").read_text(encoding="utf-8") == canvas_content
        assert client.get(
            "/api/web/v1/projects/project-a/resources/content", params={"path": "excalidraw/sketch.excalidraw"}
        ).json()["content"] == canvas_content
        svg_content = '<svg xmlns="http://www.w3.org/2000/svg"/>'
        svg_path = "excalidraw/output-svg/sketch.svg"
        exported_svg = client.post(
            "/api/web/v1/projects/project-a/resources/create",
            headers=_csrf(client),
            json={"name": svg_path, "content": svg_content},
        )
        assert exported_svg.status_code == 200, exported_svg.text
        assert exported_svg.json()["path"] == svg_path
        assert (project_root / svg_path).read_text(encoding="utf-8") == svg_content
        assert client.post(
            "/api/web/v1/projects/project-a/resources/create",
            json={"name": "blocked.excalidraw", "content": canvas_content},
        ).status_code == 403
        stale_write = client.put(
            "/api/web/v1/projects/project-a/resources/content",
            headers=_csrf(client),
            json={"path": "notes.txt", "content": "stale", "expected_revision": original_revision},
        )
        assert stale_write.status_code == 409
        renamed = client.post(
            "/api/web/v1/projects/project-a/resources/rename",
            headers=_csrf(client),
            json={"path": "notes.txt", "new_name": "renamed.txt"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["path"] == "renamed.txt"
        assert (project_root / "renamed.txt").read_text(encoding="utf-8") == "updated\nline"
        removed = client.delete(
            "/api/web/v1/projects/project-a/resources",
            headers=_csrf(client),
            params={"path": "renamed.txt"},
        )
        assert removed.status_code == 200
        assert not (project_root / "renamed.txt").exists()
        assert client.delete(
            "/api/web/v1/projects/project-a/resources", headers=_csrf(client), params={"path": ""},
        ).status_code == 422
        assert client.post(
            "/api/web/v1/projects/project-a/resources/rename",
            headers=_csrf(client),
            json={"path": "nested", "new_name": "../escape"},
        ).status_code == 422
        if outside_link is not None:
            assert client.put(
                "/api/web/v1/projects/project-a/resources/content",
                headers=_csrf(client),
                json={"path": "outside-link.txt", "content": "do not follow"},
            ).status_code == 404

        bob_id = _active_account(store, client, login="bob")
        assert bob_id != alice_id
        assert client.get("/api/web/v1/projects").json()["items"] == []
        assert client.get("/api/web/v1/projects/project-a/tree").status_code == 404
        assert client.get("/api/web/v1/projects/project-a/resources/metadata", params={"path": "notes.txt"}).status_code == 404
        assert client.get("/api/web/v1/projects/project-a/resources/content", params={"path": "notes.txt"}).status_code == 404
        assert client.put(
            "/api/web/v1/projects/project-a/resources/content",
            headers=_csrf(client),
            json={"path": "notes.txt", "content": "intrusion"},
        ).status_code == 404
        assert client.post(
            "/api/web/v1/projects/project-a/resources/rename",
            headers=_csrf(client),
            json={"path": "nested/data.json", "new_name": "secret.json"},
        ).status_code == 404
        assert client.delete(
            "/api/web/v1/projects/project-a/resources", headers=_csrf(client), params={"path": "nested/data.json"},
        ).status_code == 404
        assert client.get("/api/web/v1/projects/project-a/resources/blob", params={"path": "pixel.png"}).status_code == 404
        assert client.get("/api/web/v1/projects/project-a/resources/preview/preview.html").status_code == 404

        catalog.items[0].canonical_path = str(tmp_path / ".." / "outside-project")
        assert client.get("/api/web/v1/projects/project-a/tree").status_code == 404
    finally:
        client.close()
        store.close()


def test_admin_project_owner_transfer_is_audited_and_takes_effect_immediately(tmp_path):
    store, client = _client(tmp_path, runtime_store=_ProjectCatalog())
    try:
        admin_id = _active_account(store, client, login="admin", role="admin")
        alice, alice_token = store.create_pending_account(
            login="alice", email="alice@example.com", display_name="Alice", password="a-long-test-password"
        )
        store.verify_email(alice_token)
        alice_id = alice.id
        store.set_project_owner("project-a", alice_id)
        headers = _csrf(client)
        headers["x-hyperagent-runtime-token"] = "test-admin-token"
        response = client.put("/api/web/v1/admin/projects/project-a/owner", headers=headers, json={"account_id": admin_id})
        assert response.status_code == 200
        assert store.owned_project_ids(admin_id) == ["project-a"]
        assert store.owned_project_ids(alice_id) == []
        audit = store._conn.execute("SELECT action FROM web_audit_events WHERE action LIKE 'project.owner_%'").fetchone()
        assert audit[0] == "project.owner_transferred"
    finally:
        client.close()
        store.close()


def test_registration_verification_login_and_logout_cookie_lifecycle(tmp_path):
    delivered = {}
    profile = SimpleNamespace(id="profile-a", model="model-a", is_default=True)
    catalog_models = ["model-a", *(f"model-{index}" for index in range(1, 130))]
    runtime_store = SimpleNamespace(
        model_profiles=lambda: [profile],
        models_for_profile=lambda profile_id: catalog_models if profile_id == "profile-a" else [],
    )

    def send(email, token, origin):
        delivered.update(email=email, token=token, origin=origin)

    store, client = _client(tmp_path, mailer=send, runtime_store=runtime_store)
    try:
        headers = _csrf(client)
        registration = _register(client, store, headers, {
            "login": "alice", "email": "alice@example.com", "display_name": "Alice", "password": "a-long-test-password", "password_confirm": "a-long-test-password"
        })
        assert registration.status_code == 200
        assert "token" not in registration.text
        assert delivered["email"] == "alice@example.com"
        assert delivered["origin"] == ORIGIN
        assert client.get("/api/web/v1/auth/me").status_code == 401

        verify = client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered["token"]})
        assert verify.status_code == 200
        assert verify.json()["account"]["email_verified"] is True
        assert verify.json()["account"]["api_enabled"] is True
        assert "权限已开通" in verify.json()["message"]
        billing = store.billing_account(verify.json()["account"]["id"])
        assert billing["balance_units"] == 500_000_000
        assert billing["transactions"][0]["note"] == "新用户注册赠送余额"
        grant = store.service_grant(verify.json()["account"]["id"])
        assert grant.api_enabled is True
        assert grant.service_enabled is True
        assert grant.all_agents is True
        assert grant.concurrency_limit == 3
        assert grant.allowed_models == (
            model_scope_key("profile-a", "model-a"),
        )
        assert grant.monthly_quota == 0
        assert store.default_model(verify.json()["account"]["id"]) == ("profile-a", "model-a")

        login_headers = _csrf(client)
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "alice", "password": "a-long-test-password"
        })
        assert login.status_code == 200
        assert "hyperagent_dev_session" in login.headers["set-cookie"]
        assert "Max-Age=28800" in login.headers["set-cookie"]
        assert client.cookies.get("hyperagent_dev_session")
        me = client.get("/api/web/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["account"]["id"] == verify.json()["account"]["id"]
        assert me.json()["account"]["api_enabled"] is True
        assert client.get("/api/web/v1/auth/me/default-model").json()["default_model"] == {
            "model_profile_id": "profile-a", "model_id": "model-a"
        }

        logout_headers = _csrf(client)
        logout = client.post("/api/web/v1/auth/logout", headers=logout_headers)
        assert logout.status_code == 200
        assert client.get("/api/web/v1/auth/me").status_code == 401
    finally:
        client.close()
        store.close()


def test_admin_can_save_and_read_smtp_settings(tmp_path):
    env_store = LocalEnvStore(tmp_path / ".env")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        pending, token = store.create_pending_account(
            login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
        )
        store.verify_email(token)
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (pending.id,))
        login_headers = _csrf(client)
        login_headers["x-hyperagent-runtime-token"] = "test-admin-token"
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "admin", "password": "admin-password-123",
        })
        assert login.status_code == 200
        settings_headers = _csrf(client)
        settings_headers["x-hyperagent-runtime-token"] = "test-admin-token"
        saved = client.put("/api/web/v1/auth/admin/smtp", headers=settings_headers, json={
            "host": "smtp.163.com", "port": 465, "tls": "implicit",
            "from_address": "admin@example.com", "username": "admin@example.com", "password": "secret-code",
        })
        assert saved.status_code == 200
        assert saved.json()["password_configured"] is True
        assert saved.json()["password"] == "secret-code"
        loaded = client.get("/api/web/v1/auth/admin/smtp", headers=settings_headers)
        assert loaded.status_code == 200
        assert loaded.json()["password"] == "secret-code"
        assert env_store.value("HYPERAGENT_WEB_SMTP_HOST") == "smtp.163.com"
        assert env_store.value("HYPERAGENT_WEB_SMTP_PASSWORD") == "secret-code"
    finally:
        client.close()
        store.close()


def test_admin_cannot_test_smtp_without_authorization_code(tmp_path):
    env_store = LocalEnvStore(tmp_path / ".env")
    env_store.set("HYPERAGENT_WEB_SMTP_HOST", "smtp.example.com")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        _active_account(store, client, login="admin", role="admin")
        headers = {**_csrf(client), "x-hyperagent-runtime-token": "test-admin-token"}
        checked = client.post("/api/web/v1/auth/admin/smtp/test", headers=headers)
        assert checked.status_code == 409
        assert "authorization code" in checked.json()["detail"]
    finally:
        client.close()
        store.close()


def test_admin_smtp_and_account_status_mutations_require_csrf(tmp_path):
    env_store = LocalEnvStore(tmp_path / ".env")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        _active_account(store, client, login="admin", role="admin")
        target_id = _active_account(store, client, login="member")
        headers = {"x-hyperagent-runtime-token": "test-admin-token"}

        smtp = client.put("/api/web/v1/auth/admin/smtp", headers=headers, json={
            "host": "smtp.example.com", "port": 465, "tls": "implicit",
            "from_address": "admin@example.com", "username": "admin", "password": "secret",
        })
        assert smtp.status_code == 403
        assert env_store.value("HYPERAGENT_WEB_SMTP_HOST") == ""

        status = client.put(
            f"/api/web/v1/auth/admin/accounts/{target_id}/status",
            headers=headers,
            json={"status": "disabled"},
        )
        assert status.status_code == 403
        assert store.account(target_id).status == "active"
    finally:
        client.close()
        store.close()


def test_admin_can_configure_unified_token_price_and_adjust_account_balance(tmp_path):
    store, client = _client(tmp_path)
    try:
        admin_id = _active_account(store, client, login="billing-admin", role="admin")
        admin_headers = {**_csrf(client), "x-hyperagent-runtime-token": "test-admin-token"}

        initial_price = client.get("/api/web/v1/auth/admin/billing/price", headers=admin_headers).json()
        assert initial_price["input_price_fen_per_million"] == 100
        assert initial_price["output_price_fen_per_million"] == 200
        denied = client.put(
            "/api/web/v1/auth/admin/billing/price",
            headers={"x-hyperagent-runtime-token": "test-admin-token"},
            json={"input_price_fen_per_million": 100, "output_price_fen_per_million": 250},
        )
        assert denied.status_code == 403

        saved = client.put(
            "/api/web/v1/auth/admin/billing/price", headers=admin_headers,
            json={
                "input_price_fen_per_million": 125, "output_price_fen_per_million": 375,
                "web_search_price_fen_per_1000_calls": 25, "web_fetch_price_fen_per_1000_calls": 30,
                "web_research_price_fen_per_call": 7,
                "audio_price_fen_per_minute": 60, "video_price_fen_per_100_frames": 10,
                "ocr_price_fen_per_page": 5,
                "image_generation_price_fen_per_image": 12,
                "video_generation_price_fen_per_second": 25,
            },
        )
        assert saved.status_code == 200
        assert saved.json()["input_price_fen_per_million"] == 125
        assert saved.json()["output_price_fen_per_million"] == 375
        assert saved.json()["web_search_price_fen_per_1000_calls"] == 25
        assert saved.json()["web_fetch_price_fen_per_1000_calls"] == 30
        assert saved.json()["web_research_price_fen_per_call"] == 7
        assert saved.json()["audio_price_fen_per_minute"] == 60
        assert saved.json()["video_price_fen_per_100_frames"] == 10
        assert saved.json()["ocr_price_fen_per_page"] == 5
        assert saved.json()["image_generation_price_fen_per_image"] == 12
        assert saved.json()["video_generation_price_fen_per_second"] == 25

        adjusted = client.post(
            f"/api/web/v1/auth/admin/accounts/{admin_id}/billing/adjust", headers=admin_headers,
            json={"amount_fen": 325, "note": "test credit"},
        )
        assert adjusted.status_code == 200
        assert adjusted.json()["balance_units"] == 325_000_000

        mine = client.get("/api/web/v1/auth/me/billing")
        assert mine.status_code == 200
        assert mine.json()["input_price_fen_per_million"] == 125
        assert mine.json()["output_price_fen_per_million"] == 375
        assert mine.json()["web_search_price_fen_per_1000_calls"] == 25
        assert mine.json()["web_fetch_price_fen_per_1000_calls"] == 30
        assert mine.json()["web_research_price_fen_per_call"] == 7
        assert mine.json()["audio_price_fen_per_minute"] == 60
        assert mine.json()["video_price_fen_per_100_frames"] == 10
        assert mine.json()["ocr_price_fen_per_page"] == 5
        assert mine.json()["image_generation_price_fen_per_image"] == 12
        assert mine.json()["video_generation_price_fen_per_second"] == 25
        assert mine.json()["transactions"][0]["kind"] == "adjustment"
    finally:
        client.close()
        store.close()


def test_admin_assigns_subscription_from_plan_catalog_only(tmp_path):
    store, client = _client(tmp_path)
    try:
        target_id = _active_account(store, client, login="subscription-member")
        admin_id = _active_account(store, client, login="subscription-admin", role="admin")
        plan = store.save_subscription_plan(
            plan_id=None, name="Team", price_fen=7900, monthly_quota_fen=15000,
            period_kind="week", period_quota_fen=4000, active=True, actor_account_id=admin_id,
        )
        url = f"/api/web/v1/auth/admin/accounts/{target_id}/subscription"
        admin_headers = {**_csrf(client), "x-hyperagent-runtime-token": "test-admin-token"}

        no_csrf = client.post(url, headers={"x-hyperagent-runtime-token": "test-admin-token"}, json={"plan_id": plan["id"]})
        assert no_csrf.status_code == 403
        tampered = client.post(url, headers=admin_headers, json={"plan_id": plan["id"], "monthly_quota_fen": 1})
        assert tampered.status_code == 422

        assigned = client.post(url, headers=admin_headers, json={"plan_id": plan["id"]})
        assert assigned.status_code == 200
        assert assigned.json()["current_subscription"]["plan_name"] == "Team"
        assert assigned.json()["monthly_subscription"]["quota_fen"] == 15000
        assert assigned.json()["monthly_subscription"]["period_kind"] == "week"
        assert assigned.json()["monthly_subscription"]["period_quota_fen"] == 4000
        assert store.billing_account(target_id)["balance_units"] == 0

        future_start = datetime.now(UTC) + timedelta(days=35)
        future_end = future_start + timedelta(days=30)
        with store._lock:
            store._conn.execute(
                "INSERT INTO web_account_subscriptions "
                "(id,account_id,payment_order_id,plan_id,plan_name,price_fen,monthly_quota_fen,period_kind,period_quota_fen,starts_at,expires_at,created_at) "
                "VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?)",
                ("future-subscription", target_id, plan["id"], plan["name"], plan["price_fen"],
                 plan["monthly_quota_fen"], plan["period_kind"], plan["period_quota_fen"],
                 future_start.isoformat().replace("+00:00", "Z"), future_end.isoformat().replace("+00:00", "Z"),
                 datetime.now(UTC).isoformat().replace("+00:00", "Z")),
            )

        cancel_url = f"/api/web/v1/auth/admin/accounts/{target_id}/subscription"
        no_csrf_cancel = client.delete(cancel_url, headers={"x-hyperagent-runtime-token": "test-admin-token"})
        assert no_csrf_cancel.status_code == 403
        cancelled = client.delete(cancel_url, headers=admin_headers)
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["cancelled_subscriptions"] == 2
        assert cancelled.json()["billing"]["current_subscription"] is None
        assert cancelled.json()["billing"]["upcoming_subscriptions"] == []
        assert store._conn.execute(
            "SELECT COUNT(*) FROM web_account_subscriptions WHERE account_id=? AND expires_at>?",
            (target_id, datetime.now(UTC).isoformat().replace("+00:00", "Z")),
        ).fetchone()[0] == 0
        assert store._conn.execute(
            "SELECT COUNT(*) FROM web_audit_events WHERE account_id=? AND action='billing.subscription.cancelled'",
            (target_id,),
        ).fetchone()[0] == 1
    finally:
        client.close()
        store.close()


def test_admin_can_manage_payhydro_key_and_https_service_address(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_PAYHYDRO_API_KEY", "deployment-key")
    monkeypatch.delenv("HYPERAGENT_PAYHYDRO_BASE_URL", raising=False)
    env_store = LocalEnvStore(tmp_path / ".env")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        _active_account(store, client, login="pay-admin", role="admin")
        admin_headers = {**_csrf(client), "x-hyperagent-runtime-token": "test-admin-token"}

        initial = client.get("/api/web/v1/auth/admin/billing/payhydro", headers=admin_headers)
        assert initial.status_code == 200
        assert initial.json() == {
            "api_key_configured": True,
            "api_key": "deployment-key",
            "base_url": "https://pay.hydrocoder.com/api/v1",
            "managed_settings_available": True,
        }
        assert "Cache-Control" in initial.headers and "no-store" in initial.headers["Cache-Control"]

        missing_csrf = client.put(
            "/api/web/v1/auth/admin/billing/payhydro",
            headers={"x-hyperagent-runtime-token": "test-admin-token"},
            json={"base_url": "https://pay.example.test/api/v1", "api_key": "new-secret"},
        )
        assert missing_csrf.status_code == 403

        invalid_url = client.put(
            "/api/web/v1/auth/admin/billing/payhydro", headers=admin_headers,
            json={"base_url": "http://pay.example.test/api/v1", "api_key": "new-secret"},
        )
        assert invalid_url.status_code == 422
        assert env_store.value("HYPERAGENT_PAYHYDRO_API_KEY") == ""

        saved = client.put(
            "/api/web/v1/auth/admin/billing/payhydro", headers=admin_headers,
            json={"base_url": "https://pay.example.test/api/v1/", "api_key": "new-secret"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["api_key_configured"] is True
        assert saved.json()["api_key"] == "new-secret"
        assert saved.json()["base_url"] == "https://pay.example.test/api/v1"
        assert env_store.value("HYPERAGENT_PAYHYDRO_API_KEY") == "new-secret"
        assert env_store.value("HYPERAGENT_PAYHYDRO_BASE_URL") == "https://pay.example.test/api/v1"

        address_only = client.put(
            "/api/web/v1/auth/admin/billing/payhydro", headers=admin_headers,
            json={"base_url": "https://pay.example.test/api/v2"},
        )
        assert address_only.status_code == 200
        assert address_only.json()["api_key_configured"] is True
        assert address_only.json()["api_key"] == "new-secret"
        assert env_store.value("HYPERAGENT_PAYHYDRO_API_KEY") == "new-secret"
        assert env_store.value("HYPERAGENT_PAYHYDRO_BASE_URL") == "https://pay.example.test/api/v2"

        cleared = client.put(
            "/api/web/v1/auth/admin/billing/payhydro", headers=admin_headers,
            json={"base_url": "https://pay.example.test/api/v2", "clear_api_key": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["api_key_configured"] is False
        assert cleared.json()["api_key"] == ""
        assert env_store.value("HYPERAGENT_PAYHYDRO_API_KEY") == ""
    finally:
        client.close()
        store.close()
        monkeypatch.delenv("HYPERAGENT_PAYHYDRO_API_KEY", raising=False)
        monkeypatch.delenv("HYPERAGENT_PAYHYDRO_BASE_URL", raising=False)


def test_non_admin_cannot_read_payhydro_settings(tmp_path):
    env_store = LocalEnvStore(tmp_path / ".env")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        _active_account(store, client, login="pay-user")
        denied = client.get(
            "/api/web/v1/auth/admin/billing/payhydro",
            headers={"x-hyperagent-runtime-token": "test-admin-token"},
        )
        assert denied.status_code == 403
    finally:
        client.close()
        store.close()


def test_user_top_up_accepts_custom_amount_and_verifies_gateway_before_credit(tmp_path, monkeypatch):
    import app.web_auth as web_auth_module

    monkeypatch.setenv("HYPERAGENT_PAYHYDRO_API_KEY", "server-only-key")
    monkeypatch.delenv("HYPERAGENT_PAYHYDRO_BASE_URL", raising=False)
    monkeypatch.delenv("HYPERAGENT_PAYHYDRO_TOPUP_AMOUNTS_FEN", raising=False)

    class BillingEventService:
        def __init__(self):
            self.events = []

        def publish_account_event(self, kind, *, account_id):
            self.events.append({"kind": kind, "account_id": account_id})

    event_service = BillingEventService()
    store, client = _client(tmp_path, runtime_service=event_service)
    captured = {}

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def create_order(url, **kwargs):
        captured["create_url"] = url
        captured["headers"] = kwargs["headers"]
        captured["create_payload"] = kwargs["json"]
        return FakeResponse({
            "success": True,
            "order_no": "PH-TEST-1",
            "amount": kwargs["json"]["amount"],
            "code_url": "weixin://wxpay/test",
            "qrcode": "data:image/png;base64,cXJjb2Rl",
        })

    def query_order(url, **kwargs):
        captured["query_url"] = url
        captured["query_headers"] = kwargs["headers"]
        captured["query_params"] = kwargs["params"]
        return FakeResponse({"success": True, "order": {
                "status": "paid" if captured.get("gateway_paid") else "pending",
            "amount": captured["create_payload"]["amount"],
            "attach": captured["create_payload"]["attach"],
        }})

    monkeypatch.setattr(web_auth_module.httpx, "post", create_order)
    monkeypatch.setattr(web_auth_module.httpx, "get", query_order)
    try:
        account_id = _active_account(store, client, login="topup-user")
        headers = _csrf(client)
        invalid = client.post("/api/web/v1/auth/me/billing/top-up", headers=headers, json={"amount_fen": 99})
        assert invalid.status_code == 422

        created = client.post("/api/web/v1/auth/me/billing/top-up", headers=headers, json={"amount_fen": 501})
        assert created.status_code == 200
        order = created.json()["order"]
        assert order["amount_fen"] == 501
        assert order["status"] == "pending"
        assert order["qr_data"].startswith("data:image/png;base64,")
        resumed = client.get("/api/web/v1/auth/me/billing")
        assert resumed.status_code == 200
        assert resumed.json()["pending_topup_order"]["id"] == order["id"]
        assert resumed.json()["pending_topup_order"]["qr_data"] == order["qr_data"]
        assert captured["create_url"] == "https://pay.hydrocoder.com/api/v1/pay/create"
        assert captured["headers"]["X-API-Key"] == "server-only-key"
        assert "server-only-key" not in created.text

        captured["gateway_paid"] = True
        notified = client.post("/api/web/v1/auth/payhydro/notify", json={"order_no": "PH-TEST-1", "status": "paid"})
        assert notified.status_code == 200
        assert notified.json()["success"] is True
        assert event_service.events == [{"kind": "billing.updated", "account_id": account_id}]

        repeated_notification = client.post(
            "/api/web/v1/auth/payhydro/notify",
            json={"order_no": "PH-TEST-1", "status": "paid"},
        )
        assert repeated_notification.status_code == 200
        assert repeated_notification.json()["success"] is True
        assert event_service.events == [
            {"kind": "billing.updated", "account_id": account_id},
            {"kind": "billing.updated", "account_id": account_id},
        ]

        paid = client.get(f"/api/web/v1/auth/me/billing/top-up/{order['id']}")
        assert paid.status_code == 200
        assert paid.json()["order"]["status"] == "paid"
        assert captured["query_url"] == "https://pay.hydrocoder.com/api/v1/pay/query"
        assert captured["query_headers"]["X-API-Key"] == "server-only-key"
        assert captured["query_headers"]["Content-Type"] == "application/json"
        assert captured["query_params"] == {"order_no": "PH-TEST-1"}
        billing = client.get("/api/web/v1/auth/me/billing").json()
        assert billing["balance_units"] == 501_000_000
        assert len([item for item in billing["transactions"] if item.get("payment_order_id") == order["id"]]) == 1
        assert billing["transactions"][0]["payment_order_id"] == order["id"]
        assert billing["pending_topup_order"] is None
    finally:
        client.close()
        store.close()


def test_user_subscription_is_activated_only_after_verified_payment(tmp_path, monkeypatch):
    import app.web_auth as web_auth_module

    monkeypatch.setenv("HYPERAGENT_PAYHYDRO_API_KEY", "server-only-key")
    monkeypatch.delenv("HYPERAGENT_PAYHYDRO_BASE_URL", raising=False)

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    captured = {}

    def create_order(url, **kwargs):
        captured["payload"] = kwargs["json"]
        return FakeResponse({
            "success": True,
            "order_no": "PH-SUB-TEST-1",
            "amount": kwargs["json"]["amount"],
            "code_url": "weixin://wxpay/subscription",
            "qrcode": "data:image/png;base64,c3Vic2NyaXB0aW9u",
        })

    def query_order(_url, **kwargs):
        return FakeResponse({"success": True, "order": {
            "status": "paid",
            "amount": captured["payload"]["amount"],
            "attach": captured["payload"]["attach"],
        }})

    monkeypatch.setattr(web_auth_module.httpx, "post", create_order)
    monkeypatch.setattr(web_auth_module.httpx, "get", query_order)
    store, client = _client(tmp_path)
    try:
        account_id = _active_account(store, client, login="subscriber")
        initial_balance = store.billing_account(account_id)["balance_units"]
        plan = store.save_subscription_plan(
            plan_id=None, name="Standard", price_fen=9900, monthly_quota_fen=12000,
            period_kind="day", period_quota_fen=500, active=True, actor_account_id=account_id,
        )

        created = client.post(
            "/api/web/v1/auth/me/billing/subscribe",
            headers=_csrf(client),
            json={"plan_id": plan["id"]},
        )
        assert created.status_code == 200, created.text
        order = created.json()["order"]
        assert order["product_kind"] == "subscription"
        assert order["plan_name"] == "Standard"
        assert order["amount_fen"] == 9900
        assert order["status"] == "pending"
        assert store.billing_account(account_id)["current_subscription"] is None
        assert store.billing_account(account_id)["balance_units"] == initial_balance

        notified = client.post(
            "/api/web/v1/auth/payhydro/notify", json={"order_no": "PH-SUB-TEST-1", "status": "paid"},
        )
        assert notified.status_code == 200, notified.text
        billing = store.billing_account(account_id)
        assert billing["current_subscription"]["plan_name"] == "Standard"
        assert billing["current_subscription"]["price_fen"] == 9900
        assert billing["monthly_subscription"]["quota_fen"] == 12000
        assert billing["monthly_subscription"]["period_kind"] == "day"
        assert billing["balance_units"] == initial_balance
        assert store.payment_order(account_id, order["id"])["status"] == "paid"
    finally:
        client.close()
        store.close()


def test_admin_smtp_save_ignores_readonly_password_configured_field(tmp_path):
    env_store = LocalEnvStore(tmp_path / ".env")
    env_store.set("HYPERAGENT_WEB_SMTP_PASSWORD", "existing-secret")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        pending, token = store.create_pending_account(
            login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
        )
        store.verify_email(token)
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (pending.id,))
        login_headers = _csrf(client)
        login_headers["x-hyperagent-runtime-token"] = "test-admin-token"
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "admin", "password": "admin-password-123",
        })
        assert login.status_code == 200
        settings_headers = _csrf(client)
        settings_headers["x-hyperagent-runtime-token"] = "test-admin-token"
        saved = client.put("/api/web/v1/auth/admin/smtp", headers=settings_headers, json={
            "host": "smtp.163.com", "port": 465, "tls": "implicit",
            "from_address": "admin@example.com", "username": "admin@example.com",
            "password": "", "password_configured": True,
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["password_configured"] is True
        assert env_store.value("HYPERAGENT_WEB_SMTP_PASSWORD") == "existing-secret"
    finally:
        client.close()
        store.close()

def test_registration_smtp_failure_is_safe_and_does_not_return_an_error(tmp_path):
    class FailingMailer:
        def __call__(self, _email, _token, _origin):
            raise SmtpDeliveryError("authentication")

    store, client = _client(tmp_path, mailer=FailingMailer())
    try:
        response = _register(client, store, _csrf(client), {
            "login": "alice", "email": "alice@example.com", "display_name": "Alice",
            "password": "a-long-test-password", "password_confirm": "a-long-test-password",
        })
        assert response.status_code == 200
        assert response.json() == {"message": "If registration can proceed, check the supplied address for next steps."}
        assert "alice@example.com" not in response.text
        assert store._conn.execute("SELECT COUNT(*) FROM web_accounts WHERE status='pending_email'").fetchone()[0] == 0
    finally:
        client.close()
        store.close()

def test_registration_requires_matching_password_confirmation(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda email, token, origin: delivered.append(token))
    try:
        response = _register(client, store, _csrf(client), {
            "login": "alice", "email": "alice@example.com", "display_name": "Alice",
            "password": "a-long-test-password", "password_confirm": "a-different-password",
        })
        assert response.status_code == 422
        assert response.json()["detail"] == "Passwords do not match"
        assert delivered == []
        assert store._conn.execute("SELECT COUNT(*) FROM web_accounts").fetchone()[0] == 0
    finally:
        client.close()
        store.close()

def test_registration_duplicate_username_is_explicit_and_verification_token_is_one_use(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda email, token, origin: delivered.append(token))
    try:
        headers = _csrf(client)
        body = {"login": "alice", "email": "alice@example.com", "display_name": "Alice", "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        first = _register(client, store, headers, body)
        second = _register(client, store, headers, body)
        assert first.status_code == second.status_code == 200
        assert first.json() == {"message": "If registration can proceed, check the supplied address for next steps."}
        assert second.json() == {"code": "username_exists", "message": "Login name is already in use."}
        assert len(delivered) == 1
        verify = client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered[0]})
        assert verify.status_code == 200
        account_id = verify.json()["account"]["id"]
        assert store.billing_account(account_id)["balance_units"] == 500_000_000
        replay = client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered[0]})
        assert replay.status_code == 400
        assert store.billing_account(account_id)["balance_units"] == 500_000_000
    finally:
        client.close()
        store.close()


def test_admin_invitation_lifecycle_and_single_use_registration(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda email, token, origin: delivered.append((email, token)))
    try:
        admin = store.bootstrap_admin(
            login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123",
        )
        headers = _csrf(client)
        headers["x-hyperagent-runtime-token"] = "test-admin-token"
        assert client.post("/api/web/v1/auth/login", headers=headers, json={
            "login": "admin", "password": "admin-password-123",
        }).status_code == 200

        created = client.post("/api/web/v1/auth/admin/invitations", headers=_csrf(client) | {
            "x-hyperagent-runtime-token": "test-admin-token",
        }, json={"expires_in_hours": 72})
        assert created.status_code == 200, created.text
        invitation = created.json()
        assert len(invitation["code"]) == 12
        assert invitation["code"] == invitation["code"].upper()
        stored = store._conn.execute("SELECT code_hash,code_hint FROM web_invitations WHERE id=?", (invitation["id"],)).fetchone()
        assert stored["code_hash"] != invitation["code"]
        assert stored["code_hint"] == invitation["code_hint"]

        listed = client.get("/api/web/v1/auth/admin/invitations", headers={"x-hyperagent-runtime-token": "test-admin-token"})
        assert listed.status_code == 200
        assert invitation["code"] not in listed.text
        assert listed.json()["items"][0]["code_hint"] == invitation["code_hint"]

        registration = {
            "login": "invited-user", "email": "invited@example.com", "display_name": "Invited",
            "password": "a-long-test-password", "password_confirm": "a-long-test-password", "invite_code": f" {invitation['code'].lower()} ",
        }
        registered = client.post("/api/web/v1/auth/register", headers=_csrf(client), json=registration)
        assert registered.status_code == 200, registered.text
        replay = client.post("/api/web/v1/auth/register", headers=_csrf(client), json={
            **registration, "login": "second-user", "email": "second@example.com",
        })
        assert replay.status_code == 422
        assert replay.json()["detail"] == "Invitation code is invalid or expired"
        assert store._conn.execute("SELECT COUNT(*) FROM web_accounts WHERE login_key='second-user'").fetchone()[0] == 0

        used = store._conn.execute("SELECT redeemed_by,redeemed_at FROM web_invitations WHERE id=?", (invitation["id"],)).fetchone()
        assert used["redeemed_by"] is not None and used["redeemed_at"] is not None
        denied_delete = client.delete(f"/api/web/v1/auth/admin/invitations/{invitation['id']}", headers=_csrf(client) | {
            "x-hyperagent-runtime-token": "test-admin-token",
        })
        assert denied_delete.status_code == 409

        unused = client.post("/api/web/v1/auth/admin/invitations", headers=_csrf(client) | {
            "x-hyperagent-runtime-token": "test-admin-token",
        }, json={"expires_in_hours": 24}).json()
        removed = client.delete(f"/api/web/v1/auth/admin/invitations/{unused['id']}", headers=_csrf(client) | {
            "x-hyperagent-runtime-token": "test-admin-token",
        })
        assert removed.status_code == 200
        deleted_code = client.post("/api/web/v1/auth/register", headers=_csrf(client), json={
            **registration, "login": "deleted-code", "email": "deleted@example.com", "invite_code": unused["code"],
        })
        assert deleted_code.status_code == 422

        non_admin, verify_token = store.create_pending_account(
            login="non-admin", email="non-admin@example.com", display_name="User", password="non-admin-password-123",
        )
        store.verify_email(verify_token)
        non_admin_login = client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": non_admin.login_key, "password": "non-admin-password-123",
        })
        assert non_admin_login.status_code == 200
        forbidden = client.get("/api/web/v1/auth/admin/invitations", headers={"x-hyperagent-runtime-token": "test-admin-token"})
        assert forbidden.status_code == 403
    finally:
        client.close()
        store.close()


def test_password_reset_is_generic_one_use_and_revokes_existing_sessions(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda email, token, origin: delivered.append((email, token)))
    try:
        headers = _csrf(client)
        registration = {
            "login": "alice", "email": "alice@example.com", "display_name": "Alice",
            "password": "a-long-test-password", "password_confirm": "a-long-test-password",
        }
        _register(client, store, headers, registration)
        client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered[-1][1]})
        login_headers = _csrf(client)
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "alice", "password": registration["password"],
        })
        assert login.status_code == 200
        old_session = client.cookies.get("hyperagent_dev_session")
        assert store.account_for_session(old_session) is not None

        request_headers = _csrf(client)
        known = client.post("/api/web/v1/auth/password-reset/request", headers=request_headers,
                            json={"email": "alice@example.com"})
        unknown = client.post("/api/web/v1/auth/password-reset/request", headers=request_headers,
                              json={"email": "nobody@example.com"})
        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json()
        token = delivered[-1][1]

        confirm_headers = _csrf(client)
        reset = client.post("/api/web/v1/auth/password-reset/confirm", headers=confirm_headers, json={
            "token": token, "new_password": "a-different-long-password",
        })
        assert reset.status_code == 200
        assert store.account_for_session(old_session) is None
        assert client.get("/api/web/v1/auth/me").status_code == 401
        replay = client.post("/api/web/v1/auth/password-reset/confirm", headers=confirm_headers, json={
            "token": token, "new_password": "another-different-password",
        })
        assert replay.status_code == 400
        assert store.authenticate(login="alice", password="a-long-test-password") is None
        assert store.authenticate(login="alice", password="a-different-long-password") is not None
    finally:
        client.close()
        store.close()


def test_authenticated_password_change_requires_current_password_and_reauthenticates(tmp_path):
    store, client = _client(tmp_path)
    try:
        _pending, verification_token = store.create_pending_account(
            login="password-user", email="password@example.com", display_name="Password User",
            password="original-password-123",
        )
        store.verify_email(verification_token)

        login = client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": "password-user", "password": "original-password-123",
        })
        assert login.status_code == 200
        _account, another_session = store.authenticate(login="password-user", password="original-password-123")
        payload = {
            "current_password": "wrong-password", "new_password": "replacement-password-123",
            "new_password_confirm": "replacement-password-123",
        }
        wrong = client.put("/api/web/v1/auth/me/password", headers=_csrf(client), json=payload)
        assert wrong.status_code == 403
        assert client.get("/api/web/v1/auth/me").status_code == 200

        payload["current_password"] = "original-password-123"
        changed = client.put("/api/web/v1/auth/me/password", headers=_csrf(client), json=payload)
        assert changed.status_code == 200
        assert changed.json()["message"] == "Password changed. Please sign in again."
        assert client.get("/api/web/v1/auth/me").status_code == 401
        assert store.account_for_session(another_session) is None
        assert store.authenticate(login="password-user", password="original-password-123") is None
        assert store.authenticate(login="password-user", password="replacement-password-123") is not None

        mismatch = client.put("/api/web/v1/auth/me/password", headers=_csrf(client), json={
            "current_password": "original-password-123", "new_password": "replacement-password-456",
            "new_password_confirm": "different-password-789",
        })
        assert mismatch.status_code == 422
    finally:
        client.close()
        store.close()


def test_csrf_requires_double_submit_and_exact_origin(tmp_path):
    store, client = _client(tmp_path, mailer=lambda *_: None)
    try:
        body = {"login": "alice", "email": "alice@example.com", "display_name": "Alice", "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        missing = _register(client, store, {}, body)
        assert missing.status_code == 403
        headers = _csrf(client)
        headers["origin"] = "https://attacker.example"
        rejected = _register(client, store, headers, body)
        assert rejected.status_code == 403
    finally:
        client.close()
        store.close()


def test_rate_limiter_is_bounded_and_enforces_window():
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, max_keys=2)
    assert limiter.allow("a", now=1)
    assert limiter.allow("a", now=2)
    assert not limiter.allow("a", now=3)
    assert limiter.allow("a", now=62)
    assert limiter.allow("b", now=62)
    assert limiter.allow("c", now=62)
    assert len(limiter._events) <= 2


def test_csrf_seed_is_uncached_and_cookie_is_readable_for_double_submit(tmp_path):
    store, client = _client(tmp_path)
    try:
        first = client.get("/api/web/v1/auth/csrf")
        second = client.get("/api/web/v1/auth/csrf")
        assert first.headers["cache-control"] == "no-store"
        assert first.json()["csrf_token"] != second.json()["csrf_token"]
        assert "hyperagent_dev_csrf" in first.headers["set-cookie"]
    finally:
        client.close()
        store.close()


def test_smtp_sender_uses_distinct_verification_and_password_reset_links(monkeypatch):
    import app.web_auth as web_auth

    messages = []

    class FakeSMTP:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def send_message(self, message):
            messages.append(message)

    monkeypatch.setattr(web_auth, "SMTP_SSL", FakeSMTP)
    sender = RegistrationEmailSender({
        "HYPERAGENT_WEB_SMTP_HOST": "mail.example",
        "HYPERAGENT_WEB_SMTP_FROM": "noreply@example.com",
        "HYPERAGENT_WEB_SMTP_TLS": "implicit",
    })
    sender.send_verification("alice@example.com", "verify-token", "https://hyperagent.example")
    sender.send_password_reset("alice@example.com", "reset-token", "https://hyperagent.example")

    assert "Verify your HyperAgent account" in messages[0]["Subject"]
    assert "https://hyperagent.example/#/verify-email?token=verify-token" in messages[0].get_payload()[0].get_content()
    verification_html = messages[0].get_payload()[1].get_content()
    assert '<a href="https://hyperagent.example/#/verify-email?token=verify-token">' in verification_html
    assert "Reset your HyperAgent password" in messages[1]["Subject"]
    assert "https://hyperagent.example/#/reset-password?token=reset-token" in messages[1].get_payload()[0].get_content()
    reset_html = messages[1].get_payload()[1].get_content()
    assert '<a href="https://hyperagent.example/#/reset-password?token=reset-token">' in reset_html


def test_admin_smtp_test_checks_connection_and_authentication(tmp_path, monkeypatch):
    import app.web_auth as web_auth

    class FakeSMTP:
        calls = []

        def __init__(self, host, port, timeout):
            self.calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def login(self, username, password):
            self.calls.append(("login", username, password))

    monkeypatch.setattr(web_auth, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("HYPERAGENT_WEB_SMTP_HOST", "smtp.163.com")
    monkeypatch.setenv("HYPERAGENT_WEB_SMTP_PORT", "465")
    monkeypatch.setenv("HYPERAGENT_WEB_SMTP_TLS", "implicit")
    monkeypatch.setenv("HYPERAGENT_WEB_SMTP_USERNAME", "admin@example.com")
    monkeypatch.setenv("HYPERAGENT_WEB_SMTP_PASSWORD", "secret-code")
    env_store = LocalEnvStore(tmp_path / ".env")
    env_store.set("HYPERAGENT_WEB_SMTP_PASSWORD", "secret-code")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        pending, token = store.create_pending_account(
            login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
        )
        store.verify_email(token)
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (pending.id,))
        login_headers = _csrf(client)
        login_headers["x-hyperagent-runtime-token"] = "test-admin-token"
        assert client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "admin", "password": "admin-password-123",
        }).status_code == 200
        headers = _csrf(client)
        headers["x-hyperagent-runtime-token"] = "test-admin-token"
        checked = client.post("/api/web/v1/auth/admin/smtp/test", headers=headers)
        assert checked.status_code == 200, checked.text
        assert FakeSMTP.calls[0][1:] == ("smtp.163.com", 465, 10.0)
        assert FakeSMTP.calls[1] == ("login", "admin@example.com", "secret-code")
        assert "secret-code" not in checked.text
    finally:
        client.close()
        store.close()

def test_user_deletion_requires_recent_authentication_and_locks_account(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda _email, token, _origin: delivered.append(token))
    try:
        csrf = _csrf(client)
        body = {"login": "alice", "email": "alice@example.com", "display_name": "Alice",
                "password": "a-long-test-password",
                    "password_confirm": "a-long-test-password"}
        _register(client, store, csrf, body)
        client.post("/api/web/v1/auth/verify-email", headers=csrf, json={"token": delivered[-1]})
        login = client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": "alice", "password": body["password"],
        })
        account_id = login.json()["account"]["id"]

        csrf = _csrf(client)
        bad_password = client.post("/api/web/v1/auth/account/delete", headers=csrf, json={
            "password": "wrong-password", "confirm": "DELETE MY ACCOUNT",
        })
        assert bad_password.status_code == 403
        deletion = client.post("/api/web/v1/auth/account/delete", headers=csrf, json={
            "password": body["password"], "confirm": "DELETE MY ACCOUNT",
        })
        assert deletion.status_code == 200
        assert deletion.json()["account"]["status"] == "deleting"
        assert deletion.json()["cleanup"] == "pending"
        assert client.get("/api/web/v1/auth/me").status_code == 401
        assert store.account(account_id).status == "deleting"
        assert "account.deletion_started" in {
            row[0] for row in store._conn.execute("SELECT action FROM web_audit_events WHERE account_id=?", (account_id,))
        }
    finally:
        client.close()
        store.close()


def test_admin_account_controls_require_admin_role_and_runtime_token(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda _email, token, _origin: delivered.append(token))
    try:
        csrf = _csrf(client)
        body = {"login": "admin", "email": "admin@example.com", "display_name": "Admin",
                "password": "a-long-admin-password", "password_confirm": "a-long-admin-password"}
        _register(client, store, csrf, body)
        client.post("/api/web/v1/auth/verify-email", headers=csrf, json={"token": delivered[-1]})
        account_id = store._conn.execute("SELECT id FROM web_accounts WHERE login_key='admin'").fetchone()[0]
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account_id,))
        client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": "admin", "password": body["password"],
        })

        denied = client.get("/api/web/v1/auth/admin/accounts", headers={"x-hyperagent-runtime-token": "wrong"})
        assert denied.status_code == 403
        listed = client.get("/api/web/v1/auth/admin/accounts", headers={"x-hyperagent-runtime-token": "test-admin-token"})
        assert listed.status_code == 200
        assert listed.json()["items"][0]["role"] == "admin"

        missing_reauth = client.put("/api/web/v1/auth/admin/accounts/fake/status", headers={
            "x-hyperagent-runtime-token": "test-admin-token", **_csrf(client),
        }, json={"status": "deleting"})
        assert missing_reauth.status_code == 422
        last_admin = client.put(f"/api/web/v1/auth/admin/accounts/{account_id}/status", headers={
            "x-hyperagent-runtime-token": "test-admin-token", **_csrf(client),
        }, json={"status": "disabled"})
        assert last_admin.status_code == 409
        assert store.account(account_id).status == "active"
    finally:
        client.close()
        store.close()


def test_approving_a_permission_request_enables_the_grant_end_to_end(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda _email, token, _origin: delivered.append(token))
    try:
        csrf = _csrf(client)
        body = {"login": "alice", "email": "alice@example.com", "display_name": "Alice",
                "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        _register(client, store, csrf, body)
        verified = client.post("/api/web/v1/auth/verify-email", headers=_csrf(client), json={"token": delivered[-1]})
        _revoke_registration_default(store, verified.json()["account"]["id"])
        client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": "alice", "password": body["password"],
        })

        requested = client.post("/api/web/v1/auth/me/permission-requests", headers=_csrf(client),
                                json={"kind": "api_access", "payload": {"reason": "need api"}})
        assert requested.status_code == 200
        request_id = requested.json()["request"]["id"]
        before = client.get("/api/web/v1/auth/me/permissions").json()
        assert before["grant"]["api_enabled"] is False

        alice_id = store._conn.execute("SELECT id FROM web_accounts WHERE login_key='alice'").fetchone()[0]
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (alice_id,))
            store._conn.commit()
        admin_headers = {"x-hyperagent-runtime-token": "test-admin-token"}
        pending = client.get("/api/web/v1/auth/admin/permission-requests", headers=admin_headers)
        assert pending.status_code == 200
        assert [item["id"] for item in pending.json()["items"]] == [request_id]

        reviewed = client.post(f"/api/web/v1/auth/admin/permission-requests/{request_id}/review",
                               headers={**admin_headers, **_csrf(client)}, json={"approved": True})
        assert reviewed.status_code == 200
        assert reviewed.json()["request"]["status"] == "approved"

        service_requested = client.post("/api/web/v1/auth/me/permission-requests", headers={**admin_headers, **_csrf(client)},
                                        json={"kind": "service_grant", "payload": {"reason": "need agents"}})
        assert service_requested.status_code == 200
        service_request_id = service_requested.json()["request"]["id"]
        service_reviewed = client.post(
            f"/api/web/v1/auth/admin/permission-requests/{service_request_id}/review",
            headers={**admin_headers, **_csrf(client)},
            json={"approved": True, "allowed_agents": ["writer"], "concurrency_limit": 3},
        )
        assert service_reviewed.status_code == 200
        assert service_reviewed.json()["request"]["status"] == "approved"

        # The live grant must reflect approval, which is what the admin form renders.
        grant = client.get(f"/api/web/v1/auth/admin/accounts/{alice_id}/authorization", headers=admin_headers)
        assert grant.status_code == 200
        assert grant.json()["grant"]["api_enabled"] is True
        assert grant.json()["grant"]["service_enabled"] is True
        assert grant.json()["grant"]["allowed_agents"] == ["writer"]
        assert grant.json()["grant"]["concurrency_limit"] == 3
        assert grant.json()["account"]["api_enabled"] is True
        after = client.get("/api/web/v1/auth/me/permissions").json()
        assert after["grant"]["api_enabled"] is True
        assert after["requests"][0]["status"] == "approved"
        assert client.get("/api/web/v1/auth/admin/permission-requests", headers=admin_headers).json()["items"] == []

        saved = client.put(f"/api/web/v1/auth/admin/accounts/{alice_id}/authorization",
                           headers={**admin_headers, **_csrf(client)},
                           json={"api_enabled": True, "service_enabled": True, "allowed_agents": ["analyst"], "allowed_models": [], "concurrency_limit": 4})
        assert saved.status_code == 200
        assert saved.json()["grant"]["service_enabled"] is True
        assert saved.json()["grant"]["monthly_quota_fen"] == 0
        assert saved.json()["grant"]["subscription_period_kind"] == "none"
        assert saved.json()["grant"]["subscription_period_quota_fen"] == 0
        permissions = client.get("/api/web/v1/auth/me/permissions").json()
        assert permissions["effective"]["service_grant"] is True
        assert permissions["grant"]["subscription_period_kind"] == "none"
        assert "monthly_quota" not in permissions["grant"]

        revoked = client.put(f"/api/web/v1/auth/admin/accounts/{alice_id}/authorization",
                             headers={**admin_headers, **_csrf(client)},
                             json={"api_enabled": False, "service_enabled": False, "allowed_agents": [], "allowed_models": [], "concurrency_limit": 1})
        assert revoked.status_code == 200
        cleared = client.get("/api/web/v1/auth/me/permissions").json()
        assert cleared["effective"] == {"api_access": False, "service_grant": False}
        assert cleared["requests"] == []
        reapply = client.post("/api/web/v1/auth/me/permission-requests", headers=_csrf(client),
                              json={"kind": "api_access", "payload": {"reason": "after revoke"}})
        assert reapply.status_code == 200
        assert reapply.json()["request"]["status"] == "pending"
    finally:
        client.close()
        store.close()


def test_approving_all_agents_with_default_limits_is_valid(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda _email, token, _origin: delivered.append(token))
    try:
        registration = {"login": "all-agents", "email": "all-agents@example.com", "display_name": "All Agents",
                       "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        _register(client, store, _csrf(client), registration)
        verified = client.post("/api/web/v1/auth/verify-email", headers=_csrf(client), json={"token": delivered[-1]})
        _revoke_registration_default(store, verified.json()["account"]["id"])
        client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": registration["login"], "password": registration["password"],
        })
        requested = client.post("/api/web/v1/auth/me/permission-requests", headers=_csrf(client),
                                json={"kind": "service_grant", "payload": {"reason": "need all agents"}})
        assert requested.status_code == 200

        account_id = requested.json()["request"]["account_id"]
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account_id,))
            store._conn.commit()
        admin_headers = {"x-hyperagent-runtime-token": "test-admin-token"}
        reviewed = client.post(
            f"/api/web/v1/auth/admin/permission-requests/{requested.json()['request']['id']}/review",
            headers={**admin_headers, **_csrf(client)},
            json={"approved": True, "all_agents": True, "allowed_agents": [], "allowed_models": [],
                  "concurrency_limit": 1},
        )
        assert reviewed.status_code == 200, reviewed.text
        grant = client.get(f"/api/web/v1/auth/admin/accounts/{account_id}/authorization", headers=admin_headers)
        assert grant.status_code == 200
        assert grant.json()["grant"]["all_agents"] is True
        assert grant.json()["grant"]["allowed_agents"] == []
    finally:
        client.close()
        store.close()


def test_permission_review_ignores_stale_form_fields(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda _email, token, _origin: delivered.append(token))
    try:
        registration = {"login": "stale-fields", "email": "stale-fields@example.com", "display_name": "Stale Fields",
                       "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        _register(client, store, _csrf(client), registration)
        verified = client.post("/api/web/v1/auth/verify-email", headers=_csrf(client), json={"token": delivered[-1]})
        _revoke_registration_default(store, verified.json()["account"]["id"])
        client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": registration["login"], "password": registration["password"],
        })
        requested = client.post("/api/web/v1/auth/me/permission-requests", headers=_csrf(client),
                                json={"kind": "service_grant", "payload": {"reason": "request"}})
        account_id = requested.json()["request"]["account_id"]
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account_id,))
            store._conn.commit()
        reviewed = client.post(
            f"/api/web/v1/auth/admin/permission-requests/{requested.json()['request']['id']}/review",
            headers={"x-hyperagent-runtime-token": "test-admin-token", **_csrf(client)},
            json={"approved": True, "all_agents": True, "allowed_agents": [], "allowed_models": [],
                  "concurrency_limit": 1, "service_enabled": True},
        )
        assert reviewed.status_code == 200, reviewed.text
    finally:
        client.close()
        store.close()


def test_mobile_voice_input_requires_ownership_csrf_and_cleans_temporary_audio(tmp_path, monkeypatch):
    from app.attachments import voice_input
    from app.attachments.transcription import TranscriptionResult

    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "projects" / "alice"
    project_root.mkdir(parents=True)
    project = runtime.open_project(str(project_root))
    conversation = runtime.create_conversation(project.id)
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity, public_origin=ORIGIN, secure_cookies=False,
        runtime_store=runtime, web_config=SimpleNamespace(project_root=tmp_path / "projects"),
    ))
    files = {"file": ("voice.m4a", b"voice", "audio/mp4")}
    route = f"/api/web/v1/conversations/{conversation.id}/voice-transcriptions"
    checked_paths = []
    def validate(path, filename):
        assert filename == "voice.m4a"
        assert path.read_bytes() == b"voice"
        checked_paths.append(path)
        return "audio/mp4", 5
    calls = []
    def transcribe(**kwargs):
        calls.append(kwargs)
        return TranscriptionResult(text="转写文字", segments=[], model="asr")
    monkeypatch.setattr(voice_input, "validate_audio_video", validate)
    monkeypatch.setattr(voice_input, "media_duration_milliseconds", lambda _path: 1000)
    monkeypatch.setattr(voice_input, "scan_file", lambda path: None)
    monkeypatch.setattr(voice_input, "transcribe_audio", transcribe)
    monkeypatch.setenv("TEST_VOICE_INPUT_KEY", "test-key")
    profile = {"model": "asr", "base_url": "https://asr.example/v1", "api_key_env": "TEST_VOICE_INPUT_KEY"}
    monkeypatch.setattr(runtime, "active_audio_transcription_profile", lambda: profile)
    with TestClient(app) as client:
        assert client.post(route, files=files).status_code == 401
        alice_id = _active_account(identity, client)
        headers = _csrf(client)
        assert client.post(route, headers=headers, files=files).status_code == 404
        identity.set_project_owner(project.id, alice_id)
        identity.set_billing_prices(
            100, 200, web_search_price_fen_per_1000_calls=0, web_fetch_price_fen_per_1000_calls=0,
            web_research_price_fen_per_call=0,
            audio_price_fen_per_minute=60, video_price_fen_per_100_frames=0, ocr_price_fen_per_page=0,
            actor_account_id=alice_id,
        )
        identity.adjust_account_balance(alice_id, 100, actor_account_id=alice_id, note="voice test")
        assert client.post(route, files=files).status_code == 403
        result = client.post(route, headers=headers, files=files)
        assert result.status_code == 200, result.text
        assert result.json() == {"text": "转写文字"}
        assert len(calls) == 1 and calls[0]["api_key"] == "test-key"
        assert all(not path.exists() for path in checked_paths)
        assert runtime.attachment_bytes_for_conversation(conversation.id) == 0
        assert client.post(route, headers=headers, files={"file": ("video.mp4", b"data", "video/mp4")}).status_code == 400
        monkeypatch.setattr(voice_input, "MAX_VOICE_BYTES", 3)
        assert client.post(route, headers=headers, files=files).status_code == 400
        monkeypatch.setattr(voice_input, "MAX_VOICE_BYTES", 16 * 1024 * 1024)
        def fail(**kwargs):
            raise RuntimeError("provider_timeout")
        monkeypatch.setattr(voice_input, "transcribe_audio", fail)
        assert client.post(route, headers=headers, files=files).status_code == 502
        assert all(not path.exists() for path in checked_paths)
        monkeypatch.setattr(runtime, "active_audio_transcription_profile", lambda: None)
        assert client.post(route, headers=headers, files=files).status_code == 400
    identity.close()
    runtime.close()


@pytest.mark.parametrize('trigger', ['billing', 'poll'])
def test_payment_fallback_reconciles_hidden_paid_orders_for_current_account(tmp_path, monkeypatch, trigger):
    import app.web_auth as module
    monkeypatch.setenv('HYPERAGENT_PAYHYDRO_API_KEY', 'test-payment-key')
    store, client = _client(tmp_path)
    try:
        other_id = _active_account(store, client, login='other-payer')
        other_order = store.create_payment_order(other_id,100)
        store.attach_gateway_payment(other_id,other_order['id'],'OTHER','url','qr')
        account_id = _active_account(store, client, login='fallback-payer')
        plan = store.save_subscription_plan(plan_id=None,name='Recovered',price_fen=100,monthly_quota_fen=1000,period_kind='day',period_quota_fen=100,active=True,actor_account_id=account_id)
        older = store.create_payment_order(account_id,100,product_kind='subscription',subscription_plan_id=plan['id'])
        store.attach_gateway_payment(account_id,older['id'],'OLDER-PAID','url','qr')
        newer = store.create_payment_order(account_id,500)
        store.attach_gateway_payment(account_id,newer['id'],'NEWER-PENDING','url','qr')
        seen=[]
        def query(url, **kwargs):
            number=kwargs['params']['order_no'];seen.append(number)
            assert number != 'OTHER'
            data={'status':'pending'} if number=='NEWER-PENDING' else {'status':'paid','amount':100,'attach':older['id']}
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'success':True,'order':data})
        monkeypatch.setattr(module.httpx,'get',query)
        url='/api/web/v1/auth/me/billing' if trigger=='billing' else f"/api/web/v1/auth/me/billing/top-up/{newer['id']}"
        result=client.get(url)
        assert result.status_code == 200,result.text
        assert store.payment_order(account_id,older['id'])['status'] == 'paid'
        assert store.payment_order(account_id,newer['id'])['status'] == 'pending'
        assert store.payment_order(other_id,other_order['id'])['status'] == 'pending'
        assert store.billing_account(account_id)['current_subscription']['plan_name'] == 'Recovered'
        assert seen.count('OLDER-PAID') == 1
        assert seen.count('NEWER-PENDING') == 1
        # Repeated billing reads neither duplicate the entitlement nor hammer the gateway.
        client.get('/api/web/v1/auth/me/billing')
        assert seen.count('OLDER-PAID') == 1
        assert store._conn.execute('SELECT COUNT(*) FROM web_account_subscriptions WHERE account_id=?',(account_id,)).fetchone()[0] == 1
    finally:
        client.close();store.close()


def test_payment_fallback_rotates_batches_and_isolates_gateway_failures(tmp_path, monkeypatch):
    import app.web_auth as module
    import httpx
    monkeypatch.setenv('HYPERAGENT_PAYHYDRO_API_KEY','test-payment-key')
    store,client=_client(tmp_path)
    try:
        account_id=_active_account(store,client,login='batch-payer')
        orders=[]
        for n in range(7):
            order=store.create_payment_order(account_id,100)
            store.attach_gateway_payment(account_id,order['id'],f'BATCH-{n}','url','qr')
            orders.append(order)
        ordered=sorted(orders,key=lambda item:item['id'])
        failed_id=ordered[0]['id']; paid_id=ordered[1]['id']
        by_number={f'BATCH-{n}':order for n,order in enumerate(orders)}
        seen=[]
        def query(url,**kwargs):
            order=by_number[kwargs['params']['order_no']];seen.append(order['id'])
            if order['id']==failed_id:raise httpx.ConnectError('gateway offline')
            data={'status':'paid','amount':100,'attach':paid_id} if order['id']==paid_id else {'status':'pending'}
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'success':True,'order':data})
        monkeypatch.setattr(module.httpx,'get',query)
        clock=[100.0]
        monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
        for _ in range(4):
            result=client.get('/api/web/v1/auth/me/billing')
            assert result.status_code == 200,result.text
            clock[0]+=11
        assert set(seen)=={order['id'] for order in orders}
        assert seen.count(failed_id)>=2
        assert store.payment_order(account_id,paid_id)['status']=='paid'
        assert store.billing_account(account_id)['balance_units']==100_000_000
    finally:
        client.close();store.close()


def test_billing_sends_local_snapshot_before_slow_gateway_reconciliation(tmp_path, monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    import app.web_auth as module

    monkeypatch.setenv("HYPERAGENT_PAYHYDRO_API_KEY", "test-payment-key")
    store, client = _client(tmp_path)
    released = threading.Event()
    response_sent = threading.Event()
    gateway_started = threading.Event()
    try:
        account_id = _active_account(store, client, login="fast-billing")
        order = store.create_payment_order(account_id, 100)
        store.attach_gateway_payment(account_id, order["id"], "SLOW-PAID", "url", "qr")
        def query(url, **kwargs):
            gateway_started.set()
            assert released.wait(5), "test did not release gateway"
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
                "success": True, "order": {"status": "paid", "amount": 100, "attach": order["id"]},
            })
        monkeypatch.setattr(module.httpx, "get", query)
        base_app = client.app
        response_times = []
        async def observed_app(scope, receive, send):
            async def observed_send(message):
                await send(message)
                if message["type"] == "http.response.body" and not message.get("more_body"):
                    response_times.append(time.perf_counter())
                    response_sent.set()
            await base_app(scope, receive, observed_send)
        with TestClient(observed_app) as observed, ThreadPoolExecutor() as executor:
            observed.cookies.update(client.cookies)
            started = time.perf_counter()
            pending = executor.submit(observed.get, "/api/web/v1/auth/me/billing")
            try:
                assert response_sent.wait(2), "billing response waited on payment gateway"
                assert gateway_started.wait(2)
                assert not pending.done(), "gateway should still be blocked after response was sent"
            finally:
                released.set()
            result = pending.result(timeout=5)
            assert result.status_code == 200
            assert result.json()["balance_units"] == 0
            assert store.billing_account(account_id)["balance_units"] == 100_000_000
            print(f"Local billing response sent in {(response_times[0] - started) * 1000:.1f} ms before gateway completed")
    finally:
        released.set()
        client.close()
        store.close()


def test_billing_history_pagination_is_consistent_and_account_scoped(tmp_path):
    store, client = _client(tmp_path)
    try:
        account_id = _active_account(store, client, login="history-payer", role="admin")
        for n in range(63):
            store.adjust_account_balance(account_id, 100, actor_account_id=account_id, note=f"history-{n:02d}")
        first = client.get("/api/web/v1/auth/me/billing").json()
        assert first["transactions_pagination"] == {"page": 1, "page_size": 10, "total": 63, "pages": 7}
        assert len(first["transactions"]) == 10
        seen = []
        for page in range(1, 8):
            user = client.get(f"/api/web/v1/auth/me/billing?page={page}")
            admin = client.get(f"/api/web/v1/auth/admin/accounts/{account_id}/billing?page={page}", headers={"x-hyperagent-runtime-token": "test-admin-token"})
            assert user.status_code == admin.status_code == 200
            assert user.json()["transactions"] == admin.json()["transactions"]
            assert user.json()["transactions_pagination"] == admin.json()["transactions_pagination"]
            seen.extend(row["id"] for row in user.json()["transactions"])
        assert len(seen) == len(set(seen)) == 63
        last = client.get("/api/web/v1/auth/me/billing?page=999").json()
        assert last["transactions_pagination"]["page"] == 7
        assert len(last["transactions"]) == 3
        assert client.get("/api/web/v1/auth/me/billing?page=0").status_code == 422
        other_id = _active_account(store, client, login="history-other")
        other = client.get("/api/web/v1/auth/me/billing?page=7").json()
        assert other["transactions"] == []
        assert other["transactions_pagination"] == {"page": 1, "page_size": 10, "total": 0, "pages": 1}
        denied = client.get(f"/api/web/v1/auth/admin/accounts/{account_id}/billing?page=7")
        assert denied.status_code == 403
    finally:
        client.close()
        store.close()


@pytest.mark.parametrize("note_fields", [{}, {"note": ""}, {"note": "   "}])
def test_admin_balance_adjustment_reason_is_optional(tmp_path, note_fields):
    store, client = _client(tmp_path)
    try:
        account_id = _active_account(store, client, login="optional-reason", role="admin")
        response = client.post(
            f"/api/web/v1/auth/admin/accounts/{account_id}/billing/adjust",
            headers={**_csrf(client), "x-hyperagent-runtime-token": "test-admin-token"},
            json={"amount_fen": 100, **note_fields},
        )
        assert response.status_code == 200, response.text
        assert response.json()["balance_units"] == 100_000_000
        assert response.json()["transactions"][0]["note"] == "管理员调整余额"
        assert store._conn.execute("SELECT COUNT(*) FROM web_audit_events WHERE account_id=? AND action='billing.balance.adjust'", (account_id,)).fetchone()[0] == 1
    finally:
        client.close()
        store.close()
