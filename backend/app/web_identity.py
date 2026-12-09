"""Isolated persistence primitives for Web account identity.

This module is deliberately not wired into HTTP routes yet. It keeps Web
authentication state outside the desktop Foundation schema and exposes only
hashed action/session tokens and Argon2id password verification.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import threading
import uuid
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .web_mfa import (
    MfaSecretCipher,
    generate_recovery_codes,
    generate_totp_secret,
    recovery_code_digest,
    verify_totp_code,
)


_PASSWORD_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1)
_LOGIN_KEY_RE = re.compile(r"^[^\s@]{1,64}$")
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_ACTION_TOKEN_TTL = timedelta(hours=24)
_SESSION_TTL = timedelta(hours=8)
_SESSION_IDLE_TTL = timedelta(minutes=30)
_PERSISTENT_SESSION_TTL = timedelta(days=30)
_PERSISTENT_SESSION_IDLE_TTL = timedelta(days=30)
MAX_SERVICE_GRANT_ITEMS = 100
MAX_CONCURRENCY_LIMIT = 100
MAX_ACCESS_KEYS_PER_ACCOUNT = 10
MAX_ACCESS_KEY_TTL_DAYS = 90
MAX_TOKEN_PRICE_FEN_PER_MILLION = 10_000_000
MAX_ACCOUNT_CREDIT_FEN = 10_000_000_000
SERVICE_RESERVATION_STALE_AFTER = timedelta(minutes=15)
_CURRENCY_UNITS_PER_FEN = 1_000_000
_DEFAULT_NATIVE_BILLING_PRICES = {
    "web_search_price_fen_per_1000_calls": 6_000,
    "web_fetch_price_fen_per_1000_calls": 1_000,
    "web_research_price_fen_per_call": 100,
    "audio_price_fen_per_minute": 2,
    "video_price_fen_per_100_frames": 10,
    "ocr_price_fen_per_page": 5,
}


class IdentityError(ValueError):
    """Invalid identity input or an unavailable identity transition."""


class DuplicateLoginError(IdentityError):
    """The requested login name is already reserved."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _add_months(value: datetime, months: int) -> datetime:
    month_index = value.year * 12 + value.month - 1 + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    import calendar
    return value.replace(year=year, month=month, day=min(value.day, calendar.monthrange(year, month)[1]))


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


class _WebRevocationLog:
    """Durable revocation fence that survives restoring an older SQLite backup.

    The file intentionally lives outside the SQLite file's parent directory. A
    backup of the Web data directory can therefore be restored without removing
    the revocation evidence written after that backup was taken.
    """

    def __init__(self, database_path: Path) -> None:
        data_dir = database_path.parent
        self.path = data_dir.parent / f".{data_dir.name}-web-revocations.jsonl"
        self._lock = threading.RLock()

    def revoke(self, digests: list[str] | tuple[str, ...] | set[str], *, revoked_at: str) -> None:
        values = sorted({value for value in digests if isinstance(value, str) and value})
        if not values:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                for digest in values:
                    handle.write(json.dumps({"digest": digest, "revoked_at": revoked_at}, separators=(",", ":")) + "\n")
                handle.flush()
                os.fsync(handle.fileno())

    def contains(self, digest: str) -> bool:
        if not self.path.is_file():
            return False
        with self._lock:
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        try:
                            payload = json.loads(line)
                            if isinstance(payload, dict) and payload.get("digest") == digest:
                                return True
                        except (TypeError, ValueError):
                            continue
            except (OSError, UnicodeError):
                # A failed revocation read must fail closed for authentication.
                return True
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
    mfa_enabled: bool = False


@dataclass(frozen=True)
class AccountCleanupJob:
    id: str
    account_id: str
    project_ids: tuple[str, ...]
    state: str
    attempts: int
    available_at: str
    locked_at: str | None
    last_error: str | None
    created_at: str
    updated_at: str
    completed_at: str | None


@dataclass(frozen=True)
class AccountServiceGrant:
    account_id: str
    api_enabled: bool
    service_enabled: bool
    allowed_agents: tuple[str, ...]
    allowed_models: tuple[str, ...]
    monthly_quota: int
    monthly_quota_fen: int
    concurrency_limit: int
    revision: int
    all_agents: bool = False
    subscription_period_kind: str = "none"
    subscription_period_quota_fen: int = 0
    subscription_cycle_key: str | None = None
    subscription: dict[str, object] | None = None


@dataclass(frozen=True)
class PermissionChangeRequest:
    id: str
    account_id: str
    requested_by: str
    kind: str
    payload: dict[str, object]
    status: str
    reviewed_by: str | None
    created_at: str
    reviewed_at: str | None


class WebIdentityStore:
    """Web-only SQLite store with independent schema versioning."""

    SCHEMA_VERSION = 31

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._revocations = _WebRevocationLog(self.path)
        self._mfa_cipher = MfaSecretCipher(self.path)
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
                    persistent INTEGER NOT NULL DEFAULT 0 CHECK(persistent IN (0,1)),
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
            # Keep the real version; a literal 1 here would re-run every later step
            # on an already-migrated database (v3's ALTER would fail on a v2 store).
            version = max(version, 1)
            if version < 2:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS account_service_grants (
                        account_id TEXT PRIMARY KEY REFERENCES web_accounts(id) ON DELETE CASCADE,
                        api_enabled INTEGER NOT NULL DEFAULT 0 CHECK(api_enabled IN (0,1)),
                        allowed_agents TEXT NOT NULL DEFAULT '[]',
                        allowed_models TEXT NOT NULL DEFAULT '[]',
                        monthly_quota INTEGER NOT NULL DEFAULT 0 CHECK(monthly_quota >= 0),
                        concurrency_limit INTEGER NOT NULL DEFAULT 3 CHECK(concurrency_limit > 0),
                        revision INTEGER NOT NULL DEFAULT 1,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS web_project_owners (
                        project_id TEXT PRIMARY KEY,
                        owner_account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS ix_project_owners_account ON web_project_owners(owner_account_id, project_id);
                    CREATE TABLE IF NOT EXISTS permission_change_requests (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        requested_by TEXT NOT NULL REFERENCES web_accounts(id),
                        kind TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','cancelled')),
                        reviewed_by TEXT REFERENCES web_accounts(id),
                        created_at TEXT NOT NULL,
                        reviewed_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS ix_permission_requests_account ON permission_change_requests(account_id,status,created_at);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(2,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 2
            if version < 3:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    ALTER TABLE account_service_grants ADD COLUMN service_enabled INTEGER NOT NULL DEFAULT 0 CHECK(service_enabled IN (0,1));
                    UPDATE account_service_grants SET service_enabled=1
                        WHERE allowed_agents NOT IN ('[]','') OR allowed_models NOT IN ('[]','')
                           OR monthly_quota > 0 OR concurrency_limit > 1;
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(3,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 3
            if version < 4:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    ALTER TABLE account_service_grants ADD COLUMN all_agents INTEGER NOT NULL DEFAULT 0 CHECK(all_agents IN (0,1));
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(4,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 4
            if version < 5:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS web_run_quota_reservations (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        conversation_id TEXT NOT NULL,
                        run_id TEXT UNIQUE,
                        month_key TEXT NOT NULL,
                        reserved_tokens INTEGER NOT NULL CHECK(reserved_tokens >= 0),
                        settled_tokens INTEGER,
                        status TEXT NOT NULL CHECK(status IN ('reserved','settled','released')),
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        settled_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS ix_web_run_quota_account_month
                        ON web_run_quota_reservations(account_id,month_key,status);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(5,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 5
            if version < 6:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS web_account_project_orders (
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        state TEXT NOT NULL CHECK(state IN ('active','archived','removed')),
                        project_id TEXT NOT NULL,
                        position INTEGER NOT NULL CHECK(position >= 0),
                        PRIMARY KEY(account_id,state,project_id),
                        UNIQUE(account_id,state,position)
                    );
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(6,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 6
            if version < 7:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS service_access_keys (
                        id TEXT PRIMARY KEY,
                        owner_account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        secret_hash TEXT NOT NULL UNIQUE,
                        display_prefix TEXT NOT NULL,
                        name TEXT NOT NULL,
                        scopes TEXT NOT NULL,
                        allowed_agents TEXT,
                        project_ids TEXT,
                        created_by TEXT REFERENCES web_accounts(id) ON DELETE SET NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        last_used_at TEXT,
                        revoked_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS ix_service_access_keys_owner
                        ON service_access_keys(owner_account_id,created_at);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(7,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 7
            if version < 8:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    DROP INDEX IF EXISTS ix_service_access_keys_owner;
                    ALTER TABLE service_access_keys RENAME TO service_access_keys_v7;
                    CREATE TABLE service_access_keys (
                        id TEXT PRIMARY KEY,
                        owner_account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        secret_hash TEXT NOT NULL UNIQUE,
                        display_prefix TEXT NOT NULL,
                        name TEXT NOT NULL,
                        scopes TEXT NOT NULL,
                        allowed_agents TEXT,
                        project_ids TEXT,
                        created_by TEXT NOT NULL REFERENCES web_accounts(id),
                        created_at TEXT NOT NULL,
                        expires_at TEXT,
                        last_used_at TEXT,
                        revoked_at TEXT
                    );
                    INSERT INTO service_access_keys(
                        id,owner_account_id,secret_hash,display_prefix,name,scopes,allowed_agents,
                        project_ids,created_by,created_at,expires_at,last_used_at,revoked_at
                    ) SELECT id,owner_account_id,secret_hash,display_prefix,name,scopes,allowed_agents,
                        project_ids,created_by,created_at,expires_at,last_used_at,revoked_at
                    FROM service_access_keys_v7;
                    DROP TABLE service_access_keys_v7;
                    CREATE INDEX ix_service_access_keys_owner ON service_access_keys(owner_account_id,created_at);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(8,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 8
            if version < 9:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS web_account_cleanup_jobs (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL,
                        project_ids TEXT NOT NULL DEFAULT '[]',
                        kind TEXT NOT NULL CHECK(kind = 'account_delete'),
                        state TEXT NOT NULL CHECK(state IN ('pending','running','completed','failed')),
                        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
                        available_at TEXT NOT NULL,
                        locked_at TEXT,
                        last_error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        completed_at TEXT,
                        UNIQUE(account_id, kind)
                    );
                    CREATE INDEX IF NOT EXISTS ix_web_account_cleanup_jobs_ready
                        ON web_account_cleanup_jobs(state, available_at, created_at);
                    CREATE TABLE IF NOT EXISTS web_account_tombstones (
                        account_id TEXT PRIMARY KEY,
                        login_key TEXT NOT NULL UNIQUE,
                        email TEXT NOT NULL UNIQUE,
                        deleted_at TEXT NOT NULL
                    );
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(9,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 9
            if version < 10:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE INDEX IF NOT EXISTS ix_web_audit_events_created_at
                        ON web_audit_events(created_at);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(10,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 10
            if version < 11:
                self._conn.execute("BEGIN IMMEDIATE")
                account_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_accounts)")}
                if "mfa_enabled" not in account_columns:
                    self._conn.execute(
                        "ALTER TABLE web_accounts ADD COLUMN mfa_enabled INTEGER NOT NULL DEFAULT 0 CHECK(mfa_enabled IN (0,1))"
                    )
                if "mfa_secret_ciphertext" not in account_columns:
                    self._conn.execute("ALTER TABLE web_accounts ADD COLUMN mfa_secret_ciphertext TEXT")
                if "mfa_recovery_code_hashes" not in account_columns:
                    self._conn.execute(
                        "ALTER TABLE web_accounts ADD COLUMN mfa_recovery_code_hashes TEXT NOT NULL DEFAULT '[]'"
                    )
                self._conn.execute(
                    """CREATE TABLE IF NOT EXISTS mfa_login_challenges (
                        token_hash TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        expires_at TEXT NOT NULL,
                        consumed_at TEXT,
                        created_at TEXT NOT NULL
                    )"""
                )
                self._conn.execute(
                    """CREATE INDEX IF NOT EXISTS ix_mfa_login_challenges_account
                    ON mfa_login_challenges(account_id,expires_at,consumed_at)"""
                )
                self._conn.execute(
                    """INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                    VALUES(11,strftime('%Y-%m-%dT%H:%M:%fZ','now'))"""
                )
                self._conn.commit()
                version = 11
            if version < 12:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS web_account_model_preferences (
                        account_id TEXT PRIMARY KEY REFERENCES web_accounts(id) ON DELETE CASCADE,
                        default_model_profile_id TEXT NOT NULL,
                        default_model_id TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(12,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 12
            if version < 13:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS web_invitations (
                        id TEXT PRIMARY KEY,
                        code_hash TEXT NOT NULL UNIQUE,
                        code_hint TEXT NOT NULL,
                        created_by TEXT NOT NULL REFERENCES web_accounts(id),
                        redeemed_by TEXT REFERENCES web_accounts(id) ON DELETE SET NULL,
                        expires_at TEXT NOT NULL,
                        redeemed_at TEXT,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS ix_web_invitations_expiry_redemption
                        ON web_invitations(expires_at,redeemed_at);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(13,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 13
            if version < 14:
                reservation_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_run_quota_reservations)")}
                reservation_alters = []
                if "token_price_fen_per_million" not in reservation_columns:
                    reservation_alters.append("ALTER TABLE web_run_quota_reservations ADD COLUMN token_price_fen_per_million INTEGER NOT NULL DEFAULT 0 CHECK(token_price_fen_per_million >= 0);")
                if "reserved_amount_units" not in reservation_columns:
                    reservation_alters.append("ALTER TABLE web_run_quota_reservations ADD COLUMN reserved_amount_units INTEGER NOT NULL DEFAULT 0 CHECK(reserved_amount_units >= 0);")
                if "settled_amount_units" not in reservation_columns:
                    reservation_alters.append("ALTER TABLE web_run_quota_reservations ADD COLUMN settled_amount_units INTEGER;")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS web_billing_settings (
                        id INTEGER PRIMARY KEY CHECK(id=1),
                        token_price_fen_per_million INTEGER NOT NULL DEFAULT 0 CHECK(token_price_fen_per_million >= 0),
                        updated_at TEXT NOT NULL
                    );
                    INSERT OR IGNORE INTO web_billing_settings(id,token_price_fen_per_million,updated_at)
                        VALUES(1,0,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    CREATE TABLE IF NOT EXISTS web_account_balances (
                        account_id TEXT PRIMARY KEY REFERENCES web_accounts(id) ON DELETE CASCADE,
                        balance_units INTEGER NOT NULL DEFAULT 0,
                        debt_units INTEGER NOT NULL DEFAULT 0 CHECK(debt_units >= 0),
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS web_billing_transactions (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        amount_units INTEGER NOT NULL,
                        kind TEXT NOT NULL CHECK(kind IN ('usage','adjustment')),
                        tokens INTEGER NOT NULL DEFAULT 0 CHECK(tokens >= 0),
                        token_price_fen_per_million INTEGER NOT NULL DEFAULT 0 CHECK(token_price_fen_per_million >= 0),
                        run_id TEXT,
                        note TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        UNIQUE(kind,run_id)
                    );
                    CREATE INDEX IF NOT EXISTS ix_web_billing_transactions_account_created
                        ON web_billing_transactions(account_id,created_at DESC);
                    {''.join(reservation_alters)}
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(14,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 14
            if version < 15:
                settings_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_settings)")}
                reservation_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_run_quota_reservations)")}
                transaction_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_transactions)")}
                alters = []
                for name in ("input_price_fen_per_million", "output_price_fen_per_million"):
                    if name not in settings_columns:
                        alters.append(f"ALTER TABLE web_billing_settings ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                for name in ("input_price_fen_per_million", "output_price_fen_per_million"):
                    if name not in reservation_columns:
                        alters.append(f"ALTER TABLE web_run_quota_reservations ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                for name in ("reserved_input_amount_units", "reserved_output_amount_units", "settled_input_tokens", "settled_output_tokens", "settled_input_amount_units", "settled_output_amount_units"):
                    if name not in reservation_columns:
                        alters.append(f"ALTER TABLE web_run_quota_reservations ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                for name in ("input_tokens", "output_tokens"):
                    if name not in transaction_columns:
                        alters.append(f"ALTER TABLE web_billing_transactions ADD COLUMN {name} INTEGER CHECK({name} >= 0);")
                for name in ("input_price_fen_per_million", "output_price_fen_per_million"):
                    if name not in transaction_columns:
                        alters.append(f"ALTER TABLE web_billing_transactions ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    UPDATE web_billing_settings
                    SET input_price_fen_per_million=token_price_fen_per_million,
                        output_price_fen_per_million=token_price_fen_per_million;
                    UPDATE web_run_quota_reservations
                    SET input_price_fen_per_million=token_price_fen_per_million,
                        output_price_fen_per_million=token_price_fen_per_million,
                        reserved_input_amount_units=reserved_amount_units;
                    UPDATE web_billing_transactions
                    SET input_price_fen_per_million=token_price_fen_per_million,
                        output_price_fen_per_million=token_price_fen_per_million;
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(15,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 15
            if version < 16:
                grant_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(account_service_grants)")}
                reservation_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_run_quota_reservations)")}
                transaction_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_transactions)")}
                alters = []
                if "monthly_quota_fen" not in grant_columns:
                    alters.append("ALTER TABLE account_service_grants ADD COLUMN monthly_quota_fen INTEGER NOT NULL DEFAULT 0 CHECK(monthly_quota_fen >= 0);")
                for name in ("subscription_quota_units", "reserved_subscription_amount_units", "reserved_balance_amount_units", "settled_subscription_amount_units", "settled_balance_amount_units"):
                    if name not in reservation_columns:
                        alters.append(f"ALTER TABLE web_run_quota_reservations ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                if "subscription_amount_units" not in transaction_columns:
                    alters.append("ALTER TABLE web_billing_transactions ADD COLUMN subscription_amount_units INTEGER NOT NULL DEFAULT 0 CHECK(subscription_amount_units >= 0);")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    UPDATE web_billing_settings
                    SET token_price_fen_per_million=100,
                        input_price_fen_per_million=100,
                        output_price_fen_per_million=200
                    WHERE input_price_fen_per_million=0 AND output_price_fen_per_million=0;
                    UPDATE web_run_quota_reservations
                    SET reserved_balance_amount_units=reserved_amount_units
                    WHERE status='reserved' AND reserved_balance_amount_units=0;
                    UPDATE web_run_quota_reservations
                    SET settled_balance_amount_units=COALESCE(settled_amount_units,0)
                    WHERE status='settled' AND settled_balance_amount_units=0;
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(16,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 16
            if version < 17:
                balance_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_account_balances)")}
                reservation_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_run_quota_reservations)")}
                transaction_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_transactions)")}
                alters = []
                if "debt_units" not in balance_columns:
                    alters.append("ALTER TABLE web_account_balances ADD COLUMN debt_units INTEGER NOT NULL DEFAULT 0 CHECK(debt_units >= 0);")
                if "settled_unpaid_amount_units" not in reservation_columns:
                    alters.append("ALTER TABLE web_run_quota_reservations ADD COLUMN settled_unpaid_amount_units INTEGER NOT NULL DEFAULT 0 CHECK(settled_unpaid_amount_units >= 0);")
                if "unpaid_amount_units" not in transaction_columns:
                    alters.append("ALTER TABLE web_billing_transactions ADD COLUMN unpaid_amount_units INTEGER NOT NULL DEFAULT 0 CHECK(unpaid_amount_units >= 0);")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    UPDATE web_account_balances SET debt_units=-balance_units,balance_units=0 WHERE balance_units<0;
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(17,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 17
            if version < 18:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    UPDATE account_service_grants SET monthly_quota=0 WHERE monthly_quota<>0;
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(18,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 18
            if version < 19:
                transaction_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_transactions)")}
                alters = []
                if "payment_order_id" not in transaction_columns:
                    alters.append("ALTER TABLE web_billing_transactions ADD COLUMN payment_order_id TEXT;")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_web_billing_transactions_payment_order
                        ON web_billing_transactions(payment_order_id) WHERE payment_order_id IS NOT NULL;
                    CREATE TABLE IF NOT EXISTS web_payment_orders (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        amount_fen INTEGER NOT NULL CHECK(amount_fen > 0),
                        status TEXT NOT NULL CHECK(status IN ('creating','pending','paid','closed','failed')),
                        gateway_order_no TEXT UNIQUE,
                        code_url TEXT,
                        qr_data TEXT,
                        created_at TEXT NOT NULL,
                        paid_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS ix_web_payment_orders_account_created
                        ON web_payment_orders(account_id,created_at DESC);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(19,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 19
            if version < 20:
                grant_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(account_service_grants)")}
                reservation_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_run_quota_reservations)")}
                alters = []
                if "subscription_period_kind" not in grant_columns:
                    alters.append("ALTER TABLE account_service_grants ADD COLUMN subscription_period_kind TEXT NOT NULL DEFAULT 'none' CHECK(subscription_period_kind IN ('none','day','week'));")
                if "subscription_period_quota_fen" not in grant_columns:
                    alters.append("ALTER TABLE account_service_grants ADD COLUMN subscription_period_quota_fen INTEGER NOT NULL DEFAULT 0 CHECK(subscription_period_quota_fen >= 0);")
                if "subscription_period_key" not in reservation_columns:
                    alters.append("ALTER TABLE web_run_quota_reservations ADD COLUMN subscription_period_key TEXT;")
                if "subscription_period_quota_units" not in reservation_columns:
                    alters.append("ALTER TABLE web_run_quota_reservations ADD COLUMN subscription_period_quota_units INTEGER NOT NULL DEFAULT 0 CHECK(subscription_period_quota_units >= 0);")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    CREATE INDEX IF NOT EXISTS ix_web_run_quota_account_period
                        ON web_run_quota_reservations(account_id,subscription_period_key,status);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(20,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 20
            if version < 21:
                order_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_payment_orders)")}
                alters = []
                for name, definition in (
                    ("product_kind", "TEXT NOT NULL DEFAULT 'topup' CHECK(product_kind IN ('topup','subscription'))"),
                    ("subscription_plan_id", "TEXT"),
                    ("plan_name", "TEXT NOT NULL DEFAULT ''"),
                    ("subscription_quota_fen", "INTEGER NOT NULL DEFAULT 0 CHECK(subscription_quota_fen >= 0)"),
                    ("subscription_period_kind", "TEXT NOT NULL DEFAULT 'none' CHECK(subscription_period_kind IN ('none','day','week'))"),
                    ("subscription_period_quota_fen", "INTEGER NOT NULL DEFAULT 0 CHECK(subscription_period_quota_fen >= 0)"),
                ):
                    if name not in order_columns:
                        alters.append(f"ALTER TABLE web_payment_orders ADD COLUMN {name} {definition};")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    CREATE TABLE IF NOT EXISTS web_subscription_plans (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        price_fen INTEGER NOT NULL CHECK(price_fen > 0),
                        monthly_quota_fen INTEGER NOT NULL CHECK(monthly_quota_fen > 0),
                        period_kind TEXT NOT NULL CHECK(period_kind IN ('none','day','week')),
                        period_quota_fen INTEGER NOT NULL DEFAULT 0 CHECK(period_quota_fen >= 0),
                        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS web_account_subscriptions (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        payment_order_id TEXT NOT NULL UNIQUE REFERENCES web_payment_orders(id),
                        plan_id TEXT REFERENCES web_subscription_plans(id) ON DELETE SET NULL,
                        plan_name TEXT NOT NULL,
                        price_fen INTEGER NOT NULL CHECK(price_fen > 0),
                        monthly_quota_fen INTEGER NOT NULL CHECK(monthly_quota_fen > 0),
                        period_kind TEXT NOT NULL CHECK(period_kind IN ('none','day','week')),
                        period_quota_fen INTEGER NOT NULL DEFAULT 0 CHECK(period_quota_fen >= 0),
                        starts_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS ix_web_account_subscriptions_active
                        ON web_account_subscriptions(account_id,starts_at,expires_at);
                    CREATE INDEX IF NOT EXISTS ix_web_subscription_plans_active
                        ON web_subscription_plans(active,name);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(21,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 21
            if version < 22:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    ALTER TABLE web_account_subscriptions RENAME TO web_account_subscriptions_v21;
                    CREATE TABLE web_account_subscriptions (
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        payment_order_id TEXT UNIQUE REFERENCES web_payment_orders(id),
                        plan_id TEXT REFERENCES web_subscription_plans(id) ON DELETE SET NULL,
                        plan_name TEXT NOT NULL,
                        price_fen INTEGER NOT NULL CHECK(price_fen > 0),
                        monthly_quota_fen INTEGER NOT NULL CHECK(monthly_quota_fen > 0),
                        period_kind TEXT NOT NULL CHECK(period_kind IN ('none','day','week')),
                        period_quota_fen INTEGER NOT NULL DEFAULT 0 CHECK(period_quota_fen >= 0),
                        starts_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    INSERT INTO web_account_subscriptions(
                        id,account_id,payment_order_id,plan_id,plan_name,price_fen,monthly_quota_fen,
                        period_kind,period_quota_fen,starts_at,expires_at,created_at
                    ) SELECT id,account_id,payment_order_id,plan_id,plan_name,price_fen,monthly_quota_fen,
                        period_kind,period_quota_fen,starts_at,expires_at,created_at
                    FROM web_account_subscriptions_v21;
                    DROP TABLE web_account_subscriptions_v21;
                    CREATE INDEX ix_web_account_subscriptions_active
                        ON web_account_subscriptions(account_id,starts_at,expires_at);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(22,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 22
            if version < 23:
                settings_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_settings)")}
                reservation_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_run_quota_reservations)")}
                transaction_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_transactions)")}
                alters: list[str] = []
                for name in (
                    "web_search_price_fen_per_1000_calls", "web_fetch_price_fen_per_1000_calls",
                    "web_research_price_fen_per_call", "audio_price_fen_per_minute",
                    "video_price_fen_per_100_frames", "ocr_price_fen_per_page",
                ):
                    if name not in settings_columns:
                        alters.append(f"ALTER TABLE web_billing_settings ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                for name, declaration in (
                    ("reservation_type", "TEXT NOT NULL DEFAULT 'run' CHECK(reservation_type IN ('run','service'))"),
                    ("service_category", "TEXT"), ("meter_unit", "TEXT"), ("meter_quantity", "INTEGER"),
                    ("provider", "TEXT"), ("model", "TEXT"), ("native_rate_fen", "INTEGER NOT NULL DEFAULT 0 CHECK(native_rate_fen >= 0)"),
                    ("native_rate_denominator", "INTEGER NOT NULL DEFAULT 1 CHECK(native_rate_denominator > 0)"),
                    ("parent_run_id", "TEXT"),
                ):
                    if name not in reservation_columns:
                        alters.append(f"ALTER TABLE web_run_quota_reservations ADD COLUMN {name} {declaration};")
                for name, declaration in (
                    ("reservation_id", "TEXT"), ("service_category", "TEXT"), ("meter_unit", "TEXT"),
                    ("meter_quantity", "INTEGER"), ("provider", "TEXT"), ("model", "TEXT"),
                    ("native_rate_fen", "INTEGER NOT NULL DEFAULT 0 CHECK(native_rate_fen >= 0)"),
                    ("native_rate_denominator", "INTEGER NOT NULL DEFAULT 1 CHECK(native_rate_denominator > 0)"),
                    ("parent_run_id", "TEXT"),
                ):
                    if name not in transaction_columns:
                        alters.append(f"ALTER TABLE web_billing_transactions ADD COLUMN {name} {declaration};")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_web_billing_transactions_reservation
                        ON web_billing_transactions(reservation_id) WHERE reservation_id IS NOT NULL;
                    CREATE INDEX IF NOT EXISTS ix_web_quota_reservations_account_period
                        ON web_run_quota_reservations(account_id,subscription_period_key,status);
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(23,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 23
            if version < 24:
                settings_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_settings)")}
                alter = (
                    "ALTER TABLE web_billing_settings ADD COLUMN web_research_price_fen_per_call "
                    "INTEGER NOT NULL DEFAULT 0 CHECK(web_research_price_fen_per_call >= 0);"
                    if "web_research_price_fen_per_call" not in settings_columns else ""
                )
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {alter}
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(24,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 24
            if version < 25:
                assignments = ",".join(
                    f"{name}=CASE WHEN {name}=0 THEN {price} ELSE {name} END"
                    for name, price in _DEFAULT_NATIVE_BILLING_PRICES.items()
                )
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    UPDATE web_billing_settings SET {assignments} WHERE id=1 AND NOT EXISTS (
                        SELECT 1 FROM web_audit_events WHERE action='billing.price.update' AND result='success'
                    );
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(25,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 25
            if version < 26:
                assignments = ",".join(
                    f"{name}={price}"
                    for name, price in _DEFAULT_NATIVE_BILLING_PRICES.items()
                )
                all_prices_zero = " AND ".join(
                    f"{name}=0" for name in _DEFAULT_NATIVE_BILLING_PRICES
                )
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    UPDATE web_billing_settings SET {assignments}
                    WHERE id=1 AND {all_prices_zero};
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(26,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 26
            if version < 27:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS project_deletion_claims (
                        project_id TEXT PRIMARY KEY,
                        owner_account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
                        created_at TEXT NOT NULL
                    );
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(27,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )
                version = 27

            if version < 28:
                self._conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS realtime_speech_tickets (
                        token_hash TEXT PRIMARY KEY,
                        session_hash TEXT NOT NULL,
                        conversation_id TEXT NOT NULL,
                        origin TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    );
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(28,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )

            version_row = self._conn.execute("SELECT MAX(version) FROM web_schema_migrations").fetchone()
            version = int(version_row[0] or 0)
            if version < 29:
                settings_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_settings)")}
                alters = []
                for name in ("image_generation_price_fen_per_image", "video_generation_price_fen_per_second"):
                    if name not in settings_columns:
                        alters.append(f"ALTER TABLE web_billing_settings ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0 CHECK({name} >= 0);")
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {''.join(alters)}
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(29,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )

            version_row = self._conn.execute("SELECT MAX(version) FROM web_schema_migrations").fetchone()
            version = int(version_row[0] or 0)
            if version < 30:
                settings_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(web_billing_settings)")}
                migration = ""
                if "podcast_generation_price_fen_per_minute" not in settings_columns:
                    migration = "ALTER TABLE web_billing_settings ADD COLUMN podcast_generation_price_fen_per_minute INTEGER NOT NULL DEFAULT 0 CHECK(podcast_generation_price_fen_per_minute >= 0);"
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {migration}
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(30,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )

            version_row = self._conn.execute("SELECT MAX(version) FROM web_schema_migrations").fetchone()
            version = int(version_row[0] or 0)
            if version < 31:
                session_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(auth_sessions)")}
                migration = ""
                if "persistent" not in session_columns:
                    migration = "ALTER TABLE auth_sessions ADD COLUMN persistent INTEGER NOT NULL DEFAULT 0 CHECK(persistent IN (0,1));"
                self._conn.executescript(
                    f"""
                    BEGIN IMMEDIATE;
                    {migration}
                    INSERT OR IGNORE INTO web_schema_migrations(version,applied_at)
                        VALUES(31,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
                    COMMIT;
                    """
                )

    def create_realtime_speech_ticket(self, session_token: str, conversation_id: str, origin: str) -> str:
        """Issue a one-use, 60-second credential bound to the current session and conversation."""
        if self.account_for_session(session_token, touch=False) is None:
            raise IdentityError("Session is no longer valid")
        token = secrets.token_urlsafe(32)
        now = _utcnow()
        with self._lock:
            self._conn.execute("DELETE FROM realtime_speech_tickets WHERE expires_at<=?", (_stamp(now),))
            self._conn.execute(
                "INSERT INTO realtime_speech_tickets VALUES(?,?,?,?,?)",
                (_token_digest(token), _token_digest(session_token), conversation_id, origin, _stamp(now + timedelta(seconds=60))),
            )
        return token

    def consume_realtime_speech_ticket(self, token: str, conversation_id: str, origin: str) -> WebAccount | None:
        """Atomically consume the credential and recheck session revocation and account status."""
        now = _utcnow()
        with self._lock:
            ticket = self._conn.execute(
                "DELETE FROM realtime_speech_tickets WHERE token_hash=? RETURNING *", (_token_digest(token),),
            ).fetchone()
            if (ticket is None or ticket["expires_at"] <= _stamp(now)
                    or ticket["conversation_id"] != conversation_id or ticket["origin"] != origin
                    or self._revocations.contains(ticket["session_hash"])):
                return None
            row = self._conn.execute(
                "SELECT a.* FROM auth_sessions s JOIN web_accounts a ON a.id=s.account_id "
                "WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? "
                "AND s.last_interaction_at>? AND a.status='active'",
                (ticket["session_hash"], _stamp(now), _stamp(now - _SESSION_IDLE_TTL)),
            ).fetchone()
            return self._account(row) if row else None

    @staticmethod
    def _account(row: sqlite3.Row) -> WebAccount:
        return WebAccount(
            id=row["id"], login_key=row["login_key"], email=row["email"],
            display_name=row["display_name"], status=row["status"], role=row["role"],
            email_verified_at=row["email_verified_at"],
            mfa_enabled=bool(row["mfa_enabled"]) if "mfa_enabled" in row.keys() else False,
        )

    @staticmethod
    def _cleanup_job(row: sqlite3.Row) -> AccountCleanupJob:
        try:
            project_ids = tuple(str(item) for item in json.loads(row["project_ids"]))
        except (TypeError, ValueError, json.JSONDecodeError):
            project_ids = ()
        return AccountCleanupJob(
            id=row["id"], account_id=row["account_id"], project_ids=project_ids,
            state=row["state"], attempts=int(row["attempts"]), available_at=row["available_at"],
            locked_at=row["locked_at"], last_error=row["last_error"],
            created_at=row["created_at"], updated_at=row["updated_at"], completed_at=row["completed_at"],
        )

    def create_pending_account(
        self, *, login: str, email: str, display_name: str, password: str,
        invite_code: str | None = None,
    ) -> tuple[WebAccount, str]:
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
                invitation = None
                if invite_code is not None:
                    normalized_code = invite_code.strip().upper()
                    invitation = self._conn.execute(
                        "SELECT id FROM web_invitations WHERE code_hash=? AND redeemed_at IS NULL AND expires_at>?",
                        (_token_digest(normalized_code), _stamp(now)),
                    ).fetchone()
                    if invitation is None:
                        raise IdentityError("Invitation code is invalid or expired")
                if self._conn.execute(
                    "SELECT 1 FROM web_accounts WHERE login_key=? LIMIT 1",
                    (login_key,),
                ).fetchone() is not None:
                    raise DuplicateLoginError("Account identity is unavailable")
                if self._conn.execute(
                    "SELECT 1 FROM web_account_tombstones WHERE login_key=? LIMIT 1",
                    (login_key,),
                ).fetchone() is not None:
                    raise DuplicateLoginError("Account identity is unavailable")
                if self._conn.execute(
                    "SELECT 1 FROM web_account_tombstones WHERE email=? LIMIT 1",
                    (normalized_email,),
                ).fetchone() is not None:
                    raise IdentityError("Account identity is unavailable")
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
                if invitation is not None:
                    redeemed = self._conn.execute(
                        "UPDATE web_invitations SET redeemed_at=?,redeemed_by=? "
                        "WHERE id=? AND redeemed_at IS NULL AND expires_at>?",
                        (_stamp(now), account_id, invitation["id"], _stamp(now)),
                    )
                    if redeemed.rowcount != 1:
                        raise IdentityError("Invitation code has already been used")
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        return self._account(row), token

    def create_invitation(self, *, actor_account_id: str, expires_in_hours: int) -> dict[str, str]:
        if expires_in_hours not in {24, 72, 168, 720}:
            raise IdentityError("Invitation expiry must be 24, 72, 168, or 720 hours")
        code = secrets.token_hex(6).upper()
        now = _utcnow()
        expires_at = now + timedelta(hours=expires_in_hours)
        invitation_id = str(uuid.uuid4())
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO web_invitations(id,code_hash,code_hint,created_by,expires_at,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (invitation_id, _token_digest(code), f"{code[:4]}...{code[-4:]}", actor_account_id, _stamp(expires_at), _stamp(now)),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,action,result,created_at) "
                    "VALUES(?,?,'invitation.created',?,?)",
                    (str(uuid.uuid4()), actor_account_id, invitation_id, _stamp(now)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return {"id": invitation_id, "code": code, "code_hint": f"{code[:4]}...{code[-4:]}", "expires_at": _stamp(expires_at), "created_at": _stamp(now)}

    def list_invitations(self) -> list[dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.id,i.code_hint,i.created_by,i.expires_at,i.redeemed_at,i.redeemed_by,i.created_at, "
                "a.display_name AS redeemed_display_name,a.email AS redeemed_email "
                "FROM web_invitations i LEFT JOIN web_accounts a ON a.id=i.redeemed_by "
                "ORDER BY i.created_at DESC LIMIT 100"
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_invitation(self, invitation_id: str, *, actor_account_id: str) -> None:
        now = _stamp(_utcnow())
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                invitation = self._conn.execute(
                    "SELECT redeemed_at FROM web_invitations WHERE id=?", (invitation_id,)
                ).fetchone()
                if invitation is None:
                    raise IdentityError("Invitation not found")
                if invitation["redeemed_at"] is not None:
                    raise IdentityError("A redeemed invitation cannot be deleted")
                deleted = self._conn.execute(
                    "DELETE FROM web_invitations WHERE id=? AND redeemed_at IS NULL", (invitation_id,)
                )
                if deleted.rowcount != 1:
                    raise IdentityError("Invitation state changed; refresh and try again")
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,action,result,created_at) "
                    "VALUES(?,?,'invitation.deleted',?,?)",
                    (str(uuid.uuid4()), actor_account_id, invitation_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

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

    def verify_email(
        self,
        token: str,
        *,
        initial_grant: dict[str, object] | None = None,
        default_model: tuple[str, str] | None = None,
        initial_balance_fen: int = 0,
    ) -> WebAccount:
        if not 0 <= initial_balance_fen <= MAX_ACCOUNT_CREDIT_FEN:
            raise IdentityError("Initial account balance is outside the supported range")
        now = _utcnow()
        now_text = _stamp(now)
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
                    (now_text, now_text, row["id"]),
                )
                if initial_balance_fen:
                    bonus_units = initial_balance_fen * _CURRENCY_UNITS_PER_FEN
                    self._conn.execute(
                        "INSERT INTO web_account_balances(account_id,balance_units,debt_units,updated_at) VALUES(?,?,0,?) "
                        "ON CONFLICT(account_id) DO UPDATE SET balance_units=balance_units+excluded.balance_units,updated_at=excluded.updated_at",
                        (row["id"], bonus_units, now_text),
                    )
                    self._conn.execute(
                        "INSERT INTO web_billing_transactions(id,account_id,amount_units,kind,note,created_at) "
                        "VALUES(?,?,?,'adjustment','新用户注册赠送余额',?)",
                        (uuid.uuid4().hex, row["id"], bonus_units, now_text),
                    )
                if initial_grant is not None:
                    api_enabled = bool(initial_grant.get("api_enabled"))
                    service_enabled = bool(initial_grant.get("service_enabled"))
                    all_agents = bool(initial_grant.get("all_agents"))
                    allowed_agents = sorted({str(value).strip() for value in initial_grant.get("allowed_agents", []) if str(value).strip()})
                    allowed_models = sorted({str(value).strip() for value in initial_grant.get("allowed_models", []) if str(value).strip()})
                    concurrency_limit = int(initial_grant.get("concurrency_limit", 1))
                    if not 1 <= concurrency_limit <= MAX_CONCURRENCY_LIMIT:
                        raise IdentityError("Invalid registration grant limits")
                    if len(allowed_agents) > MAX_SERVICE_GRANT_ITEMS or len(allowed_models) > MAX_SERVICE_GRANT_ITEMS:
                        raise IdentityError("Registration grant scope exceeds the supported number of Agents or models")
                    if all_agents:
                        allowed_agents = []
                    if service_enabled and not (all_agents or allowed_agents or allowed_models or concurrency_limit > 1):
                        raise IdentityError("Service registration grant needs at least one Agent, model, quota or a concurrency limit above 1")
                    self._conn.execute(
                        "INSERT INTO account_service_grants(account_id,api_enabled,service_enabled,allowed_agents,allowed_models,monthly_quota,concurrency_limit,all_agents,revision,updated_at) "
                        "VALUES(?,?,?,?,?,0,?,?,1,?)",
                        (row["id"], int(api_enabled), int(service_enabled), json.dumps(allowed_agents), json.dumps(allowed_models), concurrency_limit, int(all_agents), now_text),
                    )
                    self._conn.execute(
                        "UPDATE web_accounts SET api_enabled=?,authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                        (int(api_enabled), now_text, row["id"]),
                    )
                    self._conn.execute(
                        "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,?,'success',?)",
                        (str(uuid.uuid4()), row["id"], "account.registration_default_granted", now_text),
                    )
                if default_model is not None:
                    profile_id, model_id = default_model
                    if not profile_id.strip() or not model_id.strip():
                        raise IdentityError("A default model profile and model are required")
                    self._conn.execute(
                        "INSERT INTO web_account_model_preferences(account_id,default_model_profile_id,default_model_id,updated_at) VALUES(?,?,?,?)",
                        (row["id"], profile_id, model_id, now_text),
                    )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,'account.email_verified','success',?)",
                    (str(uuid.uuid4()), row["id"], now_text),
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
                session_hashes = [item[0] for item in self._conn.execute(
                    "SELECT token_hash FROM auth_sessions WHERE account_id=? AND revoked_at IS NULL", (row["id"],)
                ).fetchall()]
                self._revocations.revoke(session_hashes, revoked_at=_stamp(now))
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

    def _create_session_locked(self, account_id: str, now: datetime, *, persistent: bool = False) -> str:
        raw_token = secrets.token_urlsafe(32)
        ttl = _PERSISTENT_SESSION_TTL if persistent else _SESSION_TTL
        self._conn.execute(
            "INSERT INTO auth_sessions(id,account_id,token_hash,created_at,last_interaction_at,expires_at,persistent) VALUES(?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), account_id, _token_digest(raw_token), _stamp(now), _stamp(now), _stamp(now + ttl), int(persistent)),
        )
        return raw_token

    def authenticate(self, *, login: str, password: str) -> tuple[WebAccount, str] | None:
        """Authenticate non-MFA accounts; MFA admins must use the Web challenge flow."""
        login_key = normalize_login(login)
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_accounts WHERE login_key=?", (login_key,)).fetchone()
            if row is None or row["status"] != "active" or not verify_password(row["password_hash"], password):
                return None
            if row["role"] == "admin" and bool(row["mfa_enabled"]):
                return None
            now = _utcnow()
            return self._account(row), self._create_session_locked(row["id"], now)

    def authenticate_for_login(self, *, login: str, password: str, persistent_session: bool = False) -> tuple[WebAccount, str | None, str | None] | None:
        """Return account/session for ordinary users or a one-use MFA challenge for admins."""
        login_key = normalize_login(login)
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_accounts WHERE login_key=?", (login_key,)).fetchone()
            if row is None or row["status"] != "active" or not verify_password(row["password_hash"], password):
                return None
            now = _utcnow()
            if row["role"] != "admin" or not bool(row["mfa_enabled"]):
                return self._account(row), self._create_session_locked(row["id"], now, persistent=persistent_session), None
            raw_challenge = secrets.token_urlsafe(32)
            self._conn.execute(
                "INSERT INTO mfa_login_challenges(token_hash,account_id,expires_at,created_at) VALUES(?,?,?,?)",
                (_token_digest(raw_challenge), row["id"], _stamp(now + timedelta(minutes=5)), _stamp(now)),
            )
            self._conn.execute(
                "DELETE FROM mfa_login_challenges WHERE account_id=? AND (consumed_at IS NOT NULL OR expires_at<=?)",
                (row["id"], _stamp(now)),
            )
            return self._account(row), None, raw_challenge

    def complete_mfa_login(self, challenge: str, code: str, *, persistent_session: bool = False) -> tuple[WebAccount, str] | None:
        now = _utcnow()
        challenge_hash = _token_digest(challenge)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT a.*,c.token_hash AS challenge_hash,c.expires_at AS challenge_expires_at "
                    "FROM mfa_login_challenges c JOIN web_accounts a ON a.id=c.account_id "
                    "WHERE c.token_hash=? AND c.consumed_at IS NULL AND c.expires_at>? "
                    "AND a.status='active' AND a.role='admin' AND a.mfa_enabled=1",
                    (challenge_hash, _stamp(now)),
                ).fetchone()
                if row is None:
                    self._conn.rollback()
                    return None
                secret_ciphertext = row["mfa_secret_ciphertext"]
                valid = False
                if isinstance(secret_ciphertext, str) and secret_ciphertext:
                    try:
                        valid = verify_totp_code(self._mfa_cipher.decrypt(secret_ciphertext), code)
                    except (ValueError, TypeError):
                        valid = False
                if not valid:
                    try:
                        parsed_hashes = json.loads(row["mfa_recovery_code_hashes"] or "[]")
                    except (TypeError, ValueError, json.JSONDecodeError):
                        parsed_hashes = []
                    hashes = {item for item in parsed_hashes if isinstance(item, str)} if isinstance(parsed_hashes, list) else set()
                    digest = recovery_code_digest(code)
                    if digest in hashes:
                        hashes.remove(digest)
                        self._conn.execute(
                            "UPDATE web_accounts SET mfa_recovery_code_hashes=? WHERE id=?",
                            (json.dumps(sorted(hashes)), row["id"]),
                        )
                        valid = True
                if not valid:
                    self._conn.rollback()
                    return None
                self._conn.execute(
                    "UPDATE mfa_login_challenges SET consumed_at=? WHERE token_hash=? AND consumed_at IS NULL",
                    (_stamp(now), challenge_hash),
                )
                token = self._create_session_locked(row["id"], now, persistent=persistent_session)
                self._conn.commit()
                return self._account(row), token
            except Exception:
                self._conn.rollback()
                raise

    def mfa_status(self, account_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT mfa_enabled FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        return bool(row is not None and row["mfa_enabled"])

    def begin_mfa_enrollment(self, account_id: str, *, actor_account_id: str) -> dict[str, object]:
        secret = generate_totp_secret()
        recovery_codes = generate_recovery_codes()
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute("SELECT login_key,role,status,mfa_enabled FROM web_accounts WHERE id=?", (account_id,)).fetchone()
                if row is None or row["status"] != "active" or row["role"] != "admin":
                    raise IdentityError("Administrator account is unavailable")
                if row["mfa_enabled"]:
                    raise IdentityError("MFA is already enabled")
                self._conn.execute(
                    "UPDATE web_accounts SET mfa_enabled=0,mfa_secret_ciphertext=?,mfa_recovery_code_hashes=?,authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (self._mfa_cipher.encrypt(secret), json.dumps([recovery_code_digest(code) for code in recovery_codes]), now, account_id),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), actor_account_id, account_id, "account.mfa_enrollment_started", "success", now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return {"secret": secret, "recovery_codes": recovery_codes}

    def confirm_mfa_enrollment(self, account_id: str, *, code: str, actor_account_id: str) -> None:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT mfa_secret_ciphertext,status,role FROM web_accounts WHERE id=?", (account_id,)
                ).fetchone()
                if row is None or row["status"] != "active" or row["role"] != "admin" or not row["mfa_secret_ciphertext"]:
                    raise IdentityError("MFA enrollment is not pending")
                try:
                    valid = verify_totp_code(self._mfa_cipher.decrypt(row["mfa_secret_ciphertext"]), code)
                except (ValueError, TypeError):
                    valid = False
                if not valid:
                    raise IdentityError("MFA code is invalid")
                self._conn.execute(
                    "UPDATE web_accounts SET mfa_enabled=1,authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (now, account_id),
                )
                session_hashes = [item[0] for item in self._conn.execute(
                    "SELECT token_hash FROM auth_sessions WHERE account_id=? AND revoked_at IS NULL", (account_id,)
                ).fetchall()]
                self._revocations.revoke(session_hashes, revoked_at=now)
                self._conn.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL", (now, account_id)
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), actor_account_id, account_id, "account.mfa_enabled", "success", now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def disable_mfa(self, account_id: str, *, code: str, actor_account_id: str) -> None:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT mfa_enabled,mfa_secret_ciphertext,status,role FROM web_accounts WHERE id=?", (account_id,)
                ).fetchone()
                if row is None or row["status"] != "active" or row["role"] != "admin" or not row["mfa_enabled"]:
                    raise IdentityError("MFA is not enabled")
                try:
                    valid = verify_totp_code(self._mfa_cipher.decrypt(row["mfa_secret_ciphertext"]), code)
                except (ValueError, TypeError):
                    valid = False
                if not valid:
                    raise IdentityError("MFA code is invalid")
                self._conn.execute(
                    "UPDATE web_accounts SET mfa_enabled=0,mfa_secret_ciphertext=NULL,mfa_recovery_code_hashes='[]',authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (now, account_id),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), actor_account_id, account_id, "account.mfa_disabled", "success", now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def verify_account_password(self, account_id: str, password: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT password_hash,status FROM web_accounts WHERE id=?",
                (account_id,),
            ).fetchone()
        return bool(row is not None and row["status"] == "active" and verify_password(row["password_hash"], password))

    def change_password(self, account_id: str, current_password: str, new_password: str) -> None:
        """Change an account password and revoke all browser sessions."""
        new_password_hash = hash_password(new_password)
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT password_hash,status FROM web_accounts WHERE id=?",
                    (account_id,),
                ).fetchone()
                if row is None or row["status"] != "active" or not verify_password(row["password_hash"], current_password):
                    raise IdentityError("Current password is incorrect")
                self._conn.execute(
                    "UPDATE web_accounts SET password_hash=?,updated_at=? WHERE id=?",
                    (new_password_hash, now, account_id),
                )
                session_hashes = [item[0] for item in self._conn.execute(
                    "SELECT token_hash FROM auth_sessions WHERE account_id=? AND revoked_at IS NULL",
                    (account_id,),
                ).fetchall()]
                self._revocations.revoke(session_hashes, revoked_at=now)
                self._conn.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                    (now, account_id),
                )
                self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? WHERE account_id=? "
                    "AND purpose='password_reset' AND consumed_at IS NULL",
                    (now, account_id),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,account_id,action,result,created_at) "
                    "VALUES(?,?,'account.password_changed','success',?)",
                    (str(uuid.uuid4()), account_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def account(self, account_id: str) -> WebAccount | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        return self._account(row) if row is not None else None

    def default_model(self, account_id: str) -> tuple[str, str] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT default_model_profile_id,default_model_id FROM web_account_model_preferences WHERE account_id=?",
                (account_id,),
            ).fetchone()
        return (row["default_model_profile_id"], row["default_model_id"]) if row is not None else None

    def set_default_model(self, account_id: str, profile_id: str, model_id: str) -> tuple[str, str]:
        if not profile_id.strip() or not model_id.strip():
            raise IdentityError("A model profile and model are required")
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if self._conn.execute("SELECT 1 FROM web_accounts WHERE id=? AND status='active'", (account_id,)).fetchone() is None:
                    raise IdentityError("Account is unavailable")
                self._conn.execute(
                    "INSERT INTO web_account_model_preferences(account_id,default_model_profile_id,default_model_id,updated_at) "
                    "VALUES(?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET "
                    "default_model_profile_id=excluded.default_model_profile_id,default_model_id=excluded.default_model_id,updated_at=excluded.updated_at",
                    (account_id, profile_id, model_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return profile_id, model_id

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
                    session_hashes = [item[0] for item in self._conn.execute(
                        "SELECT token_hash FROM auth_sessions WHERE account_id=? AND revoked_at IS NULL", (account_id,)
                    ).fetchall()]
                    key_hashes = [item[0] for item in self._conn.execute(
                        "SELECT secret_hash FROM service_access_keys WHERE owner_account_id=? AND revoked_at IS NULL", (account_id,)
                    ).fetchall()]
                    self._revocations.revoke(session_hashes + key_hashes, revoked_at=_stamp(now))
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
                if row is None or row["status"] not in {"pending_email", "active", "disabled"}:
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
                session_hashes = [item[0] for item in self._conn.execute(
                    "SELECT token_hash FROM auth_sessions WHERE account_id=? AND revoked_at IS NULL", (account_id,)
                ).fetchall()]
                key_hashes = [item[0] for item in self._conn.execute(
                    "SELECT secret_hash FROM service_access_keys WHERE owner_account_id=? AND revoked_at IS NULL", (account_id,)
                ).fetchall()]
                self._revocations.revoke(session_hashes + key_hashes, revoked_at=_stamp(now))
                self._conn.execute(
                    "UPDATE auth_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                    (_stamp(now), account_id),
                )
                self._conn.execute(
                    "UPDATE account_action_tokens SET consumed_at=? WHERE account_id=? AND consumed_at IS NULL",
                    (_stamp(now), account_id),
                )
                project_rows = self._conn.execute(
                    "SELECT project_id FROM web_project_owners WHERE owner_account_id=? ORDER BY project_id",
                    (account_id,),
                ).fetchall()
                self._conn.execute(
                    "INSERT OR IGNORE INTO web_account_cleanup_jobs("
                    "id,account_id,project_ids,kind,state,attempts,available_at,created_at,updated_at"
                    ") VALUES(?,?,?,'account_delete','pending',0,?,?,?)",
                    (
                        str(uuid.uuid4()), account_id,
                        json.dumps([row["project_id"] for row in project_rows], sort_keys=True),
                        _stamp(now), _stamp(now), _stamp(now),
                    ),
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

    def claim_account_cleanup_jobs(self, *, limit: int = 10) -> list[AccountCleanupJob]:
        """Claim due account deletion jobs; stale claims become retryable."""

        if not 1 <= limit <= 100:
            raise IdentityError("Cleanup batch size is out of range")
        now = _utcnow()
        now_text = _stamp(now)
        stale_before = _stamp(now - timedelta(minutes=5))
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    "UPDATE web_account_cleanup_jobs SET state='pending',locked_at=NULL,updated_at=? "
                    "WHERE state='running' AND locked_at IS NOT NULL AND locked_at<?",
                    (now_text, stale_before),
                )
                rows = self._conn.execute(
                    "SELECT * FROM web_account_cleanup_jobs "
                    "WHERE state IN ('pending','failed') AND available_at<=? "
                    "ORDER BY created_at,id LIMIT ?",
                    (now_text, limit),
                ).fetchall()
                claimed: list[AccountCleanupJob] = []
                for row in rows:
                    self._conn.execute(
                        "UPDATE web_account_cleanup_jobs SET state='running',attempts=attempts+1,locked_at=?,updated_at=? WHERE id=?",
                        (now_text, now_text, row["id"]),
                    )
                    claimed_row = self._conn.execute(
                        "SELECT * FROM web_account_cleanup_jobs WHERE id=?", (row["id"],)
                    ).fetchone()
                    claimed.append(self._cleanup_job(claimed_row))
                self._conn.commit()
                return claimed
            except Exception:
                self._conn.rollback()
                raise

    def fail_account_cleanup_job(self, job_id: str, error: str, *, retry_after: timedelta = timedelta(seconds=30)) -> AccountCleanupJob:
        now = _utcnow()
        message = str(error).strip()[:500] or "Account cleanup failed"
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                changed = self._conn.execute(
                    "UPDATE web_account_cleanup_jobs SET state='failed',locked_at=NULL,last_error=?,available_at=?,updated_at=? "
                    "WHERE id=? AND state='running'",
                    (message, _stamp(now + retry_after), _stamp(now), job_id),
                ).rowcount
                if changed != 1:
                    raise IdentityError("Account cleanup job is not running")
                row = self._conn.execute("SELECT * FROM web_account_cleanup_jobs WHERE id=?", (job_id,)).fetchone()
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self._cleanup_job(row)

    def complete_account_cleanup(self, job_id: str) -> AccountCleanupJob:
        """Finalize a deletion after its external project resources are gone."""

        now = _utcnow()
        now_text = _stamp(now)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                job = self._conn.execute("SELECT * FROM web_account_cleanup_jobs WHERE id=?", (job_id,)).fetchone()
                if job is None:
                    raise IdentityError("Account cleanup job not found")
                if job["state"] == "completed":
                    self._conn.commit()
                    return self._cleanup_job(job)
                account = self._conn.execute("SELECT * FROM web_accounts WHERE id=?", (job["account_id"],)).fetchone()
                if account is not None and account["status"] != "deleting":
                    raise IdentityError("Account is not pending deletion")
                if account is not None:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO web_account_tombstones(account_id,login_key,email,deleted_at) VALUES(?,?,?,?)",
                        (account["id"], account["login_key"], account["email"], now_text),
                    )
                    self._conn.execute(
                        "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,?,?,?)",
                        (str(uuid.uuid4()), account["id"], "account.deleted", "success", now_text),
                    )
                    for table, column in (
                        ("account_action_tokens", "account_id"),
                        ("auth_sessions", "account_id"),
                        ("permission_change_requests", "account_id"),
                        ("account_service_grants", "account_id"),
                        ("web_account_project_orders", "account_id"),
                        ("web_run_quota_reservations", "account_id"),
                        ("service_access_keys", "owner_account_id"),
                        ("web_project_owners", "owner_account_id"),
                    ):
                        self._conn.execute(f"DELETE FROM {table} WHERE {column}=?", (account["id"],))
                    self._conn.execute("DELETE FROM web_accounts WHERE id=?", (account["id"],))
                self._conn.execute(
                    "UPDATE web_account_cleanup_jobs SET state='completed',locked_at=NULL,last_error=NULL,completed_at=?,updated_at=? WHERE id=?",
                    (now_text, now_text, job_id),
                )
                completed = self._conn.execute("SELECT * FROM web_account_cleanup_jobs WHERE id=?", (job_id,)).fetchone()
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self._cleanup_job(completed)

    def account_for_session(self, raw_token: str, *, touch: bool = True) -> WebAccount | None:
        now = _utcnow()
        token_hash = _token_digest(raw_token)
        with self._lock:
            row = self._conn.execute(
                "SELECT a.*,s.id AS session_id,s.last_interaction_at,s.persistent FROM auth_sessions s "
                "JOIN web_accounts a ON a.id=s.account_id WHERE s.token_hash=? AND s.revoked_at IS NULL "
                "AND s.expires_at>? AND a.status='active'",
                (token_hash, _stamp(now)),
            ).fetchone()
            if row is None or self._revocations.contains(token_hash):
                return None
            idle_ttl = _PERSISTENT_SESSION_IDLE_TTL if row["persistent"] else _SESSION_IDLE_TTL
            if row["last_interaction_at"] <= _stamp(now - idle_ttl):
                return None
            if touch:
                self._conn.execute("UPDATE auth_sessions SET last_interaction_at=? WHERE id=?", (_stamp(now), row["session_id"]))
            return self._account(row)

    def revoke_session(self, raw_token: str) -> bool:
        token_hash = _token_digest(raw_token)
        now = _stamp(_utcnow())
        with self._lock:
            existing = self._conn.execute(
                "SELECT token_hash FROM auth_sessions WHERE token_hash=?", (token_hash,)
            ).fetchone()
            if existing is None:
                return False
            # Write the external fence before the SQLite update. If the process
            # fails between the two operations, the safe outcome is an
            # over-revoked token rather than a token revived by a restored DB.
            self._revocations.revoke([token_hash], revoked_at=now)
            changed = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                (now, token_hash),
            ).rowcount == 1
            return changed

    def audit_count(self, account_id: str) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM web_audit_events WHERE account_id=?", (account_id,)).fetchone()[0])

    def prune_audit_events(
        self,
        *,
        retention: timedelta = timedelta(days=365),
        batch_size: int = 500,
        now: datetime | None = None,
    ) -> int:
        """Delete expired audit rows while retaining account deletion evidence."""

        if retention <= timedelta(0) or not 1 <= batch_size <= 5_000:
            raise IdentityError("Invalid audit retention policy")
        cutoff = _stamp((now or _utcnow()) - retention)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                rows = self._conn.execute(
                    "SELECT id FROM web_audit_events WHERE created_at<? "
                    "AND action NOT IN ('account.deleted','account.deletion_started') "
                    "ORDER BY created_at,id LIMIT ?",
                    (cutoff, batch_size),
                ).fetchall()
                if not rows:
                    self._conn.commit()
                    return 0
                ids = [row["id"] for row in rows]
                placeholders = ",".join("?" for _ in ids)
                deleted = self._conn.execute(
                    f"DELETE FROM web_audit_events WHERE id IN ({placeholders})", ids,
                ).rowcount
                self._conn.commit()
                return int(deleted)
            except Exception:
                self._conn.rollback()
                raise

    def service_grant(self, account_id: str) -> AccountServiceGrant:
        now = _utcnow()
        with self._lock:
            row = self._conn.execute("SELECT * FROM account_service_grants WHERE account_id=?", (account_id,)).fetchone()
            active_subscription = self._conn.execute(
                "SELECT * FROM web_account_subscriptions WHERE account_id=? AND starts_at<=? AND expires_at>? "
                "ORDER BY starts_at DESC,created_at DESC LIMIT 1",
                (account_id, _stamp(now), _stamp(now)),
            ).fetchone()
        if row is None:
            grant = AccountServiceGrant(account_id, False, False, (), (), 0, 0, 3, 1, False)
        else:
            grant = AccountServiceGrant(
            account_id=row["account_id"], api_enabled=bool(row["api_enabled"]),
            service_enabled=bool(row["service_enabled"]),
            allowed_agents=tuple(json.loads(row["allowed_agents"])),
            allowed_models=tuple(json.loads(row["allowed_models"])), monthly_quota=0,
            monthly_quota_fen=0,
            concurrency_limit=int(row["concurrency_limit"]), revision=int(row["revision"]),
            all_agents=bool(row["all_agents"]),
            subscription_period_kind="none",
            subscription_period_quota_fen=0,
        )
        if active_subscription is None:
            return grant
        subscription = dict(active_subscription)
        starts_at = datetime.fromisoformat(str(active_subscription["starts_at"]))
        elapsed_months = (now.year - starts_at.year) * 12 + now.month - starts_at.month
        cycle_start = _add_months(starts_at, elapsed_months)
        if cycle_start > now:
            elapsed_months -= 1
            cycle_start = _add_months(starts_at, elapsed_months)
        cycle_key = f"sub:{active_subscription['id']}:{elapsed_months}"
        return AccountServiceGrant(
            account_id=grant.account_id,
            api_enabled=grant.api_enabled,
            service_enabled=grant.service_enabled,
            allowed_agents=grant.allowed_agents,
            allowed_models=grant.allowed_models,
            monthly_quota=grant.monthly_quota,
            monthly_quota_fen=int(active_subscription["monthly_quota_fen"]),
            concurrency_limit=grant.concurrency_limit,
            revision=grant.revision,
            all_agents=grant.all_agents,
            subscription_period_kind=str(active_subscription["period_kind"]),
            subscription_period_quota_fen=int(active_subscription["period_quota_fen"]),
            subscription_cycle_key=cycle_key,
            subscription=subscription,
        )

    def list_subscription_plans(self, *, active_only: bool = False) -> list[dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_subscription_plans "
                + ("WHERE active=1 " if active_only else "")
                + "ORDER BY price_fen,name,id"
            ).fetchall()
        return [{**dict(row), "active": bool(row["active"])} for row in rows]

    def save_subscription_plan(
        self, *, plan_id: str | None, name: str, price_fen: int, monthly_quota_fen: int,
        period_kind: str, period_quota_fen: int, active: bool, actor_account_id: str,
    ) -> dict[str, object]:
        clean_name = " ".join(name.split())
        if (not clean_name or len(clean_name) > 80 or not 100 <= price_fen <= MAX_ACCOUNT_CREDIT_FEN or
                not 1 <= monthly_quota_fen <= MAX_ACCOUNT_CREDIT_FEN or
                period_kind not in {"none", "day", "week"} or
                not 0 <= period_quota_fen <= MAX_ACCOUNT_CREDIT_FEN or
                (period_kind == "none" and period_quota_fen != 0) or
                (period_kind != "none" and (period_quota_fen == 0 or period_quota_fen > monthly_quota_fen))):
            raise IdentityError("Invalid subscription plan")
        now = _stamp(_utcnow())
        plan_id = plan_id or uuid.uuid4().hex
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    "INSERT INTO web_subscription_plans(id,name,price_fen,monthly_quota_fen,period_kind,period_quota_fen,active,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,price_fen=excluded.price_fen,"
                    "monthly_quota_fen=excluded.monthly_quota_fen,period_kind=excluded.period_kind,period_quota_fen=excluded.period_quota_fen,"
                    "active=excluded.active,updated_at=excluded.updated_at",
                    (plan_id, clean_name, price_fen, monthly_quota_fen, period_kind, period_quota_fen, int(active), now, now),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,action,result,created_at) VALUES(?,?,?,'success',?)",
                    (uuid.uuid4().hex, actor_account_id, "billing.subscription_plan.saved", now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            row = self._conn.execute("SELECT * FROM web_subscription_plans WHERE id=?", (plan_id,)).fetchone()
        return {**dict(row), "active": bool(row["active"])}

    def assign_account_subscription(
        self, account_id: str, plan_id: str, *, actor_account_id: str,
    ) -> dict[str, object]:
        now = _stamp(_utcnow())
        subscription_id = uuid.uuid4().hex
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if self._conn.execute("SELECT 1 FROM web_accounts WHERE id=?", (account_id,)).fetchone() is None:
                    raise IdentityError("Account is unavailable")
                plan = self._conn.execute(
                    "SELECT * FROM web_subscription_plans WHERE id=? AND active=1", (plan_id,),
                ).fetchone()
                if plan is None:
                    raise IdentityError("订阅套餐不可用")
                self._conn.execute(
                    "UPDATE web_account_subscriptions SET expires_at=? WHERE account_id=? AND expires_at>?",
                    (now, account_id, now),
                )
                expires_at = _stamp(_add_months(datetime.fromisoformat(now), 1))
                self._conn.execute(
                    "INSERT INTO web_account_subscriptions(id,account_id,payment_order_id,plan_id,plan_name,price_fen,monthly_quota_fen,period_kind,period_quota_fen,starts_at,expires_at,created_at) "
                    "VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?)",
                    (subscription_id, account_id, plan["id"], plan["name"], int(plan["price_fen"]),
                     int(plan["monthly_quota_fen"]), str(plan["period_kind"]), int(plan["period_quota_fen"]),
                     now, expires_at, now),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,'billing.subscription.assigned','success',?)",
                    (uuid.uuid4().hex, actor_account_id, account_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self.billing_account(account_id, limit=50)

    def cancel_account_subscriptions(self, account_id: str, *, actor_account_id: str) -> dict[str, object]:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if self._conn.execute("SELECT 1 FROM web_accounts WHERE id=?", (account_id,)).fetchone() is None:
                    raise IdentityError("Account is unavailable")
                cursor = self._conn.execute(
                    "UPDATE web_account_subscriptions SET expires_at=? WHERE account_id=? AND expires_at>?",
                    (now, account_id, now),
                )
                cancelled_count = cursor.rowcount
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) "
                    "VALUES(?,?,?,'billing.subscription.cancelled','success',?)",
                    (uuid.uuid4().hex, actor_account_id, account_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return {
            "billing": self.billing_account(account_id, limit=50),
            "cancelled_subscriptions": cancelled_count,
        }

    @staticmethod
    def _access_key_payload(row: sqlite3.Row) -> dict[str, object]:
        now = _stamp(_utcnow())
        revoked_at = row["revoked_at"]
        expires_at = row["expires_at"]
        status = "revoked" if revoked_at else "expired" if expires_at is not None and expires_at <= now else "active"
        return {
            "id": row["id"],
            "name": row["name"],
            "display_prefix": row["display_prefix"],
            "scopes": json.loads(row["scopes"]),
            "allowed_agents": json.loads(row["allowed_agents"]) if row["allowed_agents"] is not None else None,
            "project_ids": json.loads(row["project_ids"]) if row["project_ids"] is not None else None,
            "status": status,
            "created_at": row["created_at"],
            "expires_at": expires_at,
            "last_used_at": row["last_used_at"],
            "revoked_at": revoked_at,
        }

    def create_service_access_key(
        self, account_id: str, *, key_id: str, secret_hash: str, display_prefix: str, name: str,
        scopes: list[str], allowed_agents: list[str] | None, project_ids: list[str] | None,
        expires_at: str | None, created_by: str,
    ) -> dict[str, object]:
        normalized_name = " ".join(name.strip().split())
        normalized_scopes = sorted(set(scopes))
        agents = sorted(set(allowed_agents)) if allowed_agents is not None else None
        projects = sorted(set(project_ids)) if project_ids is not None else None
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                account = self._conn.execute(
                    "SELECT a.status,a.role,g.api_enabled,g.service_enabled,g.allowed_agents,g.all_agents "
                    "FROM web_accounts a LEFT JOIN account_service_grants g ON g.account_id=a.id WHERE a.id=?",
                    (account_id,),
                ).fetchone()
                if account is None or account["status"] != "active":
                    raise IdentityError("Account is unavailable")
                if not account["api_enabled"] or not account["service_enabled"]:
                    raise IdentityError("API and service access must be enabled before creating an access Key")
                self._require_no_project_deletion_claim(account_id, projects)
                granted_agents = set(json.loads(account["allowed_agents"] or "[]"))
                if account["role"] != "admin" and agents is not None and not account["all_agents"] and not set(agents).issubset(granted_agents):
                    raise IdentityError("Access Key Agent scope exceeds the account grant")
                active_count = self._conn.execute(
                    "SELECT COUNT(*) FROM service_access_keys WHERE owner_account_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
                    (account_id, now),
                ).fetchone()[0]
                if active_count >= MAX_ACCESS_KEYS_PER_ACCOUNT:
                    raise IdentityError(f"At most {MAX_ACCESS_KEYS_PER_ACCOUNT} active access Keys are allowed per account")
                self._conn.execute(
                    "INSERT INTO service_access_keys(id,owner_account_id,secret_hash,display_prefix,name,scopes,allowed_agents,project_ids,created_by,created_at,expires_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (key_id, account_id, secret_hash, display_prefix, normalized_name, json.dumps(normalized_scopes),
                     json.dumps(agents) if agents is not None else None, json.dumps(projects) if projects is not None else None,
                     created_by, now, expires_at),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), created_by, account_id, "access_key.created", "success", now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            row = self._conn.execute("SELECT * FROM service_access_keys WHERE id=?", (key_id,)).fetchone()
        return self._access_key_payload(row)

    def list_service_access_keys(self, account_id: str) -> list[dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM service_access_keys WHERE owner_account_id=? ORDER BY created_at DESC,id DESC",
                (account_id,),
            ).fetchall()
        return [self._access_key_payload(row) for row in rows]

    def update_service_access_key(
        self, account_id: str, key_id: str, *, scopes: list[str], allowed_agents: list[str] | None,
        project_ids: list[str] | None, actor_account_id: str,
    ) -> dict[str, object]:
        normalized_scopes = sorted(set(scopes))
        agents = sorted(set(allowed_agents)) if allowed_agents is not None else None
        projects = sorted(set(project_ids)) if project_ids is not None else None
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                account = self._conn.execute(
                    "SELECT a.status,a.role,g.api_enabled,g.service_enabled,g.allowed_agents,g.all_agents "
                    "FROM web_accounts a LEFT JOIN account_service_grants g ON g.account_id=a.id WHERE a.id=?",
                    (account_id,),
                ).fetchone()
                row = self._conn.execute(
                    "SELECT * FROM service_access_keys WHERE id=? AND owner_account_id=?",
                    (key_id, account_id),
                ).fetchone()
                if row is None:
                    raise KeyError("Access Key not found")
                if row["revoked_at"] is not None or (row["expires_at"] is not None and row["expires_at"] <= now):
                    raise IdentityError("Only active access Keys can be updated")
                if account is None or account["status"] != "active" or not account["api_enabled"] or not account["service_enabled"]:
                    raise IdentityError("API and service access must remain enabled to update an access Key")
                self._require_no_project_deletion_claim(account_id, projects)
                granted_agents = set(json.loads(account["allowed_agents"] or "[]"))
                if account["role"] != "admin" and agents is not None and not account["all_agents"] and not set(agents).issubset(granted_agents):
                    raise IdentityError("Access Key Agent scope exceeds the account grant")
                self._conn.execute(
                    "UPDATE service_access_keys SET scopes=?,allowed_agents=?,project_ids=? WHERE id=? AND owner_account_id=?",
                    (json.dumps(normalized_scopes), json.dumps(agents) if agents is not None else None,
                     json.dumps(projects) if projects is not None else None, key_id, account_id),
                )
                self._conn.execute(
                    "UPDATE web_accounts SET authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                    (now, account_id),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), actor_account_id, account_id, "access_key.permissions_updated", "success", now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            updated = self._conn.execute("SELECT * FROM service_access_keys WHERE id=?", (key_id,)).fetchone()
        return self._access_key_payload(updated)

    def revoke_service_access_key(self, account_id: str, key_id: str, *, actor_account_id: str) -> dict[str, object]:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                changed = self._conn.execute(
                    "UPDATE service_access_keys SET revoked_at=? WHERE id=? AND owner_account_id=? AND revoked_at IS NULL",
                    (now, key_id, account_id),
                ).rowcount
                if changed:
                    key_hash = self._conn.execute(
                        "SELECT secret_hash FROM service_access_keys WHERE id=? AND owner_account_id=?",
                        (key_id, account_id),
                    ).fetchone()
                    if key_hash is not None:
                        self._revocations.revoke([key_hash[0]], revoked_at=now)
                    self._conn.execute(
                        "UPDATE web_accounts SET authz_revision=authz_revision+1,updated_at=? WHERE id=?",
                        (now, account_id),
                    )
                    self._conn.execute(
                        "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                        (str(uuid.uuid4()), actor_account_id, account_id, "access_key.revoked", "success", now),
                    )
                row = self._conn.execute(
                    "SELECT * FROM service_access_keys WHERE id=? AND owner_account_id=?",
                    (key_id, account_id),
                ).fetchone()
                if row is None:
                    raise KeyError("Access Key not found")
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self._access_key_payload(row)

    def authenticate_service_access_key(self, raw_key: str) -> dict[str, object] | None:
        parts = raw_key.split(".") if isinstance(raw_key, str) else []
        if len(parts) != 3 or parts[0] not in {"ha", "ha2"} or not parts[1] or not parts[2]:
            return None
        now = _utcnow()
        now_text = _stamp(now)
        digest = _token_digest(raw_key)
        with self._lock:
            row = self._conn.execute(
                "SELECT k.*,a.status AS account_status,a.role,g.api_enabled,g.service_enabled "
                "FROM service_access_keys k JOIN web_accounts a ON a.id=k.owner_account_id "
                "LEFT JOIN account_service_grants g ON g.account_id=a.id WHERE k.id=?",
                (parts[1],),
            ).fetchone()
            if (row is None or self._revocations.contains(digest) or row["revoked_at"] is not None or (row["expires_at"] is not None and row["expires_at"] <= now_text)
                    or row["account_status"] != "active" or not row["api_enabled"] or not row["service_enabled"]
                    or not secrets.compare_digest(str(row["secret_hash"]), digest)):
                return None
            last_used = row["last_used_at"]
            should_touch = not last_used or last_used < _stamp(now - timedelta(minutes=5))
            if should_touch:
                self._conn.execute("UPDATE service_access_keys SET last_used_at=? WHERE id=?", (now_text, parts[1]))
        return {
            "key_id": row["id"],
            "account_id": row["owner_account_id"],
            "role": row["role"],
            "scopes": json.loads(row["scopes"]),
            "allowed_agents": json.loads(row["allowed_agents"]) if row["allowed_agents"] is not None else None,
            "project_ids": json.loads(row["project_ids"]) if row["project_ids"] is not None else None,
            "expires_at": row["expires_at"],
        }

    def token_prices_fen_per_million(self) -> tuple[int, int]:
        with self._lock:
            row = self._conn.execute(
                "SELECT input_price_fen_per_million,output_price_fen_per_million FROM web_billing_settings WHERE id=1"
            ).fetchone()
            return (int(row[0]), int(row[1])) if row else (0, 0)

    def billing_price_config(self) -> dict[str, int]:
        columns = (
            "input_price_fen_per_million", "output_price_fen_per_million",
            "web_search_price_fen_per_1000_calls", "web_fetch_price_fen_per_1000_calls",
            "web_research_price_fen_per_call", "audio_price_fen_per_minute",
            "video_price_fen_per_100_frames", "ocr_price_fen_per_page",
            "image_generation_price_fen_per_image", "video_generation_price_fen_per_second",
            "podcast_generation_price_fen_per_minute",
        )
        with self._lock:
            row = self._conn.execute("SELECT " + ",".join(columns) + " FROM web_billing_settings WHERE id=1").fetchone()
        return {column: int(row[column]) for column in columns} if row else {column: 0 for column in columns}

    def token_price_fen_per_million(self) -> int:
        """Backward-compatible alias for installations that used one global rate."""
        return self.token_prices_fen_per_million()[0]

    def set_token_prices_fen_per_million(
        self, input_price: int, output_price: int, *, actor_account_id: str,
    ) -> tuple[int, int]:
        if not 1 <= input_price <= MAX_TOKEN_PRICE_FEN_PER_MILLION or not 1 <= output_price <= MAX_TOKEN_PRICE_FEN_PER_MILLION:
            raise IdentityError("Input and output Token prices must be greater than zero and within the supported range")
        current = self.billing_price_config()
        self.set_billing_prices(
            input_price, output_price,
            web_search_price_fen_per_1000_calls=current["web_search_price_fen_per_1000_calls"],
            web_fetch_price_fen_per_1000_calls=current["web_fetch_price_fen_per_1000_calls"],
            web_research_price_fen_per_call=current["web_research_price_fen_per_call"],
            audio_price_fen_per_minute=current["audio_price_fen_per_minute"],
            video_price_fen_per_100_frames=current["video_price_fen_per_100_frames"],
            ocr_price_fen_per_page=current["ocr_price_fen_per_page"],
            image_generation_price_fen_per_image=current["image_generation_price_fen_per_image"],
            video_generation_price_fen_per_second=current["video_generation_price_fen_per_second"],
            podcast_generation_price_fen_per_minute=current["podcast_generation_price_fen_per_minute"],
            actor_account_id=actor_account_id,
        )
        return input_price, output_price

    def set_billing_prices(
        self, input_price: int, output_price: int, *,
        web_search_price_fen_per_1000_calls: int,
        web_fetch_price_fen_per_1000_calls: int,
        web_research_price_fen_per_call: int,
        audio_price_fen_per_minute: int,
        video_price_fen_per_100_frames: int,
        ocr_price_fen_per_page: int,
        image_generation_price_fen_per_image: int | None = None,
        video_generation_price_fen_per_second: int | None = None,
        podcast_generation_price_fen_per_minute: int | None = None,
        actor_account_id: str,
    ) -> dict[str, int]:
        current = self.billing_price_config()
        prices = {
            "web_search_price_fen_per_1000_calls": web_search_price_fen_per_1000_calls,
            "web_fetch_price_fen_per_1000_calls": web_fetch_price_fen_per_1000_calls,
            "web_research_price_fen_per_call": web_research_price_fen_per_call,
            "audio_price_fen_per_minute": audio_price_fen_per_minute,
            "video_price_fen_per_100_frames": video_price_fen_per_100_frames,
            "ocr_price_fen_per_page": ocr_price_fen_per_page,
            "image_generation_price_fen_per_image": (
                current["image_generation_price_fen_per_image"]
                if image_generation_price_fen_per_image is None
                else image_generation_price_fen_per_image
            ),
            "video_generation_price_fen_per_second": (
                current["video_generation_price_fen_per_second"]
                if video_generation_price_fen_per_second is None
                else video_generation_price_fen_per_second
            ),
            "podcast_generation_price_fen_per_minute": (
                current["podcast_generation_price_fen_per_minute"]
                if podcast_generation_price_fen_per_minute is None
                else podcast_generation_price_fen_per_minute
            ),
        }
        if not 1 <= input_price <= MAX_TOKEN_PRICE_FEN_PER_MILLION or not 1 <= output_price <= MAX_TOKEN_PRICE_FEN_PER_MILLION:
            raise IdentityError("Input and output Token prices must be greater than zero and within the supported range")
        if any(not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_TOKEN_PRICE_FEN_PER_MILLION for value in prices.values()):
            raise IdentityError("Native service prices must be non-negative integers within the supported range")
        now = _stamp(_utcnow())
        with self._lock:
            self._conn.execute(
                "UPDATE web_billing_settings SET token_price_fen_per_million=?,input_price_fen_per_million=?,output_price_fen_per_million=?,"
                "web_search_price_fen_per_1000_calls=?,web_fetch_price_fen_per_1000_calls=?,web_research_price_fen_per_call=?,audio_price_fen_per_minute=?,"
                "video_price_fen_per_100_frames=?,ocr_price_fen_per_page=?,image_generation_price_fen_per_image=?,"
                "video_generation_price_fen_per_second=?,podcast_generation_price_fen_per_minute=?,updated_at=? WHERE id=1",
                (input_price, input_price, output_price, *prices.values(), now),
            )
            self._conn.execute(
                "INSERT INTO web_audit_events(id,actor_account_id,action,result,created_at) VALUES(?,?, 'billing.price.update','success',?)",
                (uuid.uuid4().hex, actor_account_id, now),
            )
        return {"input_price_fen_per_million": input_price, "output_price_fen_per_million": output_price, **prices}

    def set_token_price_fen_per_million(self, price: int, *, actor_account_id: str) -> int:
        self.set_token_prices_fen_per_million(price, price, actor_account_id=actor_account_id)
        return price

    def billing_account(self, account_id: str, *, limit: int = 50, page: int = 1) -> dict[str, object]:
        current = _utcnow()
        grant = self.service_grant(account_id)
        month_key = grant.subscription_cycle_key or f"{current.year:04d}-{current.month:02d}"
        if grant.subscription_period_kind == "day":
            period_key = f"day:{current.date().isoformat()}"
        elif grant.subscription_period_kind == "week":
            iso_year, iso_week, _ = current.isocalendar()
            period_key = f"week:{iso_year:04d}-W{iso_week:02d}"
        else:
            period_key = None
        with self._lock:
            account = self._conn.execute("SELECT id FROM web_accounts WHERE id=?", (account_id,)).fetchone()
            if account is None:
                raise IdentityError("Account is unavailable")
            balance = self._conn.execute(
                "SELECT balance_units,debt_units FROM web_account_balances WHERE account_id=?", (account_id,),
            ).fetchone()
            page_size = max(1, min(limit, 100))
            total = int(self._conn.execute(
                "SELECT COUNT(*) FROM web_billing_transactions WHERE account_id=?", (account_id,),
            ).fetchone()[0])
            pages = max(1, (total + page_size - 1) // page_size)
            page = max(1, min(page, pages))
            items = self._conn.execute(
                "SELECT id,amount_units,kind,tokens,token_price_fen_per_million,input_tokens,output_tokens,subscription_amount_units,unpaid_amount_units,payment_order_id,"
                "input_price_fen_per_million,output_price_fen_per_million,run_id,note,created_at,reservation_id,service_category,meter_unit,meter_quantity,provider,model,native_rate_fen,native_rate_denominator,parent_run_id "
                "FROM web_billing_transactions WHERE account_id=? ORDER BY created_at DESC,rowid DESC LIMIT ? OFFSET ?",
                (account_id, page_size, (page - 1) * page_size),
            ).fetchall()
            transactions = []
            for row in items:
                item = dict(row)
                if item["input_tokens"] is not None and item["output_tokens"] is not None:
                    item["input_amount_units"] = item["input_tokens"] * item["input_price_fen_per_million"]
                    item["output_amount_units"] = item["output_tokens"] * item["output_price_fen_per_million"]
                else:
                    item["input_amount_units"] = None
                    item["output_amount_units"] = None
                item["native_amount_units"] = (
                    (int(item["meter_quantity"]) * int(item["native_rate_fen"]) * _CURRENCY_UNITS_PER_FEN
                     + int(item["native_rate_denominator"]) - 1) // int(item["native_rate_denominator"])
                    if item["meter_quantity"] is not None and item["native_rate_fen"] > 0 else None
                )
                transactions.append(item)
            subscription_quota_fen = grant.monthly_quota_fen
            subscription_used = self._conn.execute(
                "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                "WHERE account_id=? AND month_key=? AND status='settled'", (account_id, month_key),
            ).fetchone()[0]
            subscription_held = self._conn.execute(
                "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                "WHERE account_id=? AND month_key=? AND status='reserved'", (account_id, month_key),
            ).fetchone()[0]
            quota_units = subscription_quota_fen * _CURRENCY_UNITS_PER_FEN
            used_units = int(subscription_used or 0)
            held_units = int(subscription_held or 0)
            period_used = period_held = 0
            if period_key:
                period_used = int(self._conn.execute(
                    "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                    "WHERE account_id=? AND subscription_period_key=? AND status='settled'",
                    (account_id, period_key),
                ).fetchone()[0] or 0)
                period_held = int(self._conn.execute(
                    "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                    "WHERE account_id=? AND subscription_period_key=? AND status='reserved'",
                    (account_id, period_key),
                ).fetchone()[0] or 0)
            period_quota_units = grant.subscription_period_quota_fen * _CURRENCY_UNITS_PER_FEN
            upcoming_subscriptions = self._conn.execute(
                "SELECT id,plan_name,price_fen,monthly_quota_fen,period_kind,period_quota_fen,starts_at,expires_at "
                "FROM web_account_subscriptions WHERE account_id=? AND starts_at>? AND expires_at>starts_at "
                "ORDER BY starts_at,id", (account_id, _stamp(current)),
            ).fetchall()
            return {
                "account_id": account_id,
                "balance_units": int(balance[0]) if balance else 0,
                "debt_units": int(balance["debt_units"]) if balance else 0,
                "monthly_subscription": {
                    "month_key": month_key,
                    "quota_fen": subscription_quota_fen,
                    "used_units": used_units,
                    "reserved_units": held_units,
                    "remaining_units": max(quota_units - used_units - held_units, 0),
                    "period_kind": grant.subscription_period_kind,
                    "period_quota_fen": grant.subscription_period_quota_fen,
                    "period_used_units": period_used,
                    "period_reserved_units": period_held,
                    "period_remaining_units": max(period_quota_units - period_used - period_held, 0) if period_key else 0,
                },
                "current_subscription": ({
                    "id": str(grant.subscription["id"]),
                    "plan_name": str(grant.subscription["plan_name"]),
                    "price_fen": int(grant.subscription["price_fen"]),
                    "starts_at": str(grant.subscription["starts_at"]),
                    "expires_at": str(grant.subscription["expires_at"]),
                } if grant.subscription else None),
                "upcoming_subscriptions": [dict(row) for row in upcoming_subscriptions],
                "transactions_pagination": {"page": page, "page_size": page_size, "total": total, "pages": pages},
                "transactions": transactions,
            }

    def create_payment_order(
        self, account_id: str, amount_fen: int, *, product_kind: str = "topup",
        subscription_plan_id: str | None = None,
    ) -> dict[str, object]:
        if not 100 <= amount_fen <= MAX_ACCOUNT_CREDIT_FEN:
            raise IdentityError("充值金额超出支持范围")
        if product_kind not in {"topup", "subscription"}:
            raise IdentityError("支付订单类型无效")
        order_id = uuid.uuid4().hex
        created_at = _stamp(_utcnow())
        with self._lock:
            if self._conn.execute("SELECT 1 FROM web_accounts WHERE id=?", (account_id,)).fetchone() is None:
                raise IdentityError("Account is unavailable")
            plan = None
            if product_kind == "subscription":
                plan = self._conn.execute(
                    "SELECT * FROM web_subscription_plans WHERE id=? AND active=1", (subscription_plan_id,),
                ).fetchone()
                if plan is None or int(plan["price_fen"]) != amount_fen:
                    raise IdentityError("订阅套餐不可用")
            self._conn.execute(
                "INSERT INTO web_payment_orders(id,account_id,amount_fen,status,created_at,product_kind,subscription_plan_id,plan_name,subscription_quota_fen,subscription_period_kind,subscription_period_quota_fen) "
                "VALUES(?,?,?,'creating',?,?,?,?,?,?,?)",
                (order_id, account_id, amount_fen, created_at, product_kind, plan["id"] if plan else None,
                 plan["name"] if plan else "", int(plan["monthly_quota_fen"]) if plan else 0,
                 plan["period_kind"] if plan else "none", int(plan["period_quota_fen"]) if plan else 0),
            )
            return dict(self._conn.execute("SELECT * FROM web_payment_orders WHERE id=?", (order_id,)).fetchone())

    def attach_gateway_payment(self, account_id: str, order_id: str, gateway_order_no: str, code_url: str, qr_data: str) -> dict[str, object]:
        with self._lock:
            self._conn.execute(
                "UPDATE web_payment_orders SET gateway_order_no=?,code_url=?,qr_data=?,status='pending' WHERE id=? AND account_id=? AND status='creating'",
                (gateway_order_no, code_url, qr_data, order_id, account_id),
            )
            row = self._conn.execute("SELECT * FROM web_payment_orders WHERE id=? AND account_id=?", (order_id, account_id)).fetchone()
            if row is None or row["status"] != "pending":
                raise IdentityError("充值订单状态已变化")
            return dict(row)

    def fail_payment_order(self, account_id: str, order_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE web_payment_orders SET status='failed' WHERE id=? AND account_id=? AND status='creating'",
                (order_id, account_id),
            )

    def payment_order(self, account_id: str, order_id: str) -> dict[str, object]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM web_payment_orders WHERE id=? AND account_id=?", (order_id, account_id),
            ).fetchone()
            if row is None:
                raise IdentityError("充值订单不存在")
            return dict(row)

    def latest_pending_payment_order(self, account_id: str) -> dict[str, object] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM web_payment_orders WHERE account_id=? AND status='pending' "
                "ORDER BY created_at DESC,id DESC LIMIT 1",
                (account_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def pending_payment_orders(
        self, account_id: str, *, after_id: str = "", limit: int = 3,
    ) -> list[dict[str, object]]:
        """Rotate through an account's pending orders without starving older orders."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_payment_orders WHERE account_id=? AND status='pending' AND id>? ORDER BY id LIMIT ?",
                (account_id, after_id, max(1, min(limit, 10))),
            ).fetchall()
            if not rows and after_id:
                rows = self._conn.execute(
                    "SELECT * FROM web_payment_orders WHERE account_id=? AND status='pending' ORDER BY id LIMIT ?",
                    (account_id, max(1, min(limit, 10))),
                ).fetchall()
        return [dict(row) for row in rows]

    def payment_order_by_gateway_order_no(self, gateway_order_no: str) -> dict[str, object]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM web_payment_orders WHERE gateway_order_no=?", (gateway_order_no,),
            ).fetchone()
            if row is None:
                raise IdentityError("充值订单不存在")
            return dict(row)

    def settle_payment_order(self, account_id: str, order_id: str, *, paid_amount_fen: int) -> dict[str, object]:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                order = self._conn.execute(
                    "SELECT * FROM web_payment_orders WHERE id=? AND account_id=?", (order_id, account_id),
                ).fetchone()
                if order is None:
                    raise IdentityError("充值订单不存在")
                if int(order["amount_fen"]) != paid_amount_fen:
                    raise IdentityError("支付状态或金额与充值订单不匹配")
                if order["status"] == "paid":
                    self._conn.commit()
                    return self.billing_account(account_id)
                if order["status"] != "pending":
                    raise IdentityError("支付状态或金额与充值订单不匹配")
                if order["product_kind"] == "topup":
                    amount_units = paid_amount_fen * _CURRENCY_UNITS_PER_FEN
                    balance = self._conn.execute(
                        "SELECT balance_units,debt_units FROM web_account_balances WHERE account_id=?", (account_id,),
                    ).fetchone()
                    current_debt = int(balance["debt_units"]) if balance else 0
                    debt_payment = min(amount_units, current_debt)
                    self._conn.execute(
                        "INSERT INTO web_account_balances(account_id,balance_units,debt_units,updated_at) VALUES(?,?,?,?) "
                        "ON CONFLICT(account_id) DO UPDATE SET balance_units=balance_units+excluded.balance_units,debt_units=debt_units-excluded.debt_units,updated_at=excluded.updated_at",
                        (account_id, amount_units - debt_payment, debt_payment, now),
                    )
                    self._conn.execute(
                        "INSERT INTO web_billing_transactions(id,account_id,amount_units,kind,note,created_at,payment_order_id) "
                        "VALUES(?,?,?,'adjustment',?,?,?)",
                        (uuid.uuid4().hex, account_id, amount_units, f"扫码充值 ¥{paid_amount_fen / 100:.2f}", now, order_id),
                    )
                if order["product_kind"] == "subscription":
                    latest = self._conn.execute(
                        "SELECT expires_at FROM web_account_subscriptions WHERE account_id=? ORDER BY expires_at DESC LIMIT 1",
                        (account_id,),
                    ).fetchone()
                    starts = max(now, str(latest["expires_at"])) if latest else now
                    starts_at = datetime.fromisoformat(starts)
                    expires_at = _stamp(_add_months(starts_at, 1))
                    self._conn.execute(
                        "INSERT INTO web_account_subscriptions(id,account_id,payment_order_id,plan_id,plan_name,price_fen,monthly_quota_fen,period_kind,period_quota_fen,starts_at,expires_at,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex, account_id, order_id, order["subscription_plan_id"], order["plan_name"],
                         paid_amount_fen, int(order["subscription_quota_fen"]), str(order["subscription_period_kind"]),
                         int(order["subscription_period_quota_fen"]), starts, expires_at, now),
                    )
                self._conn.execute(
                    "UPDATE web_payment_orders SET status='paid',paid_at=? WHERE id=? AND status='pending'",
                    (now, order_id),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self.billing_account(account_id)

    def update_payment_order_status(self, account_id: str, order_id: str, status: str) -> dict[str, object]:
        if status not in {"closed", "pending"}:
            raise IdentityError("充值订单状态无效")
        with self._lock:
            self._conn.execute(
                "UPDATE web_payment_orders SET status=? WHERE id=? AND account_id=? AND status='pending'",
                (status, order_id, account_id),
            )
        return self.payment_order(account_id, order_id)

    def adjust_account_balance(
        self, account_id: str, amount_fen: int, *, actor_account_id: str, note: str,
    ) -> dict[str, object]:
        if not -MAX_ACCOUNT_CREDIT_FEN <= amount_fen <= MAX_ACCOUNT_CREDIT_FEN or amount_fen == 0:
            raise IdentityError("Balance adjustment is outside the supported range")
        clean_note = note.strip()
        if len(clean_note) > 200:
            raise IdentityError("A balance adjustment reason cannot exceed 200 characters")
        clean_note = clean_note or "管理员调整余额"
        amount_units = amount_fen * _CURRENCY_UNITS_PER_FEN
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if self._conn.execute("SELECT 1 FROM web_accounts WHERE id=?", (account_id,)).fetchone() is None:
                    raise IdentityError("Account is unavailable")
                balance = self._conn.execute(
                    "SELECT balance_units,debt_units FROM web_account_balances WHERE account_id=?", (account_id,),
                ).fetchone()
                current_units = int(balance[0]) if balance else 0
                current_debt_units = int(balance["debt_units"]) if balance else 0
                held_units = int(self._conn.execute(
                    "SELECT COALESCE(SUM(reserved_balance_amount_units),0) FROM web_run_quota_reservations "
                    "WHERE account_id=? AND status='reserved'",
                    (account_id,),
                ).fetchone()[0] or 0)
                if current_units + amount_units < held_units:
                    raise IdentityError("余额调整不能低于运行中任务的预留费用。")
                debt_payment = min(max(amount_units, 0), current_debt_units)
                balance_delta = amount_units - debt_payment
                self._conn.execute(
                    "INSERT INTO web_account_balances(account_id,balance_units,debt_units,updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(account_id) DO UPDATE SET balance_units=balance_units+excluded.balance_units,debt_units=debt_units-excluded.debt_units,updated_at=excluded.updated_at",
                    (account_id, balance_delta, debt_payment, now),
                )
                self._conn.execute(
                    "INSERT INTO web_billing_transactions(id,account_id,amount_units,kind,note,created_at) VALUES(?,?,?,'adjustment',?,?)",
                    (uuid.uuid4().hex, account_id, amount_units, clean_note, now),
                )
                self._conn.execute(
                    "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,'billing.balance.adjust','success',?)",
                    (uuid.uuid4().hex, actor_account_id, account_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self.billing_account(account_id, limit=50)

    def reserve_run_quota(
        self,
        account_id: str,
        *,
        reservation_id: str,
        conversation_id: str,
        month_key: str,
        monthly_quota: int = 0,
        monthly_quota_fen: int = 0,
        concurrency_limit: int,
        used_tokens: int,
        active_run_ids: set[str],
        active_conversation_ids: set[str],
        run_usage: dict[str, tuple[int, int] | int],
        estimated_input_tokens: int | None = None,
        estimated_output_tokens: int = 0,
        estimated_tokens: int | None = None,
        input_price_fen_per_million: int = 0,
        output_price_fen_per_million: int = 0,
        token_price_fen_per_million: int = 0,
        subscription_period_kind: str = "none",
        subscription_period_quota_fen: int = 0,
    ) -> None:
        """Atomically reserve one Web Run slot, quota tokens, and estimated spend."""
        if estimated_input_tokens is None:
            estimated_input_tokens = max(int(estimated_tokens or 0), 0)
        estimated_input_tokens = max(int(estimated_input_tokens), 0)
        estimated_output_tokens = max(int(estimated_output_tokens), 0)
        estimated_total_tokens = estimated_input_tokens + estimated_output_tokens
        if input_price_fen_per_million == 0 and output_price_fen_per_million == 0 and token_price_fen_per_million > 0:
            input_price_fen_per_million = output_price_fen_per_million = token_price_fen_per_million
        current = _utcnow()
        now = _stamp(current)
        if subscription_period_kind == "day":
            subscription_period_key = f"day:{current.date().isoformat()}"
        elif subscription_period_kind == "week":
            iso_year, iso_week, _ = current.isocalendar()
            subscription_period_key = f"week:{iso_year:04d}-W{iso_week:02d}"
        else:
            subscription_period_key = None
        subscription_period_quota_units = max(int(subscription_period_quota_fen), 0) * _CURRENCY_UNITS_PER_FEN
        stale_pending_before = _stamp(current - timedelta(minutes=2))
        active_ids = set(active_run_ids)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                rows = self._conn.execute(
                    "SELECT * FROM web_run_quota_reservations WHERE account_id=? AND reservation_type='run' AND status='reserved'",
                    (account_id,),
                ).fetchall()
                reserved_run_ids = {row["run_id"] for row in rows if row["run_id"]}
                terminal_run_ids: set[str] = set()
                released_pending_ids: set[str] = set()
                for row in rows:
                    run_id = row["run_id"]
                    if run_id and run_id not in active_ids and run_id in run_usage:
                        usage = run_usage[run_id]
                        input_tokens, output_tokens = usage if isinstance(usage, tuple) else (max(int(usage), 0), 0)
                        self._settle_reservation_locked(row, input_tokens, output_tokens, now)
                        reserved_run_ids.discard(run_id)
                        terminal_run_ids.add(run_id)
                    elif (run_id is None and row["conversation_id"] not in active_conversation_ids
                          and row["created_at"] < stale_pending_before):
                        self._conn.execute(
                            "UPDATE web_run_quota_reservations SET status='released',updated_at=? WHERE id=? AND status='reserved'",
                            (now, row["id"]),
                        )
                        released_pending_ids.add(row["id"])

                pending_count = sum(1 for row in rows if row["run_id"] is None and row["id"] not in released_pending_ids)
                active_count = len(active_ids | reserved_run_ids) + pending_count
                if active_count >= concurrency_limit:
                    self._conn.commit()
                    raise IdentityError("Service concurrency limit reached")

                reserved_input_amount_units = estimated_input_tokens * max(input_price_fen_per_million, 0)
                reserved_output_amount_units = estimated_output_tokens * max(output_price_fen_per_million, 0)
                reserved_amount_units = reserved_input_amount_units + reserved_output_amount_units
                if input_price_fen_per_million > 0 or output_price_fen_per_million > 0:
                    quota_units = max(monthly_quota_fen, 0) * _CURRENCY_UNITS_PER_FEN
                    subscription_used = self._conn.execute(
                        "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                        "WHERE account_id=? AND month_key=? AND status='settled'", (account_id, month_key),
                    ).fetchone()[0]
                    subscription_held = self._conn.execute(
                        "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                        "WHERE account_id=? AND month_key=? AND status='reserved'", (account_id, month_key),
                    ).fetchone()[0]
                    period_remaining_units: int | None = None
                    if subscription_period_key is not None:
                        period_used = self._conn.execute(
                            "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                            "WHERE account_id=? AND subscription_period_key=? AND status='settled'",
                            (account_id, subscription_period_key),
                        ).fetchone()[0]
                        period_held = self._conn.execute(
                            "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                            "WHERE account_id=? AND subscription_period_key=? AND status='reserved'",
                            (account_id, subscription_period_key),
                        ).fetchone()[0]
                        period_remaining_units = max(
                            subscription_period_quota_units - int(period_used or 0) - int(period_held or 0), 0,
                        )
                    reserved_subscription_amount_units = min(
                        reserved_amount_units, max(quota_units - int(subscription_used or 0) - int(subscription_held or 0), 0),
                    )
                    if period_remaining_units is not None:
                        reserved_subscription_amount_units = min(reserved_subscription_amount_units, period_remaining_units)
                    reserved_balance_amount_units = reserved_amount_units - reserved_subscription_amount_units
                    balance = self._conn.execute(
                        "SELECT balance_units,debt_units FROM web_account_balances WHERE account_id=?", (account_id,),
                    ).fetchone()
                    balance_units = int(balance["balance_units"]) if balance else 0
                    debt_units = int(balance["debt_units"]) if balance else 0
                    if debt_units > 0:
                        self._conn.commit()
                        raise IdentityError("账户存在未结费用，请先充值或联系管理员处理。")
                    held = self._conn.execute(
                        "SELECT COALESCE(SUM(reserved_balance_amount_units),0) FROM web_run_quota_reservations WHERE account_id=? AND status='reserved'",
                        (account_id,),
                    ).fetchone()[0]
                    if balance_units - int(held or 0) < reserved_balance_amount_units:
                        self._conn.commit()
                        raise IdentityError("余额不足，请联系管理员调整余额。")

                self._conn.execute(
                    "INSERT INTO web_run_quota_reservations(id,account_id,conversation_id,month_key,reserved_tokens,status,created_at,updated_at,token_price_fen_per_million,reserved_amount_units,input_price_fen_per_million,output_price_fen_per_million,reserved_input_amount_units,reserved_output_amount_units,subscription_quota_units,reserved_subscription_amount_units,reserved_balance_amount_units,subscription_period_key,subscription_period_quota_units) VALUES(?,?,?,?,?,'reserved',?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (reservation_id, account_id, conversation_id, month_key, estimated_total_tokens, now, now,
                     max(input_price_fen_per_million, 0), reserved_amount_units, max(input_price_fen_per_million, 0),
                     max(output_price_fen_per_million, 0), reserved_input_amount_units, reserved_output_amount_units,
                     max(monthly_quota_fen, 0) * _CURRENCY_UNITS_PER_FEN,
                     reserved_subscription_amount_units if input_price_fen_per_million > 0 or output_price_fen_per_million > 0 else 0,
                     reserved_balance_amount_units if input_price_fen_per_million > 0 or output_price_fen_per_million > 0 else 0,
                     subscription_period_key,
                     subscription_period_quota_units if input_price_fen_per_million > 0 or output_price_fen_per_million > 0 else 0),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def bind_run_quota_reservation(self, reservation_id: str, run_id: str) -> None:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE web_run_quota_reservations SET run_id=?,updated_at=? WHERE id=? AND reservation_type='run' AND status='reserved' AND run_id IS NULL",
                (run_id, _stamp(_utcnow()), reservation_id),
            )
            if cursor.rowcount != 1:
                raise IdentityError("Run quota reservation is no longer available")

    def release_run_quota_reservation(self, reservation_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE web_run_quota_reservations SET status='released',updated_at=? WHERE id=? AND status='reserved'",
                (_stamp(_utcnow()), reservation_id),
            )

    def reserve_service_quota(
        self,
        account_id: str,
        *,
        reservation_id: str,
        conversation_id: str | None = None,
        service_category: str,
        meter_unit: str,
        estimated_quantity: int,
        native_rate_fen: int,
        native_rate_denominator: int = 1,
        input_tokens: int = 0,
        output_tokens: int = 0,
        input_price_fen_per_million: int = 0,
        output_price_fen_per_million: int = 0,
        provider: str | None = None,
        model: str | None = None,
        parent_run_id: str | None = None,
    ) -> None:
        """Reserve account allowance and balance for one metered service call."""
        if (not service_category or not meter_unit or estimated_quantity < 0 or native_rate_fen < 0
                or native_rate_denominator <= 0 or input_tokens < 0 or output_tokens < 0):
            raise IdentityError("Invalid service usage reservation")
        current = _utcnow()
        now = _stamp(current)
        grant = self.service_grant(account_id)
        month_key = grant.subscription_cycle_key or f"{current.year:04d}-{current.month:02d}"
        if grant.subscription_period_kind == "day":
            period_key = f"day:{current.date().isoformat()}"
        elif grant.subscription_period_kind == "week":
            iso_year, iso_week, _ = current.isocalendar()
            period_key = f"week:{iso_year:04d}-W{iso_week:02d}"
        else:
            period_key = None
        estimated_amount = (
            input_tokens * max(input_price_fen_per_million, 0)
            + output_tokens * max(output_price_fen_per_million, 0)
            + (estimated_quantity * native_rate_fen * _CURRENCY_UNITS_PER_FEN + native_rate_denominator - 1)
            // native_rate_denominator
        )
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                quota_units = max(grant.monthly_quota_fen, 0) * _CURRENCY_UNITS_PER_FEN
                sub_used = self._conn.execute(
                    "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                    "WHERE account_id=? AND month_key=? AND status='settled'", (account_id, month_key),
                ).fetchone()[0]
                sub_held = self._conn.execute(
                    "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                    "WHERE account_id=? AND month_key=? AND status='reserved'", (account_id, month_key),
                ).fetchone()[0]
                sub_remaining = max(quota_units - int(sub_used or 0) - int(sub_held or 0), 0)
                period_quota_units = grant.subscription_period_quota_fen * _CURRENCY_UNITS_PER_FEN
                if period_key:
                    period_used = self._conn.execute(
                        "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                        "WHERE account_id=? AND subscription_period_key=? AND status='settled'", (account_id, period_key),
                    ).fetchone()[0]
                    period_held = self._conn.execute(
                        "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                        "WHERE account_id=? AND subscription_period_key=? AND status='reserved'", (account_id, period_key),
                    ).fetchone()[0]
                    sub_remaining = min(sub_remaining, max(period_quota_units - int(period_used or 0) - int(period_held or 0), 0))
                reserved_subscription = min(estimated_amount, sub_remaining)
                reserved_balance = estimated_amount - reserved_subscription
                balance = self._conn.execute(
                    "SELECT balance_units,debt_units FROM web_account_balances WHERE account_id=?", (account_id,),
                ).fetchone()
                available_balance = int(balance["balance_units"]) if balance else 0
                debt = int(balance["debt_units"]) if balance else 0
                held_balance = self._conn.execute(
                    "SELECT COALESCE(SUM(reserved_balance_amount_units),0) FROM web_run_quota_reservations "
                    "WHERE account_id=? AND status='reserved'", (account_id,),
                ).fetchone()[0]
                if debt > 0:
                    raise IdentityError("账户存在未结费用，请先充值或联系管理员处理。")
                if available_balance - int(held_balance or 0) < reserved_balance:
                    raise IdentityError("余额不足，请联系管理员调整余额。")
                cursor = self._conn.execute(
                    "INSERT INTO web_run_quota_reservations(id,account_id,conversation_id,month_key,reserved_tokens,status,created_at,updated_at,"
                    "token_price_fen_per_million,reserved_amount_units,input_price_fen_per_million,output_price_fen_per_million,"
                    "reserved_input_amount_units,reserved_output_amount_units,subscription_quota_units,reserved_subscription_amount_units,"
                    "reserved_balance_amount_units,subscription_period_key,subscription_period_quota_units,reservation_type,service_category,"
                    "meter_unit,meter_quantity,provider,model,native_rate_fen,native_rate_denominator,parent_run_id) "
                    "VALUES(?,?,?,?,?,'reserved',?,?,?,?,?,?,?,?,?,?,?,?,?,'service',?,?,?,?,?,?,?,?)",
                    (reservation_id, account_id, conversation_id or ("service:" + reservation_id), month_key, input_tokens + output_tokens, now, now,
                     input_price_fen_per_million, estimated_amount, input_price_fen_per_million, output_price_fen_per_million,
                     input_tokens * input_price_fen_per_million, output_tokens * output_price_fen_per_million,
                     quota_units, reserved_subscription, reserved_balance, period_key, period_quota_units,
                     service_category, meter_unit, estimated_quantity, provider, model, native_rate_fen,
                     native_rate_denominator, parent_run_id),
                )
                if cursor.rowcount != 1:
                    raise IdentityError("Could not reserve service usage")
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def settle_service_quota_reservation(
        self, reservation_id: str, *, quantity: int, input_tokens: int = 0, output_tokens: int = 0,
        usage_note: str = "专业模型用量", meter_unit: str | None = None,
    ) -> bool:
        if meter_unit not in {None, "token"}:
            raise IdentityError("Invalid service settlement unit")
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT * FROM web_run_quota_reservations WHERE id=? AND reservation_type='service' AND status='reserved'",
                    (reservation_id,),
                ).fetchone()
                if row is None:
                    self._conn.commit()
                    return False
                changed = self._settle_reservation_locked(
                    row, max(input_tokens, 0), max(output_tokens, 0), now,
                    usage_note=usage_note, native_quantity=max(quantity, 0),
                    service_meter_unit=meter_unit,
                )
                self._conn.commit()
                return changed
            except Exception:
                self._conn.rollback()
                raise

    def settle_run_quota_reservation(self, run_id: str, input_tokens: int, output_tokens: int = 0) -> bool:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT * FROM web_run_quota_reservations WHERE run_id=? AND reservation_type='run' AND status='reserved'", (run_id,),
                ).fetchone()
                if row is None:
                    self._conn.commit()
                    return False
                changed = self._settle_reservation_locked(row, max(input_tokens, 0), max(output_tokens, 0), now)
                self._conn.commit()
                return changed
            except Exception:
                self._conn.rollback()
                raise

    def settle_run_quota_reservation_by_id(
        self, reservation_id: str, input_tokens: int, output_tokens: int = 0, *, usage_note: str = "模型 Token 用量",
    ) -> bool:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT * FROM web_run_quota_reservations WHERE id=? AND reservation_type='run' AND status='reserved' AND run_id IS NULL",
                    (reservation_id,),
                ).fetchone()
                if row is None:
                    self._conn.commit()
                    return False
                changed = self._settle_reservation_locked(
                    row, max(input_tokens, 0), max(output_tokens, 0), now, usage_note=usage_note,
                )
                self._conn.commit()
                return changed
            except Exception:
                self._conn.rollback()
                raise

    def _settle_reservation_locked(
        self, row: sqlite3.Row, input_tokens: int, output_tokens: int, now: str, *,
        usage_note: str = "模型 Token 用量", native_quantity: int | None = None,
        service_meter_unit: str | None = None,
    ) -> bool:
        input_tokens = max(input_tokens, 0)
        output_tokens = max(output_tokens, 0)
        input_price = int(row["input_price_fen_per_million"])
        output_price = int(row["output_price_fen_per_million"])
        total_tokens = input_tokens + output_tokens
        input_amount = input_tokens * input_price
        output_amount = output_tokens * output_price
        native_quantity = max(int(native_quantity or 0), 0)
        native_rate = int(row["native_rate_fen"] or 0)
        native_denominator = max(int(row["native_rate_denominator"] or 1), 1)
        native_amount = (native_quantity * native_rate * _CURRENCY_UNITS_PER_FEN + native_denominator - 1) // native_denominator
        amount = input_amount + output_amount + native_amount
        settled_meter_unit = service_meter_unit or row["meter_unit"]
        settled_meter_quantity = (
            total_tokens if row["reservation_type"] == "service" and settled_meter_unit == "token"
            else native_quantity if row["reservation_type"] == "service" else row["meter_quantity"]
        )
        settled_native_rate = 0 if row["reservation_type"] == "service" and settled_meter_unit == "token" else native_rate
        subscription_used = self._conn.execute(
            "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
            "WHERE account_id=? AND month_key=? AND status='settled'",
            (row["account_id"], row["month_key"]),
        ).fetchone()[0]
        subscription_held = self._conn.execute(
            "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
            "WHERE account_id=? AND month_key=? AND status='reserved' AND id<>?",
            (row["account_id"], row["month_key"], row["id"]),
        ).fetchone()[0]
        subscription_remaining = max(
            int(row["subscription_quota_units"]) - int(subscription_used or 0) - int(subscription_held or 0), 0,
        )
        period_key = row["subscription_period_key"]
        period_quota_units = int(row["subscription_period_quota_units"] or 0)
        if period_key:
            period_used = self._conn.execute(
                "SELECT COALESCE(SUM(settled_subscription_amount_units),0) FROM web_run_quota_reservations "
                "WHERE account_id=? AND subscription_period_key=? AND status='settled'",
                (row["account_id"], period_key),
            ).fetchone()[0]
            period_held = self._conn.execute(
                "SELECT COALESCE(SUM(reserved_subscription_amount_units),0) FROM web_run_quota_reservations "
                "WHERE account_id=? AND subscription_period_key=? AND status='reserved' AND id<>?",
                (row["account_id"], period_key, row["id"]),
            ).fetchone()[0]
            subscription_remaining = min(
                subscription_remaining,
                max(period_quota_units - int(period_used or 0) - int(period_held or 0), 0),
            )
        subscription_amount = min(amount, subscription_remaining)
        requested_balance_amount = amount - subscription_amount
        balance = self._conn.execute(
            "SELECT balance_units,debt_units FROM web_account_balances WHERE account_id=?", (row["account_id"],),
        ).fetchone()
        balance_units = int(balance["balance_units"]) if balance else 0
        debt_units = int(balance["debt_units"]) if balance else 0
        other_held = self._conn.execute(
            "SELECT COALESCE(SUM(reserved_balance_amount_units),0) FROM web_run_quota_reservations "
            "WHERE account_id=? AND status='reserved' AND id<>?",
            (row["account_id"], row["id"]),
        ).fetchone()[0]
        available_balance = max(balance_units - int(other_held or 0), 0)
        balance_amount = min(requested_balance_amount, available_balance)
        unpaid_amount = requested_balance_amount - balance_amount
        cursor = self._conn.execute(
            "UPDATE web_run_quota_reservations SET status='settled',settled_tokens=?,settled_amount_units=?,settled_at=?,updated_at=?,"
            "settled_input_tokens=?,settled_output_tokens=?,settled_input_amount_units=?,settled_output_amount_units=?,"
            "settled_subscription_amount_units=?,settled_balance_amount_units=?,settled_unpaid_amount_units=?,meter_quantity=?,"
            "meter_unit=COALESCE(?,meter_unit),native_rate_fen=CASE WHEN ?='token' THEN 0 ELSE native_rate_fen END "
            "WHERE id=? AND status='reserved'",
            (total_tokens, amount, now, now, input_tokens, output_tokens, input_amount, output_amount,
             subscription_amount, balance_amount, unpaid_amount, settled_meter_quantity,
             service_meter_unit, service_meter_unit, row["id"]),
        )
        if cursor.rowcount != 1:
            return False
        if amount > 0:
            self._conn.execute(
                "INSERT INTO web_account_balances(account_id,balance_units,debt_units,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(account_id) DO UPDATE SET balance_units=balance_units-?,debt_units=debt_units+?,updated_at=excluded.updated_at",
                (row["account_id"], -balance_amount, unpaid_amount, now, balance_amount, unpaid_amount),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO web_billing_transactions(id,account_id,amount_units,kind,tokens,token_price_fen_per_million,run_id,note,created_at,input_tokens,output_tokens,input_price_fen_per_million,output_price_fen_per_million,subscription_amount_units,unpaid_amount_units,reservation_id,service_category,meter_unit,meter_quantity,provider,model,native_rate_fen,native_rate_denominator,parent_run_id) "
                "VALUES(?,?,?,'usage',?,?,?, ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, row["account_id"], -balance_amount, total_tokens, input_price, row["run_id"], usage_note, now,
                 input_tokens, output_tokens, input_price, output_price, subscription_amount, unpaid_amount,
                 row["id"], row["service_category"], settled_meter_unit, settled_meter_quantity,
                 row["provider"], row["model"], settled_native_rate, native_denominator, row["parent_run_id"]),
            )
        return True

    def reconcile_run_quota_reservations(
        self,
        account_id: str,
        *,
        active_run_ids: set[str],
        active_conversation_ids: set[str],
        run_usage: dict[str, tuple[int, int] | int],
    ) -> tuple[int, int]:
        """Close abandoned Run reservations and stale service reservations."""

        now = _stamp(_utcnow())
        stale_before = _stamp(_utcnow() - SERVICE_RESERVATION_STALE_AFTER)
        settled = released = 0
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                rows = self._conn.execute(
                    "SELECT * FROM web_run_quota_reservations "
                    "WHERE account_id=? AND reservation_type='run' AND status='reserved'",
                    (account_id,),
                ).fetchall()
                stale_service_rows = self._conn.execute(
                    "SELECT id,parent_run_id,conversation_id FROM web_run_quota_reservations "
                    "WHERE account_id=? AND reservation_type='service' AND status='reserved' AND created_at<?",
                    (account_id, stale_before),
                ).fetchall()
                for row in stale_service_rows:
                    if row["parent_run_id"] in active_run_ids or row["conversation_id"] in active_conversation_ids:
                        continue
                    released += self._conn.execute(
                        "UPDATE web_run_quota_reservations SET status='released',updated_at=? "
                        "WHERE id=? AND reservation_type='service' AND status='reserved'",
                        (now, row["id"]),
                    ).rowcount
                for row in rows:
                    run_id = row["run_id"]
                    if run_id and run_id not in active_run_ids and run_id in run_usage:
                        usage = run_usage[run_id]
                        input_tokens, output_tokens = usage if isinstance(usage, tuple) else (max(int(usage), 0), 0)
                        changed = int(self._settle_reservation_locked(row, input_tokens, output_tokens, now))
                        settled += changed
                    elif run_id is None and row["conversation_id"] not in active_conversation_ids:
                        released += self._conn.execute(
                            "UPDATE web_run_quota_reservations SET status='released',updated_at=? "
                            "WHERE id=? AND status='reserved'",
                            (now, row["id"]),
                        ).rowcount
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return settled, released

    def set_service_grant(self, account_id: str, *, api_enabled: bool, service_enabled: bool,
                          allowed_agents: list[str], allowed_models: list[str],
                          monthly_quota: int, concurrency_limit: int, all_agents: bool = False,
                          monthly_quota_fen: int = 0, subscription_period_kind: str = "none",
                          subscription_period_quota_fen: int = 0, actor_account_id: str) -> AccountServiceGrant:
        if not 1 <= concurrency_limit <= MAX_CONCURRENCY_LIMIT:
            raise IdentityError("Invalid service grant limits")
        agents = sorted({str(value).strip() for value in allowed_agents if str(value).strip()})
        models = sorted({str(value).strip() for value in allowed_models if str(value).strip()})
        if len(agents) > MAX_SERVICE_GRANT_ITEMS or len(models) > MAX_SERVICE_GRANT_ITEMS:
            raise IdentityError("Service grant scope exceeds the supported number of Agents or models")
        all_agents = bool(all_agents)
        if all_agents:
            agents = []
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                account = self._conn.execute("SELECT role FROM web_accounts WHERE id=?", (account_id,)).fetchone()
                if account is None:
                    raise IdentityError("Account is unavailable")
                if service_enabled and account["role"] != "admin" and not (
                    all_agents or agents or models or concurrency_limit > 1
                ):
                    raise IdentityError(
                        "Service permission needs at least one Agent, model, quota or a concurrency limit above 1"
                    )
                self._conn.execute(
                    "INSERT INTO account_service_grants(account_id,api_enabled,service_enabled,allowed_agents,allowed_models,monthly_quota,concurrency_limit,all_agents,revision,updated_at,monthly_quota_fen,subscription_period_kind,subscription_period_quota_fen) "
                    "VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET api_enabled=excluded.api_enabled,service_enabled=excluded.service_enabled,allowed_agents=excluded.allowed_agents,allowed_models=excluded.allowed_models,monthly_quota=excluded.monthly_quota,monthly_quota_fen=excluded.monthly_quota_fen,subscription_period_kind=excluded.subscription_period_kind,subscription_period_quota_fen=excluded.subscription_period_quota_fen,concurrency_limit=excluded.concurrency_limit,all_agents=excluded.all_agents,revision=account_service_grants.revision+1,updated_at=excluded.updated_at",
                    (account_id, int(api_enabled), int(service_enabled), json.dumps(agents), json.dumps(models), 0, concurrency_limit, int(all_agents), now, 0, "none", 0),
                )
                self._conn.execute("UPDATE web_accounts SET api_enabled=?,authz_revision=authz_revision+1,updated_at=? WHERE id=?", (int(api_enabled), now, account_id))
                self._conn.execute("INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), actor_account_id, account_id, "authorization.grant_updated", "success", now))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self.service_grant(account_id)

    def set_project_owner(self, project_id: str, owner_account_id: str, *, actor_account_id: str | None = None) -> None:
        if not project_id.strip():
            raise IdentityError("Project id is required")
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                if self._conn.execute("SELECT 1 FROM web_accounts WHERE id=? AND status='active'", (owner_account_id,)).fetchone() is None:
                    raise IdentityError("Account is unavailable")
                previous = self._conn.execute("SELECT owner_account_id FROM web_project_owners WHERE project_id=?", (project_id,)).fetchone()
                self._conn.execute("INSERT INTO web_project_owners(project_id,owner_account_id,created_at) VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET owner_account_id=excluded.owner_account_id", (project_id, owner_account_id, now))
                if actor_account_id is not None:
                    self._conn.execute(
                        "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
                        (str(uuid.uuid4()), actor_account_id, owner_account_id, "project.owner_transferred" if previous and previous[0] != owner_account_id else "project.owner_assigned", "success", now),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def owned_project_ids(self, account_id: str) -> list[str]:
        with self._lock:
            rows = self._conn.execute("SELECT project_id FROM web_project_owners WHERE owner_account_id=? ORDER BY project_id", (account_id,)).fetchall()
        return [str(row[0]) for row in rows]

    def project_owner_account_id(self, project_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT owner_account_id FROM web_project_owners WHERE project_id=?", (project_id,)).fetchone()
        return str(row[0]) if row is not None else None

    def access_keys_for_project(self, owner_account_id: str, project_id: str) -> list[str]:
        """Return active, unexpired access keys that can access a project."""
        now = _stamp(_utcnow())
        with self._lock:
            rows = self._conn.execute(
                "SELECT name,project_ids FROM service_access_keys "
                "WHERE owner_account_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
                (owner_account_id, now),
            ).fetchall()
        names = []
        for row in rows:
            try:
                allowed_projects = json.loads(row["project_ids"]) if row["project_ids"] is not None else None
            except (TypeError, json.JSONDecodeError):
                # Malformed legacy grants are treated as unrestricted for safety.
                allowed_projects = None
            if allowed_projects is None or project_id in allowed_projects:
                names.append(str(row["name"]))
        return names

    def _require_no_project_deletion_claim(self, owner_account_id: str, project_ids: list[str] | None) -> None:
        rows = self._conn.execute(
            "SELECT project_id FROM project_deletion_claims WHERE owner_account_id=?",
            (owner_account_id,),
        ).fetchall()
        claimed = {str(row[0]) for row in rows}
        if claimed and (project_ids is None or claimed.intersection(project_ids)):
            raise IdentityError("An API key cannot be granted access while a project is being deleted")

    def begin_project_deletion(self, owner_account_id: str, project_id: str) -> None:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                owner = self._conn.execute(
                    "SELECT 1 FROM web_project_owners WHERE project_id=? AND owner_account_id=?",
                    (project_id, owner_account_id),
                ).fetchone()
                if owner is None:
                    raise KeyError("Project not found")
                if self._conn.execute(
                    "SELECT 1 FROM project_deletion_claims WHERE project_id=?", (project_id,)
                ).fetchone() is not None:
                    raise IdentityError("Project deletion is already in progress")
                rows = self._conn.execute(
                    "SELECT name,project_ids FROM service_access_keys "
                    "WHERE owner_account_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
                    (owner_account_id, now),
                ).fetchall()
                names = []
                for row in rows:
                    try:
                        allowed_projects = json.loads(row["project_ids"]) if row["project_ids"] is not None else None
                    except (TypeError, json.JSONDecodeError):
                        allowed_projects = None
                    if allowed_projects is None or project_id in allowed_projects:
                        names.append(str(row["name"]))
                if names:
                    raise IdentityError(
                        "This project is still accessible to API keys (" + ", ".join(names)
                        + "). Revoke the project permission from those keys before archiving, removing, or deleting it."
                    )
                self._conn.execute(
                    "INSERT INTO project_deletion_claims(project_id,owner_account_id,created_at) VALUES(?,?,?)",
                    (project_id, owner_account_id, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def release_project_deletion(self, project_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM project_deletion_claims WHERE project_id=?", (project_id,))

    def delete_project_owner(self, project_id: str) -> None:
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute("DELETE FROM web_project_owners WHERE project_id=?", (project_id,))
                self._conn.execute("DELETE FROM web_account_project_orders WHERE project_id=?", (project_id,))
                self._conn.execute("DELETE FROM project_deletion_claims WHERE project_id=?", (project_id,))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def project_order(self, account_id: str, state: str) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT project_id FROM web_account_project_orders WHERE account_id=? AND state=? ORDER BY position",
                (account_id, state),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def set_project_order(
        self,
        account_id: str,
        state: str,
        project_ids: list[str],
        visible_project_ids: list[str],
    ) -> None:
        if state not in {"active", "archived", "removed"}:
            raise IdentityError("Project state is invalid")
        if len(project_ids) != len(set(project_ids)) or set(project_ids) != set(visible_project_ids):
            raise IdentityError("Project order must include every owned project in the selected list exactly once")
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    "DELETE FROM web_account_project_orders WHERE account_id=? AND state=?",
                    (account_id, state),
                )
                self._conn.executemany(
                    "INSERT INTO web_account_project_orders(account_id,state,project_id,position) VALUES(?,?,?,?)",
                    ((account_id, state, project_id, position) for position, project_id in enumerate(project_ids)),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    @staticmethod
    def scope_is_meaningful(grant: AccountServiceGrant) -> bool:
        """A service grant only means something once it actually widens some scope.

        `service_enabled` alone is not enough: an enabled grant with no agents, no
        quota and the default concurrency would block re-application while granting
        nothing, which is a dead end for the user.
        """
        return grant.all_agents or bool(grant.allowed_agents or grant.allowed_models) or grant.concurrency_limit > 1

    @staticmethod
    def grant_satisfies(kind: str, grant: AccountServiceGrant) -> bool:
        """Whether the currently effective grant already covers this request kind."""
        # Effective grant decides; request history is only an audit trail.
        if kind == "api_access":
            return grant.api_enabled
        if kind == "service_grant":
            return grant.service_enabled and WebIdentityStore.scope_is_meaningful(grant)
        return False

    def effective_grant(self, account_id: str) -> AccountServiceGrant:
        return self.service_grant(account_id)

    def create_permission_request(self, account_id: str, *, kind: str, payload: dict[str, object]) -> PermissionChangeRequest:
        if kind not in {"api_access", "service_grant"}:
            raise IdentityError("Unsupported permission request")
        request_id, now = str(uuid.uuid4()), _stamp(_utcnow())
        with self._lock:
            if self.grant_satisfies(kind, self.service_grant(account_id)):
                raise IdentityError("Permission is already effective")
            pending = self._conn.execute(
                "SELECT * FROM permission_change_requests WHERE account_id=? AND kind=? AND status='pending' "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (account_id, kind),
            ).fetchone()
            if pending is not None:
                return self._permission_request(pending)
            self._conn.execute("INSERT INTO permission_change_requests(id,account_id,requested_by,kind,payload,status,created_at) VALUES(?,?,?,?,?,'pending',?)", (request_id, account_id, account_id, kind, json.dumps(payload, sort_keys=True), now))
            row = self._conn.execute("SELECT * FROM permission_change_requests WHERE id=?", (request_id,)).fetchone()
        return self._permission_request(row)

    @staticmethod
    def _permission_request(row: sqlite3.Row) -> PermissionChangeRequest:
        return PermissionChangeRequest(row["id"], row["account_id"], row["requested_by"], row["kind"], json.loads(row["payload"]), row["status"], row["reviewed_by"], row["created_at"], row["reviewed_at"])

    def permission_requests(self, *, account_id: str | None = None, status: str | None = None) -> list[PermissionChangeRequest]:
        clauses, values = [], []
        if account_id: clauses.append("account_id=?"); values.append(account_id)
        if status: clauses.append("status=?"); values.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM permission_change_requests{where} ORDER BY created_at,rowid", values).fetchall()
        grants: dict[str, AccountServiceGrant] = {}
        result: list[PermissionChangeRequest] = []
        active_seen: set[tuple[str, str]] = set()
        for row in reversed(rows):
            account_id, kind = str(row["account_id"]), str(row["kind"])
            key = (account_id, kind)
            if row["status"] in {"pending", "approved"}:
                if key in active_seen:
                    continue
                active_seen.add(key)
            if row["status"] == "approved":
                # An approval only stays visible while the grant it produced is still in force.
                # Once an administrator revokes it, the row is history and must not gate new requests.
                if account_id not in grants:
                    grants[account_id] = self.service_grant(account_id)
                if not self.grant_satisfies(kind, grants[account_id]):
                    continue
            result.append(self._permission_request(row))
        # Newest first: callers (and the Web UI) treat index 0 as the latest state.
        return result

    def _apply_approved_request(self, account_id: str, kind: str, payload: dict[str, object], *,
                                actor_account_id: str, now: str) -> AccountServiceGrant:
        """Materialize an approved permission request into the live service grant.

        Runs inside the caller's transaction; it must not open a new one.
        """
        current = self._conn.execute("SELECT * FROM account_service_grants WHERE account_id=?", (account_id,)).fetchone()
        account = self._conn.execute("SELECT role FROM web_accounts WHERE id=?", (account_id,)).fetchone()
        account_is_admin = account is not None and account["role"] == "admin"
        api_enabled = bool(current["api_enabled"]) if current is not None else False
        service_enabled = bool(current["service_enabled"]) if current is not None else False
        agents = list(json.loads(current["allowed_agents"])) if current is not None else []
        models = list(json.loads(current["allowed_models"])) if current is not None else []
        quota_fen = 0
        period_kind = "none"
        period_quota_fen = 0
        concurrency = int(current["concurrency_limit"]) if current is not None else 1
        all_agents = bool(current["all_agents"]) if current is not None else False

        if kind == "api_access":
            api_enabled = True
        elif kind == "service_grant":
            # Service grants widen Agent/quota/concurrency; they must not silently grant API access.
            service_enabled = True
            requested_agents = payload.get("allowed_agents")
            requested_models = payload.get("allowed_models")
            requested_all_agents = payload.get("all_agents")
            if isinstance(requested_all_agents, bool):
                all_agents = requested_all_agents
            if isinstance(requested_agents, list):
                agents = [str(value) for value in requested_agents]
            if isinstance(requested_models, list):
                models = [str(value) for value in requested_models]
            requested_concurrency = payload.get("concurrency_limit")
            if isinstance(requested_concurrency, int) and not isinstance(requested_concurrency, bool) and requested_concurrency >= 1:
                concurrency = requested_concurrency

        clean_agents = sorted({value.strip() for value in agents if value.strip()})
        clean_models = sorted({value.strip() for value in models if value.strip()})
        if len(clean_agents) > MAX_SERVICE_GRANT_ITEMS or len(clean_models) > MAX_SERVICE_GRANT_ITEMS:
            raise IdentityError("Service grant scope exceeds the supported number of Agents or models")
        if not 1 <= concurrency <= MAX_CONCURRENCY_LIMIT:
            raise IdentityError("Service grant limits exceed the supported maximum")
        if all_agents:
            clean_agents = []

        # Approving a service request with nothing to grant would create an enabled-but-empty
        # grant that blocks future requests while giving the user no capability. Refuse instead.
        if kind == "service_grant" and not (
            account_is_admin or all_agents or clean_agents or clean_models or concurrency > 1
        ):
            raise IdentityError(
                "Service permission needs at least one Agent, model, quota or a concurrency limit above 1"
            )

        self._conn.execute(
            "INSERT INTO account_service_grants(account_id,api_enabled,service_enabled,allowed_agents,allowed_models,monthly_quota,concurrency_limit,all_agents,revision,updated_at,monthly_quota_fen,subscription_period_kind,subscription_period_quota_fen) "
            "VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET api_enabled=excluded.api_enabled,service_enabled=excluded.service_enabled,"
            "allowed_agents=excluded.allowed_agents,allowed_models=excluded.allowed_models,monthly_quota=excluded.monthly_quota,monthly_quota_fen=excluded.monthly_quota_fen,"
            "subscription_period_kind=excluded.subscription_period_kind,subscription_period_quota_fen=excluded.subscription_period_quota_fen,"
            "concurrency_limit=excluded.concurrency_limit,all_agents=excluded.all_agents,revision=account_service_grants.revision+1,updated_at=excluded.updated_at",
            (account_id, int(api_enabled), int(service_enabled), json.dumps(clean_agents), json.dumps(clean_models), 0, concurrency, int(all_agents), now, quota_fen, period_kind, period_quota_fen),
        )
        self._conn.execute(
            "UPDATE web_accounts SET api_enabled=?,authz_revision=authz_revision+1,updated_at=? WHERE id=?",
            (int(api_enabled), now, account_id),
        )
        self._conn.execute(
            "INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), actor_account_id, account_id, "authorization.grant_applied", "success", now),
        )
        return self.service_grant(account_id)

    def review_permission_request(self, request_id: str, *, approved: bool, reviewer_id: str,
                                  approval_payload: dict[str, object] | None = None) -> PermissionChangeRequest:
        now = _stamp(_utcnow())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute("SELECT * FROM permission_change_requests WHERE id=?", (request_id,)).fetchone()
                if row is None or row["status"] != "pending":
                    raise IdentityError("Permission request is no longer pending")
                request_payload = json.loads(row["payload"])
                if approval_payload:
                    request_payload.update(approval_payload)
                status = "approved" if approved else "rejected"
                if approved and approval_payload:
                    self._conn.execute(
                        "UPDATE permission_change_requests SET payload=? WHERE id=? AND status='pending'",
                        (json.dumps(request_payload, sort_keys=True), request_id),
                    )
                self._conn.execute("UPDATE permission_change_requests SET status=?,reviewed_by=?,reviewed_at=? WHERE id=? AND status='pending'", (status, reviewer_id, now, request_id))
                if approved:
                    self._conn.execute(
                        "UPDATE permission_change_requests SET status='cancelled',reviewed_by=?,reviewed_at=? "
                        "WHERE account_id=? AND kind=? AND status='pending' AND id<>?",
                        (reviewer_id, now, row["account_id"], row["kind"], request_id),
                    )
                    self._apply_approved_request(
                        str(row["account_id"]), str(row["kind"]), request_payload, actor_account_id=reviewer_id, now=now,
                    )
                self._conn.execute("INSERT INTO web_audit_events(id,actor_account_id,account_id,action,result,created_at) VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), reviewer_id, row["account_id"], "authorization.request_reviewed", status, now))
                self._conn.commit()
                updated = self._conn.execute("SELECT * FROM permission_change_requests WHERE id=?", (request_id,)).fetchone()
            except Exception:
                self._conn.rollback()
                raise
        return self._permission_request(updated)


__all__ = ["AccountCleanupJob", "AccountServiceGrant", "IdentityError", "PermissionChangeRequest", "WebAccount", "WebIdentityStore", "digest_token", "hash_password", "normalize_email", "normalize_login", "verify_password"]
