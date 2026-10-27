from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web_auth import RegistrationEmailSender, SlidingWindowLimiter, SmtpDeliveryError, create_web_auth_router
from app.web_identity import WebIdentityStore
from app.env_store import LocalEnvStore


ORIGIN = "http://testserver"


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


def _csrf(client: TestClient) -> dict[str, str]:
    response = client.get("/api/web/v1/auth/csrf")
    assert response.status_code == 200
    return {
        "origin": ORIGIN,
        "x-hydroagent-csrf": response.json()["csrf_token"],
    }


def test_registration_verification_login_and_logout_cookie_lifecycle(tmp_path):
    delivered = {}

    def send(email, token, origin):
        delivered.update(email=email, token=token, origin=origin)

    store, client = _client(tmp_path, mailer=send)
    try:
        headers = _csrf(client)
        registration = client.post("/api/web/v1/auth/register", headers=headers, json={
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
        assert verify.json()["account"]["api_enabled"] is False

        login_headers = _csrf(client)
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "alice", "password": "a-long-test-password"
        })
        assert login.status_code == 200
        assert "hydroagent_dev_session" in login.headers["set-cookie"]
        assert client.cookies.get("hydroagent_dev_session")
        me = client.get("/api/web/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["account"]["id"] == verify.json()["account"]["id"]

        logout_headers = _csrf(client)
        logout = client.post("/api/web/v1/auth/logout", headers=logout_headers)
        assert logout.status_code == 200
        assert client.get("/api/web/v1/auth/me").status_code == 401
    finally:
        client.close()
        store.close()


def test_admin_can_save_smtp_settings_without_reading_password(tmp_path):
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
        login_headers["x-hydroagent-runtime-token"] = "test-admin-token"
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "admin", "password": "admin-password-123",
        })
        assert login.status_code == 200
        settings_headers = _csrf(client)
        settings_headers["x-hydroagent-runtime-token"] = "test-admin-token"
        saved = client.put("/api/web/v1/auth/admin/smtp", headers=settings_headers, json={
            "host": "smtp.163.com", "port": 465, "tls": "implicit",
            "from_address": "admin@example.com", "username": "admin@example.com", "password": "secret-code",
        })
        assert saved.status_code == 200
        assert saved.json()["password_configured"] is True
        assert "secret-code" not in saved.text
        assert env_store.value("HYDROAGENT_WEB_SMTP_HOST") == "smtp.163.com"
        assert env_store.value("HYDROAGENT_WEB_SMTP_PASSWORD") == "secret-code"
    finally:
        client.close()
        store.close()


def test_admin_smtp_save_ignores_readonly_password_configured_field(tmp_path):
    env_store = LocalEnvStore(tmp_path / ".env")
    env_store.set("HYDROAGENT_WEB_SMTP_PASSWORD", "existing-secret")
    store, client = _client(tmp_path, env_store=env_store)
    try:
        pending, token = store.create_pending_account(
            login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
        )
        store.verify_email(token)
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (pending.id,))
        login_headers = _csrf(client)
        login_headers["x-hydroagent-runtime-token"] = "test-admin-token"
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "admin", "password": "admin-password-123",
        })
        assert login.status_code == 200
        settings_headers = _csrf(client)
        settings_headers["x-hydroagent-runtime-token"] = "test-admin-token"
        saved = client.put("/api/web/v1/auth/admin/smtp", headers=settings_headers, json={
            "host": "smtp.163.com", "port": 465, "tls": "implicit",
            "from_address": "admin@example.com", "username": "admin@example.com",
            "password": "", "password_configured": True,
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["password_configured"] is True
        assert env_store.value("HYDROAGENT_WEB_SMTP_PASSWORD") == "existing-secret"
    finally:
        client.close()
        store.close()

def test_registration_smtp_failure_is_safe_and_rolls_back_pending_account(tmp_path):
    class FailingMailer:
        def __call__(self, _email, _token, _origin):
            raise SmtpDeliveryError("authentication")

    store, client = _client(tmp_path, mailer=FailingMailer())
    try:
        response = client.post("/api/web/v1/auth/register", headers=_csrf(client), json={
            "login": "alice", "email": "alice@example.com", "display_name": "Alice",
            "password": "a-long-test-password", "password_confirm": "a-long-test-password",
        })
        assert response.status_code == 503
        assert "authorization code" in response.json()["detail"]
        assert "alice@example.com" not in response.text
        assert store._conn.execute("SELECT COUNT(*) FROM web_accounts").fetchone()[0] == 0
    finally:
        client.close()
        store.close()

def test_registration_requires_matching_password_confirmation(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda email, token, origin: delivered.append(token))
    try:
        response = client.post("/api/web/v1/auth/register", headers=_csrf(client), json={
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

def test_registration_duplicate_is_generic_and_verification_token_is_one_use(tmp_path):
    delivered = []
    store, client = _client(tmp_path, mailer=lambda email, token, origin: delivered.append(token))
    try:
        headers = _csrf(client)
        body = {"login": "alice", "email": "alice@example.com", "display_name": "Alice", "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        first = client.post("/api/web/v1/auth/register", headers=headers, json=body)
        second = client.post("/api/web/v1/auth/register", headers=headers, json=body)
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert len(delivered) == 1
        verify = client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered[0]})
        assert verify.status_code == 200
        replay = client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered[0]})
        assert replay.status_code == 400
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
        client.post("/api/web/v1/auth/register", headers=headers, json=registration)
        client.post("/api/web/v1/auth/verify-email", headers=headers, json={"token": delivered[-1][1]})
        login_headers = _csrf(client)
        login = client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "alice", "password": registration["password"],
        })
        assert login.status_code == 200
        old_session = client.cookies.get("hydroagent_dev_session")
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


def test_csrf_requires_double_submit_and_exact_origin(tmp_path):
    store, client = _client(tmp_path, mailer=lambda *_: None)
    try:
        body = {"login": "alice", "email": "alice@example.com", "display_name": "Alice", "password": "a-long-test-password", "password_confirm": "a-long-test-password"}
        missing = client.post("/api/web/v1/auth/register", json=body)
        assert missing.status_code == 403
        headers = _csrf(client)
        headers["origin"] = "https://attacker.example"
        rejected = client.post("/api/web/v1/auth/register", headers=headers, json=body)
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
        assert "hydroagent_dev_csrf" in first.headers["set-cookie"]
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
        "HYDROAGENT_WEB_SMTP_HOST": "mail.example",
        "HYDROAGENT_WEB_SMTP_FROM": "noreply@example.com",
        "HYDROAGENT_WEB_SMTP_TLS": "implicit",
    })
    sender.send_verification("alice@example.com", "verify-token", "https://hydroagent.example")
    sender.send_password_reset("alice@example.com", "reset-token", "https://hydroagent.example")

    assert "Verify your HydroAgent account" in messages[0]["Subject"]
    assert "https://hydroagent.example/#/verify-email?token=verify-token" in messages[0].get_content()
    assert "Reset your HydroAgent password" in messages[1]["Subject"]
    assert "https://hydroagent.example/#/reset-password?token=reset-token" in messages[1].get_content()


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
    monkeypatch.setenv("HYDROAGENT_WEB_SMTP_HOST", "smtp.163.com")
    monkeypatch.setenv("HYDROAGENT_WEB_SMTP_PORT", "465")
    monkeypatch.setenv("HYDROAGENT_WEB_SMTP_TLS", "implicit")
    monkeypatch.setenv("HYDROAGENT_WEB_SMTP_USERNAME", "admin@example.com")
    monkeypatch.setenv("HYDROAGENT_WEB_SMTP_PASSWORD", "secret-code")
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
        login_headers["x-hydroagent-runtime-token"] = "test-admin-token"
        assert client.post("/api/web/v1/auth/login", headers=login_headers, json={
            "login": "admin", "password": "admin-password-123",
        }).status_code == 200
        headers = _csrf(client)
        headers["x-hydroagent-runtime-token"] = "test-admin-token"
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
        client.post("/api/web/v1/auth/register", headers=csrf, json=body)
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
        client.post("/api/web/v1/auth/register", headers=csrf, json=body)
        client.post("/api/web/v1/auth/verify-email", headers=csrf, json={"token": delivered[-1]})
        account_id = store._conn.execute("SELECT id FROM web_accounts WHERE login_key='admin'").fetchone()[0]
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account_id,))
        client.post("/api/web/v1/auth/login", headers=_csrf(client), json={
            "login": "admin", "password": body["password"],
        })

        denied = client.get("/api/web/v1/auth/admin/accounts", headers={"x-hydroagent-runtime-token": "wrong"})
        assert denied.status_code == 403
        listed = client.get("/api/web/v1/auth/admin/accounts", headers={"x-hydroagent-runtime-token": "test-admin-token"})
        assert listed.status_code == 200
        assert listed.json()["items"][0]["role"] == "admin"

        missing_reauth = client.put("/api/web/v1/auth/admin/accounts/fake/status", headers={
            "x-hydroagent-runtime-token": "test-admin-token",
        }, json={"status": "deleting"})
        assert missing_reauth.status_code == 422
        last_admin = client.put(f"/api/web/v1/auth/admin/accounts/{account_id}/status", headers={
            "x-hydroagent-runtime-token": "test-admin-token",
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
        client.post("/api/web/v1/auth/register", headers=csrf, json=body)
        client.post("/api/web/v1/auth/verify-email", headers=_csrf(client), json={"token": delivered[-1]})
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
        admin_headers = {"x-hydroagent-runtime-token": "test-admin-token"}
        pending = client.get("/api/web/v1/auth/admin/permission-requests", headers=admin_headers)
        assert pending.status_code == 200
        assert [item["id"] for item in pending.json()["items"]] == [request_id]

        reviewed = client.post(f"/api/web/v1/auth/admin/permission-requests/{request_id}/review",
                               headers={**admin_headers, **_csrf(client)}, json={"approved": True})
        assert reviewed.status_code == 200
        assert reviewed.json()["request"]["status"] == "approved"

        # The live grant must reflect approval, which is what the admin form renders.
        grant = client.get(f"/api/web/v1/auth/admin/accounts/{alice_id}/authorization", headers=admin_headers)
        assert grant.status_code == 200
        assert grant.json()["grant"]["api_enabled"] is True
        assert grant.json()["grant"]["service_enabled"] is False
        assert grant.json()["account"]["api_enabled"] is True
        after = client.get("/api/web/v1/auth/me/permissions").json()
        assert after["grant"]["api_enabled"] is True
        assert after["requests"][0]["status"] == "approved"
        assert client.get("/api/web/v1/auth/admin/permission-requests", headers=admin_headers).json()["items"] == []

        saved = client.put(f"/api/web/v1/auth/admin/accounts/{alice_id}/authorization",
                           headers={**admin_headers, **_csrf(client)},
                           json={"api_enabled": True, "service_enabled": True, "allowed_agents": ["analyst"], "allowed_models": [], "monthly_quota": 250, "concurrency_limit": 4})
        assert saved.status_code == 200
        assert saved.json()["grant"]["service_enabled"] is True
        permissions = client.get("/api/web/v1/auth/me/permissions").json()
        assert permissions["effective"]["service_grant"] is True
        assert permissions["grant"]["monthly_quota"] == 250

        revoked = client.put(f"/api/web/v1/auth/admin/accounts/{alice_id}/authorization",
                             headers={**admin_headers, **_csrf(client)},
                             json={"api_enabled": False, "service_enabled": False, "allowed_agents": [], "allowed_models": [], "monthly_quota": 0, "concurrency_limit": 1})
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
