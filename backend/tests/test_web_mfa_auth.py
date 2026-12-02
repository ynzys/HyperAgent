from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web_auth import create_web_auth_router
from app.web_identity import WebIdentityStore
from app.web_mfa import totp_code


ORIGIN = "http://testserver"


def _csrf(client: TestClient) -> dict[str, str]:
    response = client.get("/api/web/v1/auth/csrf")
    assert response.status_code == 200
    return {"origin": ORIGIN, "x-hyperagent-csrf": response.json()["csrf_token"]}


def test_admin_mfa_api_requires_password_and_supports_challenge_login(tmp_path):
    store = WebIdentityStore(tmp_path / "identity.sqlite3")
    admin = store.bootstrap_admin(
        login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
    )
    assert admin is not None
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(store, public_origin=ORIGIN, secure_cookies=False))
    client = TestClient(app)
    try:
        csrf = _csrf(client)
        assert client.post(
            "/api/web/v1/auth/login", headers=csrf, json={"login": "admin", "password": "wrong"}
        ).status_code == 401
        login = client.post(
            "/api/web/v1/auth/login", headers=csrf, json={"login": "admin", "password": "admin-password-123"}
        )
        assert login.status_code == 200 and login.json()["account"]["mfa_enabled"] is False
        assert client.post("/api/web/v1/auth/admin/mfa/enroll", headers=csrf, json={"password": "wrong"}).status_code == 403
        enrollment = client.post(
            "/api/web/v1/auth/admin/mfa/enroll", headers=csrf, json={"password": "admin-password-123"}
        )
        assert enrollment.status_code == 200
        secret = enrollment.json()["secret"]
        assert enrollment.json()["otpauth_uri"].startswith("otpauth://totp/")
        confirmed = client.post(
            "/api/web/v1/auth/admin/mfa/confirm", headers=csrf, json={"code": totp_code(secret)}
        )
        assert confirmed.status_code == 200

        login = client.post(
            "/api/web/v1/auth/login", headers=_csrf(client), json={"login": "admin", "password": "admin-password-123"}
        )
        assert login.status_code == 200
        challenge = login.json()["challenge_token"]
        assert login.json()["mfa_required"] is True
        assert client.post(
            "/api/web/v1/auth/login/mfa", headers=_csrf(client), json={"challenge_token": challenge, "code": "000000"}
        ).status_code == 401
        completed = client.post(
            "/api/web/v1/auth/login/mfa", headers=_csrf(client), json={"challenge_token": challenge, "code": totp_code(secret)}
        )
        assert completed.status_code == 200
        assert completed.json()["account"]["mfa_enabled"] is True
        assert client.get("/api/web/v1/auth/admin/mfa").json() == {"enabled": True}

        disabled = client.post(
            "/api/web/v1/auth/admin/mfa/disable", headers=_csrf(client),
            json={"password": "admin-password-123", "code": totp_code(secret)},
        )
        assert disabled.status_code == 200
        login = client.post(
            "/api/web/v1/auth/login", headers=_csrf(client), json={"login": "admin", "password": "admin-password-123"}
        )
        assert login.status_code == 200 and "account" in login.json()
    finally:
        client.close()
        store.close()
