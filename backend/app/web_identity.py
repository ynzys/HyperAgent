"""Isolated persistence primitives for Web account identity.

This module is deliberately not wired into HTTP routes yet. It keeps Web
authentication state outside the desktop Foundation schema and exposes only
hashed action/session tokens and Argon2id password verification.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


_PASSWORD_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1)
_LOGIN_KEY_RE = re.compile(r"^[^\s@]{1,64}$")
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_ACTION_TOKEN_TTL = timedelta(hours=24)
_SESSION_TTL = timedelta(hours=8)
_SESSION_IDLE_TTL = timedelta(minutes=30)


class IdentityError(ValueError):
    """Invalid identity input or an unavailable identity transition."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def digest_token(token: str) -> str:
    """Return a one-way digest for storing a bearer/action token."""
    return _token_digest(token)


def normalize_login(value: str) -> str:
    normalized = value.strip().casefold()
    if not _LOGIN_KEY_RE.fullmatch(normalized):
        raise IdentityError("Login must be 1–64 non-space characters")
    return normalized


def normalize_email(value: str) -> str:
    normalized = value.strip().casefold()
    if len(normalized) > 254 or not _EMAIL_RE.fullmatch(normalized):
        raise IdentityError("A valid email address is required")
    return normalized


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise IdentityError("Password must be between 12 and 128 characters")
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class WebAccount:
    id: str
    login_key: str
    email: str
    display_name: str
    status: str
    role: str
    email_verified_at: str | None


class WebIdentityStore:
    """Web-only SQLite store with independent schema versioning."""

    SCHEMA_VERSION = 1

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._migrate()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _migrate(self) -> None:
        with self._lock:
            self._conn.execute("CREATE TABLE IF NOT EXISTS web_schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            version_row = self._conn.execute("SELECT MAX(version) FROM web_schema_migrations").fetchone()
            version = int(version_row[0] or 0)
            if version > self.SCHEMA_VERSION:
                raise RuntimeError("Web identity schema is newer than this application supports")
            if version == self.SCHEMA_VERSION:
                return
            self._conn.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS web_accounts (
                    id TEXT PRIMARY KEY,
                    login_key TEXT NOT NULL UNIQUE,
                    email TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending_email','active','disabled','deleting')),
                    role TEXT NOT NULL CHECK(role IN ('user','admin')) DEFAULT 'user',
                    api_enabled INTEGER NOT NULL DEFAULT 0 CHECK(api_enabled IN (0,1)),
                    authz_revision INTEGER NOT NULL DEFAULT 1,
                    email_verified_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_action_tokens (
                    token_hash TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                    purpose TEXT NOT NULL CHECK(purpose IN ('verify_email','password_reset')),
                    expires_at TEXT NOT NULL,
                    consumed_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_action_tokens_account ON account_action_tokens(account_id,purpose);
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    last_interaction_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_auth_sessions_account ON auth_sessions(account_id,revoked_at);
                CREATE TABLE IF NOT EXISTS web_audit_events (
                    id TEXT PRIMARY KEY,
                    actor_account_id TEXT,
                    account_id TEXT,
                    action TEXT NOT NULL,
                    result TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                    VALUES(1,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                COMMIT;
                """
            )

    @staticmethod
    def _account(row: sqlite3.Row) -> WebAccount:
        return WebAccount(
            id=row["id"], login_key=row["login_key"], email=row["email"],
            display_name=row["display_name"], status=row["status"], role=row["role"],
            email_verified_at=row["email_verified_at"],
        )

    def create_pending_account(self, *, login: str, email: str, display_name: str, password: str) -> tuple[WebAccount, str]:
        login_key = normalize_login(login)
        normalized_email = normalize_email(email)
        label = " ".join(display_name.strip().split())
        if not label or len(label) > 120:
            raise IdentityError("Display name must be between 1 and 120 characters")
        password_hash = hash_password(password)
        account_id = str(uuid.uuid4())
        token = secrets.token_urlsafe(32)
        now = _utcnow()
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    "INSERT INTO web_accounts(id,login_key,email,display_name,password_hash,status,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,'pending_email',?,?)",
                    (account_id, login_key, normalized_email, label, password_hash, _stamp(now), _stamp(now)),
                )
                self._conn.execute(
                    "INSERT INTO account_action_tokens(token_hash,account_id,purpose,expires_at,created_at) VALUES(?,?, 'verify_email', ?, ?)",
                    (_token_digest(token), account_id, _stamp(now + _ACTION_TOKEN_TTL), _stamp(now)),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,'account.register','pending_email',?)",
                    (str(uuid.uuid4()), account_id, _stamp(now)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        return self._account(row), token

    def bootstrap_admin(self, *, login: str, email: str, display_name: str, password: str) -> WebAccount | None:
        """Create the first active administrator exactly once.

        This is intended for an explicit deployment bootstrap configuration. Once
        an active administrator exists, later starts are a no-op.
        """
        login_key = normalize_login(login)
        normalized_email = normalize_email(email)
        label = " ".join(display_name.strip().split())
        if not label or len(label) > 120:
            raise IdentityError("Display name must be between 1 and 120 characters")
        password_hash = hash_password(password)
        account_id = str(uuid.uuid4())
        now = _utcnow()
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                existing_admin = self._conn.execute(
                    "SELECT * FROM web_accounts WHERE role='admin' AND status='active' LIMIT 1"
                ).fetchone()
                if existing_admin is not None:
                    self._conn.commit()
                    return None
                self._conn.execute(
                    "INSERT INTO web_accounts(id,login_key,email,display_name,password_hash,status,role,email_verified_at,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,'active','admin',?,?,?)",
                    (account_id, login_key, normalized_email, label, password_hash, _stamp(now), _stamp(now), _stamp(now)),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,'account.bootstrap_admin','success',?)",
                    (str(uuid.uuid4()), account_id, _stamp(now)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        return self._account(row)

    def verify_email(self, token: str) -> WebAccount:
        now = _utcnow()
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT a.* FROM account_action_tokens t JOIN web_accounts a ON a.id=t.account_id "
                    "WHERE t.token_hash=? AND t.purpose='verify_email' AND t.consumed_at IS NULL AND t.expires_at>? AND a.status='pending_email'",
                    (_token_digest(token), _stamp(now)),
                ).fetchone()
                if row is None:
                    raise IdentityError("Verification token is invalid or expired")
                changed = self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? WHERE token_hash=? AND consumed_at IS NULL",
                    (_stamp(now), _token_digest(token)),
                ).rowcount
                if changed != 1:
                    raise IdentityError("Verification token is invalid or expired")
                self._conn.execute(
                    "UPDATE web_accounts SET status='active',email_verified_at=?,updated_at=? WHERE id=? AND status='pending_email'",
                    (_stamp(now), _stamp(now), row["id"]),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,'account.email_verified','success',?)",
                    (str(uuid.uuid4()), row["id"], _stamp(now)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            verified = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (row["id"],)).fetchone()
        return self._account(verified)

    def create_password_reset(self, email: str) -> tuple[WebAccount, str] | None:
        """Create a one-use password reset action for an active account."""
        normalized_email = normalize_email(email)
        now = _utcnow()
        token = secrets.token_urlsafe(32)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT * FROM web_accounts WHERE email=? AND status='active'",
                    (normalized_email,),
                ).fetchone()
                if row is None:
                    self._conn.rollback()
                    return None
                self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? "
                    "WHERE account_id=? AND purpose='password_reset' AND consumed_at IS NULL",
                    (_stamp(now), row["id"]),
                )
                self._conn.execute(
                    "INSERT INTO account_action_tokens(token_hash,account_id,purpose,expires_at,created_at) "
                    "VALUES(?,?,'password_reset',?,?)",
                    (_token_digest(token), row["id"], _stamp(now + _ACTION_TOKEN_TTL), _stamp(now)),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) "
                    "VALUES(?,?,'account.password_reset_requested','success',?)",
                    (str(uuid.uuid4()), row["id"], _stamp(now)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self._account(row), token

    def reset_password(self, token: str, new_password: str) -> WebAccount:
        """Consume a password reset token and revoke all existing sessions."""
        password_hash = hash_password(new_password)
        now = _utcnow()
        token_hash = _token_digest(token)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT a.* FROM account_action_tokens t JOIN web_accounts a ON a.id=t.account_id "
                    "WHERE t.token_hash=? AND t.purpose='password_reset' AND t.consumed_at IS NULL "
                    "AND t.expires_at>? AND a.status='active'",
                    (token_hash, _stamp(now)),
                ).fetchone()
                if row is None:
                    raise IdentityError("Password reset token is invalid or expired")
                changed = self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? WHERE token_hash=? AND consumed_at IS NULL",
                    (_stamp(now), token_hash),
                ).rowcount
                if changed != 1:
                    raise IdentityError("Password reset token is invalid or expired")
                self._conn.execute(
                    "UPDATE web_accounts SET password_hash=?,authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (password_hash, _stamp(now), row["id"]),
                )
                self._conn.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                    (_stamp(now), row["id"]),
                )
                self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? WHERE account_id=? "
                    "AND purpose='password_reset' AND consumed_at IS NULL",
                    (_stamp(now), row["id"]),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) "
                    "VALUES(?,?,'account.password_reset','success',?)",
                    (str(uuid.uuid4()), row["id"], _stamp(now)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            updated = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (row["id"],)).fetchone()
        return self._account(updated)

    def authenticate(self, *, login: str, password: str) -> tuple[WebAccount, str] | None:
        login_key = normalize_login(login)
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_accounts WHERE login_key=?", (login_key,)).fetchone()
            if row is None or row["status"] != "active" or not verify_password(row["password_hash"], password):
                return None
            now = _utcnow()
            raw_token = secrets.token_urlsafe(32)
            self._conn.execute(
                "INSERT INTO auth_sessions(id,account_id,token_hash,created_at,last_interaction_at,expires_at) VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), row["id"], _token_digest(raw_token), _stamp(now), _stamp(now), _stamp(now + _SESSION_TTL)),
            )
            return self._account(row), raw_token

    def account(self, account_id: str) -> WebAccount | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        return self._account(row) if row is not None else None

    def list_accounts(self) -> list[WebAccount]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_accounts ORDER BY created_at,id"
            ).fetchall()
        return [self._account(row) for row in rows]

    def set_account_status(self, account_id: str, status: str, *, actor_account_id: str | None = None) -> WebAccount:
        if status not in {"active", "disabled"}:
            raise IdentityError("Unsupported account status transition")
        now = _utcnow()
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
                if row is None or row["status"] not in {"active", "disabled"}:
                    raise IdentityError("Account is unavailable")
                if row["status"] == status:
                    self._conn.commit()
                    return self._account(row)
                if status == "disabled" and row["role"] == "admin":
                    active_admins = self._conn.execute(
                        "SELECT COUNT(*) FROM web_accounts WHERE role='admin' AND status='active'"
                    ).fetchone()[0]
                    if active_admins <= 1:
                        raise IdentityError("The last active administrator cannot be disabled")
                self._conn.execute(
                    "UPDATE web_accounts SET status=?,authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (status, _stamp(now), account_id),
                )
                if status == "disabled":
                    self._conn.execute(
                        "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                        (_stamp(now), account_id),
                    )
                    self._conn.execute(
                        "UPDATE account_action_tokens SET consumed_at=? WHERE account_id=? AND consumed_at IS NULL",
                        (_stamp(now), account_id),
                    )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), actor_account_id, account_id,
                     "account.disabled" if status == "disabled" else "account.enabled", "success", _stamp(now)),
                )
                self._conn.commit()
                updated = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
            except Exception:
                self._conn.rollback()
                raise
        return self._account(updated)

    def begin_account_deletion(self, account_id: str, *, actor_account_id: str | None = None) -> WebAccount:
        """Immediately lock an account while a later cleanup workflow removes owned resources."""
        now = _utcnow()
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
                if row is None or row["status"] not in {"active", "disabled"}:
                    raise IdentityError("Account is unavailable")
                if row["role"] == "admin":
                    active_admins = self._conn.execute(
                        "SELECT COUNT(*) FROM web_accounts WHERE role='admin' AND status='active'"
                    ).fetchone()[0]
                    if row["status"] == "active" and active_admins <= 1:
                        raise IdentityError("The last active administrator cannot be deleted")
                self._conn.execute(
                    "UPDATE web_accounts SET status='deleting',authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (_stamp(now), account_id),
                )
                self._conn.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                    (_stamp(now), account_id),
                )
                self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? WHERE account_id=? AND consumed_at IS NULL",
                    (_stamp(now), account_id),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), actor_account_id, account_id, "account.deletion_started", "cleanup_pending", _stamp(now)),
                )
                self._conn.commit()
                updated = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
            except Exception:
                self._conn.rollback()
                raise
        return self._account(updated)

    def account_for_session(self, raw_token: str, *, touch: bool = True) -> WebAccount | None:
        now = _utcnow()
        idle_after = _stamp(now - _SESSION_IDLE_TTL)
        with self._lock:
            row = self._conn.execute(
                "SELECT a.*,s.id AS session_id,s.last_interaction_at FROM auth_sessions s "
                "JOIN web_accounts a ON a.id=s.account_id WHERE s.token_hash=? AND s.revoked_at IS NULL "
                "AND s.expires_at>? AND s.last_interaction_at>? AND a.status='active'",
                (_token_digest(raw_token), _stamp(now), idle_after),
            ).fetchone()
            if row is None:
                return None
            if touch:
                self._conn.execute("UPDATE auth_sessions SET last_interaction_at=? WHERE id=?", (_stamp(now), row["session_id"]))
            return self._account(row)

    def revoke_session(self, raw_token: str) -> bool:
        with self._lock:
            return self._conn.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                (_stamp(_utcnow()), _token_digest(raw_token)),
            ).rowcount == 1

    def audit_count(self, account_id: str) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM web_audit_events WHERE account_id=?", (account_id,)).fetchone()[0])


__all__ = ["IdentityError", "WebAccount", "WebIdentityStore", "digest_token", "hash_password", "normalize_email", "normalize_login", "verify_password"]
