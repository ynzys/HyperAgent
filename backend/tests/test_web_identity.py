from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from app.web_identity import IdentityError, WebIdentityStore, hash_password, verify_password


def test_registration_stores_only_password_and_action_token_hashes(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    store = WebIdentityStore(path)
    try:
        account, token = store.create_pending_account(
            login="  Alice ", email="Alice@Example.com", display_name=" Alice A ", password="a-long-password-123"
        )
        assert account.login_key == "alice"
        assert account.email == "alice@example.com"
        assert account.status == "pending_email"
        assert store.authenticate(login="alice", password="a-long-password-123") is None
        conn = sqlite3.connect(path)
        try:
            password_hash = conn.execute("SELECT password_hash FROM web_accounts").fetchone()[0]
            token_hash = conn.execute("SELECT token_hash FROM account_action_tokens").fetchone()[0]
        finally:
            conn.close()
        assert password_hash.startswith("$argon2id$")
        assert password_hash != "a-long-password-123"
        assert token_hash != token
        assert store.audit_count(account.id) == 1
    finally:
        store.close()


def test_verification_token_is_single_use_and_creates_secure_session(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        pending, verification_token = store.create_pending_account(
            login="bob", email="bob@example.com", display_name="Bob", password="another-long-password"
        )
        active = store.verify_email(verification_token)
        assert active.id == pending.id
        assert active.status == "active"
        assert active.email_verified_at
        with pytest.raises(IdentityError, match="invalid or expired"):
            store.verify_email(verification_token)

        result = store.authenticate(login="BOB", password="another-long-password")
        assert result is not None
        account, session_token = result
        assert account.id == active.id
        assert len(session_token) >= 32
        assert store.account_for_session(session_token).id == active.id
        assert store.revoke_session(session_token) is True
        assert store.account_for_session(session_token) is None
        assert store.revoke_session(session_token) is False
        assert store.audit_count(active.id) == 2
    finally:
        store.close()


def test_expired_verification_and_idle_sessions_are_rejected(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _account, token = store.create_pending_account(
            login="carol", email="carol@example.com", display_name="Carol", password="a-different-long-password"
        )
        with store._lock:
            store._conn.execute(
                "UPDATE account_action_tokens SET expires_at=?",
                ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(),),
            )
        with pytest.raises(IdentityError, match="invalid or expired"):
            store.verify_email(token)

        _pending, token = store.create_pending_account(
            login="dana", email="dana@example.com", display_name="Dana", password="yet-another-long-password"
        )
        account = store.verify_email(token)
        _account, session = store.authenticate(login="dana", password="yet-another-long-password")
        with store._lock:
            store._conn.execute(
                "UPDATE auth_sessions SET last_interaction_at=? WHERE account_id=?",
                ((datetime.now(UTC) - timedelta(minutes=31)).isoformat(), account.id),
            )
        assert store.account_for_session(session) is None
    finally:
        store.close()


@pytest.mark.parametrize("password", ["short", "x" * 129])
def test_password_length_is_bounded(password):
    with pytest.raises(IdentityError):
        hash_password(password)


def test_password_verification_handles_bad_hash_without_leaking_errors():
    password_hash = hash_password("correct-horse-battery-staple")
    assert verify_password(password_hash, "correct-horse-battery-staple")
    assert not verify_password(password_hash, "wrong-password")
    assert not verify_password("not-a-hash", "wrong-password")
