from __future__ import annotations

from app.web_identity import WebIdentityStore
from app.web_mfa import MfaSecretCipher, totp_code, verify_totp_code


def _admin(store: WebIdentityStore):
    account = store.bootstrap_admin(
        login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
    )
    assert account is not None
    return account


def test_totp_matches_rfc_vector_and_accepts_adjacent_window():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp_code(secret, timestamp=59) == "287082"
    assert verify_totp_code(secret, "287082", timestamp=59)
    assert verify_totp_code(secret, totp_code(secret, timestamp=60), timestamp=90)
    assert not verify_totp_code(secret, "000000", timestamp=59)


def test_mfa_secret_is_encrypted_and_key_is_outside_web_data_dir(tmp_path):
    database = tmp_path / "web" / "identity.sqlite3"
    cipher = MfaSecretCipher(database)
    encrypted = cipher.encrypt("JBSWY3DPEHPK3PXP")
    assert encrypted != "JBSWY3DPEHPK3PXP"
    assert cipher.decrypt(encrypted) == "JBSWY3DPEHPK3PXP"
    assert cipher.key_path == tmp_path / ".web-web-mfa.key"
    assert cipher.key_path.exists()
    assert not (database.parent / ".web-web-mfa.key").exists()


def test_admin_mfa_enrollment_login_recovery_code_is_one_time(tmp_path):
    store = WebIdentityStore(tmp_path / "web" / "identity.sqlite3")
    try:
        account = _admin(store)
        enrollment = store.begin_mfa_enrollment(account.id, actor_account_id=account.id)
        assert len(enrollment["recovery_codes"]) == 10
        assert store.mfa_status(account.id) is False
        assert store.confirm_mfa_enrollment(
            account.id, code=totp_code(enrollment["secret"]), actor_account_id=account.id
        ) is None
        assert store.mfa_status(account.id) is True

        account_result, session, challenge = store.authenticate_for_login(
            login="admin", password="admin-password-123"
        )
        assert account_result.mfa_enabled is True
        assert session is None and challenge
        assert store.complete_mfa_login(challenge, "000000") is None
        logged_in, session_token = store.complete_mfa_login(challenge, enrollment["recovery_codes"][0])
        assert logged_in.id == account.id and session_token
        assert store.complete_mfa_login(challenge, enrollment["recovery_codes"][0]) is None

        account_result, _, second_challenge = store.authenticate_for_login(
            login="admin", password="admin-password-123"
        )
        assert account_result.mfa_enabled is True and second_challenge
        assert store.complete_mfa_login(second_challenge, totp_code(enrollment["secret"])) is not None
    finally:
        store.close()


def test_corrupt_recovery_code_data_fails_closed(tmp_path):
    store = WebIdentityStore(tmp_path / "identity.sqlite3")
    try:
        account = _admin(store)
        enrollment = store.begin_mfa_enrollment(account.id, actor_account_id=account.id)
        store.confirm_mfa_enrollment(account.id, code=totp_code(enrollment["secret"]), actor_account_id=account.id)
        with store._lock:
            store._conn.execute(
                "UPDATE web_accounts SET mfa_recovery_code_hashes=? WHERE id=?",
                ("{not-json", account.id),
            )
            store._conn.commit()
        _, _, challenge = store.authenticate_for_login(login="admin", password="admin-password-123")
        assert challenge
        assert store.complete_mfa_login(challenge, "not-a-valid-code") is None
    finally:
        store.close()


def test_mfa_disable_removes_secret_and_recovery_hashes(tmp_path):
    store = WebIdentityStore(tmp_path / "identity.sqlite3")
    try:
        account = _admin(store)
        enrollment = store.begin_mfa_enrollment(account.id, actor_account_id=account.id)
        store.confirm_mfa_enrollment(account.id, code=totp_code(enrollment["secret"]), actor_account_id=account.id)
        store.disable_mfa(account.id, code=totp_code(enrollment["secret"]), actor_account_id=account.id)
        assert store.mfa_status(account.id) is False
        row = store._conn.execute(
            "SELECT mfa_secret_ciphertext,mfa_recovery_code_hashes FROM web_accounts WHERE id=?", (account.id,)
        ).fetchone()
        assert row[0] is None and row[1] == "[]"
        assert store.authenticate_for_login(login="admin", password="admin-password-123")[1] is not None
    finally:
        store.close()
