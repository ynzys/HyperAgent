from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from .models import (
    ApplicationSettings,
    Approval,
    ApprovalStatus,
    Artifact,
    ConversationDetail,
    ConversationState,
    ConversationSummary,
    ContextSettings,
    DEFAULT_AUTO_COMPACT_THRESHOLD,
    DEFAULT_PROJECT_PERMISSION_PRESET,
    DEFAULT_WEB_HOME_URL,
    Message,
    MessageRole,
    ModelCapability,
    ModelCapabilitySource,
    ModelProfile,
    Project,
    ProjectPermissionPreset,
    PermissionPolicy,
    ProjectState,
    Run,
    RunSummary,
    RunStatus,
    RequestProtocol,
    TransportMode,
    normalize_request_protocol,
    normalize_transport_settings,
    normalize_permission_policy,
    permission_policy_for_preset,
)
from .model_catalog import DiscoveredModel

logger = logging.getLogger("hyperagent.store")


def now() -> str:
    return datetime.now(UTC).isoformat()


def uid() -> str:
    return str(uuid.uuid4())


def dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connections = threading.local()
        self._connections.conn = self._connect()
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._connections, "conn", None)
        if conn is None:
            conn = self._connect()
            self._connections.conn = conn
        return conn

    def migrate(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
              id TEXT PRIMARY KEY, canonical_path TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL,
              trust_state TEXT NOT NULL, permission_policy_json TEXT NOT NULL, created_at TEXT NOT NULL, last_opened_at TEXT NOT NULL,
              archived_at TEXT, removed_at TEXT, list_order INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS model_profiles (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, base_url TEXT NOT NULL,
              model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
              request_protocol TEXT NOT NULL DEFAULT 'chat_completions' CHECK (request_protocol IN ('chat_completions', 'responses')),
              transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '',
              is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_catalog (
              profile_id TEXT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
              model_id TEXT NOT NULL,
              context_window INTEGER,
              capability_source TEXT NOT NULL DEFAULT 'unknown',
              discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              PRIMARY KEY (profile_id, model_id)
            );
            CREATE TABLE IF NOT EXISTS context_settings (
              singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
              auto_compact_threshold REAL NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS application_settings (
              singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
              default_web_url TEXT NOT NULL, default_project_permission_preset TEXT NOT NULL DEFAULT 'controlled',
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS conversations (
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
              lifecycle_state TEXT NOT NULL, model_profile_id TEXT REFERENCES model_profiles(id),
              model_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT,
              list_order INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS runtime_bindings (
              conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
              runtime_kind TEXT NOT NULL, thread_id TEXT UNIQUE NOT NULL, runtime_version TEXT NOT NULL,
              config_fingerprint TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
              id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
              run_id TEXT, role TEXT NOT NULL, content TEXT NOT NULL, state TEXT NOT NULL,
              created_at TEXT NOT NULL, completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS runs (
              id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
              trigger_message_id TEXT NOT NULL REFERENCES messages(id), sequence INTEGER NOT NULL,
              status TEXT NOT NULL, model_snapshot_json TEXT NOT NULL, capability_snapshot_json TEXT NOT NULL,
              permission_policy_json TEXT NOT NULL DEFAULT '{}',
              error_code TEXT, error_message TEXT, started_at TEXT, finished_at TEXT,
              UNIQUE(conversation_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS run_capability_snapshots (
              run_id TEXT NOT NULL REFERENCES runs(id),
              revision INTEGER NOT NULL,
              snapshot_json TEXT NOT NULL,
              snapshot_hash TEXT NOT NULL,
              created_at TEXT NOT NULL,
              PRIMARY KEY (run_id, revision)
            );
            CREATE TABLE IF NOT EXISTS events (
              id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
              kind TEXT NOT NULL, payload_json TEXT NOT NULL, occurred_at TEXT NOT NULL,
              UNIQUE(run_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS compactions (
              conversation_id TEXT NOT NULL REFERENCES conversations(id), event_key TEXT NOT NULL,
              source TEXT NOT NULL, run_id TEXT REFERENCES runs(id), summary TEXT NOT NULL,
              summary_message_id TEXT NOT NULL, notice_message_id TEXT, created_at TEXT NOT NULL,
              summary_status TEXT NOT NULL DEFAULT 'valid', summary_issue TEXT,
              model_id TEXT, context_window INTEGER, auto_compact_threshold REAL,
              PRIMARY KEY (conversation_id, event_key)
            );
            CREATE TABLE IF NOT EXISTS approvals (
              id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), status TEXT NOT NULL,
              action_kind TEXT NOT NULL, action_payload_json TEXT NOT NULL, decision TEXT,
              requested_at TEXT NOT NULL, decided_at TEXT
            );
            CREATE TABLE IF NOT EXISTS artifacts (
              id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), kind TEXT NOT NULL,
              display_name TEXT NOT NULL, locator TEXT NOT NULL, metadata_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            """
        )
        self._drop_column_if_present("model_profiles", "context_window")
        self._drop_column_if_present("model_profiles", "output_token_reserve")

        profile_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        if "request_protocol" not in profile_columns:
            self.conn.execute("ALTER TABLE model_profiles ADD COLUMN request_protocol TEXT NOT NULL DEFAULT 'chat_completions'")
        if "transport_mode" not in profile_columns:
            self.conn.execute("ALTER TABLE model_profiles ADD COLUMN transport_mode TEXT NOT NULL DEFAULT 'system'")
        if "proxy_url" not in profile_columns:
            self.conn.execute("ALTER TABLE model_profiles ADD COLUMN proxy_url TEXT NOT NULL DEFAULT ''")
        self._migrate_model_profile_request_protocols()
        self._migrate_model_profile_transport_settings()
        self._migrate_model_catalog()
        application_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        if "default_project_permission_preset" not in application_columns:
            self.conn.execute("ALTER TABLE application_settings ADD COLUMN default_project_permission_preset TEXT NOT NULL DEFAULT 'controlled'")
        self.conn.execute(
            """INSERT OR IGNORE INTO context_settings (singleton, auto_compact_threshold, updated_at)
               VALUES (1, ?, ?)""",
            (DEFAULT_AUTO_COMPACT_THRESHOLD, now()),
        )
        self.conn.execute(
            """INSERT OR IGNORE INTO application_settings
               (singleton, default_web_url, default_project_permission_preset, updated_at)
               VALUES (1, ?, ?, ?)""",
            (DEFAULT_WEB_HOME_URL, DEFAULT_PROJECT_PERMISSION_PRESET, now()),
        )

        compaction_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(compactions)")}
        if "summary_status" not in compaction_columns:
            self.conn.execute("ALTER TABLE compactions ADD COLUMN summary_status TEXT NOT NULL DEFAULT 'valid'")
        if "summary_issue" not in compaction_columns:
            self.conn.execute("ALTER TABLE compactions ADD COLUMN summary_issue TEXT")
        if "model_id" not in compaction_columns:
            self.conn.execute("ALTER TABLE compactions ADD COLUMN model_id TEXT")
        if "context_window" not in compaction_columns:
            self.conn.execute("ALTER TABLE compactions ADD COLUMN context_window INTEGER")
        if "auto_compact_threshold" not in compaction_columns:
            self.conn.execute("ALTER TABLE compactions ADD COLUMN auto_compact_threshold REAL")

        project_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(projects)")}
        if "archived_at" not in project_columns:
            self.conn.execute("ALTER TABLE projects ADD COLUMN archived_at TEXT")
        if "removed_at" not in project_columns:
            self.conn.execute("ALTER TABLE projects ADD COLUMN removed_at TEXT")
        if "list_order" not in project_columns:
            self.conn.execute("ALTER TABLE projects ADD COLUMN list_order INTEGER NOT NULL DEFAULT 0")
            rows = self.conn.execute("SELECT id FROM projects ORDER BY last_opened_at DESC, id").fetchall()
            self.conn.executemany("UPDATE projects SET list_order = ? WHERE id = ?", enumerate(row["id"] for row in rows))
        if "permission_policy_json" not in project_columns:
            self.conn.execute("ALTER TABLE projects ADD COLUMN permission_policy_json TEXT NOT NULL DEFAULT ''")
        default_policy_json = permission_policy_for_preset(DEFAULT_PROJECT_PERMISSION_PRESET).model_dump_json()
        self.conn.execute(
            "UPDATE projects SET permission_policy_json = ? WHERE permission_policy_json IS NULL OR permission_policy_json = ''",
            (default_policy_json,),
        )
        self._migrate_project_permission_policies()

        run_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(runs)")}
        if "permission_policy_json" not in run_columns:
            self.conn.execute("ALTER TABLE runs ADD COLUMN permission_policy_json TEXT NOT NULL DEFAULT '{}'")

        conversation_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(conversations)")}
        if "model_id" not in conversation_columns:
            self.conn.execute("ALTER TABLE conversations ADD COLUMN model_id TEXT")
        if "list_order" not in conversation_columns:
            self.conn.execute("ALTER TABLE conversations ADD COLUMN list_order INTEGER NOT NULL DEFAULT 0")
            rows = self.conn.execute(
                "SELECT id, project_id, lifecycle_state FROM conversations ORDER BY project_id, lifecycle_state, updated_at DESC, id"
            ).fetchall()
            orders: dict[tuple[str, str], int] = {}
            updates: list[tuple[int, str]] = []
            for row in rows:
                key = (row["project_id"], row["lifecycle_state"])
                order = orders.get(key, 0)
                updates.append((order, row["id"]))
                orders[key] = order + 1
            self.conn.executemany("UPDATE conversations SET list_order = ? WHERE id = ?", updates)
        self.conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_messages_conversation
              ON messages(conversation_id, created_at, id);
            CREATE INDEX IF NOT EXISTS idx_messages_run
              ON messages(run_id);
            CREATE INDEX IF NOT EXISTS idx_approvals_run
              ON approvals(run_id);
            CREATE INDEX IF NOT EXISTS idx_artifacts_run
              ON artifacts(run_id);
            CREATE INDEX IF NOT EXISTS idx_conversations_project
              ON conversations(project_id, lifecycle_state, list_order, id);
            """
        )
        self.conn.commit()

    def _drop_column_if_present(self, table: str, column: str) -> None:
        columns = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
        if column in columns:
            self.conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")

    def _migrate_model_catalog(self) -> None:
        """Discard development-era URL-scoped catalogs in favor of profile-scoped records."""

        columns = list(self.conn.execute("PRAGMA table_info(model_catalog)"))
        column_names = {row["name"] for row in columns}
        primary_key = [row["name"] for row in sorted((row for row in columns if row["pk"]), key=lambda row: row["pk"])]
        foreign_keys = list(self.conn.execute("PRAGMA foreign_key_list(model_catalog)"))
        has_profile_cascade = any(
            row["table"] == "model_profiles"
            and row["from"] == "profile_id"
            and row["on_delete"].upper() == "CASCADE"
            for row in foreign_keys
        )
        expected_columns = {
            "profile_id",
            "model_id",
            "context_window",
            "capability_source",
            "discovered_at",
            "updated_at",
        }
        if column_names == expected_columns and primary_key == ["profile_id", "model_id"] and has_profile_cascade:
            return

        self.conn.execute("DROP TABLE model_catalog")
        self.conn.execute(
            """CREATE TABLE model_catalog (
                 profile_id TEXT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
                 model_id TEXT NOT NULL,
                 context_window INTEGER,
                 capability_source TEXT NOT NULL DEFAULT 'unknown',
                 discovered_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL,
                 PRIMARY KEY (profile_id, model_id)
               )"""
        )

    def _migrate_model_profile_transport_settings(self) -> None:
        """Normalize legacy rows before Pydantic reads them back from SQLite."""
        rows = self.conn.execute("SELECT id, transport_mode, proxy_url FROM model_profiles").fetchall()
        updates: list[tuple[str, str, str]] = []
        for row in rows:
            try:
                mode, proxy_url = normalize_transport_settings(row["transport_mode"], row["proxy_url"])
            except ValueError:
                # Older databases have no transport settings. Treat malformed
                # future/experimental rows as the secure default rather than
                # retaining a possibly credential-bearing proxy URL.
                mode, proxy_url = TransportMode.SYSTEM, ""
            if mode != row["transport_mode"] or proxy_url != row["proxy_url"]:
                updates.append((mode.value, proxy_url, row["id"]))
        if updates:
            self.conn.executemany(
                "UPDATE model_profiles SET transport_mode = ?, proxy_url = ?, updated_at = ? WHERE id = ?",
                [(mode, proxy_url, now(), profile_id) for mode, proxy_url, profile_id in updates],
            )

    def _migrate_project_permission_policies(self) -> None:
        """Persist native policy fields while restoring the original preset boundaries."""

        rows = self.conn.execute("SELECT id, permission_policy_json FROM projects").fetchall()
        updates: list[tuple[str, str]] = []
        for row in rows:
            policy = normalize_permission_policy(PermissionPolicy.model_validate_json(row["permission_policy_json"]))
            serialized = policy.model_dump_json()
            if serialized != row["permission_policy_json"]:
                updates.append((serialized, row["id"]))
        if updates:
            self.conn.executemany(
                "UPDATE projects SET permission_policy_json = ? WHERE id = ?",
                updates,
            )

    def _migrate_model_profile_request_protocols(self) -> None:
        """Keep legacy and malformed profiles on the stable Chat Completions default."""
        rows = self.conn.execute("SELECT id, request_protocol FROM model_profiles").fetchall()
        updates: list[tuple[str, str]] = []
        for row in rows:
            try:
                protocol = normalize_request_protocol(row["request_protocol"])
            except ValueError:
                protocol = RequestProtocol.CHAT_COMPLETIONS
            if protocol != row["request_protocol"]:
                updates.append((protocol.value, row["id"]))
        if updates:
            self.conn.executemany(
                "UPDATE model_profiles SET request_protocol = ?, updated_at = ? WHERE id = ?",
                [(protocol, now(), profile_id) for protocol, profile_id in updates],
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def open_project(self, path: str) -> Project:
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError("Project path must be an existing directory")
        timestamp = now()
        default_permission_policy = permission_policy_for_preset(self.application_settings().default_project_permission_preset)
        row = self.conn.execute("SELECT * FROM projects WHERE canonical_path = ?", (str(resolved),)).fetchone()
        with self.transaction() as conn:
            if row:
                conn.execute("UPDATE projects SET last_opened_at = ?, archived_at = NULL, removed_at = NULL WHERE id = ?", (timestamp, row["id"]))
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (row["id"],)).fetchone()
            else:
                project_id = uid()
                conn.execute(
                    """INSERT INTO projects
                       (id, canonical_path, display_name, trust_state, permission_policy_json, created_at, last_opened_at, archived_at, removed_at, list_order)
                       VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)""",
                    (project_id, str(resolved), resolved.name or str(resolved), ProjectState.TRUSTED, default_permission_policy.model_dump_json(), timestamp, timestamp, self._next_project_order(conn)),
                )
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._project(row)

    def project(self, project_id: str) -> Project:
        row = self.conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise KeyError("Project not found")
        return self._project(row)

    def project_permission_policy(self, project_id: str) -> PermissionPolicy:
        row = self.conn.execute("SELECT permission_policy_json FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise KeyError("Project not found")
        raw = row["permission_policy_json"]
        if not raw:
            return permission_policy_for_preset(DEFAULT_PROJECT_PERMISSION_PRESET)
        return normalize_permission_policy(PermissionPolicy.model_validate_json(raw))

    def save_project_permission_policy(self, project_id: str, policy: PermissionPolicy) -> PermissionPolicy:
        normalized = normalize_permission_policy(policy)
        with self.transaction() as conn:
            updated = conn.execute(
                "UPDATE projects SET permission_policy_json = ? WHERE id = ?",
                (normalized.model_dump_json(), project_id),
            ).rowcount
            if not updated:
                raise KeyError("Project not found")
        return normalized

    def save_project_permission_preset(self, project_id: str, preset: ProjectPermissionPreset | str) -> PermissionPolicy:
        return self.save_project_permission_policy(project_id, permission_policy_for_preset(preset))

    def projects(self, state: str = "active") -> list[Project]:
        predicates = {
            "active": "archived_at IS NULL AND removed_at IS NULL",
            "archived": "archived_at IS NOT NULL AND removed_at IS NULL",
            "removed": "removed_at IS NOT NULL",
        }
        if state not in predicates:
            raise ValueError("Project state must be active, archived, or removed")
        predicate = predicates[state]
        return [self._project(r) for r in self.conn.execute(f"SELECT * FROM projects WHERE {predicate} ORDER BY list_order, id")]

    def reorder_projects(self, state: str, project_ids: list[str]) -> list[Project]:
        predicates = {
            "active": "archived_at IS NULL AND removed_at IS NULL",
            "archived": "archived_at IS NOT NULL AND removed_at IS NULL",
            "removed": "removed_at IS NOT NULL",
        }
        if state not in predicates:
            raise ValueError("Project state must be active, archived, or removed")
        if len(project_ids) != len(set(project_ids)):
            raise ValueError("Project order must not contain duplicate project IDs")

        with self.transaction() as conn:
            rows = conn.execute(f"SELECT id FROM projects WHERE {predicates[state]} ORDER BY list_order, id").fetchall()
            visible_ids = [row["id"] for row in rows]
            if set(project_ids) != set(visible_ids) or len(project_ids) != len(visible_ids):
                raise ValueError("Project order must include every project in the selected list exactly once")
            conn.executemany("UPDATE projects SET list_order = ? WHERE id = ?", enumerate(project_ids))
        return self.projects(state)

    def _next_project_order(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT COALESCE(MAX(list_order), -1) + 1 AS next_order FROM projects").fetchone()
        return int(row["next_order"])

    def rename_project(self, project_id: str, display_name: str) -> Project:
        normalized = display_name.strip()
        if not normalized:
            raise ValueError("Project name must not be empty")
        if len(normalized) > 120:
            raise ValueError("Project name must be at most 120 characters")
        with self.transaction() as conn:
            updated = conn.execute("UPDATE projects SET display_name = ? WHERE id = ?", (normalized, project_id))
            if updated.rowcount == 0:
                raise KeyError("Project not found")
        return self.project(project_id)

    def archive_project(self, project_id: str) -> Project:
        with self.transaction() as conn:
            updated = conn.execute("UPDATE projects SET archived_at = ? WHERE id = ? AND removed_at IS NULL", (now(), project_id))
            if updated.rowcount == 0:
                self._project_or_raise(conn, project_id)
                raise RuntimeError("Removed projects cannot be archived")
        return self.project(project_id)

    def restore_project(self, project_id: str) -> Project:
        with self.transaction() as conn:
            updated = conn.execute("UPDATE projects SET archived_at = NULL, last_opened_at = ? WHERE id = ? AND removed_at IS NULL", (now(), project_id))
            if updated.rowcount == 0:
                self._project_or_raise(conn, project_id)
                raise RuntimeError("Removed projects cannot be restored from archive")
        return self.project(project_id)

    def remove_project(self, project_id: str) -> Project:
        with self.transaction() as conn:
            self._require_no_active_project_run(conn, project_id)
            updated = conn.execute(
                "UPDATE projects SET removed_at = ? WHERE id = ? AND archived_at IS NULL",
                (now(), project_id),
            )
            if updated.rowcount == 0:
                self._project_or_raise(conn, project_id)
                raise RuntimeError("Archived projects cannot be removed")
        return self.project(project_id)

    def restore_project_to_list(self, project_id: str) -> Project:
        with self.transaction() as conn:
            updated = conn.execute(
                "UPDATE projects SET removed_at = NULL, last_opened_at = ? WHERE id = ? AND archived_at IS NULL",
                (now(), project_id),
            )
            if updated.rowcount == 0:
                self._project_or_raise(conn, project_id)
                raise RuntimeError("Only removed active projects can be restored to the list")
        return self.project(project_id)

    def project_conversation_ids(self, project_id: str) -> list[str]:
        self.project(project_id)
        return [row["id"] for row in self.conn.execute("SELECT id FROM conversations WHERE project_id = ? ORDER BY id", (project_id,))]

    def project_thread_ids(self, project_id: str) -> list[str]:
        self.project(project_id)
        return [
            row["thread_id"]
            for row in self.conn.execute(
                """SELECT rb.thread_id FROM runtime_bindings rb
                   JOIN conversations c ON c.id = rb.conversation_id
                   WHERE c.project_id = ? ORDER BY rb.thread_id""",
                (project_id,),
            )
        ]

    def require_no_active_project_run(self, project_id: str) -> None:
        with self.transaction() as conn:
            self._require_no_active_project_run(conn, project_id)

    def delete_project(self, project_id: str) -> None:
        with self.transaction() as conn:
            self._require_no_active_project_run(conn, project_id)
            project_runs = "SELECT id FROM runs WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)"
            conn.execute("DELETE FROM compactions WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute(f"DELETE FROM events WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(f"DELETE FROM approvals WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(f"DELETE FROM artifacts WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(f"DELETE FROM run_capability_snapshots WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute("DELETE FROM runtime_bindings WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM runs WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM conversations WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def conversations(
        self,
        project_id: str,
        lifecycle_state: ConversationState = ConversationState.ACTIVE,
    ) -> list[ConversationSummary]:
        lifecycle_state = ConversationState(lifecycle_state)
        rows = self.conn.execute(
            """SELECT c.*, (SELECT status FROM runs r WHERE r.conversation_id = c.id
               AND r.status IN ('queued','resolving','running','waiting_approval','resuming')
               ORDER BY CASE WHEN r.status = 'queued' THEN 1 ELSE 0 END, sequence ASC LIMIT 1) active_run_status
               FROM conversations c WHERE project_id = ? AND lifecycle_state = ? ORDER BY list_order, id""",
            (project_id, lifecycle_state.value),
        )
        return [self._conversation(r) for r in rows]

    def create_conversation(self, project_id: str, model_profile_id: str | None = None, model_id: str | None = None) -> ConversationSummary:
        project = self.project(project_id)
        if project.archived:
            raise RuntimeError("Archived projects cannot create conversations")
        if project.removed:
            raise RuntimeError("Removed projects cannot create conversations")
        if model_profile_id is not None:
            self._profile_or_raise(model_profile_id)
        if model_id is not None and model_profile_id is None:
            raise ValueError("A model ID requires a model profile")
        timestamp, conversation_id = now(), uid()
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO conversations
                   (id, project_id, title, lifecycle_state, model_profile_id, model_id, created_at, updated_at, archived_at, list_order)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
                (conversation_id, project_id, "New chat", ConversationState.ACTIVE, model_profile_id, model_id, timestamp, timestamp, self._next_conversation_order(conn, project_id)),
            )
            conn.execute(
                "INSERT INTO runtime_bindings VALUES (?, 'deepagents', ?, '0.1', '', ?)",
                (conversation_id, uid(), timestamp),
            )
        return self.conversation_summary(conversation_id)

    def reorder_conversations(
        self,
        project_id: str,
        lifecycle_state: ConversationState,
        conversation_ids: list[str],
    ) -> list[ConversationSummary]:
        lifecycle_state = ConversationState(lifecycle_state)
        if len(conversation_ids) != len(set(conversation_ids)):
            raise ValueError("Conversation order must not contain duplicate chat IDs")

        with self.transaction() as conn:
            self._project_or_raise(conn, project_id)
            rows = conn.execute(
                "SELECT id FROM conversations WHERE project_id = ? AND lifecycle_state = ? ORDER BY list_order, id",
                (project_id, lifecycle_state.value),
            ).fetchall()
            visible_ids = [row["id"] for row in rows]
            if set(conversation_ids) != set(visible_ids) or len(conversation_ids) != len(visible_ids):
                raise ValueError("Conversation order must include every chat in the selected list exactly once")
            conn.executemany("UPDATE conversations SET list_order = ? WHERE id = ?", enumerate(conversation_ids))
        return self.conversations(project_id, lifecycle_state)

    @staticmethod
    def _next_conversation_order(conn: sqlite3.Connection, project_id: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(list_order), -1) + 1 AS next_order FROM conversations WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        return int(row["next_order"])

    def rename_conversation(self, conversation_id: str, title: str) -> ConversationSummary:
        normalized_title = title.strip()
        if not normalized_title:
            raise ValueError("Conversation title must not be empty")
        if len(normalized_title) > 120:
            raise ValueError("Conversation title must be at most 120 characters")
        with self.transaction() as conn:
            updated = conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (normalized_title, now(), conversation_id),
            )
            if updated.rowcount == 0:
                raise KeyError("Conversation not found")
        return self.conversation_summary(conversation_id)

    def archive_conversation(self, conversation_id: str) -> ConversationSummary:
        timestamp = now()
        with self.transaction() as conn:
            self._require_no_active_run(conn, conversation_id)
            conn.execute(
                "UPDATE conversations SET lifecycle_state = ?, archived_at = ?, updated_at = ? WHERE id = ?",
                (ConversationState.ARCHIVED, timestamp, timestamp, conversation_id),
            )
        return self.conversation_summary(conversation_id)

    def restore_conversation(self, conversation_id: str) -> ConversationSummary:
        with self.transaction() as conn:
            self._require_no_active_run(conn, conversation_id)
            conn.execute(
                "UPDATE conversations SET lifecycle_state = ?, archived_at = NULL, updated_at = ? WHERE id = ?",
                (ConversationState.ACTIVE, now(), conversation_id),
            )
        return self.conversation_summary(conversation_id)

    def delete_conversation(self, conversation_id: str) -> None:
        """Permanently remove Foundation records after Runtime state was cleared.

        Runtime checkpoint deletion deliberately belongs to RuntimeService because
        it lives in a separate SQLite database. Callers must clear that state
        before invoking this method so a checkpoint failure leaves Foundation
        history intact.
        """

        with self.transaction() as conn:
            self._require_no_active_run(conn, conversation_id)
            conn.execute("DELETE FROM compactions WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM events WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM approvals WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM artifacts WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM run_capability_snapshots WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM runs WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM runtime_bindings WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def set_conversation_model_profile(self, conversation_id: str, model_profile_id: str | None, model_id: str | None = None) -> ConversationSummary:
        """Bind future Runs to a profile and optional concrete model ID.

        A Run stores its own model snapshot, so changing this value never
        changes the model associated with an already-created Run.
        """
        if model_profile_id is not None:
            self._profile_or_raise(model_profile_id)
        if model_id is not None and model_profile_id is None:
            raise ValueError("A model ID requires a model profile")
        with self.transaction() as conn:
            conversation = conn.execute(
                "SELECT lifecycle_state FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if not conversation:
                raise KeyError("Conversation not found")
            if conversation["lifecycle_state"] != ConversationState.ACTIVE.value:
                raise RuntimeError("Archived conversations cannot change their model")
            conn.execute(
                "UPDATE conversations SET model_profile_id = ?, model_id = ?, updated_at = ? WHERE id = ?",
                (model_profile_id, model_id, now(), conversation_id),
            )
        return self.conversation_summary(conversation_id)

    def conversation_summary(self, conversation_id: str) -> ConversationSummary:
        row = self.conn.execute(
            """SELECT c.*, (SELECT status FROM runs r WHERE r.conversation_id = c.id
               AND r.status IN ('queued','resolving','running','waiting_approval','resuming')
               ORDER BY CASE WHEN r.status = 'queued' THEN 1 ELSE 0 END, sequence ASC LIMIT 1) active_run_status
               FROM conversations c WHERE c.id = ?""", (conversation_id,)
        ).fetchone()
        if not row:
            raise KeyError("Conversation not found")
        return self._conversation(row)

    def conversation_detail(self, conversation_id: str) -> ConversationDetail:
        conversation = self.conversation_summary(conversation_id)
        messages = [
            self._message(row)
            for row in self.conn.execute(
                """SELECT messages.*
                   FROM messages
                   LEFT JOIN runs AS direct_run ON direct_run.id = messages.run_id
                   LEFT JOIN runs AS triggered_run ON triggered_run.trigger_message_id = messages.id
                   LEFT JOIN compactions AS compaction_notice
                     ON compaction_notice.conversation_id = messages.conversation_id
                    AND compaction_notice.notice_message_id = messages.id
                   WHERE messages.conversation_id = ?
                   ORDER BY COALESCE(
                               direct_run.sequence,
                               triggered_run.sequence,
                               (
                                   SELECT next_run.sequence
                                   FROM messages AS next_message
                                   JOIN runs AS next_run ON next_run.trigger_message_id = next_message.id
                                   WHERE next_message.conversation_id = messages.conversation_id
                                     AND next_message.rowid > messages.rowid
                                   ORDER BY next_message.rowid
                                   LIMIT 1
                               ),
                               1000000000
                             ),
                             messages.created_at,
                             CASE
                               WHEN compaction_notice.run_id IS NOT NULL THEN 0.5
                               WHEN messages.role = 'system' THEN -1
                               WHEN messages.role = 'assistant' THEN 1
                               ELSE 0
                             END,
                             messages.id""",
                (conversation_id,),
            )
        ]
        runs = [
            RunSummary.from_run(self._run(r))
            for r in self.conn.execute("SELECT * FROM runs WHERE conversation_id = ? ORDER BY sequence DESC", (conversation_id,))
        ]
        approvals = [self._approval(r) for r in self.conn.execute("SELECT * FROM approvals WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?) ORDER BY requested_at DESC", (conversation_id,))]
        artifacts = [self._artifact(r) for r in self.conn.execute("SELECT * FROM artifacts WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?) ORDER BY created_at DESC", (conversation_id,))]
        return ConversationDetail(conversation=conversation, messages=messages, runs=runs, approvals=approvals, artifacts=artifacts)

    def conversation_user_assistant_messages(self, conversation_id: str) -> list[Message]:
        """Return only user/assistant messages for context-usage estimation.

        Token counting is additive per message, so the ordering does not affect
        the estimate. This avoids loading runs, approvals, and artifacts.
        """
        return [
            self._message(row)
            for row in self.conn.execute(
                """SELECT * FROM messages
                   WHERE conversation_id = ? AND role IN ('user', 'assistant')
                   ORDER BY created_at, id""",
                (conversation_id,),
            )
        ]

    def begin_run(
        self,
        conversation_id: str,
        content: str,
        model_snapshot: dict[str, Any],
        capability_snapshot: dict[str, Any] | None = None,
        permission_policy: PermissionPolicy | None = None,
    ) -> tuple[Message, Run]:
        conversation = self.conversation_summary(conversation_id)
        if conversation.lifecycle_state != ConversationState.ACTIVE:
            raise RuntimeError("Archived conversations cannot start a Run")
        project = self.project(conversation.project_id)
        if project.archived:
            raise RuntimeError("Archived projects cannot start a Run")
        if project.removed:
            raise RuntimeError("Removed projects cannot start a Run")
        timestamp, message_id, run_id = now(), uid(), uid()
        with self.transaction() as conn:
            sequence = conn.execute("SELECT COALESCE(MAX(sequence), 0) + 1 FROM runs WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
            conn.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)", (message_id, conversation_id, run_id, MessageRole.USER, content, timestamp, timestamp))
            conn.execute(
                """INSERT INTO runs
                   (id, conversation_id, trigger_message_id, sequence, status,
                    model_snapshot_json, capability_snapshot_json, permission_policy_json,
                    error_code, error_message, started_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL)""",
                (
                    run_id,
                    conversation_id,
                    message_id,
                    sequence,
                    RunStatus.QUEUED,
                    json.dumps(model_snapshot),
                    json.dumps(capability_snapshot or {}),
                    permission_policy.model_dump_json() if permission_policy else "{}",
                ),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (timestamp, conversation_id))
        return self.message(message_id), self.run(run_id)

    def update_run_capability_snapshot(self, run_id: str, snapshot: dict[str, Any]) -> Run:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE runs SET capability_snapshot_json = ? WHERE id = ? AND status IN ('queued', 'waiting_approval')",
                (json.dumps(snapshot), run_id),
            )
        if cursor.rowcount != 1:
            raise RuntimeError("Run capabilities can only change before execution starts")
        return self.run(run_id)

    def append_queued_run_input(self, run_id: str, content: str) -> Message:
        """Add a supplementary user message to an unstarted queued Run."""

        run = self.run(run_id)
        if run.status != RunStatus.QUEUED:
            raise RuntimeError("Supplementary messages can only join a queued Run")
        conversation = self.conversation_summary(run.conversation_id)
        if conversation.lifecycle_state != ConversationState.ACTIVE:
            raise RuntimeError("Archived conversations cannot receive messages")

        message_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
                (message_id, run.conversation_id, run_id, MessageRole.USER, content, timestamp, timestamp),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (timestamp, run.conversation_id))
        return self.message(message_id)

    def run_input_messages(self, run_id: str) -> list[Message]:
        """Return all user inputs for a Run, including single-message legacy Runs."""

        rows = self.conn.execute(
            """SELECT messages.*
               FROM messages JOIN runs ON runs.id = ?
               WHERE messages.role = ?
                 AND (messages.run_id = runs.id OR messages.id = runs.trigger_message_id)
               ORDER BY messages.created_at, messages.id""",
            (run_id, MessageRole.USER),
        )
        return [self._message(row) for row in rows]

    def next_queued_run(self, conversation_id: str) -> Run | None:
        row = self.conn.execute(
            "SELECT * FROM runs WHERE conversation_id = ? AND status = ? ORDER BY sequence ASC LIMIT 1",
            (conversation_id, RunStatus.QUEUED),
        ).fetchone()
        return self._run(row) if row else None

    def queued_runs(self, conversation_id: str) -> list[Run]:
        rows = self.conn.execute(
            "SELECT * FROM runs WHERE conversation_id = ? AND status = ? ORDER BY sequence ASC",
            (conversation_id, RunStatus.QUEUED),
        )
        return [self._run(row) for row in rows]

    def has_executing_run(self, conversation_id: str) -> bool:
        row = self.conn.execute(
            """SELECT 1 FROM runs WHERE conversation_id = ?
               AND status IN ('resolving', 'running', 'waiting_approval', 'resuming') LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        return row is not None

    def mark_run(
        self,
        run_id: str,
        status: RunStatus,
        *,
        error: tuple[str, str] | None = None,
        from_statuses: tuple[RunStatus, ...] | None = None,
    ) -> Run:
        timestamp = now()
        terminal = status in {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED}
        sql = "UPDATE runs SET status = ?, started_at = COALESCE(started_at, ?), finished_at = CASE WHEN ? THEN ? ELSE finished_at END, error_code = ?, error_message = ? WHERE id = ?"
        params: list[Any] = [status, timestamp, terminal, timestamp, error[0] if error else None, error[1] if error else None, run_id]
        if from_statuses is not None:
            sql += " AND status IN ({})".format(", ".join("?" for _ in from_statuses))
            params.extend(from_statuses)
        with self.transaction() as conn:
            conn.execute(sql, params)
        return self.run(run_id)

    def add_event(self, run_id: str, kind: str, payload: dict[str, Any]) -> None:
        with self.transaction() as conn:
            sequence = conn.execute("SELECT COALESCE(MAX(sequence), 0) + 1 FROM events WHERE run_id = ?", (run_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO events (id, run_id, sequence, kind, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?, ?)",
                (uid(), run_id, sequence, kind, json.dumps(payload), now()),
            )

    def prune_terminal_assistant_deltas(self, *, max_age: timedelta = timedelta(days=1)) -> int:
        """Bound the durable streaming log after clients can no longer resume it."""

        cutoff = (datetime.now(UTC) - max_age).isoformat()
        terminal = (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED)
        placeholders = ", ".join("?" for _ in terminal)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"""DELETE FROM events
                    WHERE kind = 'assistant_delta'
                      AND run_id IN (
                        SELECT id FROM runs
                        WHERE status IN ({placeholders}) AND finished_at IS NOT NULL AND finished_at < ?
                      )""",
                (*terminal, cutoff),
            )
        return cursor.rowcount

    def events_for_run(self, run_id: str) -> list[tuple[str, dict[str, Any]]]:
        rows = self.conn.execute("SELECT kind, payload_json FROM events WHERE run_id = ? ORDER BY sequence", (run_id,))
        return [(row["kind"], json.loads(row["payload_json"])) for row in rows]

    def events_after(self, run_id: str, sequence: int) -> list[tuple[int, str, dict[str, Any]]]:
        rows = self.conn.execute(
            "SELECT sequence, kind, payload_json FROM events WHERE run_id = ? AND sequence > ? ORDER BY sequence",
            (run_id, sequence),
        )
        return [(row["sequence"], row["kind"], json.loads(row["payload_json"])) for row in rows]

    def interrupt_incomplete_runs(self) -> int:
        active = (RunStatus.QUEUED, RunStatus.RESOLVING, RunStatus.RUNNING, RunStatus.WAITING_APPROVAL, RunStatus.RESUMING)
        placeholders = ", ".join("?" for _ in active)
        message = "The local Runtime restarted before this Run completed."
        with self.transaction() as conn:
            rows = conn.execute(f"SELECT id FROM runs WHERE status IN ({placeholders})", tuple(active)).fetchall()
            if rows:
                logger.warning("Interrupting %d incomplete runs from previous Runtime session", len(rows))
            timestamp = now()
            conn.execute(
                f"UPDATE runs SET status = ?, finished_at = ?, error_code = ?, error_message = ? WHERE status IN ({placeholders})",
                (RunStatus.INTERRUPTED, timestamp, "runtime_restarted", message, *active),
            )
            conn.execute(
                """UPDATE messages
                   SET content = CASE WHEN content = '' THEN ? ELSE content || ? END,
                       state = 'complete', completed_at = ?
                   WHERE role = ? AND state = 'streaming'
                     AND run_id IN (SELECT id FROM runs WHERE status = ?)""",
                (message, f"\n\n{message}", timestamp, MessageRole.ASSISTANT, RunStatus.INTERRUPTED),
            )
        for row in rows:
            self.add_event(row["id"], "error", {"code": "runtime_restarted", "message": message})
        return len(rows)

    def finalize_terminal_streaming_messages(self) -> int:
        """Recover messages left streaming after a previous Runtime stopped."""
        terminal = (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED)
        placeholders = ", ".join("?" for _ in terminal)
        rows = self.conn.execute(
            f"""SELECT messages.id, messages.content, runs.status, runs.error_message
                FROM messages JOIN runs ON runs.id = messages.run_id
                WHERE messages.role = ? AND messages.state = 'streaming'
                  AND runs.status IN ({placeholders})""",
            (MessageRole.ASSISTANT, *terminal),
        ).fetchall()
        timestamp = now()
        updates: list[tuple[str, str, str]] = []
        for row in rows:
            if row["status"] == RunStatus.FAILED:
                suffix = f"Unable to continue: {row['error_message'] or 'The Run failed before it completed.'}"
            elif row["status"] == RunStatus.CANCELLED:
                suffix = "The Run was cancelled before it completed."
            elif row["status"] == RunStatus.INTERRUPTED:
                suffix = "The local Runtime restarted before this Run completed."
            else:
                suffix = "The Run completed without a final assistant message."
            content = row["content"] or suffix
            if row["content"]:
                content = f"{content}\n\n{suffix}"
            updates.append((content, timestamp, row["id"]))
        if updates:
            with self.transaction() as conn:
                conn.executemany("UPDATE messages SET content = ?, state = 'complete', completed_at = ? WHERE id = ?", updates)
        return len(updates)

    def finalize_cancelled_assistant_message(self, run_id: str) -> Message | None:
        """Persist the partial reply from a cancelled Run as a completed message."""

        note = "The Run was cancelled before it completed."
        with self.transaction() as conn:
            row = conn.execute(
                """SELECT id, content FROM messages
                   WHERE run_id = ? AND role = ? AND state = 'streaming'
                   ORDER BY created_at DESC LIMIT 1""",
                (run_id, MessageRole.ASSISTANT),
            ).fetchone()
            if not row:
                return None
            content = row["content"] or note
            if row["content"]:
                content = f"{row['content']}\n\n{note}"
            conn.execute(
                "UPDATE messages SET content = ?, state = 'complete', completed_at = ? WHERE id = ?",
                (content, now(), row["id"]),
            )
        return self.message(row["id"])

    def create_assistant_message(self, run_id: str) -> Message:
        run = self.run(run_id)
        message_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute("INSERT INTO messages VALUES (?, ?, ?, ?, '', 'streaming', ?, NULL)", (message_id, run.conversation_id, run_id, MessageRole.ASSISTANT, timestamp))
        return self.message(message_id)

    def create_system_message(self, run_id: str, content: str) -> Message:
        """Persist one neutral transcript event generated while a Run executes."""

        run = self.run(run_id)
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM messages WHERE run_id = ? AND role = ? AND content = ? ORDER BY created_at DESC LIMIT 1",
                (run_id, MessageRole.SYSTEM, content),
            ).fetchone()
            if existing:
                return self.message(existing["id"])
            message_id, timestamp = uid(), now()
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
                (message_id, run.conversation_id, run_id, MessageRole.SYSTEM, content, timestamp, timestamp),
            )
        return self.message(message_id)

    def create_conversation_system_message(self, conversation_id: str, content: str) -> Message:
        """Persist a neutral transcript event that is not part of a Run."""

        self.conversation_summary(conversation_id)
        message_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, NULL, ?, ?, 'complete', ?, ?)",
                (message_id, conversation_id, MessageRole.SYSTEM, content, timestamp, timestamp),
            )
        return self.message(message_id)

    def create_conversation_assistant_message(self, conversation_id: str, content: str) -> Message:
        """Persist a completed assistant message that is not associated with a Run."""

        self.conversation_summary(conversation_id)
        message_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, NULL, ?, ?, 'complete', ?, ?)",
                (message_id, conversation_id, MessageRole.ASSISTANT, content, timestamp, timestamp),
            )
        return self.message(message_id)

    def has_compaction(self, conversation_id: str, event_key: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM compactions WHERE conversation_id = ? AND event_key = ?",
            (conversation_id, event_key),
        ).fetchone() is not None

    def record_compaction(
        self,
        conversation_id: str,
        *,
        event_key: str,
        source: str,
        summary: str,
        run_id: str | None = None,
        show_manual_notice: bool = False,
        notice_content: str | None = None,
        summary_status: str = "valid",
        summary_issue: str | None = None,
        model_id: str | None = None,
        context_window: int | None = None,
        auto_compact_threshold: float | None = None,
    ) -> Message:
        """Persist one checkpoint compaction and its transcript representation atomically."""

        if summary_status not in {"valid", "degraded", "failed"}:
            raise ValueError("Compaction summary status is invalid")
        summary_text = summary.strip()
        if summary_status == "valid" and not summary_text:
            raise ValueError("A valid compaction summary must not be empty")
        if summary_status == "failed" and not summary_issue:
            raise ValueError("A failed compaction summary requires a diagnostic issue")

        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT summary_message_id FROM compactions WHERE conversation_id = ? AND event_key = ?",
                (conversation_id, event_key),
            ).fetchone()
            if existing:
                return self.message(existing["summary_message_id"])

            recorded_at = now()
            transcript_timestamp = recorded_at
            if run_id:
                trigger = conn.execute(
                    """SELECT messages.created_at FROM runs
                       JOIN messages ON messages.id = runs.trigger_message_id
                       WHERE runs.id = ?""",
                    (run_id,),
                ).fetchone()
                if trigger:
                    # The summary was generated while this Run was processing
                    # its input. Keep it ahead of the streamed assistant reply
                    # even though the durable write is finalized at completion.
                    transcript_timestamp = trigger["created_at"]
            effective_notice_content = notice_content
            if effective_notice_content is None and show_manual_notice:
                effective_notice_content = "Context compacted manually. Full chat history is retained."
            notice_message_id = None
            if effective_notice_content:
                notice_message_id = uid()
                conn.execute(
                    "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
                    (
                        notice_message_id,
                        conversation_id,
                        run_id,
                        MessageRole.SYSTEM,
                        effective_notice_content,
                        transcript_timestamp,
                        transcript_timestamp,
                    ),
                )

            summary_message_id = uid()
            transcript_summary = (
                "Conversation summary unavailable\n\nNo usable summary was produced."
                if summary_status == "failed"
                else f"Conversation summary\n\n{summary_text}"
            )
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
                (
                    summary_message_id,
                    conversation_id,
                    run_id,
                    MessageRole.ASSISTANT,
                    transcript_summary,
                    transcript_timestamp,
                    transcript_timestamp,
                ),
            )
            conn.execute(
                """INSERT INTO compactions (
                     conversation_id, event_key, source, run_id, summary, summary_message_id,
                     notice_message_id, created_at, summary_status, summary_issue, model_id,
                     context_window, auto_compact_threshold
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    conversation_id,
                    event_key,
                    source,
                    run_id,
                    summary_text,
                    summary_message_id,
                    notice_message_id,
                    recorded_at,
                    summary_status,
                    summary_issue,
                    model_id,
                    context_window,
                    auto_compact_threshold,
                ),
            )
        return self.message(summary_message_id)

    def conversation_runtime_bindings(self) -> list[tuple[str, str]]:
        rows = self.conn.execute("SELECT conversation_id, thread_id FROM runtime_bindings").fetchall()
        return [(row["conversation_id"], row["thread_id"]) for row in rows]

    def create_completed_assistant_message(self, run_id: str, content: str) -> Message:
        """Persist an assistant transcript entry emitted by a completed Run event."""

        run = self.run(run_id)
        message_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
                (message_id, run.conversation_id, run_id, MessageRole.ASSISTANT, content, timestamp, timestamp),
            )
        return self.message(message_id)

    def clear_manual_compaction_notices(self, conversation_id: str) -> None:
        """Remove obsolete permanent compaction notices from the former transcript flow."""

        with self.transaction() as conn:
            conn.execute(
                """UPDATE compactions SET notice_message_id = NULL
                   WHERE conversation_id = ? AND source = 'manual' AND summary_status = 'valid'""",
                (conversation_id,),
            )
            conn.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND role = ? AND content IN (?, ?)",
                (
                    conversation_id,
                    MessageRole.SYSTEM,
                    "Context compacted manually. Full chat history is retained.",
                    "Context compacted. Full chat history is retained.",
                ),
            )

    def append_message(self, message_id: str, text: str, complete: bool = False) -> Message:
        with self.transaction() as conn:
            conn.execute("UPDATE messages SET content = content || ?, state = ?, completed_at = CASE WHEN ? THEN ? ELSE completed_at END WHERE id = ?", (text, 'complete' if complete else 'streaming', complete, now(), message_id))
        return self.message(message_id)

    def create_approval(self, run_id: str, action_kind: str, payload: dict[str, Any]) -> Approval:
        approval_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute("INSERT INTO approvals VALUES (?, ?, ?, ?, ?, NULL, ?, NULL)", (approval_id, run_id, ApprovalStatus.PENDING, action_kind, json.dumps(payload), timestamp))
        return self.approval(approval_id)

    def decide_approval(self, approval_id: str, approved: bool, decision: str | None = None) -> Approval:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE approvals SET status = ?, decision = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                (ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED, decision or ('approved' if approved else 'rejected'), now(), approval_id),
            )
        if cursor.rowcount != 1:
            raise RuntimeError("Approval is no longer pending")
        return self.approval(approval_id)

    def approval(self, approval_id: str) -> Approval:
        row = self.conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if not row:
            raise KeyError("Approval not found")
        return self._approval(row)

    def run(self, run_id: str) -> Run:
        row = self.conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise KeyError("Run not found")
        return self._run(row)

    def message(self, message_id: str) -> Message:
        row = self.conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise KeyError("Message not found")
        return self._message(row)

    def model_profiles(self) -> list[ModelProfile]:
        return [self._profile(r) for r in self.conn.execute("SELECT * FROM model_profiles ORDER BY is_default DESC, name")]

    def sanitize_model_profile_env_names(self) -> int:
        """Remove accidentally persisted key values from an env-var-name field."""
        rows = self.conn.execute("SELECT id, api_key_env FROM model_profiles").fetchall()
        invalid_ids = [row["id"] for row in rows if row["api_key_env"] and (not row["api_key_env"].replace("_", "a").isalnum() or row["api_key_env"][0].isdigit())]
        if not invalid_ids:
            return 0
        with self.transaction() as conn:
            conn.executemany("UPDATE model_profiles SET api_key_env = ?, updated_at = ? WHERE id = ?", [("OPENAI_API_KEY", now(), profile_id) for profile_id in invalid_ids])
        return len(invalid_ids)

    def redact_legacy_model_key_references(self) -> int:
        """Remove a key value from old missing-environment error messages."""
        pattern = re.compile(r"(Set\s+)[^\s]+(\s+to\s+run)")
        updates: list[tuple[str, str, str]] = []
        for table, column in (("runs", "error_message"), ("messages", "content")):
            rows = self.conn.execute(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL").fetchall()
            for row in rows:
                redacted = pattern.sub(r"\1OPENAI_API_KEY\2", row[column])
                if redacted != row[column]:
                    updates.append((table, row["id"], redacted))
        if updates:
            with self.transaction() as conn:
                for table, row_id, redacted in updates:
                    column = "error_message" if table == "runs" else "content"
                    conn.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", (redacted, row_id))
        return len(updates)

    def save_profile(self, data: dict[str, Any]) -> ModelProfile:
        if not data.get("model", "").strip():
            raise ValueError("A model ID is required")
        profile_id, timestamp = data.get("id") or uid(), now()
        existing = self.conn.execute(
            """SELECT api_key_env, request_protocol, transport_mode, proxy_url
               FROM model_profiles WHERE id = ?""",
            (profile_id,),
        ).fetchone()
        api_key_env = data.get("api_key_env") or (existing["api_key_env"] if existing else f"HYPERAGENT_MODEL_{profile_id.replace('-', '_').upper()}_API_KEY")
        transport_mode, proxy_url = normalize_transport_settings(
            data["transport_mode"] if "transport_mode" in data else (existing["transport_mode"] if existing else TransportMode.SYSTEM),
            data["proxy_url"] if "proxy_url" in data else (existing["proxy_url"] if existing else ""),
        )
        request_protocol = normalize_request_protocol(
            data["request_protocol"] if "request_protocol" in data else (existing["request_protocol"] if existing else RequestProtocol.CHAT_COMPLETIONS)
        )
        with self.transaction() as conn:
            if data.get("is_default"):
                conn.execute("UPDATE model_profiles SET is_default = 0")
            conn.execute(
                """INSERT INTO model_profiles
                   (id, name, provider, base_url, model, api_key_env, temperature, request_protocol, transport_mode, proxy_url, is_default, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, provider=excluded.provider, base_url=excluded.base_url,
                model=excluded.model, api_key_env=excluded.api_key_env, temperature=excluded.temperature,
                request_protocol=excluded.request_protocol, transport_mode=excluded.transport_mode, proxy_url=excluded.proxy_url,
                is_default=excluded.is_default, updated_at=excluded.updated_at""",
                (
                    profile_id,
                    data["name"],
                    data.get("provider", "openai_compatible"),
                    data.get("base_url", ""),
                    data["model"],
                    api_key_env,
                    data.get("temperature", 0.2),
                    request_protocol.value,
                    transport_mode.value,
                    proxy_url,
                    bool(data.get("is_default")),
                    timestamp,
                    timestamp,
                ),
            )
        row = self.conn.execute("SELECT * FROM model_profiles WHERE id = ?", (profile_id,)).fetchone()
        return self._profile(row)

    def default_profile(self) -> ModelProfile | None:
        row = self.conn.execute("SELECT * FROM model_profiles ORDER BY is_default DESC, updated_at DESC LIMIT 1").fetchone()
        return self._profile(row) if row else None

    def set_default_profile(self, profile_id: str) -> ModelProfile:
        self._profile_or_raise(profile_id)
        with self.transaction() as conn:
            conn.execute("UPDATE model_profiles SET is_default = 0")
            conn.execute("UPDATE model_profiles SET is_default = 1, updated_at = ? WHERE id = ?", (now(), profile_id))
        return self._profile_or_raise(profile_id)

    def delete_profile(self, profile_id: str) -> ModelProfile:
        profile = self._profile_or_raise(profile_id)
        with self.transaction() as conn:
            active = conn.execute(
                """SELECT 1 FROM runs WHERE status IN ('queued', 'resolving', 'running', 'waiting_approval', 'resuming')
                   AND (json_extract(model_snapshot_json, '$.profile.id') = ?
                        OR json_extract(model_snapshot_json, '$.profile_id') = ?) LIMIT 1""",
                (profile_id, profile_id),
            ).fetchone()
            if active:
                raise RuntimeError("Model profile is still required by an active Run")
            conn.execute("UPDATE conversations SET model_profile_id = NULL, model_id = NULL WHERE model_profile_id = ?", (profile_id,))
            conn.execute("DELETE FROM model_profiles WHERE id = ?", (profile_id,))
            if profile.is_default:
                replacement = conn.execute("SELECT id FROM model_profiles ORDER BY updated_at DESC LIMIT 1").fetchone()
                if replacement:
                    conn.execute("UPDATE model_profiles SET is_default = 1 WHERE id = ?", (replacement["id"],))
        return profile

    def api_key_env_is_referenced(self, api_key_env: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM model_profiles WHERE api_key_env = ? LIMIT 1", (api_key_env,)).fetchone()
        return row is not None

    def model_capabilities_for_profile(self, profile_id: str) -> list[ModelCapability]:
        self._profile_or_raise(profile_id)
        rows = self.conn.execute(
            "SELECT * FROM model_catalog WHERE profile_id = ? ORDER BY model_id",
            (profile_id,),
        )
        return [self._model_capability(row) for row in rows]

    def models_for_profile(self, profile_id: str) -> list[str]:
        return [capability.model_id for capability in self.model_capabilities_for_profile(profile_id)]

    def context_settings(self) -> ContextSettings:
        row = self.conn.execute(
            "SELECT auto_compact_threshold FROM context_settings WHERE singleton = 1"
        ).fetchone()
        if not row:
            raise RuntimeError("Context settings are unavailable")
        return ContextSettings(auto_compact_threshold=row["auto_compact_threshold"])

    def save_context_settings(self, auto_compact_threshold: float | int) -> ContextSettings:
        settings = ContextSettings(auto_compact_threshold=auto_compact_threshold)
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO context_settings (singleton, auto_compact_threshold, updated_at)
                   VALUES (1, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                     auto_compact_threshold = excluded.auto_compact_threshold,
                     updated_at = excluded.updated_at""",
                (settings.auto_compact_threshold, now()),
            )
        return settings

    def application_settings(self) -> ApplicationSettings:
        row = self.conn.execute(
            "SELECT default_web_url, default_project_permission_preset FROM application_settings WHERE singleton = 1"
        ).fetchone()
        if not row:
            raise RuntimeError("Application settings are unavailable")
        return ApplicationSettings(
            default_web_url=row["default_web_url"],
            default_project_permission_preset=row["default_project_permission_preset"],
        )

    def save_application_settings(
        self,
        default_web_url: str | None = None,
        default_project_permission_preset: ProjectPermissionPreset | str | None = None,
    ) -> ApplicationSettings:
        current = self.application_settings()
        settings = ApplicationSettings(
            default_web_url=default_web_url if default_web_url is not None else current.default_web_url,
            default_project_permission_preset=default_project_permission_preset or current.default_project_permission_preset,
        )
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO application_settings
                   (singleton, default_web_url, default_project_permission_preset, updated_at)
                   VALUES (1, ?, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                      default_web_url = excluded.default_web_url,
                      default_project_permission_preset = excluded.default_project_permission_preset,
                      updated_at = excluded.updated_at""",
                (settings.default_web_url, settings.default_project_permission_preset, now()),
            )
        return settings

    def model_capability_for_profile(self, profile_id: str, model_id: str) -> ModelCapability:
        self._profile_or_raise(profile_id)
        row = self.conn.execute(
            "SELECT * FROM model_catalog WHERE profile_id = ? AND model_id = ?",
            (profile_id, model_id),
        ).fetchone()
        if row:
            return self._model_capability(row)
        timestamp = now()
        return ModelCapability(
            profile_id=profile_id,
            model_id=model_id,
            source=ModelCapabilitySource.UNKNOWN,
            discovered_at=timestamp,
            updated_at=timestamp,
        )

    def replace_models_for_profile(self, profile_id: str, models: list[str | DiscoveredModel]) -> list[str]:
        """Refresh discovery without discarding manually configured model limits."""

        self._profile_or_raise(profile_id)
        discovered_by_id: dict[str, DiscoveredModel] = {}
        for item in models:
            discovered = DiscoveredModel(item) if isinstance(item, str) else item
            model_id = discovered.model_id.strip()
            if not model_id:
                continue
            existing = discovered_by_id.get(model_id)
            discovered_by_id[model_id] = DiscoveredModel(
                model_id=model_id,
                context_window=discovered.context_window if discovered.context_window is not None else (existing.context_window if existing else None),
            )

        timestamp = now()
        with self.transaction() as conn:
            model_ids = sorted(discovered_by_id)
            manual_source = ModelCapabilitySource.MANUAL.value
            if model_ids:
                placeholders = ", ".join("?" for _ in model_ids)
                conn.execute(
                    f"""DELETE FROM model_catalog
                        WHERE profile_id = ? AND capability_source != ?
                        AND model_id NOT IN ({placeholders})""",
                    (profile_id, manual_source, *model_ids),
                )
            else:
                conn.execute(
                    "DELETE FROM model_catalog WHERE profile_id = ? AND capability_source != ?",
                    (profile_id, manual_source),
                )

            for discovered in discovered_by_id.values():
                source = (
                    ModelCapabilitySource.PROVIDER.value
                    if discovered.context_window is not None
                    else ModelCapabilitySource.UNKNOWN.value
                )
                conn.execute(
                    """INSERT INTO model_catalog
                       (profile_id, model_id, context_window, capability_source, discovered_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(profile_id, model_id) DO UPDATE SET
                         context_window = CASE WHEN model_catalog.capability_source = ? THEN model_catalog.context_window ELSE excluded.context_window END,
                         capability_source = CASE WHEN model_catalog.capability_source = ? THEN model_catalog.capability_source ELSE excluded.capability_source END,
                         discovered_at = excluded.discovered_at,
                         updated_at = CASE WHEN model_catalog.capability_source = ? THEN model_catalog.updated_at ELSE excluded.updated_at END""",
                    (
                        profile_id,
                        discovered.model_id,
                        discovered.context_window,
                        source,
                        timestamp,
                        timestamp,
                        manual_source,
                        manual_source,
                        manual_source,
                    ),
                )
        return self.models_for_profile(profile_id)

    def save_model_capability(
        self,
        profile_id: str,
        model_id: str,
        *,
        context_window: int | None,
    ) -> ModelCapability:
        self._profile_or_raise(profile_id)
        normalized_model_id = model_id.strip()
        if not normalized_model_id:
            raise ValueError("A model ID is required")
        timestamp = now()
        existing = self.conn.execute(
            "SELECT discovered_at FROM model_catalog WHERE profile_id = ? AND model_id = ?",
            (profile_id, normalized_model_id),
        ).fetchone()
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO model_catalog
                   (profile_id, model_id, context_window, capability_source, discovered_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(profile_id, model_id) DO UPDATE SET
                     context_window = excluded.context_window,
                     capability_source = excluded.capability_source,
                     updated_at = excluded.updated_at""",
                (
                    profile_id,
                    normalized_model_id,
                    context_window,
                    ModelCapabilitySource.MANUAL.value,
                    existing["discovered_at"] if existing else timestamp,
                    timestamp,
                ),
            )
        return self.model_capability_for_profile(profile_id, normalized_model_id)

    def delete_model_capability(self, profile_id: str, model_id: str) -> list[str]:
        """Remove one model from a profile's catalog. Idempotent for unknown IDs."""

        self._profile_or_raise(profile_id)
        normalized_model_id = model_id.strip()
        if not normalized_model_id:
            raise ValueError("A model ID is required")
        with self.transaction() as conn:
            conn.execute(
                "DELETE FROM model_catalog WHERE profile_id = ? AND model_id = ?",
                (profile_id, normalized_model_id),
            )
        return self.models_for_profile(profile_id)

    def _profile_or_raise(self, profile_id: str) -> ModelProfile:
        row = self.conn.execute("SELECT * FROM model_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            raise KeyError("Model profile not found")
        return self._profile(row)

    def profile_or_raise(self, profile_id: str) -> ModelProfile:
        return self._profile_or_raise(profile_id)

    def binding(self, conversation_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM runtime_bindings WHERE conversation_id = ?", (conversation_id,)).fetchone()
        if not row:
            raise KeyError("Runtime binding not found")
        return row

    @staticmethod
    def _require_no_active_run(conn: sqlite3.Connection, conversation_id: str) -> None:
        row = conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not row:
            raise KeyError("Conversation not found")
        active = conn.execute(
            """SELECT 1 FROM runs WHERE conversation_id = ?
               AND status IN ('queued', 'resolving', 'running', 'waiting_approval', 'resuming') LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        if active:
            raise RuntimeError("Conversation has an active Run")

    @staticmethod
    def _project_or_raise(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise KeyError("Project not found")
        return row

    @classmethod
    def _require_no_active_project_run(cls, conn: sqlite3.Connection, project_id: str) -> None:
        cls._project_or_raise(conn, project_id)
        active = conn.execute(
            """SELECT 1 FROM runs r
               JOIN conversations c ON c.id = r.conversation_id
               WHERE c.project_id = ?
               AND r.status IN ('queued', 'resolving', 'running', 'waiting_approval', 'resuming') LIMIT 1""",
            (project_id,),
        ).fetchone()
        if active:
            raise RuntimeError("Project has an active Run")

    @staticmethod
    def _project(r: sqlite3.Row) -> Project:
        return Project(id=r["id"], canonical_path=r["canonical_path"], display_name=r["display_name"], trust_state=r["trust_state"], archived=bool(r["archived_at"]), removed=bool(r["removed_at"]), created_at=dt(r["created_at"]), last_opened_at=dt(r["last_opened_at"]))

    @staticmethod
    def _conversation(r: sqlite3.Row) -> ConversationSummary:
        return ConversationSummary(id=r["id"], project_id=r["project_id"], title=r["title"], lifecycle_state=r["lifecycle_state"], model_profile_id=r["model_profile_id"], model_id=r["model_id"], updated_at=dt(r["updated_at"]), active_run_status=r["active_run_status"])

    @staticmethod
    def _message(r: sqlite3.Row) -> Message:
        return Message(id=r["id"], conversation_id=r["conversation_id"], run_id=r["run_id"], role=r["role"], content=r["content"], state=r["state"], created_at=dt(r["created_at"]), completed_at=dt(r["completed_at"]))

    @staticmethod
    def _run(r: sqlite3.Row) -> Run:
        policy = None
        raw_policy = r["permission_policy_json"] if "permission_policy_json" in r.keys() else "{}"
        try:
            parsed_policy = json.loads(raw_policy or "{}")
            if parsed_policy:
                policy = PermissionPolicy.model_validate(parsed_policy)
        except (TypeError, ValueError):
            logger.warning("Run %s has an invalid permission policy snapshot", r["id"])
        return Run(id=r["id"], conversation_id=r["conversation_id"], trigger_message_id=r["trigger_message_id"], sequence=r["sequence"], status=r["status"], model_snapshot=json.loads(r["model_snapshot_json"]), capability_snapshot=json.loads(r["capability_snapshot_json"]), permission_policy=policy, error_code=r["error_code"], error_message=r["error_message"], started_at=dt(r["started_at"]), finished_at=dt(r["finished_at"]))

    @staticmethod
    def _model_capability(r: sqlite3.Row) -> ModelCapability:
        return ModelCapability(
            profile_id=r["profile_id"],
            model_id=r["model_id"],
            context_window=r["context_window"],
            source=r["capability_source"],
            discovered_at=dt(r["discovered_at"]),
            updated_at=dt(r["updated_at"]),
        )

    @staticmethod
    def _approval(r: sqlite3.Row) -> Approval:
        return Approval(id=r["id"], run_id=r["run_id"], status=r["status"], action_kind=r["action_kind"], action_payload=json.loads(r["action_payload_json"]), decision=r["decision"], requested_at=dt(r["requested_at"]), decided_at=dt(r["decided_at"]))

    @staticmethod
    def _artifact(r: sqlite3.Row) -> Artifact:
        return Artifact(id=r["id"], run_id=r["run_id"], kind=r["kind"], display_name=r["display_name"], locator=r["locator"], metadata=json.loads(r["metadata_json"]), created_at=dt(r["created_at"]))

    @staticmethod
    def _profile(r: sqlite3.Row) -> ModelProfile:
        return ModelProfile(
            id=r["id"],
            name=r["name"],
            provider=r["provider"],
            base_url=r["base_url"],
            model=r["model"],
            api_key_env=r["api_key_env"],
            temperature=r["temperature"],
            request_protocol=r["request_protocol"],
            transport_mode=r["transport_mode"],
            proxy_url=r["proxy_url"],
            is_default=bool(r["is_default"]),
            created_at=dt(r["created_at"]),
            updated_at=dt(r["updated_at"]),
        )
