from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import hashlib
import sqlite3
import sys
import threading
import uuid
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from importlib import metadata
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
    DEFAULT_WEB_SEARCH_PROVIDER,
    DEFAULT_WEB_SEARCH_MAX_CALLS_PER_RUN,
    DEFAULT_PROJECT_PERMISSION_PRESET,
    DEFAULT_WEB_HOME_URL,
    DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN,
    DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH,
    DEFAULT_ENABLE_GENERAL_PURPOSE_SUBAGENT,
    ImMessageSource,
    Message,
    MessageRole,
    ModelCapability,
    ModelCapabilitySource,
    ModelProfile,
    ModelParameterConfig,
    ModelProvider,
    Project,
    ProjectPermissionPreset,
    PermissionPolicy,
    ProjectState,
    QueuedInputDraft,
    Run,
    RunSummary,
    RunTokenUsage,
    RunUsageCall,
    RunUsageGroup,
    RunUsageSummary,
    RunStatus,
    RequestProtocol,
    Schedule,
    ScheduleRunStatus,
    SCHEDULE_CAPABILITY_REFS,
    TransportMode,
    VisionInputState,
    WebSearchProvider,
    normalize_model_provider,
    normalize_profile_base_url,
    normalize_request_protocol_for_provider,
    normalize_transport_settings,
    normalize_permission_policy,
    official_base_url_for_provider,
    permission_policy_for_preset,
    web_permission_policy_for_preset,
)
from .model_catalog import DiscoveredModel
from .attachments.models import StoredAttachment
from .attachments.file_validation import (
    MAX_CONVERSATION_ATTACHMENT_BYTES,
    MAX_GLOBAL_ATTACHMENT_BYTES,
    MAX_MESSAGE_ATTACHMENT_BYTES,
)
from .product import LOGGER_NAME, TECHNICAL_PREFIX, env, rename_legacy_env_name

logger = logging.getLogger(f"{LOGGER_NAME}.store")


def _summarize_run_usage(rows: list[sqlite3.Row]) -> RunUsageSummary | None:
    calls: list[RunUsageCall] = []
    seen_call_ids: set[str] = set()
    through_sequence: int | None = None
    for row in sorted(rows, key=lambda item: int(item["sequence"])):
        sequence = int(row["sequence"])
        through_sequence = sequence if through_sequence is None else max(through_sequence, sequence)
        try:
            payload = json.loads(row["payload_json"])
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        raw_call_id = payload.get("model_call_id")
        model_call_id = raw_call_id.strip() if isinstance(raw_call_id, str) and raw_call_id.strip() else None
        if model_call_id is not None and model_call_id in seen_call_ids:
            continue
        if model_call_id is not None:
            seen_call_ids.add(model_call_id)

        values: dict[str, int | None] = {}
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            value = payload.get(key)
            values[key] = value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
        if values["total_tokens"] is None and values["input_tokens"] is not None and values["output_tokens"] is not None:
            values["total_tokens"] = values["input_tokens"] + values["output_tokens"]
        if all(value is None for value in values.values()):
            continue
        role = payload.get("agent_role")
        role = role if role in {"parent", "child", "other"} else "unknown"
        name = payload.get("agent_name")
        name = name.strip() if isinstance(name, str) and name.strip() else None
        call_id = payload.get("agent_call_id")
        call_id = call_id.strip() if isinstance(call_id, str) and call_id.strip() else None
        calls.append(RunUsageCall(
            sequence=sequence,
            model_call_id=model_call_id,
            agent_role=role,
            agent_name=name,
            agent_call_id=call_id,
            **values,
        ))

    if not calls:
        return None

    def sum_dimension(items: list[RunUsageCall], key: str) -> tuple[int | None, bool]:
        values = [getattr(item, key) for item in items]
        complete = all(value is not None for value in values)
        return (sum(value for value in values if value is not None) if complete else None), complete

    grouped: dict[tuple[str, str | None], list[RunUsageCall]] = {}
    for call in calls:
        display_name = call.agent_name if call.agent_role in {"child", "other"} else None
        grouped.setdefault((call.agent_role, display_name), []).append(call)
    groups: list[RunUsageGroup] = []
    for (role, name), items in grouped.items():
        inputs, input_complete = sum_dimension(items, "input_tokens")
        outputs, output_complete = sum_dimension(items, "output_tokens")
        totals, total_complete = sum_dimension(items, "total_tokens")
        groups.append(RunUsageGroup(
            agent_role=role,
            agent_name=name,
            agent_call_ids=sorted({item.agent_call_id for item in items if item.agent_call_id}),
            delegation_count=len({item.agent_call_id for item in items if item.agent_call_id}) if role == "child" else 0,
            call_count=len(items),
            input_tokens=inputs,
            output_tokens=outputs,
            total_tokens=totals,
            input_complete=input_complete,
            output_complete=output_complete,
            total_complete=total_complete,
        ))
    inputs, input_complete = sum_dimension(calls, "input_tokens")
    outputs, output_complete = sum_dimension(calls, "output_tokens")
    totals, total_complete = sum_dimension(calls, "total_tokens")
    latest = calls[-1]
    return RunUsageSummary(
        input_tokens=inputs,
        output_tokens=outputs,
        total_tokens=totals,
        recorded_call_count=len(calls),
        through_sequence=through_sequence,
        input_complete=input_complete,
        output_complete=output_complete,
        total_complete=total_complete,
        groups=groups,
        latest_call=latest,
    )

SCHEMA_VERSION = 70
MIGRATION_BACKUP_DIR_NAME = "migration-backups"
_UNCHANGED = object()

# Run states that mean "this conversation is busy right now".
_ACTIVE_RUN_STATUSES = (
    RunStatus.QUEUED.value,
    RunStatus.RESOLVING.value,
    RunStatus.RUNNING.value,
    RunStatus.WAITING_APPROVAL.value,
    RunStatus.RESUMING.value,
)

# Unattended tasks spend real quota, so a project cannot accumulate an unbounded set.
MAX_SCHEDULES_PER_PROJECT = 50


def now() -> str:
    return datetime.now(UTC).isoformat()


def uid() -> str:
    return str(uuid.uuid4())


def dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def snapshot_hash(snapshot_json: str) -> str:
    return hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()


def _without_http_url_userinfo(value: str) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if parsed.scheme.lower() not in {"http", "https"} or parsed.username is None:
        return value
    return urlunsplit((parsed.scheme, parsed.netloc.rpartition("@")[2], parsed.path, parsed.query, parsed.fragment))


def _redact_git_credentials_from_snapshot(snapshot: object) -> bool:
    if not isinstance(snapshot, dict):
        return False
    skills = snapshot.get("skills")
    if not isinstance(skills, dict):
        return False
    entries = skills.get("skills")
    if not isinstance(entries, list):
        return False
    changed = False
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("git_url"), str):
            continue
        url = entry["git_url"]
        redacted = _without_http_url_userinfo(url)
        if redacted != url:
            entry["git_url"] = redacted
            changed = True
    return changed


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connections = threading.local()
        self._connection_lock = threading.Lock()
        self._connections_by_thread: dict[int, sqlite3.Connection] = {}
        self._closed_connection_ids: set[int] = set()
        self._event_waiters_lock = threading.Lock()
        self._event_waiters: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
        self._connections.conn = self._connect()

        self.migrate()
        self.seed_builtin_reasoning_templates()
        self.seed_builtin_model_configuration_templates()

    def migrate_legacy_api_key_env(self) -> None:
        rows = self.conn.execute("SELECT id, api_key_env FROM model_profiles").fetchall()
        updates = []
        for row in rows:
            current = row["api_key_env"] or ""
            renamed = rename_legacy_env_name(current)
            if renamed != current:
                updates.append((renamed, row["id"]))
        if not updates:
            return
        with self.transaction() as conn:
            conn.executemany("UPDATE model_profiles SET api_key_env = ? WHERE id = ?", updates)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        with self._connection_lock:
            self._connections_by_thread[threading.get_ident()] = conn
            self._closed_connection_ids.discard(id(conn))
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._connections, "conn", None)
        if conn is None or id(conn) in self._closed_connection_ids:
            conn = self._connect()
            self._connections.conn = conn
        return conn

    def migrate(self) -> None:
        """Apply schema migrations with a recoverable pre-migration snapshot."""

        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Foundation database schema version {version} is newer than this Runtime supports ({SCHEMA_VERSION})"
            )
        if version == SCHEMA_VERSION:
            self._migrate_schema()
            return

        backup_path = self._create_migration_backup(version)
        try:
            self._migrate_schema()
        except Exception as exc:
            self._restore_migration_backup(backup_path)
            if isinstance(exc, RuntimeError) and "predates the v1 baseline" in str(exc):
                raise
            raise RuntimeError(
                f"Foundation database migration from version {version} failed; "
                f"the original database was restored from {backup_path}"
            ) from exc

    def _create_migration_backup(self, version: int) -> Path:
        backup_dir = self.path.parent / MIGRATION_BACKUP_DIR_NAME
        backup_dir.mkdir(parents=True, exist_ok=True)
        created_at = datetime.now(UTC)
        timestamp = created_at.strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = backup_dir / f"{self.path.stem}.v{version}.{timestamp}.sqlite3"
        backup_connection = sqlite3.connect(backup_path)
        try:
            self.conn.backup(backup_connection)
            backup_connection.commit()
        finally:
            backup_connection.close()

        try:
            runtime_version = metadata.version("hyperagent-runtime")
        except metadata.PackageNotFoundError:
            runtime_version = "unknown"
        metadata_path = backup_path.with_suffix(".json")
        temporary_path = metadata_path.with_suffix(".json.tmp")
        migration_metadata = {
            "created_at": created_at.isoformat(),
            "database_path": str(self.path.resolve()),
            "schema_version_before": version,
            "schema_version_after": SCHEMA_VERSION,
            "runtime_version": runtime_version,
            "environment": env("ENVIRONMENT", "") or "",
            "runtime_executable": sys.executable,
            "entrypoint": sys.argv[0],
            "process_id": os.getpid(),
            "packaged": bool(getattr(sys, "frozen", False)),
        }
        temporary_path.write_text(
            json.dumps(migration_metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(metadata_path)
        return backup_path

    def _restore_migration_backup(self, backup_path: Path) -> None:
        self.conn.rollback()
        backup_connection = sqlite3.connect(backup_path)
        try:
            backup_connection.backup(self.conn)
            self.conn.commit()
        finally:
            backup_connection.close()

    def _migrate_schema(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Foundation database schema version {version} is newer than this Runtime supports ({SCHEMA_VERSION})"
            )

        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
              id TEXT PRIMARY KEY, canonical_path TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL,
              trust_state TEXT NOT NULL, permission_policy_json TEXT NOT NULL, created_at TEXT NOT NULL, last_opened_at TEXT NOT NULL,
              archived_at TEXT, removed_at TEXT, list_order INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS model_profiles (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL DEFAULT '',
              provider TEXT NOT NULL DEFAULT 'openai_compatible' CHECK (provider IN ('openai_compatible', 'anthropic', 'google_genai')),
              base_url TEXT NOT NULL,
              model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
              request_protocol TEXT NOT NULL DEFAULT 'chat_completions' CHECK (request_protocol IN ('chat_completions', 'responses', 'provider_native')),
              transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '',
              model_parameter_config_json TEXT NOT NULL DEFAULT '{}',
              is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_catalog (
              profile_id TEXT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
              model_id TEXT NOT NULL,
              context_window INTEGER,
              max_output_tokens INTEGER,
              provider_output_limit INTEGER,
              manual_output_limit INTEGER,
              vision_input INTEGER NOT NULL DEFAULT 0,
              capability_source TEXT NOT NULL DEFAULT 'unknown',
              vision_source TEXT NOT NULL DEFAULT 'unknown',
              temperature REAL,
              reasoning_level TEXT,
              reasoning_level_exclusions_json TEXT NOT NULL DEFAULT '[]',
              reasoning_levels_by_protocol_json TEXT NOT NULL DEFAULT '{}',
              reasoning_level_exclusions_by_protocol_json TEXT NOT NULL DEFAULT '{}',
              discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              PRIMARY KEY (profile_id, model_id)
            );
            CREATE TABLE IF NOT EXISTS context_settings (
              singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
              auto_compact_threshold REAL NOT NULL,
              office_document_max_size_mib INTEGER NOT NULL DEFAULT 100,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS application_settings (
              singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
              default_web_url TEXT NOT NULL, default_project_permission_preset TEXT NOT NULL DEFAULT 'controlled',
              web_search_max_calls_per_run INTEGER NOT NULL DEFAULT 8,
              web_search_provider TEXT NOT NULL DEFAULT 'deepseek' CHECK (web_search_provider IN ('duckduckgo', 'tavily', 'deepseek')),
              enable_general_purpose_subagent INTEGER NOT NULL DEFAULT 0 CHECK (enable_general_purpose_subagent IN (0, 1)),
              persist_im_bindings INTEGER NOT NULL DEFAULT 0 CHECK (persist_im_bindings IN (0, 1)),
              enable_run_completion_voice_reminder INTEGER NOT NULL DEFAULT 1 CHECK (enable_run_completion_voice_reminder IN (0, 1)),
              run_completion_voice_reminder_text_zh TEXT NOT NULL DEFAULT 'HyperAgent 任务已经{status}',
              run_completion_voice_reminder_text_en TEXT NOT NULL DEFAULT 'HyperAgent task {status}',
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reasoning_templates (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              provider TEXT NOT NULL,
              request_protocol TEXT NOT NULL,
              levels_json TEXT NOT NULL,
              shared_parameters_json TEXT NOT NULL DEFAULT '{}',
              is_builtin INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1)),
              builtin_modified INTEGER NOT NULL DEFAULT 0 CHECK (builtin_modified IN (0, 1)),
              builtin_order INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_configuration_templates (
              id TEXT PRIMARY KEY,
              definition_json TEXT NOT NULL,
              is_builtin INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1)),
              builtin_modified INTEGER NOT NULL DEFAULT 0 CHECK (builtin_modified IN (0, 1)),
              builtin_order INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS conversations (
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
              lifecycle_state TEXT NOT NULL, model_profile_id TEXT REFERENCES model_profiles(id),
              model_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT,
              list_order INTEGER NOT NULL DEFAULT 0, permission_policy_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS browser_screenshots (
              capture_id TEXT PRIMARY KEY,
              conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              run_folder TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS browser_screenshots_history
              ON browser_screenshots(conversation_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS agent_service_apps (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'revoked')),
              credential_hash TEXT,
              credential_prefix TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              last_used_at TEXT,
              revoked_at TEXT,
              deleted_at TEXT,
              billing_account_id TEXT
            );
            CREATE TABLE IF NOT EXISTS embedded_agent_sessions (
              session_id TEXT PRIMARY KEY,
              app_id TEXT NOT NULL REFERENCES agent_service_apps(id),
              external_key TEXT NOT NULL,
              conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
              agent_name TEXT NOT NULL,
              context TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(app_id, external_key)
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
            CREATE TABLE IF NOT EXISTS message_attachments (
              id TEXT PRIMARY KEY,
              conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              message_id TEXT REFERENCES messages(id) ON DELETE CASCADE,
              original_name TEXT NOT NULL,
              media_type TEXT NOT NULL,
              byte_size INTEGER NOT NULL,
              width INTEGER NOT NULL,
              height INTEGER NOT NULL,
              sha256 TEXT NOT NULL,
              storage_key TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attachment_extractions (
              id TEXT PRIMARY KEY,
              attachment_id TEXT NOT NULL REFERENCES message_attachments(id) ON DELETE CASCADE,
              conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              extract_kind TEXT NOT NULL,
              status TEXT NOT NULL,
              input_sha256 TEXT NOT NULL,
              extractor_id TEXT NOT NULL,
              extractor_version TEXT NOT NULL,
              result_storage_key TEXT,
              summary TEXT,
              item_count INTEGER NOT NULL DEFAULT 0,
              byte_size INTEGER NOT NULL DEFAULT 0,
              error_code TEXT,
              error_message TEXT,
              attempt_count INTEGER NOT NULL DEFAULT 0,
              queued_at TEXT,
              started_at TEXT,
              finished_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(attachment_id, extract_kind, input_sha256, extractor_version)
            );
            CREATE TABLE IF NOT EXISTS audio_transcription_profiles (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              base_url TEXT NOT NULL,
              model TEXT NOT NULL,
              api_key_env TEXT NOT NULL,
              language TEXT NOT NULL DEFAULT '',
              protocol TEXT NOT NULL DEFAULT 'auto' CHECK (protocol IN ('auto', 'openai_compatible', 'qianwen_filetrans')),
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS realtime_speech_profiles (
              id TEXT PRIMARY KEY,
              provider TEXT NOT NULL DEFAULT 'qianwen_cloud',
              app_key TEXT NOT NULL DEFAULT '',
              access_key_id TEXT NOT NULL DEFAULT '',
              secret_env TEXT NOT NULL DEFAULT '',
              region TEXT NOT NULL DEFAULT 'cn-beijing',
              audio_profile_id TEXT NOT NULL DEFAULT '',
              model TEXT NOT NULL DEFAULT 'qwen3-asr-flash-realtime',
              vad_silence_duration_ms INTEGER NOT NULL DEFAULT 800 CHECK (vad_silence_duration_ms BETWEEN 200 AND 6000),
              audio_chunk_size_samples INTEGER NOT NULL DEFAULT 4096 CHECK (audio_chunk_size_samples IN (1024, 2048, 4096, 8192)),
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS video_understanding_profiles (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              base_url TEXT NOT NULL,
              model TEXT NOT NULL,
              api_key_env TEXT NOT NULL,
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ocr_profiles (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              base_url TEXT NOT NULL,
              model TEXT NOT NULL,
              api_key_env TEXT NOT NULL,
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS image_generation_profiles (
              id TEXT PRIMARY KEY,
              provider TEXT NOT NULL CHECK (provider IN ('google', 'qianwen_cloud', 'bytedance')),
              name TEXT NOT NULL,
              base_url TEXT NOT NULL,
              model TEXT NOT NULL,
              api_key_env TEXT NOT NULL,
              transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '',
              model_ids_json TEXT NOT NULL DEFAULT '[]',
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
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
            CREATE TABLE IF NOT EXISTS run_interjection_windows (
              run_id TEXT PRIMARY KEY REFERENCES runs(id),
              accepting INTEGER NOT NULL CHECK (accepting IN (0, 1)),
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_interjections (
              message_id TEXT PRIMARY KEY REFERENCES messages(id),
              source_run_id TEXT NOT NULL REFERENCES runs(id),
              target_run_id TEXT NOT NULL REFERENCES runs(id),
              sequence INTEGER NOT NULL,
              status TEXT NOT NULL CHECK (status IN ('pending', 'claimed', 'applied', 'failed')),
              created_at TEXT NOT NULL,
              applied_at TEXT,
              UNIQUE(target_run_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS queued_input_drafts (
              id TEXT PRIMARY KEY,
              conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              sequence INTEGER NOT NULL,
              payload_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(conversation_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS compactions (
              conversation_id TEXT NOT NULL REFERENCES conversations(id), event_key TEXT NOT NULL,
              source TEXT NOT NULL, run_id TEXT REFERENCES runs(id), summary TEXT NOT NULL,
              summary_message_id TEXT NOT NULL, notice_message_id TEXT, created_at TEXT NOT NULL,
              summary_status TEXT NOT NULL DEFAULT 'valid', summary_issue TEXT,
              model_id TEXT, context_window INTEGER, auto_compact_threshold REAL,
              PRIMARY KEY (conversation_id, event_key)
            );
            CREATE TABLE IF NOT EXISTS conversation_summary_progress (
              destination_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              source_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              progress_json TEXT NOT NULL,
              PRIMARY KEY (destination_id, source_id)
            );
            CREATE INDEX IF NOT EXISTS idx_conversation_summary_source ON conversation_summary_progress(source_id);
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
            CREATE TABLE IF NOT EXISTS schedules (
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
              conversation_id TEXT NOT NULL REFERENCES conversations(id), name TEXT NOT NULL,
              prompt TEXT NOT NULL, cron TEXT NOT NULL, timezone TEXT NOT NULL,
              enabled INTEGER NOT NULL, catch_up INTEGER NOT NULL, capability_refs_json TEXT NOT NULL,
              next_run_at TEXT NOT NULL, last_run_at TEXT, last_run_id TEXT, last_status TEXT,
              last_error TEXT, consecutive_failures INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS im_channel_configurations (
              id TEXT PRIMARY KEY,
              provider TEXT NOT NULL,
              channel_id TEXT NOT NULL,
              enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
              configuration_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(provider, channel_id)
            );
            CREATE TABLE IF NOT EXISTS im_inbound_deduplication (
              endpoint_key TEXT NOT NULL,
              platform_message_id TEXT NOT NULL,
              conversation_id TEXT,
              received_at TEXT NOT NULL,
              processed_at TEXT,
              message_id TEXT,
              run_id TEXT,
              PRIMARY KEY (endpoint_key, platform_message_id)
            );
            CREATE TABLE IF NOT EXISTS im_message_sources (
              id TEXT PRIMARY KEY,
              endpoint_key TEXT NOT NULL,
              platform_message_id TEXT NOT NULL,
              provider TEXT NOT NULL,
              channel_id TEXT NOT NULL,
              subject_type TEXT NOT NULL,
              subject_id TEXT NOT NULL,
              conversation_id TEXT REFERENCES conversations(id),
              message_id TEXT REFERENCES messages(id),
              source_json TEXT NOT NULL DEFAULT '{}',
              received_at TEXT NOT NULL,
              UNIQUE(endpoint_key, platform_message_id)
            );
            CREATE TABLE IF NOT EXISTS im_approval_audit (
              id TEXT PRIMARY KEY,
              approval_id TEXT NOT NULL,
              endpoint_key TEXT NOT NULL,
              actor_id TEXT NOT NULL,
              decision TEXT NOT NULL,
              decided_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS im_approval_cards (
              id TEXT PRIMARY KEY,
              approval_id TEXT NOT NULL REFERENCES approvals(id) ON DELETE CASCADE,
              provider TEXT NOT NULL,
              channel_id TEXT NOT NULL,
              endpoint_key TEXT NOT NULL,
              subject_type TEXT NOT NULL,
              subject_id TEXT NOT NULL,
              message_id TEXT NOT NULL,
              card_correlation_id TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending',
              decision TEXT,
              attempts INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(provider, channel_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS im_delivery_receipts (
              id TEXT PRIMARY KEY,
              delivery_key TEXT NOT NULL UNIQUE,
              run_id TEXT NOT NULL,
              conversation_id TEXT NOT NULL,
              endpoint_key TEXT NOT NULL,
              generation INTEGER NOT NULL,
              kind TEXT NOT NULL,
              status TEXT NOT NULL,
              error TEXT,
              endpoint_json TEXT NOT NULL DEFAULT '{}',
              payload_json TEXT NOT NULL DEFAULT '{}',
              attempts INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL DEFAULT '',
              sent_at TEXT,
              next_attempt_at TEXT
            );
            CREATE TABLE IF NOT EXISTS im_persisted_bindings (
              endpoint_key TEXT PRIMARY KEY,
              provider TEXT NOT NULL,
              channel_id TEXT NOT NULL,
              channel_name TEXT,
              subject_type TEXT NOT NULL CHECK (subject_type IN ('direct', 'group')),
              subject_id TEXT NOT NULL,
              display_name TEXT,
              conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              bound_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            """
        )
        inbound_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(im_inbound_deduplication)")}
        if "message_id" not in inbound_columns:
            self.conn.execute("ALTER TABLE im_inbound_deduplication ADD COLUMN message_id TEXT")
        if "run_id" not in inbound_columns:
            self.conn.execute("ALTER TABLE im_inbound_deduplication ADD COLUMN run_id TEXT")
        schedule_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(schedules)")}
        if "agent_mode" not in schedule_columns:
            self.conn.execute("ALTER TABLE schedules ADD COLUMN agent_mode TEXT")
        if "skill_ref" not in schedule_columns:
            self.conn.execute("ALTER TABLE schedules ADD COLUMN skill_ref TEXT")
        app_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(agent_service_apps)")}
        if "deleted_at" not in app_columns:
            self.conn.execute("ALTER TABLE agent_service_apps ADD COLUMN deleted_at TEXT")
        if "manage_integration" not in app_columns:
            self.conn.execute("ALTER TABLE agent_service_apps ADD COLUMN manage_integration INTEGER NOT NULL DEFAULT 0")
        if "billing_account_id" not in app_columns:
            self.conn.execute("ALTER TABLE agent_service_apps ADD COLUMN billing_account_id TEXT")
        reasoning_template_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(reasoning_templates)")}
        reasoning_template_additions = {
            "shared_parameters_json": "TEXT NOT NULL DEFAULT '{}'",
            "is_builtin": "INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1))",
            "builtin_modified": "INTEGER NOT NULL DEFAULT 0 CHECK (builtin_modified IN (0, 1))",
            "builtin_order": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, definition in reasoning_template_additions.items():
            if name not in reasoning_template_columns:
                self.conn.execute(f"ALTER TABLE reasoning_templates ADD COLUMN {name} {definition}")
        if version < 2:
            self._migrate_model_profiles_to_provider_registry()
        if version < 3:
            self._migrate_native_provider_default_base_urls()
        if version < 5:
            self._migrate_profile_default_models_to_catalog()
        if version < 6:
            self._migrate_google_genai_official_base_url_to_root()
        if version < 7:
            self._migrate_native_provider_request_protocol_marker()
        if version < 8:
            self._redact_git_credentials_from_skill_audits()
        if version < 9:
            self._migrate_model_catalog_vision_input()
        if version < 11:
            self._migrate_application_settings_web_search_limit()
        if version < 12:
            self._migrate_application_settings_web_search_provider()
        if version < 13:
            self._migrate_application_settings_general_purpose_subagent()
        if version < 14:
            self._migrate_model_catalog_vision_source()
        if version < 15:
            self._backfill_manual_vision_source()
        if version < 19:
            self._migrate_application_settings_im_bindings()
        self._migrate_application_settings_deepseek_provider()
        if version < 21:
            self._migrate_im_delivery_outbox()
        if version < 22:
            self._migrate_im_delivery_retry_schedule()
        if version < 23:
            pass
        if version < 24:
            self._migrate_audio_transcription_protocol()
        self._ensure_video_understanding_profiles_table()
        self._ensure_ocr_profiles_table()
        self._ensure_image_generation_profiles_table()
        if version < 61:
            self._migrate_image_generation_profiles_for_mlx()
        if version < 62:
            self._migrate_mlx_image_generation_default_model()
        if version < 63:
            self._migrate_application_settings_run_completion_voice_reminder()
        if version < 64:
            self._migrate_application_settings_run_completion_voice_texts()
        self._ensure_video_generation_profiles_table()
        self._ensure_podcast_generation_profiles_table()
        self._ensure_podcast_generation_profile_tos_columns()
        self._migrate_model_profile_name_uniqueness()
        if version < 40:
            self._migrate_image_generation_profile_defaults()
        if version < 41:
            self._migrate_qianwen_image_endpoint()
        if version < 42:
            self._migrate_bytedance_seedream_model_defaults()
        if version < 43:
            self._migrate_google_and_qianwen_image_model_defaults()
        if version < 44:
            self._migrate_bytedance_seedream_versioned_model_ids()
        self._migrate_podcast_generation_profiles_for_multiple_providers()
        if version < 59:
            self._migrate_podcast_generation_profiles_for_qwen_tts()
        if version < 60:
            self._migrate_qwen_tts_default_endpoint()
        if version < 47:
            self._migrate_volcengine_podcast_api_v3_base_url()
        if version < 48:
            self._migrate_podcast_default_to_volcengine()
        if version < 49:
            self._migrate_podcast_generation_single_provider()
        if version < 51:
            self._migrate_podcast_tos_prefix_brand()
        if version < 55:
            self._migrate_qianwen_native_api_endpoints()
        if version < 56:
            self._migrate_remove_siliconflow_audio_profile()
        self._ensure_realtime_speech_profile_columns()
        if version < 57:
            self._migrate_default_profile_selections()
        if version < 58:
            self._migrate_office_document_max_size()
        if version < 30:
            self._migrate_conversation_permission_policies()
        if version < 35:
            self._migrate_model_parameter_configuration()
            self._migrate_protocol_reasoning_levels()
        if version < 70:
            columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
            if "max_output_tokens" not in columns:
                self.conn.execute("ALTER TABLE model_catalog ADD COLUMN max_output_tokens INTEGER")
            if "provider_output_limit" not in columns:
                self.conn.execute("ALTER TABLE model_catalog ADD COLUMN provider_output_limit INTEGER")
            if "manual_output_limit" not in columns:
                self.conn.execute("ALTER TABLE model_catalog ADD COLUMN manual_output_limit INTEGER")
        self._assert_baseline_schema()
        self.conn.execute(
            """INSERT OR IGNORE INTO context_settings
               (singleton, auto_compact_threshold, office_document_max_size_mib, updated_at)
               VALUES (1, ?, ?, ?)""",
            (DEFAULT_AUTO_COMPACT_THRESHOLD, 100, now()),
        )
        self.conn.execute(
            """INSERT OR IGNORE INTO application_settings
               (singleton, default_web_url, default_project_permission_preset, web_search_max_calls_per_run, web_search_provider, enable_general_purpose_subagent, persist_im_bindings, updated_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?)""",
            (
                DEFAULT_WEB_HOME_URL,
                DEFAULT_PROJECT_PERMISSION_PRESET,
                DEFAULT_WEB_SEARCH_MAX_CALLS_PER_RUN,
                DEFAULT_WEB_SEARCH_PROVIDER,
                int(DEFAULT_ENABLE_GENERAL_PURPOSE_SUBAGENT),
                0,
                now(),
            ),
        )
        if version < 38:
            self._migrate_application_settings_default_web_search()
        self.conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_messages_conversation
              ON messages(conversation_id, created_at, id);
            CREATE INDEX IF NOT EXISTS idx_messages_run
              ON messages(run_id);
            CREATE INDEX IF NOT EXISTS idx_message_attachments_conversation
              ON message_attachments(conversation_id, message_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_message_attachments_message
              ON message_attachments(message_id);
            CREATE INDEX IF NOT EXISTS idx_attachment_extractions_attachment
              ON attachment_extractions(attachment_id, status, updated_at);
            CREATE INDEX IF NOT EXISTS idx_audio_transcription_profiles_active
              ON audio_transcription_profiles(is_active, updated_at);
            CREATE INDEX IF NOT EXISTS idx_video_understanding_profiles_active
              ON video_understanding_profiles(is_active, updated_at);
            CREATE INDEX IF NOT EXISTS idx_approvals_run
              ON approvals(run_id);
            CREATE INDEX IF NOT EXISTS idx_artifacts_run
              ON artifacts(run_id);
            CREATE INDEX IF NOT EXISTS idx_conversations_project
              ON conversations(project_id, lifecycle_state, list_order, id);
            CREATE INDEX IF NOT EXISTS idx_embedded_agent_sessions_conversation
              ON embedded_agent_sessions(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_embedded_agent_sessions_app
              ON embedded_agent_sessions(app_id, updated_at);
            CREATE INDEX IF NOT EXISTS idx_schedules_due
              ON schedules(enabled, next_run_at, id);
            CREATE INDEX IF NOT EXISTS idx_schedules_project
              ON schedules(project_id, created_at, id);
            CREATE INDEX IF NOT EXISTS idx_im_inbound_conversation
              ON im_inbound_deduplication(conversation_id, received_at);
            CREATE INDEX IF NOT EXISTS idx_im_message_sources_conversation
              ON im_message_sources(conversation_id, received_at);
            CREATE INDEX IF NOT EXISTS idx_im_approval_audit_approval
              ON im_approval_audit(approval_id, decided_at);
            CREATE INDEX IF NOT EXISTS idx_im_approval_cards_approval
              ON im_approval_cards(approval_id, status, updated_at);
            CREATE INDEX IF NOT EXISTS idx_im_delivery_run
              ON im_delivery_receipts(run_id, created_at);
            """
        )
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self.conn.commit()

    def _migrate_model_profile_name_uniqueness(self) -> None:
        """Keep legacy profiles while making their display names unique."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        if "name_key" not in columns:
            self.conn.execute(
                "ALTER TABLE model_profiles ADD COLUMN name_key TEXT NOT NULL DEFAULT ''"
            )
        rows = self.conn.execute(
            "SELECT id, name, name_key FROM model_profiles ORDER BY created_at, rowid"
        ).fetchall()
        used_names: set[str] = set()
        timestamp = now()
        for row in rows:
            original_name = row["name"] if isinstance(row["name"], str) else ""
            base_name = original_name.strip() or "Model Profile"
            candidate = base_name
            suffix = 2
            while candidate.casefold() in used_names:
                candidate = f"{base_name} ({suffix})"
                suffix += 1
            used_names.add(candidate.casefold())
            candidate_key = candidate.casefold()
            if candidate != original_name or candidate_key != row["name_key"]:
                self.conn.execute(
                    "UPDATE model_profiles SET name = ?, name_key = ?, updated_at = ? WHERE id = ?",
                    (candidate, candidate_key, timestamp, row["id"]),
                )
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_model_profiles_name_unique "
            "ON model_profiles(name_key)"
        )

    def ensure_agent_service_app(self, app_id: str, name: str) -> dict[str, Any]:
        timestamp = now()
        self.conn.execute(
            """INSERT INTO agent_service_apps(id, name, status, created_at, updated_at)
               VALUES (?, ?, 'pending', ?, ?)
               ON CONFLICT(id) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at""",
            (app_id, name.strip(), timestamp, timestamp),
        )
        self.conn.commit()
        return self.agent_service_app(app_id)

    def create_agent_service_app(self, app_id: str, name: str) -> dict[str, Any]:
        timestamp = now()
        self.conn.execute(
            "INSERT INTO agent_service_apps(id, name, status, created_at, updated_at) VALUES (?, ?, 'pending', ?, ?)",
            (app_id, name.strip(), timestamp, timestamp),
        )
        self.conn.commit()
        return self.agent_service_app(app_id)

    def agent_service_app(self, app_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT id, name, status, credential_prefix, created_at, updated_at, last_used_at, revoked_at, manage_integration, billing_account_id FROM agent_service_apps WHERE id = ? AND deleted_at IS NULL",
            (app_id,),
        ).fetchone()
        if not row:
            raise KeyError("Agent Service app not found")
        return {**dict(row), "manage_integration": bool(row["manage_integration"])}

    def save_agent_service_app_permissions(self, app_id: str, *, manage_integration: bool) -> dict[str, Any]:
        changed = self.conn.execute(
            "UPDATE agent_service_apps SET manage_integration = ?, updated_at = ? WHERE id = ? AND deleted_at IS NULL",
            (int(manage_integration), now(), app_id),
        ).rowcount
        if not changed:
            raise KeyError("Agent Service app not found")
        self.conn.commit()
        return self.agent_service_app(app_id)

    def save_agent_service_app_billing_account(self, app_id: str, billing_account_id: str) -> dict[str, Any]:
        changed = self.conn.execute(
            "UPDATE agent_service_apps SET billing_account_id = ?, updated_at = ? WHERE id = ? AND deleted_at IS NULL",
            (billing_account_id, now(), app_id),
        ).rowcount
        if not changed:
            raise KeyError("Agent Service app not found")
        self.conn.commit()
        return self.agent_service_app(app_id)

    def agent_service_app_credential(self, app_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT id, status, credential_hash FROM agent_service_apps WHERE id = ? AND deleted_at IS NULL",
            (app_id,),
        ).fetchone()
        return dict(row) if row else None

    def list_agent_service_apps(self) -> list[dict[str, Any]]:
        return [{**dict(row), "manage_integration": bool(row["manage_integration"])} for row in self.conn.execute(
            "SELECT id, name, status, credential_prefix, created_at, updated_at, last_used_at, revoked_at, manage_integration, billing_account_id FROM agent_service_apps WHERE deleted_at IS NULL ORDER BY created_at, id"
        ).fetchall()]

    def save_agent_service_app_credential(self, app_id: str, credential_hash: str, prefix: str) -> dict[str, Any]:
        timestamp = now()
        changed = self.conn.execute(
            """UPDATE agent_service_apps SET status = 'active', credential_hash = ?, credential_prefix = ?,
               updated_at = ?, revoked_at = NULL WHERE id = ? AND deleted_at IS NULL""",
            (credential_hash, prefix, timestamp, app_id),
        ).rowcount
        if not changed:
            raise KeyError("Agent Service app not found")
        self.conn.commit()
        return self.agent_service_app(app_id)

    def revoke_agent_service_app(self, app_id: str) -> dict[str, Any]:
        timestamp = now()
        changed = self.conn.execute(
            """UPDATE agent_service_apps SET status = 'revoked', credential_hash = NULL,
               updated_at = ?, revoked_at = ? WHERE id = ? AND deleted_at IS NULL""",
            (timestamp, timestamp, app_id),
        ).rowcount
        if not changed:
            raise KeyError("Agent Service app not found")
        self.conn.commit()
        return self.agent_service_app(app_id)

    def delete_agent_service_app(self, app_id: str) -> dict[str, Any]:
        timestamp = now()
        changed = self.conn.execute(
            """UPDATE agent_service_apps SET status = 'revoked', credential_hash = NULL,
               updated_at = ?, revoked_at = ?, deleted_at = ?
               WHERE id = ? AND deleted_at IS NULL""",
            (timestamp, timestamp, timestamp, app_id),
        ).rowcount
        if not changed:
            raise KeyError("Agent Service app not found")
        self.conn.commit()
        return {"id": app_id, "deleted": True}

    def mark_agent_service_app_used(self, app_id: str) -> None:
        self.conn.execute("UPDATE agent_service_apps SET last_used_at = ? WHERE id = ?", (now(), app_id))
        self.conn.commit()

    def upsert_embedded_agent_session(self, record: dict[str, Any]) -> dict[str, Any]:
        timestamp = now()
        self.conn.execute(
            """INSERT INTO embedded_agent_sessions
               (session_id, app_id, external_key, conversation_id, project_id, agent_name, context, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(app_id, external_key) DO UPDATE SET
                 session_id = excluded.session_id, conversation_id = excluded.conversation_id,
                 project_id = excluded.project_id, agent_name = excluded.agent_name,
                 context = excluded.context, updated_at = excluded.updated_at""",
            (record["session_id"], record["app_id"], record["external_key"], record["conversation_id"],
             record["project_id"], record["agent_name"], record.get("context", ""),
             record.get("created_at", timestamp), timestamp),
        )
        self.conn.commit()
        return self.embedded_agent_session_by_external_key(record["app_id"], record["external_key"])

    def embedded_agent_session_by_external_key(self, app_id: str, external_key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM embedded_agent_sessions WHERE app_id = ? AND external_key = ?",
            (app_id, external_key),
        ).fetchone()
        return dict(row) if row else None

    def embedded_agent_sessions_for_app(
        self, app_id: str, external_key_prefix: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT s.session_id, s.app_id, s.external_key, s.conversation_id,
                      s.project_id, s.agent_name, s.created_at,
                      c.title, c.updated_at
               FROM embedded_agent_sessions s
               JOIN conversations c ON c.id = s.conversation_id
               WHERE s.app_id = ?
                 AND (? IS NULL OR substr(s.external_key, 1, length(?)) = ?)
               ORDER BY c.updated_at DESC, s.created_at DESC""",
            (app_id, external_key_prefix, external_key_prefix, external_key_prefix),
        ).fetchall()
        return [dict(row) for row in rows]

    def embedded_agent_session(self, session_id: str, app_id: str | None = None) -> dict[str, Any] | None:
        if app_id:
            row = self.conn.execute(
                "SELECT * FROM embedded_agent_sessions WHERE session_id = ? AND app_id = ?",
                (session_id, app_id),
            ).fetchone()
        else:
            row = self.conn.execute("SELECT * FROM embedded_agent_sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def embedded_agent_session_for_conversation(self, conversation_id: str, app_id: str | None = None) -> dict[str, Any] | None:
        if app_id:
            row = self.conn.execute(
                "SELECT * FROM embedded_agent_sessions WHERE conversation_id = ? AND app_id = ?",
                (conversation_id, app_id),
            ).fetchone()
        else:
            row = self.conn.execute("SELECT * FROM embedded_agent_sessions WHERE conversation_id = ?", (conversation_id,)).fetchone()
        return dict(row) if row else None

    def delete_embedded_agent_session(self, session_id: str, app_id: str) -> None:
        self.conn.execute(
            "DELETE FROM embedded_agent_sessions WHERE session_id = ? AND app_id = ?",
            (session_id, app_id),
        )
        self.conn.commit()

    def _migrate_model_profiles_to_provider_registry(self) -> None:
        """Normalize legacy provider labels into the explicit provider registry."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        required = {"provider", "base_url", "request_protocol", "transport_mode", "proxy_url", "updated_at"}
        if not required.issubset(columns):
            return

        timestamp = now()
        self.conn.execute(
            """
            UPDATE model_profiles
               SET provider = CASE
                 WHEN lower(replace(trim(provider), '-', '_')) IN ('openai', 'openai_compat', 'openai_compatible') THEN 'openai_compatible'
                 WHEN lower(replace(trim(provider), '-', '_')) IN ('anthropic', 'claude') THEN 'anthropic'
                 WHEN lower(replace(trim(provider), '-', '_')) IN ('google', 'gemini', 'google_genai') THEN 'google_genai'
                 ELSE 'openai_compatible'
               END,
               updated_at = ?
            """,
            (timestamp,),
        )
        self.conn.execute(
            """
            UPDATE model_profiles
               SET request_protocol = 'chat_completions',
                   updated_at = ?
             WHERE provider IN ('anthropic', 'google_genai')
            """,
            (timestamp,),
        )

    def _migrate_native_provider_default_base_urls(self) -> None:
        """Persist official native endpoints for rows that previously stored blanks."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        required = {"provider", "base_url", "updated_at"}
        if not required.issubset(columns):
            return

        timestamp = now()
        self.conn.execute(
            """
            UPDATE model_profiles
               SET base_url = ?,
                   updated_at = ?
             WHERE provider = 'anthropic'
               AND trim(base_url) = ''
            """,
            (official_base_url_for_provider(ModelProvider.ANTHROPIC), timestamp),
        )
        self.conn.execute(
            """
            UPDATE model_profiles
               SET base_url = ?,
                   updated_at = ?
             WHERE provider = 'google_genai'
               AND trim(base_url) = ''
            """,
            (official_base_url_for_provider(ModelProvider.GOOGLE_GENAI), timestamp),
        )

    def _migrate_profile_default_models_to_catalog(self) -> None:
        """Ensure every saved profile's default model is selectable at startup."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        if not {"id", "model"}.issubset(columns):
            return
        catalog_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
        required = {"profile_id", "model_id", "context_window", "capability_source", "discovered_at", "updated_at"}
        if not required.issubset(catalog_columns):
            return
        timestamp = now()
        self.conn.execute(
            """
            INSERT OR IGNORE INTO model_catalog
              (profile_id, model_id, context_window, capability_source, discovered_at, updated_at)
            SELECT id, trim(model), NULL, ?, ?, ?
              FROM model_profiles
             WHERE trim(model) != ''
            """,
            (ModelCapabilitySource.UNKNOWN.value, timestamp, timestamp),
        )

    def _migrate_google_genai_official_base_url_to_root(self) -> None:
        """Update the old official Gemini REST-version URL to the SDK root endpoint."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        required = {"provider", "base_url", "updated_at"}
        if not required.issubset(columns):
            return

        timestamp = now()
        self.conn.execute(
            """
            UPDATE model_profiles
               SET base_url = ?,
                   updated_at = ?
             WHERE provider = 'google_genai'
               AND lower(rtrim(base_url, '/')) = 'https://generativelanguage.googleapis.com/v1beta'
            """,
            (official_base_url_for_provider(ModelProvider.GOOGLE_GENAI), timestamp),
        )

    def _migrate_native_provider_request_protocol_marker(self) -> None:
        """Store native provider rows with an explicit non-OpenAI marker."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        required = {"provider", "request_protocol", "updated_at"}
        if not required.issubset(columns):
            return

        table_sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'model_profiles'"
        ).fetchone()
        if table_sql and "provider_native" not in table_sql["sql"]:
            self.conn.commit()
            self.conn.execute("PRAGMA foreign_keys = OFF")
            try:
                self.conn.execute(
                    """
                    CREATE TABLE model_profiles_v7 (
                      id TEXT PRIMARY KEY, name TEXT NOT NULL,
                      provider TEXT NOT NULL DEFAULT 'openai_compatible' CHECK (provider IN ('openai_compatible', 'anthropic', 'google_genai')),
                      base_url TEXT NOT NULL,
                      model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
                      request_protocol TEXT NOT NULL DEFAULT 'chat_completions' CHECK (request_protocol IN ('chat_completions', 'responses', 'provider_native')),
                      transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
                      proxy_url TEXT NOT NULL DEFAULT '',
                      is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    )
                    """
                )
                self.conn.execute(
                    """
                    INSERT INTO model_profiles_v7
                      (id, name, provider, base_url, model, api_key_env, temperature,
                       request_protocol, transport_mode, proxy_url, is_default, created_at, updated_at)
                    SELECT id, name, provider, base_url, model, api_key_env, temperature,
                           CASE
                             WHEN provider IN ('anthropic', 'google_genai') THEN ?
                             ELSE request_protocol
                           END,
                           transport_mode, proxy_url, is_default, created_at, updated_at
                      FROM model_profiles
                    """,
                    (RequestProtocol.PROVIDER_NATIVE.value,),
                )
                self.conn.execute("DROP TABLE model_profiles")
                self.conn.execute("ALTER TABLE model_profiles_v7 RENAME TO model_profiles")
            finally:
                self.conn.execute("PRAGMA foreign_keys = ON")
                self.conn.commit()
            return

        timestamp = now()
        self.conn.execute(
            """
            UPDATE model_profiles
               SET request_protocol = ?,
                   updated_at = ?
             WHERE provider IN ('anthropic', 'google_genai')
            """,
            (RequestProtocol.PROVIDER_NATIVE.value, timestamp),
        )

    def _redact_git_credentials_from_skill_audits(self) -> None:
        """Remove historic HTTP(S) userinfo from Skill audit snapshots."""

        run_updates: list[tuple[str, str]] = []
        for row in self.conn.execute("SELECT id, capability_snapshot_json FROM runs").fetchall():
            try:
                snapshot = json.loads(row["capability_snapshot_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if _redact_git_credentials_from_snapshot(snapshot):
                run_updates.append((json.dumps(snapshot), row["id"]))
        if run_updates:
            self.conn.executemany(
                "UPDATE runs SET capability_snapshot_json = ? WHERE id = ?",
                run_updates,
            )

        revision_updates: list[tuple[str, str, int]] = []
        for row in self.conn.execute("SELECT rowid, snapshot_json FROM run_capability_snapshots").fetchall():
            try:
                snapshot = json.loads(row["snapshot_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if _redact_git_credentials_from_snapshot(snapshot):
                snapshot_json = json.dumps(snapshot, sort_keys=True)
                revision_updates.append((snapshot_json, snapshot_hash(snapshot_json), row["rowid"]))
        if revision_updates:
            self.conn.executemany(
                "UPDATE run_capability_snapshots SET snapshot_json = ?, snapshot_hash = ? WHERE rowid = ?",
                revision_updates,
            )

    def _migrate_model_catalog_vision_input(self) -> None:
        """Make visual input an explicit opt-in for every saved model."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
        if "vision_input" not in columns:
            self.conn.execute(
                "ALTER TABLE model_catalog ADD COLUMN vision_input INTEGER NOT NULL DEFAULT 0"
            )

    def _migrate_model_catalog_vision_source(self) -> None:
        """Track visual input's provenance separately from the context window's.

        The two fields are written by different sources, so one row-level source
        cannot describe both: an endpoint that advertises no context window can
        still have a known vision answer.
        """

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
        if "vision_source" not in columns:
            self.conn.execute(
                "ALTER TABLE model_catalog ADD COLUMN vision_source TEXT NOT NULL DEFAULT 'unknown'"
            )

    def _migrate_model_parameter_configuration(self) -> None:
        """Add supplier-level parameter definitions and model-level defaults."""

        profile_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        if "model_parameter_config_json" not in profile_columns:
            self.conn.execute(
                "ALTER TABLE model_profiles ADD COLUMN model_parameter_config_json TEXT NOT NULL DEFAULT '{}'"
            )
        catalog_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
        if "temperature" not in catalog_columns:
            self.conn.execute("ALTER TABLE model_catalog ADD COLUMN temperature REAL")
        if "reasoning_level" not in catalog_columns:
            self.conn.execute("ALTER TABLE model_catalog ADD COLUMN reasoning_level TEXT")
        if "reasoning_level_exclusions_json" not in catalog_columns:
            self.conn.execute("ALTER TABLE model_catalog ADD COLUMN reasoning_level_exclusions_json TEXT NOT NULL DEFAULT '[]'")
        if "reasoning_levels_by_protocol_json" not in catalog_columns:
            self.conn.execute("ALTER TABLE model_catalog ADD COLUMN reasoning_levels_by_protocol_json TEXT NOT NULL DEFAULT '{}'")
        if "reasoning_level_exclusions_by_protocol_json" not in catalog_columns:
            self.conn.execute("ALTER TABLE model_catalog ADD COLUMN reasoning_level_exclusions_by_protocol_json TEXT NOT NULL DEFAULT '{}'")

    def _migrate_protocol_reasoning_levels(self) -> None:
        """Move legacy model reasoning choices under the profile's active protocol."""

        profile_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_profiles)")}
        catalog_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
        if not {"id", "provider", "request_protocol", "model_parameter_config_json"}.issubset(profile_columns):
            return
        if not {"profile_id", "model_id", "reasoning_level", "reasoning_level_exclusions_json", "reasoning_levels_by_protocol_json", "reasoning_level_exclusions_by_protocol_json"}.issubset(catalog_columns):
            return
        profiles = self.conn.execute(
            "SELECT id, provider, request_protocol, model_parameter_config_json FROM model_profiles"
        ).fetchall()
        for row in profiles:
            if row["provider"] != ModelProvider.OPENAI_COMPATIBLE.value:
                continue
            protocol = RequestProtocol(row["request_protocol"])
            try:
                config = ModelParameterConfig.model_validate(json.loads(row["model_parameter_config_json"] or "{}"))
            except ValueError:
                continue
            migrated = config.migrate_legacy_levels(protocol)
            if migrated != config:
                self.conn.execute(
                    "UPDATE model_profiles SET model_parameter_config_json = ? WHERE id = ?",
                    (migrated.model_dump_json(), row["id"]),
                )

        rows = self.conn.execute(
            """SELECT c.profile_id, c.model_id, c.reasoning_level, c.reasoning_level_exclusions_json,
                      p.request_protocol
               FROM model_catalog c JOIN model_profiles p ON p.id = c.profile_id
               WHERE c.reasoning_level IS NOT NULL OR c.reasoning_level_exclusions_json != '[]'"""
        ).fetchall()
        for row in rows:
            protocol = row["request_protocol"]
            if protocol not in {"chat_completions", "responses"}:
                continue
            levels = {"reasoning_level": row["reasoning_level"]} if row["reasoning_level"] is not None else {}
            raw_exclusions = json.loads(row["reasoning_level_exclusions_json"] or "[]")
            exclusions = {"reasoning_level_exclusions": raw_exclusions} if raw_exclusions else {}
            self.conn.execute(
                """UPDATE model_catalog
                   SET reasoning_levels_by_protocol_json = ?,
                       reasoning_level_exclusions_by_protocol_json = ?,
                       reasoning_level = NULL,
                       reasoning_level_exclusions_json = '[]'
                   WHERE profile_id = ? AND model_id = ?""",
                (
                    json.dumps({protocol: levels["reasoning_level"]} if levels else {}, ensure_ascii=False),
                    json.dumps({protocol: exclusions["reasoning_level_exclusions"]} if exclusions else {}, ensure_ascii=False),
                    row["profile_id"],
                    row["model_id"],
                ),
            )

    def _backfill_manual_vision_source(self) -> None:
        """Attribute existing hand-saved visual input to the user.

        A manual save writes both fields from the form, so a row the user owns
        already had its visual input chosen by hand. Rows discovery owns are left
        alone: only the ones it actually reported were written by it.
        """

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(model_catalog)")}
        if "vision_source" not in columns or "capability_source" not in columns:
            # A pre-baseline catalog is rejected by the baseline check that runs
            # after the migrations, so it must not fail here first.
            return
        self.conn.execute(
            "UPDATE model_catalog SET vision_source = 'manual' WHERE capability_source = 'manual' AND vision_source = 'unknown'"
        )

    def _migrate_application_settings_web_search_limit(self) -> None:
        """Add the bounded per-Run Web Access search budget."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        if "web_search_max_calls_per_run" not in columns:
            self.conn.execute(
                "ALTER TABLE application_settings ADD COLUMN web_search_max_calls_per_run INTEGER NOT NULL DEFAULT 8"
            )

    def _migrate_application_settings_web_search_provider(self) -> None:
        """Add a non-secret search-provider choice with DeepSeek as the default."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        if "web_search_provider" not in columns:
            self.conn.execute(
                "ALTER TABLE application_settings ADD COLUMN web_search_provider TEXT NOT NULL DEFAULT 'deepseek'"
            )

    def _migrate_application_settings_deepseek_provider(self) -> None:
        """Allow DeepSeek in the provider CHECK constraint on existing databases."""

        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'application_settings'"
        ).fetchone()
        if not row or "deepseek" in (row["sql"] or "").lower():
            return
        self.conn.execute("ALTER TABLE application_settings RENAME TO application_settings_legacy")
        self.conn.execute(
            """CREATE TABLE application_settings (
              singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
              default_web_url TEXT NOT NULL,
              default_project_permission_preset TEXT NOT NULL DEFAULT 'controlled',
              web_search_max_calls_per_run INTEGER NOT NULL DEFAULT 8,
              web_search_provider TEXT NOT NULL DEFAULT 'deepseek' CHECK (web_search_provider IN ('duckduckgo', 'tavily', 'deepseek')),
              enable_general_purpose_subagent INTEGER NOT NULL DEFAULT 0 CHECK (enable_general_purpose_subagent IN (0, 1)),
              persist_im_bindings INTEGER NOT NULL DEFAULT 0 CHECK (persist_im_bindings IN (0, 1)),
              updated_at TEXT NOT NULL
            )"""
        )
        self.conn.execute(
            """INSERT INTO application_settings
               (singleton, default_web_url, default_project_permission_preset, web_search_max_calls_per_run,
                web_search_provider, enable_general_purpose_subagent, persist_im_bindings, updated_at)
               SELECT singleton, default_web_url, default_project_permission_preset, web_search_max_calls_per_run,
                      web_search_provider, enable_general_purpose_subagent, persist_im_bindings, updated_at
               FROM application_settings_legacy"""
        )
        self.conn.execute("DROP TABLE application_settings_legacy")

    def _migrate_application_settings_default_web_search(self) -> None:
        """Migrate the old preview URL and search-provider defaults independently."""

        old_default_url = "https://www.baidu.com"
        self.conn.execute(
            """UPDATE application_settings
               SET default_web_url = CASE WHEN default_web_url = ? THEN ? ELSE default_web_url END,
                   web_search_provider = CASE WHEN web_search_provider = ? THEN ? ELSE web_search_provider END,
                   updated_at = ?
               WHERE singleton = 1 AND (default_web_url = ? OR web_search_provider = ?)""",
            (
                old_default_url,
                DEFAULT_WEB_HOME_URL,
                WebSearchProvider.DUCKDUCKGO.value,
                DEFAULT_WEB_SEARCH_PROVIDER.value,
                now(),
                old_default_url,
                WebSearchProvider.DUCKDUCKGO.value,
            ),
        )

    def _migrate_application_settings_general_purpose_subagent(self) -> None:
        """Add the opt-in Deep Agents default worker, off unless the user enables it."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        if "enable_general_purpose_subagent" not in columns:
            self.conn.execute(
                "ALTER TABLE application_settings ADD COLUMN enable_general_purpose_subagent INTEGER NOT NULL DEFAULT 0"
            )

    def _migrate_application_settings_im_bindings(self) -> None:
        """Add the explicit opt-in for restoring IM bindings after restart."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        if "persist_im_bindings" not in columns:
            self.conn.execute(
                "ALTER TABLE application_settings ADD COLUMN persist_im_bindings INTEGER NOT NULL DEFAULT 0"
            )

    def _migrate_application_settings_run_completion_voice_reminder(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        if "enable_run_completion_voice_reminder" not in columns:
            self.conn.execute(
                "ALTER TABLE application_settings ADD COLUMN enable_run_completion_voice_reminder INTEGER NOT NULL DEFAULT 1"
            )

    def _migrate_application_settings_run_completion_voice_texts(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(application_settings)")}
        additions = {
            "run_completion_voice_reminder_text_zh": f"TEXT NOT NULL DEFAULT '{DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH}'",
            "run_completion_voice_reminder_text_en": f"TEXT NOT NULL DEFAULT '{DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN}'",
        }
        for name, definition in additions.items():
            if name not in columns:
                self.conn.execute(f"ALTER TABLE application_settings ADD COLUMN {name} {definition}")

    def _migrate_office_document_max_size(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(context_settings)")}
        if "office_document_max_size_mib" not in columns:
            self.conn.execute(
                "ALTER TABLE context_settings ADD COLUMN office_document_max_size_mib INTEGER NOT NULL DEFAULT 100"
            )

    def _migrate_im_delivery_outbox(self) -> None:
        """Add the durable payload needed to resume IM deliveries after restart."""

        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(im_delivery_receipts)")}
        additions = (
            ("endpoint_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("payload_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("updated_at", "TEXT NOT NULL DEFAULT ''"),
            ("sent_at", "TEXT"),
            ("next_attempt_at", "TEXT"),
        )
        for name, definition in additions:
            if name not in columns:
                self.conn.execute(f"ALTER TABLE im_delivery_receipts ADD COLUMN {name} {definition}")
        self.conn.execute(
            "UPDATE im_delivery_receipts SET updated_at = created_at WHERE updated_at = '' OR updated_at IS NULL"
        )

    def _migrate_im_delivery_retry_schedule(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(im_delivery_receipts)")}
        if "next_attempt_at" not in columns:
            self.conn.execute("ALTER TABLE im_delivery_receipts ADD COLUMN next_attempt_at TEXT")

    def _migrate_audio_transcription_protocol(self) -> None:
        """Add explicit protocol selection while preserving legacy auto detection."""
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(audio_transcription_profiles)")}
        if "protocol" not in columns:
            self.conn.execute(
                "ALTER TABLE audio_transcription_profiles ADD COLUMN protocol TEXT NOT NULL DEFAULT 'auto'"
            )

    def _ensure_realtime_speech_profile_columns(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(realtime_speech_profiles)")}
        additions = {
            "audio_profile_id": "TEXT NOT NULL DEFAULT ''",
            "model": "TEXT NOT NULL DEFAULT 'qwen3-asr-flash-realtime'",
            "vad_silence_duration_ms": "INTEGER NOT NULL DEFAULT 800 CHECK (vad_silence_duration_ms BETWEEN 200 AND 6000)",
            "audio_chunk_size_samples": "INTEGER NOT NULL DEFAULT 4096 CHECK (audio_chunk_size_samples IN (1024, 2048, 4096, 8192))",
        }
        for name, definition in additions.items():
            if name not in columns:
                self.conn.execute(f"ALTER TABLE realtime_speech_profiles ADD COLUMN {name} {definition}")

    def _ensure_video_understanding_profiles_table(self) -> None:
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS video_understanding_profiles (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL,
              api_key_env TEXT NOT NULL, request_protocol TEXT NOT NULL DEFAULT 'chat_completions'
                CHECK (request_protocol IN ('chat_completions', 'responses')),
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        )
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(video_understanding_profiles)")}
        if "request_protocol" not in columns:
            self.conn.execute(
                "ALTER TABLE video_understanding_profiles ADD COLUMN request_protocol TEXT NOT NULL DEFAULT 'chat_completions'"
            )

    def _ensure_ocr_profiles_table(self) -> None:
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS ocr_profiles (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL,
              api_key_env TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        )

    def _ensure_image_generation_profiles_table(self) -> None:
        create_table = """CREATE TABLE IF NOT EXISTS image_generation_profiles (
              id TEXT PRIMARY KEY, provider TEXT NOT NULL CHECK (provider IN ('google', 'qianwen_cloud', 'bytedance', 'mlx')),
              name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL,
              api_key_env TEXT NOT NULL, transport_mode TEXT NOT NULL DEFAULT 'system'
                CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '', model_ids_json TEXT NOT NULL DEFAULT '[]',
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        self.conn.execute(create_table)
        schema = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'image_generation_profiles'"
        ).fetchone()
        if schema and "qianwen_cloud" not in str(schema["sql"]):
            with self.transaction() as conn:
                conn.execute("ALTER TABLE image_generation_profiles RENAME TO image_generation_profiles_legacy")
                conn.execute(create_table)
                conn.execute(
                    """INSERT INTO image_generation_profiles
                       (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json, is_active, created_at, updated_at)
                       SELECT id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, '[]', is_active, created_at, updated_at
                       FROM image_generation_profiles_legacy"""
                )
                conn.execute("DROP TABLE image_generation_profiles_legacy")
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(image_generation_profiles)")}
        if "model_ids_json" not in columns:
            self.conn.execute(
                "ALTER TABLE image_generation_profiles ADD COLUMN model_ids_json TEXT NOT NULL DEFAULT '[]'"
            )

    def _migrate_image_generation_profiles_for_mlx(self) -> None:
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'image_generation_profiles'"
        ).fetchone()
        table_sql = str(row["sql"] or "") if row else ""
        if "'mlx'" in table_sql:
            return
        create_table = """CREATE TABLE image_generation_profiles (
              id TEXT PRIMARY KEY, provider TEXT NOT NULL CHECK (provider IN ('google', 'qianwen_cloud', 'bytedance', 'mlx')),
              name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL,
              api_key_env TEXT NOT NULL, transport_mode TEXT NOT NULL DEFAULT 'system'
                CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '', model_ids_json TEXT NOT NULL DEFAULT '[]',
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        self.conn.execute("ALTER TABLE image_generation_profiles RENAME TO image_generation_profiles_legacy")
        self.conn.execute(create_table)
        self.conn.execute(
            """INSERT INTO image_generation_profiles
               (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url,
                model_ids_json, is_active, created_at, updated_at)
               SELECT id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url,
                      model_ids_json, is_active, created_at, updated_at
               FROM image_generation_profiles_legacy"""
        )
        self.conn.execute("DROP TABLE image_generation_profiles_legacy")

    def _migrate_mlx_image_generation_default_model(self) -> None:
        from .image_generation import MLX_IMAGE_DEFAULT_MODEL, MLX_IMAGE_LEGACY_DEFAULT_MODEL

        row = self.conn.execute(
            "SELECT model, model_ids_json FROM image_generation_profiles WHERE id = 'image-mlx'"
        ).fetchone()
        if row is None or row["model"] != MLX_IMAGE_LEGACY_DEFAULT_MODEL:
            return
        try:
            model_ids = json.loads(row["model_ids_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            model_ids = []
        if not isinstance(model_ids, list):
            model_ids = []
        if MLX_IMAGE_DEFAULT_MODEL not in model_ids:
            model_ids.insert(0, MLX_IMAGE_DEFAULT_MODEL)
        self.conn.execute(
            """UPDATE image_generation_profiles
               SET model = ?, model_ids_json = ?, updated_at = ?
               WHERE id = 'image-mlx'""",
            (MLX_IMAGE_DEFAULT_MODEL, json.dumps(model_ids, ensure_ascii=False), now()),
        )

    def _ensure_video_generation_profiles_table(self) -> None:
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS video_generation_profiles (
              id TEXT PRIMARY KEY,
              provider TEXT NOT NULL CHECK (provider IN ('google', 'qianwen_cloud', 'bytedance')),
              name TEXT NOT NULL,
              base_url TEXT NOT NULL,
              model TEXT NOT NULL,
              api_key_env TEXT NOT NULL,
              transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '',
              model_ids_json TEXT NOT NULL DEFAULT '[]',
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )"""
        )

    def _ensure_podcast_generation_profiles_table(self) -> None:
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS podcast_generation_profiles (
              id TEXT PRIMARY KEY,
              provider TEXT NOT NULL CHECK (provider IN ('qianwen_cloud', 'bytedance', 'qwen3_tts')),
              name TEXT NOT NULL,
              base_url TEXT NOT NULL,
              model TEXT NOT NULL,
              api_key_env TEXT NOT NULL,
              transport_mode TEXT NOT NULL DEFAULT 'direct' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
              proxy_url TEXT NOT NULL DEFAULT '',
              model_ids_json TEXT NOT NULL DEFAULT '[]',
              tos_bucket TEXT NOT NULL DEFAULT '',
              tos_prefix TEXT NOT NULL DEFAULT 'hyperagent/podcasts/',
              is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )"""
        )

    def _ensure_podcast_generation_profile_tos_columns(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(podcast_generation_profiles)")}
        additions = {
            "tos_bucket": "TEXT NOT NULL DEFAULT ''",
            "tos_prefix": "TEXT NOT NULL DEFAULT 'hyperagent/podcasts/'",
        }
        for name, definition in additions.items():
            if name not in columns:
                self.conn.execute(f"ALTER TABLE podcast_generation_profiles ADD COLUMN {name} {definition}")

    def _migrate_podcast_generation_profiles_for_multiple_providers(self) -> None:
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='podcast_generation_profiles'"
        ).fetchone()
        table_sql = str(row["sql"] or "") if row else ""
        if "provider = 'qianwen_cloud'" not in table_sql:
            return
        with self.transaction() as conn:
            conn.execute("ALTER TABLE podcast_generation_profiles RENAME TO podcast_generation_profiles_legacy")
            self._ensure_podcast_generation_profiles_table()
            conn.execute(
                """INSERT INTO podcast_generation_profiles
                   (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                    is_active, created_at, updated_at)
                   SELECT id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                          is_active, created_at, updated_at
                   FROM podcast_generation_profiles_legacy"""
            )
            conn.execute("DROP TABLE podcast_generation_profiles_legacy")

    def _migrate_podcast_generation_profiles_for_qwen_tts(self) -> None:
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='podcast_generation_profiles'"
        ).fetchone()
        table_sql = str(row["sql"] or "") if row else ""
        if "qwen3_tts" in table_sql:
            return
        transaction = nullcontext(self.conn) if self.conn.in_transaction else self.transaction()
        with transaction as conn:
            conn.execute("ALTER TABLE podcast_generation_profiles RENAME TO podcast_generation_profiles_legacy")
            self._ensure_podcast_generation_profiles_table()
            conn.execute(
                """INSERT INTO podcast_generation_profiles
                   (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                    tos_bucket, tos_prefix, is_active, created_at, updated_at)
                   SELECT id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                          tos_bucket, tos_prefix, is_active, created_at, updated_at
                   FROM podcast_generation_profiles_legacy"""
            )
            conn.execute("DROP TABLE podcast_generation_profiles_legacy")

    def _migrate_qwen_tts_default_endpoint(self) -> None:
        from .podcast_generation import QWEN_TTS_DEFAULT_BASE_URL

        self.conn.execute(
            """UPDATE podcast_generation_profiles
               SET base_url = ?, updated_at = ?
               WHERE id = 'audio-qwen3-tts'
                 AND provider = 'qwen3_tts'
                 AND base_url = 'http://127.0.0.1:8000'""",
            (QWEN_TTS_DEFAULT_BASE_URL, now()),
        )

    def _migrate_qianwen_native_api_endpoints(self) -> None:
        from .qianwen_cloud import normalize_qianwen_cloud_api_base_url

        tables = (
            ("audio_transcription_profiles", "base_url", "protocol = 'qianwen_filetrans'"),
            ("image_generation_profiles", "base_url", "provider = 'qianwen_cloud'"),
            ("video_generation_profiles", "base_url", "provider = 'qianwen_cloud'"),
        )
        timestamp = now()
        for table, column, provider_filter in tables:
            rows = self.conn.execute(f"SELECT id, {column} FROM {table} WHERE {provider_filter}").fetchall()
            for row in rows:
                previous = str(row[column] or "")
                normalized = normalize_qianwen_cloud_api_base_url(previous)
                if normalized != previous:
                    self.conn.execute(
                        f"UPDATE {table} SET {column} = ?, updated_at = ? WHERE id = ?",
                        (normalized, timestamp, row["id"]),
                    )

    def _migrate_remove_siliconflow_audio_profile(self) -> None:
        self.conn.execute(
            "DELETE FROM audio_transcription_profiles WHERE id = ?",
            ("audio-siliconflow",),
        )

    def _ensure_default_profile_selection(self, table: str, preferred_ids: tuple[str, ...]) -> str | None:
        rows = self.conn.execute(
            f"SELECT id, is_active FROM {table} ORDER BY created_at, id"
        ).fetchall()
        if not rows:
            return None

        active_ids = {row["id"] for row in rows if row["is_active"]}
        if len(active_ids) == 1:
            return next(iter(active_ids))

        candidates = active_ids or {row["id"] for row in rows}
        selected_id = next((profile_id for profile_id in preferred_ids if profile_id in candidates), None)
        if selected_id is None:
            selected_id = next(row["id"] for row in rows if row["id"] in candidates)
        update = (
            f"UPDATE {table} SET is_active = CASE WHEN id = ? THEN 1 ELSE 0 END, updated_at = ?",
            (selected_id, now()),
        )
        if self.conn.in_transaction:
            self.conn.execute(*update)
        else:
            with self.transaction() as conn:
                conn.execute(*update)
        return selected_id

    def _migrate_default_profile_selections(self) -> None:
        profile_groups = (
            ("audio_transcription_profiles", ("audio-qianwen",)),
            ("video_understanding_profiles", ("video-qianwen-omni",)),
            ("ocr_profiles", ("ocr-qwen-35",)),
            ("image_generation_profiles", ("image-google", "image-qianwen-cloud", "image-bytedance", "image-mlx")),
            ("video_generation_profiles", ("video-google", "video-qianwen-cloud", "video-bytedance")),
            ("podcast_generation_profiles", ("podcast-volcengine",)),
        )
        for table, preferred_ids in profile_groups:
            self._ensure_default_profile_selection(table, preferred_ids)

        self.conn.commit()
        timestamp = now()
        with self.transaction() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO realtime_speech_profiles
                   (id, provider, app_key, access_key_id, secret_env, region, audio_profile_id, model,
                    vad_silence_duration_ms, audio_chunk_size_samples, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                ("realtime-speech", "qianwen_cloud", "", "", "HYPERAGENT_REALTIME_ASR_API_KEY",
                 "cn-beijing", "", "qwen3-asr-flash-realtime", 800, 4096, timestamp, timestamp),
            )
            conn.execute(
                "UPDATE realtime_speech_profiles SET is_active = 1, updated_at = ? WHERE id = 'realtime-speech'",
                (timestamp,),
            )

    def _migrate_podcast_tos_prefix_brand(self) -> None:
        timestamp = now()
        self.conn.execute(
            """UPDATE podcast_generation_profiles
               SET tos_prefix = 'hyperagent/podcasts/', updated_at = ?
               WHERE id = 'podcast-volcengine'
                 AND provider = 'bytedance'
                 AND tos_prefix = 'hydroagent/podcasts/'""",
            (timestamp,),
        )

    def _migrate_volcengine_podcast_api_v3_base_url(self) -> None:
        from .podcast_generation import VOLCENGINE_PODCAST_DEFAULT_BASE_URL

        self.conn.execute(
            """UPDATE podcast_generation_profiles
               SET base_url = ?, updated_at = ?
               WHERE id = 'podcast-volcengine'
                 AND provider = 'bytedance'
                 AND base_url = 'https://ark.cn-beijing.volces.com'""",
            (VOLCENGINE_PODCAST_DEFAULT_BASE_URL, now()),
        )

    def _migrate_podcast_default_to_volcengine(self) -> None:
        from .podcast_generation import (
            PODCAST_GENERATION_API_KEY_ENV,
            PODCAST_GENERATION_DEFAULT_BASE_URL,
            PODCAST_GENERATION_DEFAULT_MODEL,
            PODCAST_GENERATION_PROFILE_ID,
        )

        timestamp = now()
        legacy_default = self.conn.execute(
            "SELECT 1 FROM podcast_generation_profiles WHERE provider = 'qianwen_cloud' AND is_active = 1 LIMIT 1"
        ).fetchone() is not None
        if legacy_default:
            self.conn.execute(
                """INSERT OR IGNORE INTO podcast_generation_profiles
                   (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                    is_active, created_at, updated_at)
                   VALUES (?, 'bytedance', 'Seed-Audio 播客生成', ?, ?, ?, 'direct', '', ?, 1, ?, ?)""",
                (PODCAST_GENERATION_PROFILE_ID, PODCAST_GENERATION_DEFAULT_BASE_URL,
                 PODCAST_GENERATION_DEFAULT_MODEL, PODCAST_GENERATION_API_KEY_ENV,
                 json.dumps([PODCAST_GENERATION_DEFAULT_MODEL]), timestamp, timestamp),
            )
            self.conn.execute(
                "UPDATE podcast_generation_profiles SET is_active = 1, updated_at = ? WHERE id = ? AND provider = 'bytedance'",
                (timestamp, PODCAST_GENERATION_PROFILE_ID),
            )
        self.conn.execute(
            """UPDATE podcast_generation_profiles
               SET is_active = 0, updated_at = ?
               WHERE provider = 'qianwen_cloud' AND is_active = 1""",
            (timestamp,),
        )

    def _migrate_podcast_generation_single_provider(self) -> None:
        from .podcast_generation import (
            PODCAST_GENERATION_API_KEY_ENV,
            PODCAST_GENERATION_DEFAULT_BASE_URL,
            PODCAST_GENERATION_DEFAULT_MODEL,
            PODCAST_GENERATION_PROFILE_ID,
        )

        legacy_was_default = self.conn.execute(
            "SELECT 1 FROM podcast_generation_profiles WHERE provider = 'qianwen_cloud' AND is_active = 1 LIMIT 1"
        ).fetchone() is not None
        timestamp = now()
        self.conn.execute(
            """INSERT OR IGNORE INTO podcast_generation_profiles
               (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url,
                model_ids_json, is_active, created_at, updated_at)
               VALUES (?, 'bytedance', 'Seed-Audio 播客生成', ?, ?, ?, 'direct', '', ?, 0, ?, ?)""",
            (PODCAST_GENERATION_PROFILE_ID, PODCAST_GENERATION_DEFAULT_BASE_URL,
             PODCAST_GENERATION_DEFAULT_MODEL, PODCAST_GENERATION_API_KEY_ENV,
             json.dumps([PODCAST_GENERATION_DEFAULT_MODEL]), timestamp, timestamp),
        )
        if legacy_was_default:
            self.conn.execute(
                "UPDATE podcast_generation_profiles SET is_active = 0, updated_at = ? WHERE provider = 'bytedance'",
                (timestamp,),
            )
            self.conn.execute(
                "UPDATE podcast_generation_profiles SET is_active = 1, updated_at = ? WHERE id = ?",
                (timestamp, PODCAST_GENERATION_PROFILE_ID),
            )
        self.conn.execute(
            "UPDATE podcast_generation_profiles SET is_active = 0, updated_at = ? WHERE provider = 'qianwen_cloud'",
            (timestamp,),
        )

    def _migrate_image_generation_profile_defaults(self) -> None:
        from .image_generation import (
            BYTEDANCE_IMAGE_DEFAULT_MODELS,
            GOOGLE_IMAGE_DEFAULT_MODEL,
            GOOGLE_IMAGE_DEFAULT_MODELS,
            GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL,
            MLX_IMAGE_DEFAULT_MODELS,
            QIANWEN_IMAGE_DEFAULT_MODELS,
        )

        defaults_by_provider = {
            "google": GOOGLE_IMAGE_DEFAULT_MODELS,
            "qianwen_cloud": QIANWEN_IMAGE_DEFAULT_MODELS,
            "bytedance": BYTEDANCE_IMAGE_DEFAULT_MODELS,
            "mlx": MLX_IMAGE_DEFAULT_MODELS,
        }
        rows = self.conn.execute(
            "SELECT id, provider, model, model_ids_json, transport_mode FROM image_generation_profiles"
        ).fetchall()
        if not rows:
            return
        timestamp = now()
        with self.transaction() as conn:
            for row in rows:
                try:
                    model_ids = json.loads(row["model_ids_json"] or "[]")
                except (TypeError, json.JSONDecodeError):
                    model_ids = []
                if not isinstance(model_ids, list) or not model_ids:
                    model_ids = list(defaults_by_provider.get(row["provider"], ()))
                selected_model = GOOGLE_IMAGE_DEFAULT_MODEL if (
                    row["id"] == "image-google" and row["model"] == GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL
                ) else str(row["model"])
                if selected_model and selected_model not in model_ids:
                    model_ids.insert(0, selected_model)
                transport_mode = row["transport_mode"]
                if row["id"] in {"image-qianwen-cloud", "image-bytedance", "image-mlx"} and transport_mode == "system":
                    transport_mode = "direct"
                conn.execute(
                    """UPDATE image_generation_profiles
                       SET model = ?, model_ids_json = ?, transport_mode = ?, updated_at = ?
                       WHERE id = ?""",
                    (selected_model, json.dumps(model_ids, ensure_ascii=False), transport_mode, timestamp, row["id"]),
                )

    def _migrate_bytedance_seedream_model_defaults(self) -> None:
        from .image_generation import BYTEDANCE_IMAGE_DEFAULT_MODELS

        legacy_models = (
            "doubao-seedream-5-5-261028",
            "doubao-seedream-5-0-pro-260628",
            "doubao-seedream-5-0-flash-260915",
        )
        current_model_ids = {
            legacy_models[0]: BYTEDANCE_IMAGE_DEFAULT_MODELS[0],
            legacy_models[1]: BYTEDANCE_IMAGE_DEFAULT_MODELS[1],
            legacy_models[2]: BYTEDANCE_IMAGE_DEFAULT_MODELS[3],
        }
        rows = self.conn.execute(
            "SELECT id, model, model_ids_json FROM image_generation_profiles WHERE provider = 'bytedance'"
        ).fetchall()
        timestamp = now()
        for row in rows:
            try:
                model_ids = json.loads(row["model_ids_json"] or "[]")
            except (TypeError, json.JSONDecodeError):
                continue
            if model_ids != list(legacy_models):
                continue
            selected_model = current_model_ids.get(row["model"], row["model"])
            self.conn.execute(
                """UPDATE image_generation_profiles
                   SET model = ?, model_ids_json = ?, updated_at = ?
                   WHERE id = ?""",
                (selected_model, json.dumps(BYTEDANCE_IMAGE_DEFAULT_MODELS, ensure_ascii=False), timestamp, row["id"]),
            )

    def _migrate_bytedance_seedream_versioned_model_ids(self) -> None:
        from .image_generation import BYTEDANCE_IMAGE_DEFAULT_MODEL, BYTEDANCE_IMAGE_DEFAULT_MODELS

        legacy_names = {
            "Doubao-Seedream-5.5": BYTEDANCE_IMAGE_DEFAULT_MODELS[0],
            "Doubao-Seedream-5.0-pro": BYTEDANCE_IMAGE_DEFAULT_MODELS[1],
            "Doubao-Seedream-5.0-flash": BYTEDANCE_IMAGE_DEFAULT_MODELS[3],
        }
        previous_model_ids = {
            *legacy_names,
            "doubao-seedream-5-0-pro-260628",
            "doubao-seedream-5-0-flash-260915",
        }
        rows = self.conn.execute(
            "SELECT id, model, model_ids_json FROM image_generation_profiles WHERE provider = 'bytedance'"
        ).fetchall()
        timestamp = now()
        for row in rows:
            try:
                stored_model_ids = json.loads(row["model_ids_json"] or "[]")
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(stored_model_ids, list) or not previous_model_ids.intersection(stored_model_ids):
                continue
            custom_model_ids = [
                model_id for model_id in stored_model_ids
                if isinstance(model_id, str) and model_id not in previous_model_ids
            ]
            model_ids = list(dict.fromkeys([*BYTEDANCE_IMAGE_DEFAULT_MODELS, *custom_model_ids]))
            selected_model = str(row["model"] or "")
            selected_model = legacy_names.get(selected_model, selected_model)
            if selected_model in previous_model_ids and selected_model not in model_ids:
                selected_model = BYTEDANCE_IMAGE_DEFAULT_MODEL
            if selected_model and selected_model not in model_ids:
                model_ids.append(selected_model)
            self.conn.execute(
                """UPDATE image_generation_profiles
                   SET model = ?, model_ids_json = ?, updated_at = ?
                   WHERE id = ?""",
                (selected_model, json.dumps(model_ids, ensure_ascii=False), timestamp, row["id"]),
            )

    def _migrate_google_and_qianwen_image_model_defaults(self) -> None:
        from .image_generation import (
            GOOGLE_IMAGE_DEFAULT_MODEL,
            GOOGLE_IMAGE_DEFAULT_MODELS,
            QIANWEN_IMAGE_DEFAULT_MODEL,
            QIANWEN_IMAGE_DEFAULT_MODELS,
        )

        legacy_models_by_provider = {
            "google": {
                "gemini-3-pro-image",
                "gemini-3.1-flash-image",
                "gemini-3.1-flash-lite-image",
                "gemini-nano-banana-2.1",
            },
            "qianwen_cloud": {
                "qwen-image-3.0-pro",
                "qwen-image-3.0",
                "qwen-image-2.1-pro",
                "qwen-image-2.1-turbo",
                "qwen-image-2.0-pro",
                "qwen-image-2.0",
                "qwen-image-2.0-fast",
            },
        }
        defaults_by_provider = {
            "google": GOOGLE_IMAGE_DEFAULT_MODELS,
            "qianwen_cloud": QIANWEN_IMAGE_DEFAULT_MODELS,
        }
        default_model_by_provider = {
            "google": GOOGLE_IMAGE_DEFAULT_MODEL,
            "qianwen_cloud": QIANWEN_IMAGE_DEFAULT_MODEL,
        }
        rows = self.conn.execute(
            "SELECT id, provider, model, model_ids_json FROM image_generation_profiles "
            "WHERE provider IN ('google', 'qianwen_cloud')"
        ).fetchall()
        timestamp = now()
        for row in rows:
            try:
                stored_model_ids = json.loads(row["model_ids_json"] or "[]")
            except (TypeError, json.JSONDecodeError):
                stored_model_ids = []
            if not isinstance(stored_model_ids, list):
                stored_model_ids = []
            provider = row["provider"]
            legacy_models = legacy_models_by_provider[provider]
            if not legacy_models.intersection(stored_model_ids):
                continue
            custom_model_ids = [
                model_id for model_id in stored_model_ids
                if isinstance(model_id, str) and model_id not in legacy_models
            ]
            model_ids = list(dict.fromkeys([*defaults_by_provider[provider], *custom_model_ids]))
            selected_model = str(row["model"] or "")
            if selected_model in legacy_models and selected_model not in model_ids:
                selected_model = default_model_by_provider[provider]
            if selected_model and selected_model not in model_ids:
                model_ids.append(selected_model)
            self.conn.execute(
                """UPDATE image_generation_profiles
                   SET model = ?, model_ids_json = ?, updated_at = ?
                   WHERE id = ?""",
                (selected_model, json.dumps(model_ids, ensure_ascii=False), timestamp, row["id"]),
            )

    def _migrate_qianwen_image_endpoint(self) -> None:
        from .image_generation import (
            QIANWEN_IMAGE_DEFAULT_BASE_URL,
            QIANWEN_IMAGE_DEFAULT_MODEL,
            QIANWEN_IMAGE_DEFAULT_MODELS,
            QIANWEN_IMAGE_LEGACY_BASE_URL,
            QIANWEN_IMAGE_LEGACY_DEFAULT_MODEL,
        )

        row = self.conn.execute(
            "SELECT base_url, model, model_ids_json, transport_mode FROM image_generation_profiles WHERE id = 'image-qianwen-cloud'"
        ).fetchone()
        if not row:
            return
        try:
            stored_ids = json.loads(row["model_ids_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            stored_ids = []
        if not isinstance(stored_ids, list):
            stored_ids = []
        model_ids = list(dict.fromkeys(
            [*QIANWEN_IMAGE_DEFAULT_MODELS]
            + [
                model_id for model_id in stored_ids
                if isinstance(model_id, str) and model_id.strip() != "qwen-image-2.0-fast"
            ]
        ))
        selected_model = str(row["model"] or "")
        if selected_model == QIANWEN_IMAGE_LEGACY_DEFAULT_MODEL:
            selected_model = QIANWEN_IMAGE_DEFAULT_MODEL
        if selected_model and selected_model not in model_ids:
            model_ids.insert(0, selected_model)
        base_url = row["base_url"]
        if base_url.rstrip("/") == QIANWEN_IMAGE_LEGACY_BASE_URL:
            base_url = QIANWEN_IMAGE_DEFAULT_BASE_URL
        transport_mode = "direct" if row["transport_mode"] == "system" else row["transport_mode"]
        with self.transaction() as conn:
            conn.execute(
                """UPDATE image_generation_profiles
                   SET base_url = ?, model = ?, model_ids_json = ?, transport_mode = ?, updated_at = ?
                   WHERE id = 'image-qianwen-cloud'""",
                (base_url, selected_model, json.dumps(model_ids, ensure_ascii=False), transport_mode, now()),
            )

    def _migrate_conversation_permission_policies(self) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(conversations)")}
        if "permission_policy_json" not in columns:
            self.conn.execute("ALTER TABLE conversations ADD COLUMN permission_policy_json TEXT NOT NULL DEFAULT '{}' ")
        self.conn.execute(
            """UPDATE conversations SET permission_policy_json = COALESCE(
                   (SELECT permission_policy_json FROM projects WHERE projects.id = conversations.project_id), '{}'
               ) WHERE permission_policy_json = '{}' OR permission_policy_json IS NULL"""
        )

    def _assert_baseline_schema(self) -> None:
        """Fail fast when a pre-baseline development database is still in use."""

        required_columns = {
            "projects": {
                "id", "canonical_path", "display_name", "trust_state", "permission_policy_json",
                "created_at", "last_opened_at", "archived_at", "removed_at", "list_order",
            },
            "model_profiles": {
                "id", "name", "provider", "base_url", "model", "api_key_env", "temperature",
                "request_protocol", "transport_mode", "proxy_url", "is_default", "created_at", "updated_at",
            },
            "model_catalog": {
                "profile_id", "model_id", "context_window", "max_output_tokens", "provider_output_limit",
                "manual_output_limit", "vision_input", "capability_source", "vision_source",
                "reasoning_level_exclusions_json", "reasoning_levels_by_protocol_json",
                "reasoning_level_exclusions_by_protocol_json", "discovered_at", "updated_at",
            },
            "context_settings": {"singleton", "auto_compact_threshold", "office_document_max_size_mib", "updated_at"},
            "application_settings": {
                "singleton", "default_web_url", "default_project_permission_preset",
                "web_search_max_calls_per_run", "web_search_provider",
                "enable_general_purpose_subagent", "persist_im_bindings",
                "enable_run_completion_voice_reminder", "run_completion_voice_reminder_text_zh",
                "run_completion_voice_reminder_text_en", "updated_at",
            },
            "reasoning_templates": {
                "id", "name", "provider", "request_protocol", "levels_json", "shared_parameters_json",
                "is_builtin", "builtin_modified", "builtin_order", "created_at", "updated_at",
            },
            "model_configuration_templates": {
                "id", "definition_json", "is_builtin", "builtin_modified", "builtin_order", "created_at", "updated_at",
            },
            "conversations": {
                "id", "project_id", "title", "lifecycle_state", "model_profile_id", "model_id",
                "created_at", "updated_at", "archived_at", "list_order", "permission_policy_json",
            },
            "runtime_bindings": {"conversation_id", "runtime_kind", "thread_id", "runtime_version", "config_fingerprint", "updated_at"},
            "messages": {"id", "conversation_id", "run_id", "role", "content", "state", "created_at", "completed_at"},
            "message_attachments": {
                "id", "conversation_id", "message_id", "original_name", "media_type", "byte_size",
                "width", "height", "sha256", "storage_key", "created_at",
            },
            "attachment_extractions": {
                "id", "attachment_id", "conversation_id", "extract_kind", "status", "input_sha256",
                "extractor_id", "extractor_version", "result_storage_key", "summary", "item_count",
                "byte_size", "error_code", "error_message", "attempt_count", "queued_at", "started_at",
                "finished_at", "created_at", "updated_at",
            },
            "audio_transcription_profiles": {
                "id", "name", "base_url", "model", "api_key_env", "language", "protocol", "is_active", "created_at", "updated_at",
            },
            "video_understanding_profiles": {
                "id", "name", "base_url", "model", "api_key_env", "is_active", "created_at", "updated_at",
            },
            "ocr_profiles": {
                "id", "name", "base_url", "model", "api_key_env", "is_active", "created_at", "updated_at",
            },
            "runs": {
                "id", "conversation_id", "trigger_message_id", "sequence", "status", "model_snapshot_json",
                "capability_snapshot_json", "permission_policy_json", "error_code", "error_message", "started_at", "finished_at",
            },
            "run_capability_snapshots": {"run_id", "revision", "snapshot_json", "snapshot_hash", "created_at"},
            "events": {"id", "run_id", "sequence", "kind", "payload_json", "occurred_at"},
            "run_interjection_windows": {"run_id", "accepting", "updated_at"},
            "run_interjections": {
                "message_id", "source_run_id", "target_run_id", "sequence", "status", "created_at", "applied_at",
            },
            "compactions": {
                "conversation_id", "event_key", "source", "run_id", "summary", "summary_message_id",
                "notice_message_id", "created_at", "summary_status", "summary_issue", "model_id",
                "context_window", "auto_compact_threshold",
            },
            "approvals": {"id", "run_id", "status", "action_kind", "action_payload_json", "decision", "requested_at", "decided_at"},
            "artifacts": {"id", "run_id", "kind", "display_name", "locator", "metadata_json", "created_at"},
            "schedules": {
                "id", "project_id", "conversation_id", "name", "prompt", "cron", "timezone",
                "enabled", "catch_up", "capability_refs_json", "next_run_at", "last_run_at",
                "last_run_id", "last_status", "last_error", "consecutive_failures",
                "created_at", "updated_at",
            },
            "im_channel_configurations": {
                "id", "provider", "channel_id", "enabled", "configuration_json", "created_at", "updated_at",
            },
            "im_inbound_deduplication": {
                "endpoint_key", "platform_message_id", "conversation_id", "received_at", "processed_at", "message_id", "run_id",
            },
            "im_message_sources": {
                "id", "endpoint_key", "platform_message_id", "provider", "channel_id", "subject_type",
                "subject_id", "conversation_id", "message_id", "source_json", "received_at",
            },
            "im_approval_audit": {
                "id", "approval_id", "endpoint_key", "actor_id", "decision", "decided_at",
            },
            "im_approval_cards": {
                "id", "approval_id", "provider", "channel_id", "endpoint_key", "subject_type",
                "subject_id", "message_id", "card_correlation_id", "status", "decision", "attempts",
                "last_error", "created_at", "updated_at",
            },
            "im_delivery_receipts": {
                "id", "delivery_key", "run_id", "conversation_id", "endpoint_key", "generation",
                "kind", "status", "error", "endpoint_json", "payload_json", "attempts",
                "created_at", "updated_at", "sent_at", "next_attempt_at",
            },
            "im_persisted_bindings": {
                "endpoint_key", "provider", "channel_id", "channel_name", "subject_type",
                "subject_id", "display_name", "conversation_id", "bound_at", "updated_at",
            },
        }
        missing: list[str] = []
        for table, columns in required_columns.items():
            actual = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            if not actual:
                missing.append(table)
                continue
            missing_columns = columns - actual
            if missing_columns:
                missing.append(f"{table}.{','.join(sorted(missing_columns))}")
        model_catalog_info = list(self.conn.execute("PRAGMA table_info(model_catalog)"))
        model_catalog_pk = [
            row["name"]
            for row in sorted((row for row in model_catalog_info if row["pk"]), key=lambda row: row["pk"])
        ]
        if model_catalog_pk != ["profile_id", "model_id"]:
            missing.append("model_catalog.PRIMARY KEY(profile_id,model_id)")
        model_catalog_fks = list(self.conn.execute("PRAGMA foreign_key_list(model_catalog)"))
        has_profile_cascade = any(
            row["table"] == "model_profiles"
            and row["from"] == "profile_id"
            and row["on_delete"].upper() == "CASCADE"
            for row in model_catalog_fks
        )
        if not has_profile_cascade:
            missing.append("model_catalog.profile_id REFERENCES model_profiles(id) ON DELETE CASCADE")
        if missing:
            raise RuntimeError(
                "Foundation database predates the v1 baseline; rebuild the HyperAgent data root. "
                f"Missing schema entries: {'; '.join(missing)}"
            )

    def close(self) -> None:
        with self._connection_lock:
            connections = list(self._connections_by_thread.values())
            self._connections_by_thread.clear()
            self._closed_connection_ids.update(id(conn) for conn in connections)
        self._connections.conn = None
        for conn in connections:
            try:
                conn.close()
            except sqlite3.Error:
                logger.exception("Unable to close Foundation SQLite connection")

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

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

    def register_browser_screenshot(self, conversation_id: str, capture_id: str, path: Path, digest: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                'INSERT INTO browser_screenshots (conversation_id, capture_id, run_folder, filename, sha256, created_at) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (conversation_id, capture_id, path.parent.name, path.name, digest, now()),
            )

    def browser_screenshot(self, conversation_id: str, capture_id: str):
        return self.conn.execute(
            'SELECT run_folder, filename, sha256 FROM browser_screenshots WHERE conversation_id=? AND capture_id=?',
            (conversation_id, capture_id),
        ).fetchone()

    def browser_screenshot_history(self, conversation_id: str, offset: int) -> list[dict]:
        rows = self.conn.execute(
            'SELECT capture_id, run_folder, filename, created_at FROM browser_screenshots '
            'WHERE conversation_id=? ORDER BY created_at DESC, rowid DESC LIMIT 20 OFFSET ?',
            (conversation_id, offset),
        )
        return [dict(row) for row in rows]

    def open_project(self, path: str) -> Project:
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError("Project path must be an existing directory")
        timestamp = now()
        default_permission_policy = permission_policy_for_preset(DEFAULT_PROJECT_PERMISSION_PRESET)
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
        if os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            policy = PermissionPolicy.model_validate_json(raw) if raw else permission_policy_for_preset(DEFAULT_PROJECT_PERMISSION_PRESET)
            preset = ProjectPermissionPreset.FULL_ACCESS if policy.filesystem_read.value == "allow" and policy.filesystem_write.value == "allow" else ProjectPermissionPreset.CONTROLLED
            return web_permission_policy_for_preset(preset)
        if not raw:
            return permission_policy_for_preset(DEFAULT_PROJECT_PERMISSION_PRESET)
        policy = normalize_permission_policy(PermissionPolicy.model_validate_json(raw))
        return policy

    def save_project_permission_policy(self, project_id: str, policy: PermissionPolicy) -> PermissionPolicy:
        if os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            preset = ProjectPermissionPreset.FULL_ACCESS if policy.filesystem_read.value == "allow" and policy.filesystem_write.value == "allow" else ProjectPermissionPreset.CONTROLLED
            normalized = web_permission_policy_for_preset(preset)
        else:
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
        if os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            return self.save_project_permission_policy(project_id, web_permission_policy_for_preset(preset))
        return self.save_project_permission_policy(project_id, permission_policy_for_preset(preset))

    def conversation_permission_policy(self, conversation_id: str) -> PermissionPolicy:
        row = self.conn.execute("SELECT permission_policy_json FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not row:
            raise KeyError("Conversation not found")
        raw = row["permission_policy_json"]
        if not raw or raw == "{}":
            project_id = self.conversation_summary(conversation_id).project_id
            return self.project_permission_policy(project_id)
        policy = PermissionPolicy.model_validate_json(raw)
        if os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            preset = ProjectPermissionPreset.FULL_ACCESS if policy.filesystem_read.value == "allow" and policy.filesystem_write.value == "allow" else ProjectPermissionPreset.CONTROLLED
            return web_permission_policy_for_preset(preset)
        return normalize_permission_policy(policy)

    def save_conversation_permission_preset(self, conversation_id: str, preset: ProjectPermissionPreset | str) -> PermissionPolicy:
        if os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            policy = web_permission_policy_for_preset(preset)
        else:
            policy = permission_policy_for_preset(preset)
        with self.transaction() as conn:
            updated = conn.execute(
                "UPDATE conversations SET permission_policy_json = ?, updated_at = ? WHERE id = ?",
                (policy.model_dump_json(), now(), conversation_id),
            ).rowcount
            if not updated:
                raise KeyError("Conversation not found")
        return policy

    def full_access_permission_policy(self) -> PermissionPolicy:
        if os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            return web_permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
        return permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)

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

    def projects_for_ids(self, project_ids: set[str] | frozenset[str], state: str = "active") -> list[Project]:
        """Return an explicitly scoped project set without scanning other owners' rows."""
        predicates = {
            "active": "archived_at IS NULL AND removed_at IS NULL",
            "archived": "archived_at IS NOT NULL AND removed_at IS NULL",
            "removed": "removed_at IS NOT NULL",
        }
        if state not in predicates:
            raise ValueError("Project state must be active, archived, or removed")
        if not project_ids:
            return []
        ids = sorted(project_ids)
        placeholders = ", ".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM projects WHERE {predicates[state]} AND id IN ({placeholders}) ORDER BY list_order, id",
            ids,
        )
        return [self._project(row) for row in rows]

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
            self._pause_schedules(conn, project_id=project_id)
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
            self._pause_schedules(conn, project_id=project_id)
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
            project_conversations = "SELECT id FROM conversations WHERE project_id = ?"
            conn.execute(f"DELETE FROM im_inbound_deduplication WHERE conversation_id IN ({project_conversations})", (project_id,))
            conn.execute(f"DELETE FROM im_delivery_receipts WHERE conversation_id IN ({project_conversations})", (project_id,))
            conn.execute(f"DELETE FROM im_message_sources WHERE conversation_id IN ({project_conversations})", (project_id,))
            conn.execute("DELETE FROM compactions WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM message_attachments WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute(f"DELETE FROM events WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(f"DELETE FROM approvals WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(f"DELETE FROM artifacts WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(f"DELETE FROM run_capability_snapshots WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute(
                f"""DELETE FROM run_interjections
                    WHERE source_run_id IN ({project_runs}) OR target_run_id IN ({project_runs})""",
                (project_id, project_id),
            )
            conn.execute(f"DELETE FROM run_interjection_windows WHERE run_id IN ({project_runs})", (project_id,))
            conn.execute("DELETE FROM runtime_bindings WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM runs WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE project_id = ?)", (project_id,))
            conn.execute("DELETE FROM schedules WHERE project_id = ?", (project_id,))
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

    def create_conversation(
        self,
        project_id: str,
        model_profile_id: str | None = None,
        model_id: str | None = None,
        title: str = "New chat",
        permission_preset: ProjectPermissionPreset | str | None = None,
    ) -> ConversationSummary:
        project = self.project(project_id)
        if project.archived:
            raise RuntimeError("Archived projects cannot create conversations")
        if project.removed:
            raise RuntimeError("Removed projects cannot create conversations")
        if model_profile_id is not None:
            self._profile_or_raise(model_profile_id)
        if model_id is not None and model_profile_id is None:
            raise ValueError("A model ID requires a model profile")
        normalized_title = title.strip()
        if not normalized_title:
            raise ValueError("Conversation title must not be empty")
        if len(normalized_title) > 120:
            raise ValueError("Conversation title must be at most 120 characters")
        timestamp, conversation_id = now(), uid()
        if permission_preset is None:
            permission_policy = self.project_permission_policy(project_id)
        elif os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web":
            permission_policy = web_permission_policy_for_preset(permission_preset)
        else:
            permission_policy = permission_policy_for_preset(permission_preset)
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO conversations
                   (id, project_id, title, lifecycle_state, model_profile_id, model_id, created_at, updated_at, archived_at, list_order, permission_policy_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
                (conversation_id, project_id, normalized_title, ConversationState.ACTIVE, model_profile_id, model_id, timestamp, timestamp, self._next_conversation_order(conn, project_id), permission_policy.model_dump_json()),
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

    def conversation_is_live(self, conversation_id: str) -> bool:
        """Whether a chat can still receive work.

        Archived chats, chats of archived or removed projects, and chats that no
        longer exist all read as "not live": a scheduled task must not run in any of
        them, and the task list says why instead of leaving a task that never fires.
        """

        row = self.conn.execute(
            """SELECT 1 FROM conversations c JOIN projects p ON p.id = c.project_id
               WHERE c.id = ? AND c.lifecycle_state = ?
               AND p.archived_at IS NULL AND p.removed_at IS NULL""",
            (conversation_id, ConversationState.ACTIVE),
        ).fetchone()
        return row is not None

    def archive_conversation(self, conversation_id: str) -> ConversationSummary:
        timestamp = now()
        with self.transaction() as conn:
            self._require_no_active_run(conn, conversation_id)
            conn.execute(
                "UPDATE conversations SET lifecycle_state = ?, archived_at = ?, updated_at = ? WHERE id = ?",
                (ConversationState.ARCHIVED, timestamp, timestamp, conversation_id),
            )
            self._pause_schedules(conn, conversation_id=conversation_id)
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
            conn.execute("DELETE FROM im_inbound_deduplication WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM im_delivery_receipts WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM im_message_sources WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM compactions WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM message_attachments WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM events WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM approvals WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM artifacts WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute("DELETE FROM run_capability_snapshots WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)", (conversation_id,))
            conn.execute(
                """DELETE FROM run_interjections
                   WHERE source_run_id IN (SELECT id FROM runs WHERE conversation_id = ?)
                      OR target_run_id IN (SELECT id FROM runs WHERE conversation_id = ?)""",
                (conversation_id, conversation_id),
            )
            conn.execute(
                "DELETE FROM run_interjection_windows WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?)",
                (conversation_id,),
            )
            conn.execute("DELETE FROM runs WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM runtime_bindings WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM schedules WHERE conversation_id = ?", (conversation_id,))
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
        message_rows = list(
            self.conn.execute(
                """SELECT messages.*,
                          run_interjections.status AS queue_state,
                          run_interjections.target_run_id AS interjection_run_id,
                          im_message_sources.provider AS source_provider,
                          im_message_sources.subject_type AS source_subject_type,
                          im_message_sources.subject_id AS source_subject_id,
                          im_message_sources.source_json AS source_metadata_json
                   FROM messages
                   LEFT JOIN im_message_sources ON im_message_sources.message_id = messages.id
                   LEFT JOIN runs AS direct_run ON direct_run.id = messages.run_id
                   LEFT JOIN runs AS triggered_run ON triggered_run.trigger_message_id = messages.id
                   LEFT JOIN compactions AS compaction_notice
                     ON compaction_notice.conversation_id = messages.conversation_id
                    AND compaction_notice.notice_message_id = messages.id
                   LEFT JOIN run_interjections ON run_interjections.message_id = messages.id
                   WHERE messages.conversation_id = ? AND messages.state <> 'discarded'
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
                             messages.rowid,
                             CASE
                               WHEN compaction_notice.run_id IS NOT NULL THEN 0.5
                               WHEN messages.role = 'system' THEN -1
                               WHEN messages.role = 'assistant' THEN 1
                               ELSE 0
                             END,
                             messages.id""",
                (conversation_id,),
            )
        )
        attachments_by_message = self._message_attachments([row["id"] for row in message_rows])
        messages = [self._message(row, attachments_by_message.get(row["id"], [])) for row in message_rows]
        usage_rows = self.conn.execute(
            """SELECT events.run_id, events.sequence, events.payload_json
                 FROM events
                 JOIN runs ON runs.id = events.run_id
                WHERE runs.conversation_id = ? AND events.kind = 'model_usage'
                ORDER BY runs.sequence, events.sequence""",
            (conversation_id,),
        )
        usage_rows_by_run: dict[str, list[sqlite3.Row]] = {}
        for row in usage_rows:
            usage_rows_by_run.setdefault(row["run_id"], []).append(row)
        usage_summary_by_run = {
            run_id: summary
            for run_id, rows in usage_rows_by_run.items()
            if (summary := _summarize_run_usage(rows)) is not None
        }

        runs = [
            RunSummary.from_run(
                self._run(r),
                side_effect_event_count=self.side_effect_event_count_for_run(r["id"]),
                reasoning_event_count=self.reasoning_event_count_for_run(r["id"]),
                latest_usage=(
                    RunTokenUsage(
                        input_tokens=summary.latest_call.input_tokens,
                        output_tokens=summary.latest_call.output_tokens,
                        total_tokens=summary.latest_call.total_tokens,
                    )
                    if (summary := usage_summary_by_run.get(r["id"])) is not None and summary.latest_call is not None
                    else None
                ),
                usage_summary=usage_summary_by_run.get(r["id"]),
            )
            for r in self.conn.execute(
                """SELECT * FROM runs WHERE conversation_id = ?
                     AND NOT (status = 'interrupted' AND error_code = 'input_interjected')
                     AND NOT (status = 'cancelled' AND error_code = 'queued_input_deleted')
                     ORDER BY sequence DESC""",
                (conversation_id,),
            )
        ]
        approvals = [self._approval(r) for r in self.conn.execute("SELECT * FROM approvals WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?) ORDER BY requested_at DESC", (conversation_id,))]
        artifacts = [self._artifact(r) for r in self.conn.execute("SELECT * FROM artifacts WHERE run_id IN (SELECT id FROM runs WHERE conversation_id = ?) ORDER BY created_at DESC", (conversation_id,))]
        queued_input_drafts = self.queued_input_drafts(conversation_id)
        return ConversationDetail(
            conversation=conversation,
            messages=messages,
            runs=runs,
            approvals=approvals,
            artifacts=artifacts,
            queued_input_drafts=queued_input_drafts,
        )

    def queued_input_drafts(self, conversation_id: str) -> list[QueuedInputDraft]:
        self.conversation_summary(conversation_id)
        rows = self.conn.execute(
            "SELECT * FROM queued_input_drafts WHERE conversation_id = ? ORDER BY sequence",
            (conversation_id,),
        ).fetchall()
        drafts = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            attachments = [
                self.attachment(attachment_id).descriptor()
                for attachment_id in payload.get("attachment_ids", [])
            ]
            drafts.append(QueuedInputDraft(
                id=row["id"],
                conversation_id=row["conversation_id"],
                payload=payload,
                attachments=attachments,
                created_at=dt(row["created_at"]),
            ))
        return drafts

    def queued_input_draft(self, conversation_id: str, draft_id: str) -> QueuedInputDraft:
        draft = next((item for item in self.queued_input_drafts(conversation_id) if item.id == draft_id), None)
        if draft is None:
            raise KeyError("Queued draft not found")
        return draft

    def create_queued_input_draft(self, conversation_id: str, payload: dict[str, Any]) -> QueuedInputDraft:
        conversation = self.conversation_summary(conversation_id)
        if conversation.lifecycle_state != ConversationState.ACTIVE:
            raise RuntimeError("Archived conversations cannot queue a draft")
        attachment_ids = tuple(dict.fromkeys(payload.get("attachment_ids", [])))
        timestamp, draft_id = now(), uid()
        with self.transaction() as conn:
            if attachment_ids:
                placeholders = ", ".join("?" for _ in attachment_ids)
                available = conn.execute(
                    f"SELECT id FROM message_attachments WHERE conversation_id = ? AND message_id IS NULL AND id IN ({placeholders})",
                    (conversation_id, *attachment_ids),
                ).fetchall()
                if len(available) != len(attachment_ids):
                    raise ValueError("One or more attachments are no longer available for this chat")
            sequence = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM queued_input_drafts WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO queued_input_drafts (id, conversation_id, sequence, payload_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (draft_id, conversation_id, sequence, json.dumps(payload, ensure_ascii=False), timestamp, timestamp),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (timestamp, conversation_id))
        return self.queued_input_draft(conversation_id, draft_id)

    def update_queued_input_draft(self, conversation_id: str, draft_id: str, content: str) -> QueuedInputDraft:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM queued_input_drafts WHERE id = ? AND conversation_id = ?",
                (draft_id, conversation_id),
            ).fetchone()
            if row is None:
                raise KeyError("Queued draft not found")
            payload = json.loads(row["payload_json"])
            payload["content"] = content
            conn.execute(
                "UPDATE queued_input_drafts SET payload_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(payload, ensure_ascii=False), now(), draft_id),
            )
        return self.queued_input_draft(conversation_id, draft_id)

    def delete_queued_input_draft(self, conversation_id: str, draft_id: str) -> list[str]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM queued_input_drafts WHERE id = ? AND conversation_id = ?",
                (draft_id, conversation_id),
            ).fetchone()
            if row is None:
                raise KeyError("Queued draft not found")
            payload = json.loads(row["payload_json"])
            attachment_ids = list(payload.get("attachment_ids", []))
            conn.execute("DELETE FROM queued_input_drafts WHERE id = ?", (draft_id,))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
            remaining_payloads = [
                json.loads(item["payload_json"])
                for item in conn.execute(
                    "SELECT payload_json FROM queued_input_drafts WHERE conversation_id = ?",
                    (conversation_id,),
                )
            ]
            still_referenced = {
                attachment_id
                for item in remaining_payloads
                for attachment_id in item.get("attachment_ids", [])
            }
        return [attachment_id for attachment_id in attachment_ids if attachment_id not in still_referenced]

    def conversation_user_assistant_messages(self, conversation_id: str) -> list[Message]:
        """Return only user/assistant messages for context-usage estimation.

        Token counting is additive per message, so the ordering does not affect
        the estimate. This avoids loading runs, approvals, and artifacts.
        """
        return [
            self._message(row)
            for row in self.conn.execute(
                """SELECT * FROM messages
                   WHERE conversation_id = ? AND role IN ('user', 'assistant') AND state <> 'discarded'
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
        attachment_ids: tuple[str, ...] = (),
        im_source: dict[str, Any] | None = None,
        queued_draft_id: str | None = None,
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
        capability_snapshot_payload = capability_snapshot or {}
        capability_snapshot_json = json.dumps(capability_snapshot_payload)
        with self.transaction() as conn:
            if queued_draft_id is not None and conn.execute(
                "SELECT 1 FROM queued_input_drafts WHERE id = ? AND conversation_id = ?",
                (queued_draft_id, conversation_id),
            ).fetchone() is None:
                raise RuntimeError("Queued draft is no longer available")
            sequence = conn.execute("SELECT COALESCE(MAX(sequence), 0) + 1 FROM runs WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
            conn.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)", (message_id, conversation_id, run_id, MessageRole.USER, content, timestamp, timestamp))
            self._bind_draft_attachments(conn, conversation_id, message_id, attachment_ids)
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
                    capability_snapshot_json,
                    permission_policy.model_dump_json() if permission_policy else "{}",
                ),
            )
            self._upsert_run_capability_snapshot(conn, run_id, capability_snapshot_payload, timestamp)
            if im_source is not None:
                self._write_im_source(conn, im_source, conversation_id, message_id, run_id, timestamp)
            if queued_draft_id is not None:
                conn.execute(
                    "DELETE FROM queued_input_drafts WHERE id = ? AND conversation_id = ?",
                    (queued_draft_id, conversation_id),
                )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (timestamp, conversation_id))
        return self.message(message_id), self.run(run_id)

    def _upsert_run_capability_snapshot(self, conn: sqlite3.Connection, run_id: str, snapshot: dict[str, Any], timestamp: str | None = None) -> None:
        revision = snapshot.get("revision", 1)
        if not isinstance(revision, int) or revision < 1:
            revision = 1
        snapshot_json = json.dumps(snapshot, sort_keys=True)
        conn.execute(
            """INSERT INTO run_capability_snapshots
               (run_id, revision, snapshot_json, snapshot_hash, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(run_id, revision) DO UPDATE SET
                 snapshot_json = excluded.snapshot_json,
                 snapshot_hash = excluded.snapshot_hash""",
            (run_id, revision, snapshot_json, snapshot_hash(snapshot_json), timestamp or now()),
        )

    def update_run_capability_snapshot(self, run_id: str, snapshot: dict[str, Any]) -> Run:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE runs SET capability_snapshot_json = ? WHERE id = ? AND status IN ('queued', 'waiting_approval')",
                (json.dumps(snapshot), run_id),
            )
            if cursor.rowcount == 1:
                self._upsert_run_capability_snapshot(conn, run_id, snapshot)
        if cursor.rowcount != 1:
            raise RuntimeError("Run capabilities can only change before execution starts")
        return self.run(run_id)

    def queued_run_for_message(self, message_id: str) -> Run:
        row = self.conn.execute(
            """SELECT runs.* FROM runs JOIN messages
                 ON messages.id = runs.trigger_message_id OR messages.run_id = runs.id
                 WHERE messages.id = ? AND messages.role = 'user' AND messages.state <> 'discarded'
                   AND (runs.status = ? OR (runs.status = ? AND runs.error_code = 'runtime_restarted'
                        AND EXISTS (SELECT 1 FROM run_interjections i WHERE i.message_id = messages.id
                            AND i.source_run_id = runs.id AND i.status = 'failed')))
                 ORDER BY runs.sequence LIMIT 1""",
            (message_id, RunStatus.QUEUED, RunStatus.INTERRUPTED),
        ).fetchone()
        if row is None:
            raise RuntimeError("The selected message is no longer queued")
        return self._run(row)

    def update_queued_run_input(self, run_id: str, message_id: str, content: str) -> Message:
        """Edit one user input while its Run is still waiting in the queue."""

        with self.transaction() as conn:
            row = conn.execute(
                """SELECT messages.id FROM messages JOIN runs ON runs.id = ?
                     WHERE messages.id = ? AND messages.role = 'user'
                       AND messages.state <> 'discarded'
                       AND (runs.status = ? OR (runs.status = ? AND runs.error_code = 'runtime_restarted'
                            AND EXISTS (SELECT 1 FROM run_interjections i WHERE i.message_id = messages.id
                                AND i.source_run_id = runs.id AND i.status = 'failed')))
                       AND (messages.run_id = runs.id OR messages.id = runs.trigger_message_id)
                       AND NOT EXISTS (
                           SELECT 1 FROM run_interjections
                            WHERE run_interjections.message_id = messages.id
                              AND run_interjections.status IN ('pending', 'claimed', 'applied')
                       )""",
                (run_id, message_id, RunStatus.QUEUED, RunStatus.INTERRUPTED),
            ).fetchone()
            if row is None:
                raise RuntimeError("Only an unclaimed queued message can be edited")
            conn.execute("UPDATE messages SET content = ? WHERE id = ?", (content, message_id))
            conn.execute(
                """UPDATE conversations SET updated_at = ?
                     WHERE id = (SELECT conversation_id FROM messages WHERE id = ?)""",
                (now(), message_id),
            )
        return self.message(message_id)

    def discard_queued_run_input(self, run_id: str, message_id: str) -> tuple[list[str], list[str]]:
        """Remove one queued input from the transcript and return its stored files."""

        with self.transaction() as conn:
            run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            message = conn.execute(
                """SELECT messages.id FROM messages
                     WHERE messages.id = ? AND messages.role = 'user'
                       AND messages.state <> 'discarded'
                       AND (messages.run_id = ? OR messages.id = ?)
                       AND NOT EXISTS (
                           SELECT 1 FROM run_interjections
                            WHERE run_interjections.message_id = messages.id
                              AND run_interjections.status IN ('pending', 'claimed', 'applied')
                       )""",
                (message_id, run_id, run["trigger_message_id"] if run else ""),
            ).fetchone()
            if (
                run is None
                or run["status"] not in {RunStatus.QUEUED, RunStatus.INTERRUPTED}
                or (
                    run["status"] == RunStatus.INTERRUPTED
                    and (
                        run["error_code"] != "runtime_restarted"
                        or not conn.execute(
                            """SELECT 1 FROM run_interjections
                                 WHERE message_id = ? AND source_run_id = ? AND status = 'failed'""",
                            (message_id, run_id),
                        ).fetchone()
                    )
                )
                or message is None
            ):
                raise RuntimeError("Only an unclaimed queued message can be deleted")

            attachment_rows = conn.execute(
                "SELECT id, storage_key FROM message_attachments WHERE message_id = ?",
                (message_id,),
            ).fetchall()
            attachment_ids = [row["id"] for row in attachment_rows]
            storage_keys = [row["storage_key"] for row in attachment_rows]
            extraction_keys = [
                row["result_storage_key"]
                for row in conn.execute(
                    """SELECT result_storage_key FROM attachment_extractions
                         WHERE attachment_id IN (SELECT id FROM message_attachments WHERE message_id = ?)
                           AND result_storage_key IS NOT NULL""",
                    (message_id,),
                )
            ]
            conn.execute("UPDATE messages SET state = 'discarded' WHERE id = ?", (message_id,))
            if attachment_ids:
                placeholders = ", ".join("?" for _ in attachment_ids)
                conn.execute(f"DELETE FROM message_attachments WHERE id IN ({placeholders})", attachment_ids)

            remaining = conn.execute(
                """SELECT messages.id FROM messages
                     WHERE messages.role = 'user' AND messages.state <> 'discarded'
                       AND (messages.run_id = ? OR messages.id = ?)
                       AND NOT EXISTS (
                           SELECT 1 FROM run_interjections
                            WHERE run_interjections.message_id = messages.id
                              AND run_interjections.status IN ('pending', 'claimed', 'applied')
                       )
                     ORDER BY messages.created_at, messages.id LIMIT 1""",
                (run_id, run["trigger_message_id"]),
            ).fetchone()
            if remaining and run["status"] == RunStatus.QUEUED:
                conn.execute(
                    "UPDATE runs SET trigger_message_id = ? WHERE id = ?",
                    (remaining["id"], run_id),
                )
            elif not remaining and run["status"] == RunStatus.QUEUED:
                conn.execute(
                    """UPDATE runs SET status = ?, error_code = 'queued_input_deleted',
                              error_message = NULL, finished_at = ? WHERE id = ? AND status = ?""",
                    (RunStatus.CANCELLED, now(), run_id, RunStatus.QUEUED),
                )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), run["conversation_id"]))
        return storage_keys, extraction_keys

    def open_run_interjection_window(self, run_id: str) -> None:
        with self.transaction() as conn:
            run = conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
            if run is None or run["status"] not in {RunStatus.RESOLVING, RunStatus.RUNNING}:
                raise RuntimeError("The Run is not accepting interjections")
            conn.execute(
                """INSERT INTO run_interjection_windows (run_id, accepting, updated_at)
                   VALUES (?, 1, ?) ON CONFLICT(run_id) DO UPDATE SET
                     accepting = 1, updated_at = excluded.updated_at""",
                (run_id, now()),
            )

    def accepting_run_for_conversation(self, conversation_id: str) -> Run | None:
        row = self.conn.execute(
            """SELECT runs.id FROM runs
                 JOIN run_interjection_windows ON run_interjection_windows.run_id = runs.id
                 WHERE runs.conversation_id = ?
                   AND runs.status IN (?, ?, ?, ?)
                   AND run_interjection_windows.accepting = 1
                 ORDER BY runs.sequence DESC LIMIT 1""",
            (conversation_id, RunStatus.QUEUED, RunStatus.RESOLVING, RunStatus.RUNNING, RunStatus.WAITING_APPROVAL),
        ).fetchone()
        return self.run(row["id"]) if row else None

    def add_run_interjection(
        self, run_id: str, content: str, queued_draft_id: str | None = None,
        attachment_ids: tuple[str, ...] = (),
    ) -> Message:
        """Append a user message directly to an accepting Agent Run's inbox."""

        timestamp, message_id = now(), uid()
        with self.transaction() as conn:
            row = conn.execute(
                """SELECT runs.conversation_id FROM runs
                     JOIN run_interjection_windows ON run_interjection_windows.run_id = runs.id
                     JOIN conversations ON conversations.id = runs.conversation_id
                     JOIN projects ON projects.id = conversations.project_id
                     WHERE runs.id = ? AND runs.status IN (?, ?, ?, ?)
                       AND run_interjection_windows.accepting = 1
                       AND conversations.lifecycle_state = 'active'
                       AND projects.archived_at IS NULL AND projects.removed_at IS NULL""",
                (run_id, RunStatus.QUEUED, RunStatus.RESOLVING, RunStatus.RUNNING, RunStatus.WAITING_APPROVAL),
            ).fetchone()
            if row is None:
                raise RuntimeError("The current Run is no longer accepting interjections")
            if queued_draft_id is not None and conn.execute(
                "SELECT 1 FROM queued_input_drafts WHERE id = ? AND conversation_id = ?",
                (queued_draft_id, row["conversation_id"]),
            ).fetchone() is None:
                raise RuntimeError("Queued draft is no longer available")
            conn.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
                (message_id, row["conversation_id"], run_id, MessageRole.USER, content, timestamp, timestamp),
            )
            self._bind_draft_attachments(conn, row["conversation_id"], message_id, attachment_ids)
            sequence = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM run_interjections WHERE target_run_id = ?",
                (run_id,),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO run_interjections
                   (message_id, source_run_id, target_run_id, sequence, status, created_at, applied_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, NULL)""",
                (message_id, run_id, run_id, sequence, timestamp),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (timestamp, row["conversation_id"]),
            )
            if queued_draft_id is not None:
                conn.execute(
                    "DELETE FROM queued_input_drafts WHERE id = ? AND conversation_id = ?",
                    (queued_draft_id, row["conversation_id"]),
                )
        return self.message(message_id).model_copy(update={"queue_state": "pending", "interjection_run_id": run_id})

    def queue_run_interjection(self, source_run_id: str, target_run_id: str, message_id: str) -> Message:
        """Atomically move one addressable queued message into a live Run inbox."""

        with self.transaction() as conn:
            source = conn.execute("SELECT * FROM runs WHERE id = ?", (source_run_id,)).fetchone()
            target = conn.execute("SELECT * FROM runs WHERE id = ?", (target_run_id,)).fetchone()
            window = conn.execute(
                "SELECT accepting FROM run_interjection_windows WHERE run_id = ?",
                (target_run_id,),
            ).fetchone()
            message = conn.execute(
                """SELECT messages.id FROM messages
                     WHERE messages.id = ? AND messages.role = 'user'
                       AND messages.state <> 'discarded'
                       AND (messages.run_id = ? OR messages.id = ?)
                       AND NOT EXISTS (
                           SELECT 1 FROM run_interjections
                            WHERE run_interjections.message_id = messages.id
                              AND run_interjections.status IN ('pending', 'claimed', 'applied')
                       )""",
                (message_id, source_run_id, source["trigger_message_id"] if source else ""),
            ).fetchone()
            if (
                source is None
                or source["status"] not in {RunStatus.QUEUED, RunStatus.INTERRUPTED}
                or (
                    source["status"] == RunStatus.INTERRUPTED
                    and not (
                        source["error_code"] == "runtime_restarted"
                        and conn.execute(
                            "SELECT 1 FROM run_interjections WHERE message_id = ? AND source_run_id = ? AND status = 'failed'",
                            (message_id, source_run_id),
                        ).fetchone()
                    )
                )
                or target is None or target["conversation_id"] != source["conversation_id"]
                or target["status"] not in {RunStatus.RESOLVING, RunStatus.RUNNING}
                or window is None or not window["accepting"] or message is None
            ):
                raise RuntimeError("The selected message or current Run is no longer available for interjection")
            if conn.execute("SELECT 1 FROM message_attachments WHERE message_id = ?", (message_id,)).fetchone():
                raise RuntimeError("Queued attachments require a separate Run")

            sequence = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM run_interjections WHERE target_run_id = ?",
                (target_run_id,),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO run_interjections
                   (message_id, source_run_id, target_run_id, sequence, status, created_at, applied_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, NULL)
                   ON CONFLICT(message_id) DO UPDATE SET
                     source_run_id = excluded.source_run_id,
                     target_run_id = excluded.target_run_id,
                     sequence = excluded.sequence,
                     status = 'pending',
                     created_at = excluded.created_at,
                     applied_at = NULL""",
                (message_id, source_run_id, target_run_id, sequence, now()),
            )
            remaining = conn.execute(
                """SELECT id FROM messages WHERE role = 'user' AND state <> 'discarded'
                     AND run_id = ? AND id <> ? ORDER BY created_at, id LIMIT 1""",
                (source_run_id, message_id),
            ).fetchone()
            if remaining:
                conn.execute(
                    """UPDATE runs SET status = ?, trigger_message_id = ?, error_code = NULL,
                              error_message = NULL, finished_at = NULL WHERE id = ?""",
                    (RunStatus.QUEUED, remaining["id"], source_run_id),
                )
            else:
                conn.execute(
                    "UPDATE runs SET status = ?, error_code = 'input_interjected', error_message = NULL, finished_at = ? WHERE id = ?",
                    (RunStatus.INTERRUPTED, now(), source_run_id),
                )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), target["conversation_id"]))
        return self.message(message_id).model_copy(update={"queue_state": "pending", "interjection_run_id": target_run_id})

    def claim_run_interjections(self, run_id: str, *, record_event: bool = True) -> list[Message]:
        with self.transaction() as conn:
            rows = conn.execute(
                """SELECT message_id FROM run_interjections
                     WHERE target_run_id = ? AND status = 'pending' ORDER BY sequence""",
                (run_id,),
            ).fetchall()
            if rows:
                conn.execute(
                    "UPDATE run_interjections SET status = 'claimed' WHERE target_run_id = ? AND status = 'pending'",
                    (run_id,),
                )
            message_ids = [row["message_id"] for row in rows]
            if message_ids and record_event:
                sequence = conn.execute(
                    "SELECT COALESCE(MAX(sequence), 0) + 1 FROM events WHERE run_id = ?",
                    (run_id,),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO events (id, run_id, sequence, kind, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (uid(), run_id, sequence, "user.interjection", json.dumps({"message_ids": message_ids}), now()),
                )
        messages = [self.message(message_id) for message_id in message_ids]
        return messages

    def mark_run_interjections_applied(self, run_id: str, message_ids: list[str]) -> None:
        if not message_ids:
            return
        with self.transaction() as conn:
            for message_id in message_ids:
                row = conn.execute(
                    """SELECT source_run_id FROM run_interjections
                         WHERE message_id = ? AND target_run_id = ? AND status = 'claimed'""",
                    (message_id, run_id),
                ).fetchone()
                if row is None:
                    continue
                source_run_id = row["source_run_id"]
                conn.execute(
                    "UPDATE run_interjections SET status = 'applied', applied_at = ? WHERE message_id = ?",
                    (now(), message_id),
                )
                conn.execute("UPDATE messages SET run_id = ? WHERE id = ?", (run_id, message_id))
                source = conn.execute(
                    "SELECT trigger_message_id FROM runs WHERE id = ?",
                    (source_run_id,),
                ).fetchone()
                if source is None:
                    continue
                remaining = conn.execute(
                    """SELECT messages.id FROM messages
                         WHERE messages.role = 'user' AND messages.state <> 'discarded'
                           AND (messages.run_id = ? OR messages.id = ?)
                           AND NOT EXISTS (
                               SELECT 1 FROM run_interjections
                                WHERE run_interjections.message_id = messages.id
                                  AND run_interjections.status IN ('pending', 'claimed', 'applied')
                           )
                         ORDER BY messages.created_at, messages.id LIMIT 1""",
                    (source_run_id, source["trigger_message_id"]),
                ).fetchone()
                if remaining:
                    conn.execute(
                        "UPDATE runs SET trigger_message_id = ? WHERE id = ? AND status = ?",
                        (remaining["id"], source_run_id, RunStatus.QUEUED),
                    )
                else:
                    conn.execute(
                        """UPDATE runs SET status = ?, error_code = 'input_interjected',
                                  error_message = NULL, finished_at = ? WHERE id = ? AND status = ?""",
                        (RunStatus.INTERRUPTED, now(), source_run_id, RunStatus.QUEUED),
                    )
                conn.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = (SELECT conversation_id FROM runs WHERE id = ?)",
                    (now(), run_id),
                )

    def _release_direct_interjections_to_queue(self, conn: sqlite3.Connection, run_id: str) -> None:
        source_run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if source_run is None:
            return
        messages = conn.execute(
            """SELECT run_interjections.message_id FROM run_interjections
                 JOIN messages ON messages.id = run_interjections.message_id
                 WHERE run_interjections.source_run_id = ?
                   AND run_interjections.target_run_id = ?
                   AND run_interjections.status = 'failed'
                   AND messages.state <> 'discarded'
                 ORDER BY sequence""",
            (run_id, run_id),
        ).fetchall()
        if not messages:
            return

        capability_snapshot = json.loads(source_run["capability_snapshot_json"])
        timestamp = now()
        for item in messages:
            message_id = item["message_id"]
            queued_run_id = uid()
            sequence = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM runs WHERE conversation_id = ?",
                (source_run["conversation_id"],),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO runs
                   (id, conversation_id, trigger_message_id, sequence, status,
                    model_snapshot_json, capability_snapshot_json, permission_policy_json,
                    error_code, error_message, started_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL)""",
                (
                    queued_run_id,
                    source_run["conversation_id"],
                    message_id,
                    sequence,
                    RunStatus.QUEUED,
                    source_run["model_snapshot_json"],
                    source_run["capability_snapshot_json"],
                    source_run["permission_policy_json"],
                ),
            )
            conn.execute("UPDATE messages SET run_id = ? WHERE id = ?", (queued_run_id, message_id))
            conn.execute(
                "UPDATE run_interjections SET source_run_id = ? WHERE message_id = ?",
                (queued_run_id, message_id),
            )
            self._upsert_run_capability_snapshot(conn, queued_run_id, capability_snapshot, timestamp)

        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (timestamp, source_run["conversation_id"]),
        )

    def settle_run_interjections(self, run_id: str, *, applied: bool) -> None:
        """Close a Run's inbox and release inputs the model never received."""

        if applied:
            claimed = [
                row["message_id"]
                for row in self.conn.execute(
                    "SELECT message_id FROM run_interjections WHERE target_run_id = ? AND status = 'claimed'",
                    (run_id,),
                )
            ]
            self.mark_run_interjections_applied(run_id, claimed)

        with self.transaction() as conn:
            pending_sources = conn.execute(
                "SELECT DISTINCT source_run_id FROM run_interjections WHERE target_run_id = ? AND status IN ('pending', 'claimed')",
                (run_id,),
            ).fetchall()
            conn.execute(
                "UPDATE run_interjection_windows SET accepting = 0, updated_at = ? WHERE run_id = ?",
                (now(), run_id),
            )
            conn.execute(
                """UPDATE run_interjections SET status = ?
                     WHERE target_run_id = ? AND status IN ('pending', 'claimed')""",
                ("failed", run_id),
            )
            for source in pending_sources:
                conn.execute(
                    """UPDATE runs SET status = ?, error_code = NULL, error_message = NULL, finished_at = NULL
                         WHERE id = ? AND status = ? AND error_code = 'input_interjected'""",
                    (RunStatus.QUEUED, source["source_run_id"], RunStatus.INTERRUPTED),
                )
            self._release_direct_interjections_to_queue(conn, run_id)

    def discard_unaccepted_inputs_after_cancel(self, run_id: str) -> tuple[list[str], list[str]]:
        """Discard inputs that were sent after a Run but never reached the model.

        Explicit user cancellation has different semantics from a Runtime failure
        or restart. Claimed interjections stay attached to the cancelled Run, while
        pending interjections and later queued Runs are removed from the transcript.
        Drafts are stored separately and are intentionally left untouched.
        """

        storage_keys: list[str] = []
        extraction_keys: list[str] = []
        with self.transaction() as conn:
            current = conn.execute(
                "SELECT conversation_id, sequence FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            if current is None:
                return storage_keys, extraction_keys

            message_ids = [
                row["message_id"]
                for row in conn.execute(
                    """SELECT message_id FROM run_interjections
                         WHERE target_run_id = ? AND status = 'pending'""",
                    (run_id,),
                )
            ]
            queued_runs = conn.execute(
                """SELECT id, trigger_message_id FROM runs
                     WHERE conversation_id = ? AND sequence > ? AND status = ?
                     ORDER BY sequence""",
                (current["conversation_id"], current["sequence"], RunStatus.QUEUED),
            ).fetchall()
            for queued_run in queued_runs:
                message_ids.extend(
                    row["id"]
                    for row in conn.execute(
                        """SELECT id FROM messages
                             WHERE role = 'user' AND state <> 'discarded'
                               AND (run_id = ? OR id = ?)
                               AND NOT EXISTS (
                                   SELECT 1 FROM run_interjections
                                    WHERE run_interjections.message_id = messages.id
                                      AND run_interjections.status IN ('claimed', 'applied')
                               )""",
                        (queued_run["id"], queued_run["trigger_message_id"]),
                    )
                )

            unique_message_ids = list(dict.fromkeys(message_ids))
            if unique_message_ids:
                placeholders = ", ".join("?" for _ in unique_message_ids)
                attachment_rows = conn.execute(
                    f"SELECT id, storage_key FROM message_attachments WHERE message_id IN ({placeholders})",
                    unique_message_ids,
                ).fetchall()
                storage_keys.extend(row["storage_key"] for row in attachment_rows)
                extraction_keys.extend(
                    row["result_storage_key"]
                    for row in conn.execute(
                        f"""SELECT result_storage_key FROM attachment_extractions
                             WHERE attachment_id IN (
                                 SELECT id FROM message_attachments WHERE message_id IN ({placeholders})
                             ) AND result_storage_key IS NOT NULL""",
                        unique_message_ids,
                    )
                )
                conn.execute(
                    f"UPDATE messages SET state = 'discarded' WHERE id IN ({placeholders})",
                    unique_message_ids,
                )
                if attachment_rows:
                    attachment_placeholders = ", ".join("?" for _ in attachment_rows)
                    conn.execute(
                        f"DELETE FROM message_attachments WHERE id IN ({attachment_placeholders})",
                        [row["id"] for row in attachment_rows],
                    )
                conn.execute(
                    f"UPDATE run_interjections SET status = 'failed' WHERE message_id IN ({placeholders}) AND status = 'pending'",
                    unique_message_ids,
                )

            queued_run_ids = [row["id"] for row in queued_runs]
            if queued_run_ids:
                placeholders = ", ".join("?" for _ in queued_run_ids)
                conn.execute(
                    f"""UPDATE runs SET status = ?, error_code = 'queued_input_deleted',
                               error_message = NULL, finished_at = ?
                          WHERE id IN ({placeholders}) AND status = ?""",
                    [RunStatus.CANCELLED, now(), *queued_run_ids, RunStatus.QUEUED],
                )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now(), current["conversation_id"]),
            )
        return storage_keys, extraction_keys

    def run_interjection_window_has_pending(self, run_id: str) -> bool:
        """Close the acceptance window if empty, or ask the driver to take another step."""

        with self.transaction() as conn:
            pending = conn.execute(
                """SELECT 1 FROM run_interjections
                     WHERE target_run_id = ? AND status = 'pending' LIMIT 1""",
                (run_id,),
            ).fetchone()
            if pending:
                return True
            conn.execute(
                "UPDATE run_interjection_windows SET accepting = 0, updated_at = ? WHERE run_id = ?",
                (now(), run_id),
            )
            return False

    @staticmethod
    def _write_im_source(
        conn: sqlite3.Connection, source: dict[str, Any], conversation_id: str,
        message_id: str, run_id: str, timestamp: str,
    ) -> None:
        endpoint_key = source["endpoint_key"]
        platform_message_id = source["platform_message_id"]
        conn.execute(
            """INSERT INTO im_inbound_deduplication
               (endpoint_key, platform_message_id, conversation_id, received_at, processed_at, message_id, run_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (endpoint_key, platform_message_id, conversation_id, timestamp, timestamp, message_id, run_id),
        )
        conn.execute(
            """INSERT INTO im_message_sources
               (id, endpoint_key, platform_message_id, provider, channel_id, subject_type, subject_id,
                conversation_id, message_id, source_json, received_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (uid(), endpoint_key, platform_message_id, source["provider"], source["channel_id"],
             source["subject_type"], source["subject_id"], conversation_id, message_id,
             json.dumps(source.get("metadata", {}), sort_keys=True), timestamp),
        )

    def im_inbound_result(self, endpoint_key: str, platform_message_id: str) -> tuple[Message, Run] | None:
        row = self.conn.execute(
            """SELECT message_id, run_id FROM im_inbound_deduplication
               WHERE endpoint_key = ? AND platform_message_id = ?""",
            (endpoint_key, platform_message_id),
        ).fetchone()
        if not row or not row["message_id"] or not row["run_id"]:
            return None
        return self.message(row["message_id"]), self.run(row["run_id"])

    @staticmethod
    def _bind_draft_attachments(
        conn: sqlite3.Connection,
        conversation_id: str,
        message_id: str,
        attachment_ids: tuple[str, ...],
    ) -> None:
        """Claim unbound upload drafts atomically with their user message."""

        normalized = tuple(dict.fromkeys(attachment_id for attachment_id in attachment_ids if attachment_id))
        if not normalized:
            return
        placeholders = ", ".join("?" for _ in normalized)
        sizes = conn.execute(
            f"SELECT COALESCE(SUM(byte_size), 0) AS total FROM message_attachments WHERE conversation_id = ? AND message_id IS NULL AND id IN ({placeholders})",
            (conversation_id, *normalized),
        ).fetchone()
        if int(sizes["total"]) > MAX_MESSAGE_ATTACHMENT_BYTES:
            raise ValueError("Attachments for one message must be 500 MiB or smaller")
        cursor = conn.execute(
            f"""UPDATE message_attachments
                   SET message_id = ?
                 WHERE conversation_id = ?
                   AND message_id IS NULL
                   AND id IN ({placeholders})""",
            (message_id, conversation_id, *normalized),
        )
        if cursor.rowcount != len(normalized):
            raise ValueError("One or more image attachments are no longer available for this chat")

    def create_attachment(
        self,
        *,
        attachment_id: str,
        conversation_id: str,
        original_name: str,
        media_type: str,
        byte_size: int,
        width: int,
        height: int,
        sha256: str,
        storage_key: str,
    ) -> StoredAttachment:
        self.conversation_summary(conversation_id)
        timestamp = now()
        with self.transaction() as conn:
            conversation_total = conn.execute(
                "SELECT COALESCE(SUM(byte_size), 0) FROM message_attachments WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()[0]
            if int(conversation_total) + byte_size > MAX_CONVERSATION_ATTACHMENT_BYTES:
                raise ValueError("This conversation has reached its 2 GiB attachment limit")
            global_total = conn.execute("SELECT COALESCE(SUM(byte_size), 0) FROM message_attachments").fetchone()[0]
            if int(global_total) + byte_size > MAX_GLOBAL_ATTACHMENT_BYTES:
                raise ValueError("HyperAgent storage has reached its 10 GiB attachment limit")
            conn.execute(
                """INSERT INTO message_attachments
                   (id, conversation_id, message_id, original_name, media_type, byte_size,
                    width, height, sha256, storage_key, created_at)
                   VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    attachment_id, conversation_id, original_name, media_type, byte_size,
                    width, height, sha256, storage_key, timestamp,
                ),
            )
        return self.attachment(attachment_id)

    def attachment_bytes_for_conversation(self, conversation_id: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(byte_size), 0) AS total FROM message_attachments WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        return int(row["total"])

    def total_attachment_bytes(self) -> int:
        row = self.conn.execute("SELECT COALESCE(SUM(byte_size), 0) AS total FROM message_attachments").fetchone()
        return int(row["total"])

    def attachment(self, attachment_id: str) -> StoredAttachment:
        row = self.conn.execute("SELECT * FROM message_attachments WHERE id = ?", (attachment_id,)).fetchone()
        if not row:
            raise KeyError("Image attachment not found")
        return self._stored_attachment(row)

    def attachment_extraction(
        self,
        attachment_id: str,
        extract_kind: str,
        input_sha256: str,
        extractor_version: str,
    ) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM attachment_extractions
                 WHERE attachment_id = ? AND extract_kind = ? AND input_sha256 = ? AND extractor_version = ?""",
            (attachment_id, extract_kind, input_sha256, extractor_version),
        ).fetchone()

    def latest_attachment_extraction(self, attachment_id: str, extract_kind: str, input_sha256: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM attachment_extractions
                 WHERE attachment_id = ? AND extract_kind = ? AND input_sha256 = ? AND status = 'succeeded'
                   AND result_storage_key IS NOT NULL
                 ORDER BY updated_at DESC LIMIT 1""",
            (attachment_id, extract_kind, input_sha256),
        ).fetchone()

    def latest_attachment_extraction_attempt(self, attachment_id: str, extract_kind: str, input_sha256: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM attachment_extractions
                 WHERE attachment_id = ? AND extract_kind = ? AND input_sha256 = ?
                 ORDER BY updated_at DESC LIMIT 1""",
            (attachment_id, extract_kind, input_sha256),
        ).fetchone()

    def save_attachment_extraction(self, values: dict[str, Any]) -> sqlite3.Row:
        columns = (
            "id", "attachment_id", "conversation_id", "extract_kind", "status", "input_sha256",
            "extractor_id", "extractor_version", "result_storage_key", "summary", "item_count",
            "byte_size", "error_code", "error_message", "attempt_count", "queued_at", "started_at",
            "finished_at", "created_at", "updated_at",
        )
        with self.transaction() as conn:
            conn.execute(
                f"""INSERT INTO attachment_extractions ({', '.join(columns)})
                    VALUES ({', '.join('?' for _ in columns)})
                    ON CONFLICT(attachment_id, extract_kind, input_sha256, extractor_version)
                    DO UPDATE SET status = excluded.status, extractor_id = excluded.extractor_id,
                      result_storage_key = excluded.result_storage_key,
                      summary = excluded.summary, item_count = excluded.item_count, byte_size = excluded.byte_size,
                      error_code = excluded.error_code, error_message = excluded.error_message,
                      attempt_count = excluded.attempt_count, queued_at = excluded.queued_at,
                      started_at = excluded.started_at, finished_at = excluded.finished_at, updated_at = excluded.updated_at""",
                tuple(values.get(column) for column in columns),
            )
        row = self.attachment_extraction(
            values["attachment_id"], values["extract_kind"], values["input_sha256"], values["extractor_version"]
        )
        if row is None:
            raise RuntimeError("Attachment extraction was not persisted")
        return row

    def audio_transcription_profiles(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM audio_transcription_profiles ORDER BY is_active DESC, name, id"
        ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _profile_key_env(prefix: str, profile_id: str) -> str:
        safe_id = re.sub(r"[^A-Za-z0-9]", "_", profile_id).strip("_").upper() or "PROFILE"
        return f"{TECHNICAL_PREFIX}_{prefix}_PROFILE_{safe_id}_API_KEY"

    def _unique_profile_key_env(self, table: str, prefix: str, profile_id: str) -> str:
        base = self._profile_key_env(prefix, profile_id)
        candidate = base
        suffix = 2
        while self.conn.execute(
            f"SELECT 1 FROM {table} WHERE api_key_env = ? AND id != ? LIMIT 1",
            (candidate, profile_id),
        ).fetchone():
            candidate = f"{base}_{suffix}"
            suffix += 1
        return candidate

    def _audio_key_env_for_profile(self, profile_id: str, requested: str) -> str:
        existing = self.conn.execute(
            "SELECT id FROM audio_transcription_profiles WHERE api_key_env = ? AND id != ? LIMIT 1",
            (requested, profile_id),
        ).fetchone()
        if existing or (requested == f"{TECHNICAL_PREFIX}_ASR_API_KEY" and profile_id != "audio-qianwen"):
            return self._unique_profile_key_env("audio_transcription_profiles", "ASR", profile_id)
        return requested

    def normalize_audio_transcription_key_envs(self) -> list[tuple[str, str]]:
        """Split legacy duplicate ASR environment names into per-profile names."""

        migrations: list[tuple[str, str]] = []
        rows = self.conn.execute(
            "SELECT id, api_key_env FROM audio_transcription_profiles ORDER BY created_at, id"
        ).fetchall()
        seen: set[str] = set()
        with self.transaction() as conn:
            for row in rows:
                current = str(row["api_key_env"] or "").strip()
                if not current or current in seen or (current == f"{TECHNICAL_PREFIX}_ASR_API_KEY" and row["id"] != "audio-qianwen"):
                    replacement = self._unique_profile_key_env("audio_transcription_profiles", "ASR", row["id"])
                    conn.execute("UPDATE audio_transcription_profiles SET api_key_env = ?, updated_at = ? WHERE id = ?", (replacement, now(), row["id"]))
                    migrations.append((current, replacement))
                    current = replacement
                seen.add(current)
        return migrations

    def ensure_default_audio_transcription_profiles(self) -> None:
        """Create the built-in ASR profiles the first time the list is opened."""

        if not self.conn.execute("SELECT 1 FROM audio_transcription_profiles LIMIT 1").fetchone():
            self.save_audio_transcription_profile({
                "id": "audio-qianwen",
                "name": "千问云",
                "base_url": "https://cn-beijing.maas.qianwenaiapi.com/api/v1",
                "model": "qwen-audio-3.1-asr-flash-filetrans",
                "api_key_env": "HYPERAGENT_QIANWEN_ASR_API_KEY",
                "language": "zh",
                "protocol": "qianwen_filetrans",
                "is_active": False,
            })
        self._ensure_default_profile_selection("audio_transcription_profiles", ("audio-qianwen",))

    def audio_transcription_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM audio_transcription_profiles WHERE id = ?", (profile_id,)
        ).fetchone()
        if not row:
            raise KeyError("Audio transcription profile not found")
        return dict(row)

    def active_audio_transcription_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM audio_transcription_profiles WHERE is_active = 1 ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def save_audio_transcription_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        profile_id = data.get("id") or uid()
        name = str(data.get("name", "")).strip()
        base_url = str(data.get("base_url", "")).strip().rstrip("/")
        model = str(data.get("model", "")).strip()
        api_key_env = self._audio_key_env_for_profile(profile_id, str(data.get("api_key_env", "")).strip())
        language = str(data.get("language", "")).strip()
        protocol = str(data.get("protocol", "auto")).strip() or "auto"
        if protocol not in {"auto", "openai_compatible", "qianwen_filetrans"}:
            raise ValueError("Unsupported audio transcription protocol")
        if protocol == "qianwen_filetrans":
            from .qianwen_cloud import normalize_qianwen_cloud_api_base_url

            base_url = normalize_qianwen_cloud_api_base_url(base_url)
        if not name or not base_url or not model or not api_key_env:
            raise ValueError("Audio transcription profile requires name, base URL, model, and API key environment variable")
        timestamp = now()
        with self.transaction() as conn:
            if data.get("is_active"):
                conn.execute("UPDATE audio_transcription_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            existing = conn.execute(
                "SELECT created_at FROM audio_transcription_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            conn.execute(
                """INSERT INTO audio_transcription_profiles
                   (id, name, base_url, model, api_key_env, language, protocol, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, base_url=excluded.base_url,
                   model=excluded.model, api_key_env=excluded.api_key_env, language=excluded.language, protocol=excluded.protocol,
                   is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, name, base_url, model, api_key_env, language, protocol,
                  int(bool(data.get("is_active"))), existing["created_at"] if existing else timestamp, timestamp),
            )
        self._ensure_default_profile_selection("audio_transcription_profiles", ("audio-qianwen",))
        return self.audio_transcription_profile(profile_id)

    def realtime_speech_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM realtime_speech_profiles WHERE id = 'realtime-speech'"
        ).fetchone()
        return dict(row) if row else None

    def save_realtime_speech_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        profile_id = "realtime-speech"
        provider = str(data.get("provider", "qianwen_cloud")).strip()
        secret_env = str(data.get("secret_env", "HYPERAGENT_REALTIME_ASR_API_KEY")).strip()
        model = str(data.get("model", "qwen3-asr-flash-realtime")).strip()
        region = str(data.get("region", "cn-beijing")).strip()
        if provider != "qianwen_cloud":
            raise ValueError("Unsupported real-time speech provider")
        if not secret_env or not secret_env.replace("_", "a").isalnum() or secret_env[0].isdigit():
            raise ValueError("Real-time speech API key must use a valid environment-variable name")
        if model != "qwen3-asr-flash-realtime":
            raise ValueError("Unsupported QwenCloud real-time speech model")
        if region not in {"cn-beijing", "ap-southeast-1"}:
            raise ValueError("Unsupported QwenCloud real-time region")
        timestamp = now()
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT created_at, vad_silence_duration_ms, audio_chunk_size_samples FROM realtime_speech_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            silence_duration = data.get("vad_silence_duration_ms")
            if silence_duration is None:
                silence_duration = existing["vad_silence_duration_ms"] if existing else 800
            if isinstance(silence_duration, bool):
                raise ValueError("Real-time speech VAD silence duration must be between 200 and 6000 ms")
            try:
                silence_duration = int(silence_duration)
            except (TypeError, ValueError) as exc:
                raise ValueError("Real-time speech VAD silence duration must be an integer") from exc
            if not 200 <= silence_duration <= 6000:
                raise ValueError("Real-time speech VAD silence duration must be between 200 and 6000 ms")
            audio_chunk_size = data.get("audio_chunk_size_samples")
            if audio_chunk_size is None:
                audio_chunk_size = existing["audio_chunk_size_samples"] if existing else 4096
            if isinstance(audio_chunk_size, bool):
                raise ValueError("Real-time speech audio chunk size must be one of 1024, 2048, 4096, or 8192 samples")
            try:
                audio_chunk_size = int(audio_chunk_size)
            except (TypeError, ValueError) as exc:
                raise ValueError("Real-time speech audio chunk size must be an integer") from exc
            if audio_chunk_size not in {1024, 2048, 4096, 8192}:
                raise ValueError("Real-time speech audio chunk size must be one of 1024, 2048, 4096, or 8192 samples")
            conn.execute(
                """INSERT INTO realtime_speech_profiles
                   (id, provider, app_key, access_key_id, secret_env, region, audio_profile_id, model, vad_silence_duration_ms, audio_chunk_size_samples, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET provider=excluded.provider, app_key=excluded.app_key,
                   access_key_id=excluded.access_key_id, secret_env=excluded.secret_env, region=excluded.region,
                   audio_profile_id=excluded.audio_profile_id, model=excluded.model,
                   vad_silence_duration_ms=excluded.vad_silence_duration_ms,
                   audio_chunk_size_samples=excluded.audio_chunk_size_samples,
                   is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, provider, "", "", secret_env, region, "", model, silence_duration, audio_chunk_size,
                 1, existing["created_at"] if existing else timestamp, timestamp),
            )
        return self.realtime_speech_profile() or {}

    def activate_audio_transcription_profile(self, profile_id: str) -> dict[str, Any]:
        self.audio_transcription_profile(profile_id)
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("UPDATE audio_transcription_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            conn.execute("UPDATE audio_transcription_profiles SET is_active = 1, updated_at = ? WHERE id = ?", (timestamp, profile_id))
        return self.audio_transcription_profile(profile_id)

    def delete_audio_transcription_profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.audio_transcription_profile(profile_id)
        with self.transaction() as conn:
            conn.execute("DELETE FROM audio_transcription_profiles WHERE id = ?", (profile_id,))
            if profile["is_active"]:
                replacement = conn.execute(
                    "SELECT id FROM audio_transcription_profiles ORDER BY updated_at DESC, id LIMIT 1"
                ).fetchone()
                if replacement:
                    conn.execute("UPDATE audio_transcription_profiles SET is_active = 1 WHERE id = ?", (replacement["id"],))
        return profile

    def video_understanding_profiles(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM video_understanding_profiles ORDER BY is_active DESC, name, id").fetchall()
        return [dict(row) for row in rows]

    def _video_key_env_for_profile(self, profile_id: str, requested: str) -> str:
        existing = self.conn.execute(
            "SELECT id FROM video_understanding_profiles WHERE api_key_env = ? AND id != ? LIMIT 1",
            (requested, profile_id),
        ).fetchone()
        if existing or (requested == f"{TECHNICAL_PREFIX}_QIANWEN_VIDEO_API_KEY" and profile_id != "video-qianwen-omni"):
            return self._unique_profile_key_env("video_understanding_profiles", "VIDEO", profile_id)
        return requested

    def normalize_video_understanding_key_envs(self) -> list[tuple[str, str]]:
        """Split legacy duplicate video environment names into per-profile names."""

        migrations: list[tuple[str, str]] = []
        rows = self.conn.execute(
            "SELECT id, api_key_env FROM video_understanding_profiles ORDER BY created_at, id"
        ).fetchall()
        seen: set[str] = set()
        with self.transaction() as conn:
            for row in rows:
                current = str(row["api_key_env"] or "").strip()
                if not current or current in seen or (
                    current == f"{TECHNICAL_PREFIX}_QIANWEN_VIDEO_API_KEY" and row["id"] != "video-qianwen-omni"
                ):
                    replacement = self._unique_profile_key_env("video_understanding_profiles", "VIDEO", row["id"])
                    conn.execute(
                        "UPDATE video_understanding_profiles SET api_key_env = ?, updated_at = ? WHERE id = ?",
                        (replacement, now(), row["id"]),
                    )
                    migrations.append((current, replacement))
                    current = replacement
                seen.add(current)
        return migrations

    def ensure_default_video_understanding_profiles(self) -> None:
        if not self.conn.execute("SELECT 1 FROM video_understanding_profiles LIMIT 1").fetchone():
            self.save_video_understanding_profile({
                "id": "video-qianwen-omni", "name": "千问云视频理解",
                "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
                "model": "qwen3.8-omni-flash", "api_key_env": "HYPERAGENT_QIANWEN_VIDEO_API_KEY", "is_active": False,
            })
        self._ensure_default_profile_selection("video_understanding_profiles", ("video-qianwen-omni",))

    def video_understanding_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM video_understanding_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            raise KeyError("Video understanding profile not found")
        return dict(row)

    def active_video_understanding_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM video_understanding_profiles WHERE is_active = 1 ORDER BY updated_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def save_video_understanding_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        profile_id = data.get("id") or uid()
        name, base_url, model = (str(data.get(key, "")).strip() for key in ("name", "base_url", "model"))
        requested_protocol = data.get("request_protocol")
        if requested_protocol is not None and (
            not isinstance(requested_protocol, str)
            or requested_protocol not in {"chat_completions", "responses"}
        ):
            raise ValueError("Video understanding request protocol must be chat_completions or responses")
        api_key_env = self._video_key_env_for_profile(profile_id, str(data.get("api_key_env", "")).strip())
        if not name or not base_url or not model or not api_key_env:
            raise ValueError("Video understanding profile requires name, base URL, model, and API key environment variable")
        timestamp = now()
        with self.transaction() as conn:
            if data.get("is_active"):
                conn.execute("UPDATE video_understanding_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            existing = conn.execute("SELECT created_at, request_protocol FROM video_understanding_profiles WHERE id = ?", (profile_id,)).fetchone()
            request_protocol = requested_protocol or (existing["request_protocol"] if existing else "chat_completions")
            conn.execute(
                """INSERT INTO video_understanding_profiles
                   (id, name, base_url, model, api_key_env, request_protocol, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, base_url=excluded.base_url,
                   model=excluded.model, api_key_env=excluded.api_key_env, request_protocol=excluded.request_protocol,
                   is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, name, base_url.rstrip("/"), model, api_key_env,
                 request_protocol, int(bool(data.get("is_active"))),
                 existing["created_at"] if existing else timestamp, timestamp),
            )
        self._ensure_default_profile_selection("video_understanding_profiles", ("video-qianwen-omni",))
        return self.video_understanding_profile(profile_id)

    def activate_video_understanding_profile(self, profile_id: str) -> dict[str, Any]:
        self.video_understanding_profile(profile_id)
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("UPDATE video_understanding_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            conn.execute("UPDATE video_understanding_profiles SET is_active = 1, updated_at = ? WHERE id = ?", (timestamp, profile_id))
        return self.video_understanding_profile(profile_id)

    def delete_video_understanding_profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.video_understanding_profile(profile_id)
        with self.transaction() as conn:
            conn.execute("DELETE FROM video_understanding_profiles WHERE id = ?", (profile_id,))
            if profile["is_active"]:
                replacement = conn.execute("SELECT id FROM video_understanding_profiles ORDER BY updated_at DESC, id LIMIT 1").fetchone()
                if replacement:
                    conn.execute("UPDATE video_understanding_profiles SET is_active = 1 WHERE id = ?", (replacement["id"],))
        return profile

    def ocr_profiles(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM ocr_profiles ORDER BY is_active DESC, name, id").fetchall()
        return [dict(row) for row in rows]

    def ensure_default_ocr_profiles(self) -> None:
        preset = {
            "id": "ocr-qwen-35", "name": "Qwen3.5 OCR",
            "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
            "model": "qwen3.5-ocr", "api_key_env": "DASHSCOPE_API_KEY", "is_active": False,
        }
        try:
            existing = self.ocr_profile(preset["id"])
        except KeyError:
            if not self.conn.execute("SELECT 1 FROM ocr_profiles LIMIT 1").fetchone():
                self.save_ocr_profile(preset)
            self._ensure_default_profile_selection("ocr_profiles", ("ocr-qwen-35",))
            return

        changes: dict[str, Any] = {}
        if existing["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1":
            changes["base_url"] = preset["base_url"]
        if existing["model"] == "qwen-long":
            changes["model"] = preset["model"]
            changes["name"] = preset["name"]
        if existing["api_key_env"] == "HYPERAGENT_QWEN_OCR_API_KEY":
            env_in_use = self.conn.execute(
                "SELECT 1 FROM ocr_profiles WHERE api_key_env = ? AND id != ? LIMIT 1",
                (preset["api_key_env"], preset["id"]),
            ).fetchone()
            if not env_in_use:
                changes["api_key_env"] = preset["api_key_env"]
        if changes:
            self.save_ocr_profile({**existing, **changes})
        self._ensure_default_profile_selection("ocr_profiles", ("ocr-qwen-35",))

    def ocr_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM ocr_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            raise KeyError("OCR profile not found")
        return dict(row)

    def active_ocr_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM ocr_profiles WHERE is_active = 1 ORDER BY updated_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def save_ocr_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        profile_id = data.get("id") or uid()
        name, base_url, model = (str(data.get(key, "")).strip() for key in ("name", "base_url", "model"))
        api_key_env = str(data.get("api_key_env", "")).strip()
        if not name or not base_url or not model or not api_key_env:
            raise ValueError("OCR profile requires name, base URL, model, and API key environment variable")
        existing_env = self.conn.execute(
            "SELECT id FROM ocr_profiles WHERE api_key_env = ? AND id != ? LIMIT 1", (api_key_env, profile_id)
        ).fetchone()
        if existing_env:
            raise ValueError("OCR API key environment variable is already used by another profile")
        timestamp = now()
        with self.transaction() as conn:
            if data.get("is_active"):
                conn.execute("UPDATE ocr_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            existing = conn.execute("SELECT created_at FROM ocr_profiles WHERE id = ?", (profile_id,)).fetchone()
            conn.execute(
                """INSERT INTO ocr_profiles
                   (id, name, base_url, model, api_key_env, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, base_url=excluded.base_url,
                   model=excluded.model, api_key_env=excluded.api_key_env, is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, name, base_url.rstrip("/"), model, api_key_env, int(bool(data.get("is_active"))), existing["created_at"] if existing else timestamp, timestamp),
            )
        self._ensure_default_profile_selection("ocr_profiles", ("ocr-qwen-35",))
        return self.ocr_profile(profile_id)

    def activate_ocr_profile(self, profile_id: str) -> dict[str, Any]:
        self.ocr_profile(profile_id)
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("UPDATE ocr_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            conn.execute("UPDATE ocr_profiles SET is_active = 1, updated_at = ? WHERE id = ?", (timestamp, profile_id))
        return self.ocr_profile(profile_id)

    def delete_ocr_profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.ocr_profile(profile_id)
        with self.transaction() as conn:
            conn.execute("DELETE FROM ocr_profiles WHERE id = ?", (profile_id,))
            if profile["is_active"]:
                replacement = conn.execute("SELECT id FROM ocr_profiles ORDER BY updated_at DESC, id LIMIT 1").fetchone()
                if replacement:
                    conn.execute("UPDATE ocr_profiles SET is_active = 1 WHERE id = ?", (replacement["id"],))
        return profile

    def ensure_default_image_generation_profile(self) -> dict[str, Any]:
        from .image_generation import (
            BYTEDANCE_IMAGE_DEFAULT_BASE_URL,
            BYTEDANCE_IMAGE_DEFAULT_MODEL,
            BYTEDANCE_IMAGE_DEFAULT_MODELS,
            GOOGLE_IMAGE_API_KEY_ENV,
            GOOGLE_IMAGE_DEFAULT_BASE_URL,
            GOOGLE_IMAGE_DEFAULT_MODEL,
            GOOGLE_IMAGE_DEFAULT_MODELS,
            GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL,
            GOOGLE_IMAGE_PROFILE_ID,
            MLX_IMAGE_DEFAULT_BASE_URL,
            MLX_IMAGE_DEFAULT_MODEL,
            MLX_IMAGE_DEFAULT_MODELS,
            MLX_IMAGE_PROFILE_ID,
            QIANWEN_IMAGE_DEFAULT_BASE_URL,
            QIANWEN_IMAGE_DEFAULT_MODEL,
            QIANWEN_IMAGE_DEFAULT_MODELS,
        )
        defaults = (
            (GOOGLE_IMAGE_PROFILE_ID, "google", "Google Gemini Image", GOOGLE_IMAGE_DEFAULT_BASE_URL, GOOGLE_IMAGE_DEFAULT_MODEL, GOOGLE_IMAGE_DEFAULT_MODELS, GOOGLE_IMAGE_API_KEY_ENV, "system"),
            ("image-qianwen-cloud", "qianwen_cloud", "千问云图像生成", QIANWEN_IMAGE_DEFAULT_BASE_URL, QIANWEN_IMAGE_DEFAULT_MODEL, QIANWEN_IMAGE_DEFAULT_MODELS, None, "direct"),
            ("image-bytedance", "bytedance", "字节 Seedream", BYTEDANCE_IMAGE_DEFAULT_BASE_URL, BYTEDANCE_IMAGE_DEFAULT_MODEL, BYTEDANCE_IMAGE_DEFAULT_MODELS, None, "direct"),
            (MLX_IMAGE_PROFILE_ID, "mlx", "MLX-Serve 图像生成", MLX_IMAGE_DEFAULT_BASE_URL, MLX_IMAGE_DEFAULT_MODEL, MLX_IMAGE_DEFAULT_MODELS, None, "direct"),
        )
        for profile_id, provider, name, base_url, model, model_ids, api_key_env, transport_mode in defaults:
            try:
                profile = self.image_generation_profile(profile_id)
            except KeyError:
                self.save_image_generation_profile({
                    "id": profile_id,
                    "provider": provider,
                    "name": name,
                    "base_url": base_url,
                    "model": model,
                    "model_ids": list(model_ids),
                    "api_key_env": api_key_env,
                    "transport_mode": transport_mode,
                    "proxy_url": "",
                    "is_active": False,
                })
                continue
            if profile_id == MLX_IMAGE_PROFILE_ID and profile["base_url"].rstrip("/") == "https://strata.remindlog.com/v1":
                profile = self.save_image_generation_profile({**profile, "base_url": MLX_IMAGE_DEFAULT_BASE_URL})
            stored_model_ids = self.conn.execute(
                "SELECT model_ids_json FROM image_generation_profiles WHERE id = ?", (profile_id,)
            ).fetchone()["model_ids_json"]
            try:
                has_model_list = bool(json.loads(stored_model_ids or "[]"))
            except (TypeError, json.JSONDecodeError):
                has_model_list = False
            if not has_model_list:
                selected_model = profile["model"]
                if profile_id == GOOGLE_IMAGE_PROFILE_ID and selected_model == GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL:
                    selected_model = GOOGLE_IMAGE_DEFAULT_MODEL
                initial_model_ids = list(model_ids)
                if selected_model not in initial_model_ids:
                    initial_model_ids.insert(0, selected_model)
                initial_transport_mode = profile["transport_mode"]
                if profile_id in {"image-qianwen-cloud", "image-bytedance", MLX_IMAGE_PROFILE_ID} and initial_transport_mode == "system":
                    initial_transport_mode = "direct"
                self.save_image_generation_profile({
                    **profile,
                    "model": selected_model,
                    "model_ids": initial_model_ids,
                    "transport_mode": initial_transport_mode,
                })
        self._ensure_default_profile_selection(
            "image_generation_profiles", (GOOGLE_IMAGE_PROFILE_ID, "image-qianwen-cloud", "image-bytedance", MLX_IMAGE_PROFILE_ID),
        )
        return self.image_generation_profile(GOOGLE_IMAGE_PROFILE_ID)

    @staticmethod
    def _image_generation_profile_from_row(row: sqlite3.Row) -> dict[str, Any]:
        profile = dict(row)
        try:
            model_ids = json.loads(profile.pop("model_ids_json", "[]") or "[]")
        except (TypeError, json.JSONDecodeError):
            model_ids = []
        if not isinstance(model_ids, list):
            model_ids = []
        selected_model = str(profile.get("model") or "").strip()
        profile["model_ids"] = list(dict.fromkeys(
            [str(model_id).strip() for model_id in model_ids if isinstance(model_id, str) and model_id.strip()]
            + ([selected_model] if selected_model else [])
        ))
        return profile

    def image_generation_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM image_generation_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            raise KeyError("Image-generation profile not found")
        return self._image_generation_profile_from_row(row)

    def image_generation_profiles(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM image_generation_profiles ORDER BY is_active DESC, name, id"
        ).fetchall()
        return [self._image_generation_profile_from_row(row) for row in rows]

    def active_image_generation_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM image_generation_profiles WHERE is_active = 1 ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        return self._image_generation_profile_from_row(row) if row else None

    def activate_image_generation_profile(self, profile_id: str) -> dict[str, Any]:
        self.image_generation_profile(profile_id)
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("UPDATE image_generation_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            conn.execute("UPDATE image_generation_profiles SET is_active = 1, updated_at = ? WHERE id = ?", (timestamp, profile_id))
        self._ensure_default_profile_selection(
            "image_generation_profiles", ("image-google", "image-qianwen-cloud", "image-bytedance", "image-mlx"),
        )
        return self.image_generation_profile(profile_id)

    def delete_image_generation_profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.image_generation_profile(profile_id)
        if profile_id == "image-google":
            raise ValueError("The original Google image profile cannot be deleted")
        with self.transaction() as conn:
            conn.execute("DELETE FROM image_generation_profiles WHERE id = ?", (profile_id,))
            if profile["is_active"]:
                replacement = conn.execute("SELECT id FROM image_generation_profiles ORDER BY updated_at DESC, id LIMIT 1").fetchone()
                if replacement:
                    conn.execute("UPDATE image_generation_profiles SET is_active = 1 WHERE id = ?", (replacement["id"],))
        return profile

    def save_image_generation_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        from urllib.parse import urlsplit

        from .image_generation import (
            BYTEDANCE_IMAGE_DEFAULT_MODELS,
            GOOGLE_IMAGE_API_KEY_ENV,
            GOOGLE_IMAGE_DEFAULT_MODELS,
            MLX_IMAGE_DEFAULT_MODELS,
            GOOGLE_IMAGE_PROFILE_ID,
            QIANWEN_IMAGE_DEFAULT_MODELS,
        )
        from .models import normalize_transport_settings

        profile_id = str(data.get("id") or GOOGLE_IMAGE_PROFILE_ID).strip()
        provider = str(data.get("provider") or "google").strip().lower()
        name, base_url, model = (str(data.get(key, "")).strip() for key in ("name", "base_url", "model"))
        if provider == "qianwen_cloud":
            from .qianwen_cloud import normalize_qianwen_cloud_api_base_url

            base_url = normalize_qianwen_cloud_api_base_url(base_url)
        default_key_env = GOOGLE_IMAGE_API_KEY_ENV if profile_id == GOOGLE_IMAGE_PROFILE_ID else self._profile_key_env("IMAGE", profile_id)
        api_key_env = str(data.get("api_key_env") or default_key_env).strip()
        try:
            transport_mode, proxy_url = normalize_transport_settings(
                data.get("transport_mode", "system"), data.get("proxy_url", "")
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        try:
            parsed_base_url = urlsplit(base_url)
            parsed_port = parsed_base_url.port
            parsed_base_url.hostname
        except ValueError as exc:
            raise ValueError("Image-generation endpoint must be a valid absolute HTTP(S) URL") from exc
        if parsed_port == 0:
            raise ValueError("Image-generation endpoint port must be between 1 and 65535")
        expected_provider = {
            "image-google": "google",
            "image-qianwen-cloud": "qianwen_cloud",
            "image-bytedance": "bytedance",
            "image-mlx": "mlx",
        }.get(profile_id)
        if expected_provider is None or provider != expected_provider:
            raise ValueError("Image-generation profile must match one of the built-in providers")
        if (
            not name
            or not model
            or not parsed_base_url.hostname
            or parsed_base_url.scheme not in {"http", "https"}
            or parsed_base_url.username is not None
            or parsed_base_url.password is not None
            or parsed_base_url.query
            or parsed_base_url.fragment
        ):
            raise ValueError("Image-generation profile requires a name, model, and absolute HTTP(S) endpoint")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", api_key_env):
            raise ValueError("API key environment variable must be an environment-variable name")
        default_models = {
            "google": GOOGLE_IMAGE_DEFAULT_MODELS,
            "qianwen_cloud": QIANWEN_IMAGE_DEFAULT_MODELS,
            "bytedance": BYTEDANCE_IMAGE_DEFAULT_MODELS,
            "mlx": MLX_IMAGE_DEFAULT_MODELS,
        }[provider]
        supplied_model_ids = data.get("model_ids")
        if supplied_model_ids is None:
            try:
                existing_ids = json.loads(self.conn.execute(
                    "SELECT model_ids_json FROM image_generation_profiles WHERE id = ?", (profile_id,)
                ).fetchone()["model_ids_json"] or "[]")
            except (TypeError, json.JSONDecodeError):
                existing_ids = []
            model_ids = existing_ids if isinstance(existing_ids, list) and existing_ids else list(default_models)
        else:
            if not isinstance(supplied_model_ids, list) or len(supplied_model_ids) > 100:
                raise ValueError("Image-generation model list must contain at most 100 model IDs")
            model_ids = [str(model_id).strip() for model_id in supplied_model_ids if isinstance(model_id, str) and model_id.strip()]
        model_ids = list(dict.fromkeys(model_ids))
        if any(len(model_id) > 512 for model_id in model_ids):
            raise ValueError("Image-generation model IDs must be 512 characters or fewer")
        if model not in model_ids:
            model_ids.insert(0, model)
        timestamp = now()
        is_active = bool(data.get("is_active"))
        with self.transaction() as conn:
            if is_active:
                conn.execute("UPDATE image_generation_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            existing = conn.execute("SELECT created_at FROM image_generation_profiles WHERE id = ?", (profile_id,)).fetchone()
            conn.execute(
                """INSERT INTO image_generation_profiles
                   (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                    is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET provider=excluded.provider, name=excluded.name,
                   base_url=excluded.base_url, model=excluded.model, api_key_env=excluded.api_key_env,
                   transport_mode=excluded.transport_mode, proxy_url=excluded.proxy_url,
                   model_ids_json=excluded.model_ids_json,
                   is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, provider, name, base_url.rstrip("/"), model, api_key_env,
                 transport_mode.value, proxy_url, json.dumps(model_ids, ensure_ascii=False), int(is_active),
                 existing["created_at"] if existing else timestamp, timestamp),
            )
        return self.image_generation_profile(profile_id)

    def ensure_default_video_generation_profiles(self) -> list[dict[str, Any]]:
        from .video_generation import (
            BYTEDANCE_VIDEO_DEFAULT_BASE_URL,
            BYTEDANCE_VIDEO_DEFAULT_MODEL,
            BYTEDANCE_VIDEO_DEFAULT_MODELS,
            BYTEDANCE_VIDEO_PROFILE_ID,
            GOOGLE_VIDEO_API_KEY_ENV,
            GOOGLE_VIDEO_DEFAULT_BASE_URL,
            GOOGLE_VIDEO_DEFAULT_MODEL,
            GOOGLE_VIDEO_DEFAULT_MODELS,
            GOOGLE_VIDEO_PROFILE_ID,
            QIANWEN_VIDEO_DEFAULT_BASE_URL,
            QIANWEN_VIDEO_DEFAULT_MODEL,
            QIANWEN_VIDEO_DEFAULT_MODELS,
            QIANWEN_VIDEO_PROFILE_ID,
        )

        defaults = (
            (GOOGLE_VIDEO_PROFILE_ID, "google", "Google Gemini Omni Flash", GOOGLE_VIDEO_DEFAULT_BASE_URL, GOOGLE_VIDEO_DEFAULT_MODEL, GOOGLE_VIDEO_DEFAULT_MODELS, GOOGLE_VIDEO_API_KEY_ENV, "system"),
            (QIANWEN_VIDEO_PROFILE_ID, "qianwen_cloud", "千问云 Wan 视频生成", QIANWEN_VIDEO_DEFAULT_BASE_URL, QIANWEN_VIDEO_DEFAULT_MODEL, QIANWEN_VIDEO_DEFAULT_MODELS, None, "direct"),
            (BYTEDANCE_VIDEO_PROFILE_ID, "bytedance", "火山引擎 Seedance", BYTEDANCE_VIDEO_DEFAULT_BASE_URL, BYTEDANCE_VIDEO_DEFAULT_MODEL, BYTEDANCE_VIDEO_DEFAULT_MODELS, None, "direct"),
        )
        for profile_id, provider, name, base_url, model, model_ids, api_key_env, transport_mode in defaults:
            try:
                profile = self.video_generation_profile(profile_id)
            except KeyError:
                self.save_video_generation_profile({
                    "id": profile_id,
                    "provider": provider,
                    "name": name,
                    "base_url": base_url,
                    "model": model,
                    "model_ids": list(model_ids),
                    "api_key_env": api_key_env,
                    "transport_mode": transport_mode,
                    "proxy_url": "",
                    "is_active": False,
                })
                continue
            saved_model_ids = profile.get("model_ids", [])
            if not isinstance(saved_model_ids, list) or not saved_model_ids:
                next_model = profile["model"] if profile["model"] in model_ids else model
                next_model_ids = list(model_ids)
                if next_model not in next_model_ids:
                    next_model_ids.insert(0, next_model)
                self.save_video_generation_profile({**profile, "model": next_model, "model_ids": next_model_ids})
        self._ensure_default_profile_selection(
            "video_generation_profiles", (GOOGLE_VIDEO_PROFILE_ID, QIANWEN_VIDEO_PROFILE_ID, BYTEDANCE_VIDEO_PROFILE_ID),
        )
        return self.video_generation_profiles()

    def ensure_default_podcast_generation_profile(self) -> dict[str, Any]:
        from .podcast_generation import (
            PODCAST_GENERATION_API_KEY_ENV,
            PODCAST_GENERATION_DEFAULT_BASE_URL,
            PODCAST_GENERATION_DEFAULT_MODEL,
            PODCAST_GENERATION_DEFAULT_MODELS,
            PODCAST_GENERATION_PROFILE_ID,
            QWEN_TTS_API_KEY_ENV,
            QWEN_TTS_DEFAULT_BASE_URL,
            QWEN_TTS_DEFAULT_MODEL,
            QWEN_TTS_DEFAULT_MODELS,
            QWEN_TTS_PROFILE_ID,
        )

        try:
            profile = self.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)
        except KeyError:
            profile = self.save_podcast_generation_profile({
                "id": PODCAST_GENERATION_PROFILE_ID,
                "provider": "bytedance",
                "name": "Seed-Audio 播客生成",
                "base_url": PODCAST_GENERATION_DEFAULT_BASE_URL,
                "model": PODCAST_GENERATION_DEFAULT_MODEL,
                "model_ids": list(PODCAST_GENERATION_DEFAULT_MODELS),
                "api_key_env": PODCAST_GENERATION_API_KEY_ENV,
                "transport_mode": "direct",
                "proxy_url": "",
                "tos_bucket": "",
                "tos_prefix": "hyperagent/podcasts/",
                "is_active": False,
            })
        if not profile.get("model_ids"):
            model_ids = list(PODCAST_GENERATION_DEFAULT_MODELS)
            if profile["model"] not in model_ids:
                model_ids.insert(0, profile["model"])
            profile = self.save_podcast_generation_profile({**profile, "model_ids": model_ids})
        try:
            qwen_tts_profile = self.podcast_generation_profile(QWEN_TTS_PROFILE_ID)
        except KeyError:
            qwen_tts_profile = self.save_podcast_generation_profile({
                "id": QWEN_TTS_PROFILE_ID,
                "provider": "qwen3_tts",
                "name": "Qwen3-TTS 语音合成",
                "base_url": QWEN_TTS_DEFAULT_BASE_URL,
                "model": QWEN_TTS_DEFAULT_MODEL,
                "model_ids": list(QWEN_TTS_DEFAULT_MODELS),
                "api_key_env": QWEN_TTS_API_KEY_ENV,
                "transport_mode": "direct",
                "proxy_url": "",
                "tos_bucket": "",
                "tos_prefix": "",
                "is_active": False,
            })
        if qwen_tts_profile["base_url"].rstrip("/") == "https://strata.remindlog.com/v1":
            self.save_podcast_generation_profile({**qwen_tts_profile, "base_url": QWEN_TTS_DEFAULT_BASE_URL})
        self._ensure_default_profile_selection("podcast_generation_profiles", (PODCAST_GENERATION_PROFILE_ID,))
        return self.podcast_generation_profile(PODCAST_GENERATION_PROFILE_ID)

    @staticmethod
    def _podcast_generation_profile_from_row(row: sqlite3.Row) -> dict[str, Any]:
        profile = dict(row)
        try:
            model_ids = json.loads(profile.pop("model_ids_json", "[]") or "[]")
        except (TypeError, json.JSONDecodeError):
            model_ids = []
        if not isinstance(model_ids, list):
            model_ids = []
        selected_model = str(profile.get("model") or "").strip()
        profile["model_ids"] = list(dict.fromkeys(
            [str(value).strip() for value in model_ids if isinstance(value, str) and value.strip()]
            + ([selected_model] if selected_model else [])
        ))
        return profile

    def podcast_generation_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM podcast_generation_profiles WHERE id = ? AND provider IN ('bytedance', 'qwen3_tts')",
            (profile_id,),
        ).fetchone()
        if not row:
            raise KeyError("Podcast-generation profile not found")
        return self._podcast_generation_profile_from_row(row)

    def podcast_generation_profiles(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM podcast_generation_profiles WHERE provider IN ('bytedance', 'qwen3_tts') ORDER BY is_active DESC, name, id"
        ).fetchall()
        return [self._podcast_generation_profile_from_row(row) for row in rows]

    def active_podcast_generation_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM podcast_generation_profiles WHERE provider IN ('bytedance', 'qwen3_tts') AND is_active = 1 ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        return self._podcast_generation_profile_from_row(row) if row else None

    def activate_podcast_generation_profile(self, profile_id: str) -> dict[str, Any]:
        self.podcast_generation_profile(profile_id)
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("UPDATE podcast_generation_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            conn.execute("UPDATE podcast_generation_profiles SET is_active = 1, updated_at = ? WHERE id = ?", (timestamp, profile_id))
        return self.podcast_generation_profile(profile_id)

    def save_podcast_generation_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        from urllib.parse import urlsplit

        from .models import normalize_transport_settings
        from .podcast_generation import (
            PODCAST_GENERATION_API_KEY_ENV,
            PODCAST_GENERATION_DEFAULT_MODELS,
            PODCAST_GENERATION_PROFILE_ID,
            QWEN_TTS_API_KEY_ENV,
            QWEN_TTS_DEFAULT_MODELS,
            QWEN_TTS_PROFILE_ID,
            validate_podcast_generation_base_url,
        )

        profile_id = str(data.get("id") or PODCAST_GENERATION_PROFILE_ID).strip()
        provider = str(data.get("provider") or "bytedance").strip().lower()
        name = str(data.get("name") or "").strip()
        base_url = str(data.get("base_url") or "").strip()
        model = str(data.get("model") or "").strip()
        tos_bucket = str(data.get("tos_bucket") or "").strip()
        default_tos_prefix = "hyperagent/podcasts/" if provider == "bytedance" else ""
        tos_prefix = str(data.get("tos_prefix") or default_tos_prefix).strip()
        if tos_bucket and (
            len(tos_bucket) < 3
            or len(tos_bucket) > 63
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])", tos_bucket)
            or ".." in tos_bucket
        ):
            raise ValueError("TOS bucket name must contain 3–63 lowercase letters, digits, periods, or hyphens")
        if tos_prefix.startswith("/") or "\\" in tos_prefix or any(part in {".", ".."} for part in tos_prefix.split("/")):
            raise ValueError("TOS object prefix must be a relative path without dot segments")
        if len(tos_prefix) > 512:
            raise ValueError("TOS object prefix must be 512 characters or fewer")
        if tos_prefix and not tos_prefix.endswith("/"):
            tos_prefix += "/"
        allowed_profiles = {
            "bytedance": (PODCAST_GENERATION_PROFILE_ID, PODCAST_GENERATION_DEFAULT_MODELS, PODCAST_GENERATION_API_KEY_ENV),
            "qwen3_tts": (QWEN_TTS_PROFILE_ID, QWEN_TTS_DEFAULT_MODELS, QWEN_TTS_API_KEY_ENV),
        }
        provider_config = allowed_profiles.get(provider)
        if provider_config is None or profile_id != provider_config[0]:
            raise ValueError("Choose a supported audio-generation profile")
        if not name or not model:
            raise ValueError("Podcast-generation profile requires a name and model")
        base_url = validate_podcast_generation_base_url(base_url)
        try:
            transport_mode, proxy_url = normalize_transport_settings(
                data.get("transport_mode", "direct"), data.get("proxy_url", "")
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        supplied_ids = data.get("model_ids")
        if supplied_ids is None:
            try:
                row = self.conn.execute(
                    "SELECT model_ids_json FROM podcast_generation_profiles WHERE id = ?", (profile_id,)
                ).fetchone()
                model_ids = json.loads(row["model_ids_json"] or "[]") if row else list(provider_config[1])
            except (TypeError, json.JSONDecodeError):
                model_ids = list(provider_config[1])
        elif not isinstance(supplied_ids, list) or len(supplied_ids) > 100:
            raise ValueError("Podcast-generation model list must contain at most 100 model IDs")
        else:
            model_ids = [value.strip() for value in supplied_ids if isinstance(value, str) and value.strip()]
        model_ids = list(dict.fromkeys(model_ids))
        if not model_ids:
            raise ValueError("Podcast-generation model list cannot be empty")
        if any(len(value) > 512 for value in model_ids):
            raise ValueError("Podcast-generation model IDs must be 512 characters or fewer")
        if model not in model_ids:
            model_ids.insert(0, model)
        api_key_env = str(data.get("api_key_env") or provider_config[2]).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", api_key_env):
            raise ValueError("API key environment variable must be an environment-variable name")
        timestamp = now()
        is_active = bool(data.get("is_active"))
        with self.transaction() as conn:
            if is_active:
                conn.execute("UPDATE podcast_generation_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            existing = conn.execute(
                "SELECT created_at FROM podcast_generation_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            conn.execute(
                """INSERT INTO podcast_generation_profiles
                   (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                    tos_bucket, tos_prefix, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET provider=excluded.provider, name=excluded.name,
                   base_url=excluded.base_url, model=excluded.model, api_key_env=excluded.api_key_env,
                   transport_mode=excluded.transport_mode, proxy_url=excluded.proxy_url,
                   model_ids_json=excluded.model_ids_json, tos_bucket=excluded.tos_bucket,
                   tos_prefix=excluded.tos_prefix, is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, provider, name, base_url, model, api_key_env, transport_mode.value, proxy_url,
                 json.dumps(model_ids, ensure_ascii=False), tos_bucket, tos_prefix, int(is_active),
                 existing["created_at"] if existing else timestamp, timestamp),
            )
        self._ensure_default_profile_selection("podcast_generation_profiles", ("podcast-volcengine",))
        return self.podcast_generation_profile(profile_id)

    @staticmethod
    def _video_generation_profile_from_row(row: sqlite3.Row) -> dict[str, Any]:
        profile = dict(row)
        try:
            model_ids = json.loads(profile.pop("model_ids_json", "[]") or "[]")
        except (TypeError, json.JSONDecodeError):
            model_ids = []
        if not isinstance(model_ids, list):
            model_ids = []
        selected_model = str(profile.get("model") or "").strip()
        profile["model_ids"] = list(dict.fromkeys(
            [str(value).strip() for value in model_ids if isinstance(value, str) and value.strip()]
            + ([selected_model] if selected_model else [])
        ))
        return profile

    def video_generation_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM video_generation_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            raise KeyError("Video-generation profile not found")
        return self._video_generation_profile_from_row(row)

    def video_generation_profiles(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM video_generation_profiles ORDER BY is_active DESC, name, id"
        ).fetchall()
        return [self._video_generation_profile_from_row(row) for row in rows]

    def active_video_generation_profile(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM video_generation_profiles WHERE is_active = 1 ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        return self._video_generation_profile_from_row(row) if row else None

    def activate_video_generation_profile(self, profile_id: str) -> dict[str, Any]:
        self.video_generation_profile(profile_id)
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("UPDATE video_generation_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            conn.execute("UPDATE video_generation_profiles SET is_active = 1, updated_at = ? WHERE id = ?", (timestamp, profile_id))
        self._ensure_default_profile_selection(
            "video_generation_profiles", ("video-google", "video-qianwen-cloud", "video-bytedance"),
        )
        return self.video_generation_profile(profile_id)

    def delete_video_generation_profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.video_generation_profile(profile_id)
        if profile_id == "video-google":
            raise ValueError("The original Google video profile cannot be deleted")
        with self.transaction() as conn:
            conn.execute("DELETE FROM video_generation_profiles WHERE id = ?", (profile_id,))
            if profile["is_active"]:
                replacement = conn.execute(
                    "SELECT id FROM video_generation_profiles ORDER BY updated_at DESC, id LIMIT 1"
                ).fetchone()
                if replacement:
                    conn.execute("UPDATE video_generation_profiles SET is_active = 1 WHERE id = ?", (replacement["id"],))
        return profile

    def save_video_generation_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        from urllib.parse import urlsplit

        from .models import normalize_transport_settings
        from .video_generation import (
            BYTEDANCE_VIDEO_DEFAULT_MODELS,
            BYTEDANCE_VIDEO_PROFILE_ID,
            GOOGLE_VIDEO_API_KEY_ENV,
            GOOGLE_VIDEO_DEFAULT_MODELS,
            GOOGLE_VIDEO_PROFILE_ID,
            QIANWEN_VIDEO_DEFAULT_MODELS,
            QIANWEN_VIDEO_PROFILE_ID,
        )

        profile_id = str(data.get("id") or GOOGLE_VIDEO_PROFILE_ID).strip()
        provider = str(data.get("provider") or "google").strip().lower()
        name = str(data.get("name") or "").strip()
        base_url = str(data.get("base_url") or "").strip()
        model = str(data.get("model") or "").strip()
        api_key_env = str(data.get("api_key_env") or (
            GOOGLE_VIDEO_API_KEY_ENV if profile_id == GOOGLE_VIDEO_PROFILE_ID
            else self._profile_key_env("VIDEO", profile_id)
        )).strip()
        try:
            transport_mode, proxy_url = normalize_transport_settings(
                data.get("transport_mode", "system"), data.get("proxy_url", "")
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        expected_provider = {
            GOOGLE_VIDEO_PROFILE_ID: "google",
            QIANWEN_VIDEO_PROFILE_ID: "qianwen_cloud",
            BYTEDANCE_VIDEO_PROFILE_ID: "bytedance",
        }.get(profile_id)
        if provider == "qianwen_cloud":
            from .qianwen_cloud import normalize_qianwen_cloud_api_base_url

            base_url = normalize_qianwen_cloud_api_base_url(base_url)
        parsed_base_url = urlsplit(base_url)
        if expected_provider is None or provider != expected_provider:
            raise ValueError("Video-generation profile must match one of the three built-in providers")
        if (
            not name
            or not model
            or not parsed_base_url.netloc
            or parsed_base_url.scheme not in {"http", "https"}
            or parsed_base_url.username is not None
            or parsed_base_url.password is not None
            or parsed_base_url.query
            or parsed_base_url.fragment
        ):
            raise ValueError("Video-generation profile fields are invalid")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", api_key_env):
            raise ValueError("API key environment variable must be an environment-variable name")
        default_models = {
            "google": GOOGLE_VIDEO_DEFAULT_MODELS,
            "qianwen_cloud": QIANWEN_VIDEO_DEFAULT_MODELS,
            "bytedance": BYTEDANCE_VIDEO_DEFAULT_MODELS,
        }[provider]
        supplied_model_ids = data.get("model_ids")
        if supplied_model_ids is None:
            row = self.conn.execute(
                "SELECT model_ids_json FROM video_generation_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            try:
                existing_ids = json.loads(row["model_ids_json"] or "[]") if row else []
            except (TypeError, json.JSONDecodeError):
                existing_ids = []
            model_ids = existing_ids if isinstance(existing_ids, list) and existing_ids else list(default_models)
        else:
            if not isinstance(supplied_model_ids, list) or len(supplied_model_ids) > 100:
                raise ValueError("Video-generation model list must contain at most 100 model IDs")
            model_ids = [str(value).strip() for value in supplied_model_ids if isinstance(value, str) and value.strip()]
        model_ids = list(dict.fromkeys(model_ids))
        if any(len(value) > 512 for value in model_ids):
            raise ValueError("Video-generation model IDs must be 512 characters or fewer")
        if model not in model_ids:
            model_ids.insert(0, model)
        timestamp = now()
        is_active = bool(data.get("is_active"))
        with self.transaction() as conn:
            if is_active:
                conn.execute("UPDATE video_generation_profiles SET is_active = 0, updated_at = ?", (timestamp,))
            existing = conn.execute(
                "SELECT created_at FROM video_generation_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            conn.execute(
                """INSERT INTO video_generation_profiles
                   (id, provider, name, base_url, model, api_key_env, transport_mode, proxy_url, model_ids_json,
                    is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET provider=excluded.provider, name=excluded.name,
                   base_url=excluded.base_url, model=excluded.model, api_key_env=excluded.api_key_env,
                   transport_mode=excluded.transport_mode, proxy_url=excluded.proxy_url,
                   model_ids_json=excluded.model_ids_json,
                   is_active=excluded.is_active, updated_at=excluded.updated_at""",
                (profile_id, provider, name, base_url.rstrip("/"), model, api_key_env,
                 transport_mode.value, proxy_url, json.dumps(model_ids, ensure_ascii=False), int(is_active),
                 existing["created_at"] if existing else timestamp, timestamp),
            )
        return self.video_generation_profile(profile_id)

    def attachment_extraction_storage_keys_for_conversation(self, conversation_id: str) -> list[str]:
        return [
            row["result_storage_key"]
            for row in self.conn.execute(
                "SELECT result_storage_key FROM attachment_extractions WHERE conversation_id = ? AND result_storage_key IS NOT NULL",
                (conversation_id,),
            )
        ]

    def attachment_extraction_storage_keys_for_project(self, project_id: str) -> list[str]:
        return [
            row["result_storage_key"]
            for row in self.conn.execute(
                """SELECT extractions.result_storage_key FROM attachment_extractions AS extractions
                     JOIN conversations ON conversations.id = extractions.conversation_id
                    WHERE conversations.project_id = ? AND extractions.result_storage_key IS NOT NULL""",
                (project_id,),
            )
        ]

    def delete_draft_attachment(self, attachment_id: str, conversation_id: str) -> StoredAttachment:
        with self.transaction() as conn:
            row = conn.execute(
                """SELECT * FROM message_attachments
                     WHERE id = ? AND conversation_id = ? AND message_id IS NULL""",
                (attachment_id, conversation_id),
            ).fetchone()
            if not row:
                raise KeyError("Image attachment draft not found")
            conn.execute("DELETE FROM message_attachments WHERE id = ?", (attachment_id,))
        return self._stored_attachment(row)

    def delete_attachment(self, attachment_id: str, conversation_id: str) -> StoredAttachment:
        with self.transaction() as conn:
            row = conn.execute(
                """SELECT * FROM message_attachments
                     WHERE id = ? AND conversation_id = ?""",
                (attachment_id, conversation_id),
            ).fetchone()
            if not row:
                raise KeyError("Conversation attachment not found")
            conn.execute("DELETE FROM message_attachments WHERE id = ?", (attachment_id,))
        return self._stored_attachment(row)

    def expired_draft_attachments(self, cutoff: datetime) -> list[StoredAttachment]:
        rows = self.conn.execute(
            """SELECT * FROM message_attachments
                 WHERE message_id IS NULL AND created_at < ?""",
            (cutoff.isoformat(),),
        ).fetchall()
        referenced = {
            attachment_id
            for row in self.conn.execute("SELECT payload_json FROM queued_input_drafts")
            for attachment_id in json.loads(row["payload_json"]).get("attachment_ids", [])
        }
        return [self._stored_attachment(row) for row in rows if row["id"] not in referenced]

    def delete_attachments(self, attachment_ids: list[str]) -> None:
        if not attachment_ids:
            return
        placeholders = ", ".join("?" for _ in attachment_ids)
        with self.transaction() as conn:
            conn.execute(f"DELETE FROM message_attachments WHERE id IN ({placeholders}) AND message_id IS NULL", attachment_ids)

    def existing_attachment_ids(self, attachment_ids: tuple[str, ...]) -> set[str]:
        """Check a run's delivered IDs in batches without loading unrelated attachments."""
        existing: set[str] = set()
        for offset in range(0, len(attachment_ids), 500):
            batch = attachment_ids[offset:offset + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = self.conn.execute(f"SELECT id FROM message_attachments WHERE id IN ({placeholders})", batch)
            existing.update(row["id"] for row in rows)
        return existing

    def attachments_for_run(self, run_id: str) -> list[StoredAttachment]:
        rows = self.conn.execute(
            """SELECT attachments.*
                 FROM message_attachments AS attachments
                 JOIN messages ON messages.id = attachments.message_id
                WHERE messages.run_id = ?
                ORDER BY messages.created_at, messages.id, attachments.created_at, attachments.id""",
            (run_id,),
        )
        return [self._stored_attachment(row) for row in rows]

    def attachments_for_conversation(self, conversation_id: str) -> list[StoredAttachment]:
        rows = self.conn.execute(
            """SELECT * FROM message_attachments
                 WHERE conversation_id = ? AND message_id IS NOT NULL
                 ORDER BY created_at, id""",
            (conversation_id,),
        )
        return [self._stored_attachment(row) for row in rows]

    def attachment_storage_keys_for_conversation(self, conversation_id: str) -> list[str]:
        return [
            row["storage_key"]
            for row in self.conn.execute("SELECT storage_key FROM message_attachments WHERE conversation_id = ?", (conversation_id,))
        ]

    def attachment_storage_keys_for_project(self, project_id: str) -> list[str]:
        return [
            row["storage_key"]
            for row in self.conn.execute(
                """SELECT attachments.storage_key
                     FROM message_attachments AS attachments
                     JOIN conversations ON conversations.id = attachments.conversation_id
                    WHERE conversations.project_id = ?""",
                (project_id,),
            )
        ]

    def _message_attachments(self, message_ids: list[str]) -> dict[str, list[Any]]:
        if not message_ids:
            return {}
        placeholders = ", ".join("?" for _ in message_ids)
        grouped: dict[str, list[Any]] = {}
        for row in self.conn.execute(
            f"SELECT * FROM message_attachments WHERE message_id IN ({placeholders}) ORDER BY created_at, id",
            message_ids,
        ):
            if row["message_id"]:
                grouped.setdefault(row["message_id"], []).append(self._stored_attachment(row).descriptor())
        return grouped

    def run_input_messages(self, run_id: str) -> list[Message]:
        """Return all user inputs for a Run, including single-message legacy Runs."""

        rows = list(self.conn.execute(
            """SELECT messages.*,
                      im_message_sources.provider AS source_provider,
                      im_message_sources.subject_type AS source_subject_type,
                      im_message_sources.subject_id AS source_subject_id,
                      im_message_sources.source_json AS source_metadata_json
               FROM messages JOIN runs ON runs.id = ?
               LEFT JOIN im_message_sources ON im_message_sources.message_id = messages.id
               WHERE messages.role = ? AND messages.state <> 'discarded'
                 AND (messages.run_id = runs.id OR messages.id = runs.trigger_message_id)
                 AND NOT EXISTS (
                     SELECT 1 FROM run_interjections
                      WHERE run_interjections.message_id = messages.id
                        AND run_interjections.status IN ('pending', 'claimed', 'applied')
                 )
               ORDER BY messages.created_at, messages.id""",
            (run_id, MessageRole.USER),
        ))
        attachments_by_message = self._message_attachments([row["id"] for row in rows])
        return [self._message(row, attachments_by_message.get(row["id"], [])) for row in rows]

    def next_queued_run(self, conversation_id: str) -> Run | None:
        row = self.conn.execute(
            """SELECT * FROM runs
                 WHERE conversation_id = ? AND status = ?
                   AND EXISTS (
                       SELECT 1 FROM messages
                        WHERE messages.role = 'user' AND messages.state <> 'discarded'
                          AND (messages.run_id = runs.id OR messages.id = runs.trigger_message_id)
                          AND NOT EXISTS (
                              SELECT 1 FROM run_interjections
                               WHERE run_interjections.message_id = messages.id
                                 AND run_interjections.status IN ('pending', 'claimed', 'applied')
                          )
                   )
                 ORDER BY sequence ASC LIMIT 1""",
            (conversation_id, RunStatus.QUEUED),
        ).fetchone()
        return self._run(row) if row else None

    def queued_runs(self, conversation_id: str) -> list[Run]:
        rows = self.conn.execute(
            """SELECT * FROM runs
                 WHERE conversation_id = ? AND status = ?
                   AND EXISTS (
                       SELECT 1 FROM messages
                        WHERE messages.role = 'user' AND messages.state <> 'discarded'
                          AND (messages.run_id = runs.id OR messages.id = runs.trigger_message_id)
                          AND NOT EXISTS (
                              SELECT 1 FROM run_interjections
                               WHERE run_interjections.message_id = messages.id
                                 AND run_interjections.status IN ('pending', 'claimed', 'applied')
                          )
                   )
                 ORDER BY sequence ASC""",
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
            cursor = conn.execute(sql, params)
            if cursor.rowcount == 1 and terminal:
                conn.execute(
                    "UPDATE approvals SET status = ?, decision = ?, decided_at = ? WHERE run_id = ? AND status = 'pending'",
                    (ApprovalStatus.REJECTED, status.value, timestamp, run_id),
                )
        return self.run(run_id)

    def add_event(self, run_id: str, kind: str, payload: dict[str, Any]) -> None:
        with self.transaction() as conn:
            sequence = conn.execute("SELECT COALESCE(MAX(sequence), 0) + 1 FROM events WHERE run_id = ?", (run_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO events (id, run_id, sequence, kind, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?, ?)",
                (uid(), run_id, sequence, kind, json.dumps(payload), now()),
            )
        self._wake_run_event_waiters(run_id)

    def subscribe_run_events(self, run_id: str) -> tuple[asyncio.AbstractEventLoop, asyncio.Event]:
        """Register a loop-local wake signal for durable Run event changes."""
        subscription = (asyncio.get_running_loop(), asyncio.Event())
        with self._event_waiters_lock:
            self._event_waiters.setdefault(run_id, set()).add(subscription)
        return subscription

    def unsubscribe_run_events(
        self,
        run_id: str,
        subscription: tuple[asyncio.AbstractEventLoop, asyncio.Event],
    ) -> None:
        with self._event_waiters_lock:
            waiters = self._event_waiters.get(run_id)
            if waiters is None:
                return
            waiters.discard(subscription)
            if not waiters:
                self._event_waiters.pop(run_id, None)

    def _wake_run_event_waiters(self, run_id: str) -> None:
        with self._event_waiters_lock:
            waiters = tuple(self._event_waiters.get(run_id, ()))
        stale_waiters = []
        for loop, event in waiters:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                stale_waiters.append((loop, event))
        if stale_waiters:
            with self._event_waiters_lock:
                remaining = self._event_waiters.get(run_id)
                if remaining is not None:
                    remaining.difference_update(stale_waiters)
                    if not remaining:
                        self._event_waiters.pop(run_id, None)

    def im_channel_configurations(self, provider: str | None = None) -> list[dict[str, Any]]:
        """Read App-owned IM configuration; credentials remain in LocalEnvStore."""

        if provider:
            rows = self.conn.execute(
                "SELECT * FROM im_channel_configurations WHERE provider = ? ORDER BY created_at, id",
                (provider,),
            )
        else:
            rows = self.conn.execute(
                "SELECT * FROM im_channel_configurations ORDER BY provider, created_at, id",
            )
        return [
            {
                "id": row["id"],
                "provider": row["provider"],
                "channel_id": row["channel_id"],
                "enabled": bool(row["enabled"]),
                "configuration": json.loads(row["configuration_json"] or "{}"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def im_channel_configuration(self, provider: str, channel_id: str) -> dict[str, Any] | None:
        rows = self.im_channel_configurations(provider)
        return next((row for row in rows if row["channel_id"] == channel_id), None)

    def save_im_channel_configuration(
        self,
        *,
        configuration_id: str,
        provider: str,
        channel_id: str,
        enabled: bool,
        configuration: dict[str, Any],
    ) -> dict[str, Any]:
        """Create or replace one secret-free channel configuration atomically."""

        timestamp = now()
        encoded = json.dumps(configuration, sort_keys=True, ensure_ascii=True)
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM im_channel_configurations WHERE provider = ? AND channel_id = ?",
                (provider, channel_id),
            ).fetchone()
            if existing and existing["id"] != configuration_id:
                raise ValueError("An IM channel with this ID already exists")
            app_id = str(configuration.get("app_id") or "").strip()
            if app_id:
                for row in conn.execute(
                    "SELECT id, configuration_json FROM im_channel_configurations WHERE provider = ?",
                    (provider,),
                ):
                    if row["id"] == configuration_id:
                        continue
                    saved_configuration = json.loads(row["configuration_json"] or "{}")
                    if str(saved_configuration.get("app_id") or "").strip() == app_id:
                        raise ValueError("An IM channel with this app_id already exists")
            conn.execute(
                """INSERT INTO im_channel_configurations
                   (id, provider, channel_id, enabled, configuration_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(provider, channel_id) DO UPDATE SET
                     enabled = excluded.enabled,
                     configuration_json = excluded.configuration_json,
                     updated_at = excluded.updated_at""",
                (configuration_id, provider, channel_id, int(enabled), encoded, timestamp, timestamp),
            )
        saved = self.im_channel_configuration(provider, channel_id)
        if saved is None:
            raise RuntimeError("IM channel configuration was not saved")
        return saved

    def delete_im_channel_configuration(self, provider: str, channel_id: str) -> dict[str, Any] | None:
        """Delete one persisted channel configuration and return its previous value."""

        previous = self.im_channel_configuration(provider, channel_id)
        if previous is None:
            return None
        with self.transaction() as conn:
            conn.execute(
                "DELETE FROM im_channel_configurations WHERE provider = ? AND channel_id = ?",
                (provider, channel_id),
            )
        return previous

    def im_persisted_bindings(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT endpoint_key, provider, channel_id, channel_name, subject_type, subject_id, display_name, conversation_id, bound_at, updated_at "
            "FROM im_persisted_bindings ORDER BY updated_at, endpoint_key"
        )
        return [dict(row) for row in rows]

    def replace_im_persisted_bindings(self, bindings: list[dict[str, Any]]) -> None:
        timestamp = now()
        with self.transaction() as conn:
            conn.execute("DELETE FROM im_persisted_bindings")
            conn.executemany(
                """INSERT INTO im_persisted_bindings
                   (endpoint_key, provider, channel_id, channel_name, subject_type, subject_id,
                    display_name, conversation_id, bound_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        binding["endpoint_key"], binding["provider"], binding["channel_id"],
                        binding.get("channel_name"), binding["subject_type"], binding["subject_id"],
                        binding.get("display_name"), binding["conversation_id"], binding["bound_at"], timestamp,
                    )
                    for binding in bindings
                ],
            )

    def clear_im_persisted_bindings(self) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM im_persisted_bindings")

    def record_im_delivery(
        self, *, delivery_key: str, run_id: str, conversation_id: str, endpoint_key: str,
        generation: int, kind: str, status: str, error: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO im_delivery_receipts
                   (id, delivery_key, run_id, conversation_id, endpoint_key, generation, kind, status, error, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (uid(), delivery_key, run_id, conversation_id, endpoint_key, generation, kind, status, error, now()),
            )

    def claim_im_delivery(
        self, *, delivery_key: str, run_id: str, conversation_id: str, endpoint_key: str,
        generation: int, kind: str, endpoint: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        """Atomically reserve one delivery key before calling an external platform."""

        timestamp = now()
        with self.transaction() as conn:
            cursor = conn.execute(
                """INSERT OR IGNORE INTO im_delivery_receipts
                   (id, delivery_key, run_id, conversation_id, endpoint_key, generation, kind, status, error, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?)""",
                (uid(), delivery_key, run_id, conversation_id, endpoint_key, generation, kind, now()),
            )
            if cursor.rowcount == 1:
                conn.execute(
                    """UPDATE im_delivery_receipts
                          SET endpoint_json = ?, payload_json = ?, updated_at = ?
                        WHERE delivery_key = ?""",
                    (
                        json.dumps(endpoint or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                        json.dumps(payload or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                        timestamp,
                        delivery_key,
                    ),
                )
            return cursor.rowcount == 1

    def start_im_delivery(self, delivery_key: str) -> bool:
        """Move one claimed delivery into its in-flight state exactly once per attempt."""

        timestamp = now()
        with self.transaction() as conn:
            cursor = conn.execute(
                """UPDATE im_delivery_receipts
                      SET status = 'sending', attempts = attempts + 1, updated_at = ?, error = NULL
                    WHERE delivery_key = ? AND status IN ('pending', 'sending', 'failed')""",
                (timestamp, delivery_key),
            )
            return cursor.rowcount == 1

    def pending_im_deliveries(self) -> list[dict[str, Any]]:
        """Return deliveries whose external send was not durably finalized."""

        timestamp = now()
        rows = self.conn.execute(
            """SELECT * FROM im_delivery_receipts
                WHERE status IN ('pending', 'sending')
                   OR (status = 'failed' AND attempts < 5
                       AND (next_attempt_at IS NULL OR next_attempt_at <= ?))
                ORDER BY created_at, id""",
            (timestamp,),
        )
        return [dict(row) for row in rows]

    def schedule_im_delivery_retry(self, delivery_key: str, error: str | None, delay_seconds: int) -> bool:
        """Keep a failed receipt visible while scheduling a bounded retry."""

        timestamp = datetime.now(UTC)
        next_attempt = timestamp + timedelta(seconds=max(1, delay_seconds))
        with self.transaction() as conn:
            cursor = conn.execute(
                """UPDATE im_delivery_receipts
                      SET status = 'failed', error = ?, updated_at = ?, next_attempt_at = ?
                    WHERE delivery_key = ? AND status = 'failed' AND attempts < 5""",
                (error, timestamp.isoformat(), next_attempt.isoformat(), delivery_key),
            )
            return cursor.rowcount == 1

    def im_delivery_attempts(self, delivery_key: str) -> int:
        row = self.conn.execute(
            "SELECT attempts FROM im_delivery_receipts WHERE delivery_key = ?",
            (delivery_key,),
        ).fetchone()
        return int(row["attempts"]) if row is not None else 0

    def invalidate_im_deliveries(self, endpoint_key: str, generation: int, reason: str) -> int:
        """Invalidate queued deliveries from a binding generation that was removed."""

        timestamp = now()
        with self.transaction() as conn:
            cursor = conn.execute(
                """UPDATE im_delivery_receipts
                      SET status = 'skipped_unbound', error = ?, updated_at = ?, next_attempt_at = NULL
                    WHERE endpoint_key = ? AND generation = ?
                      AND status IN ('pending', 'sending', 'failed')""",
                (reason, timestamp, endpoint_key, generation),
            )
            return cursor.rowcount

    def finalize_im_delivery(
        self, delivery_key: str, status: str, error: str | None = None,
    ) -> None:
        timestamp = now()
        with self.transaction() as conn:
            conn.execute(
                """UPDATE im_delivery_receipts
                          SET status = ?, error = ?, updated_at = ?,
                          sent_at = CASE WHEN ? = 'delivered' THEN COALESCE(sent_at, ?) ELSE sent_at END,
                          next_attempt_at = CASE WHEN ? = 'delivered' THEN NULL ELSE next_attempt_at END
                    WHERE delivery_key = ? AND status IN ('pending', 'sending')""",
                (status, error, timestamp, status, timestamp, status, delivery_key),
            )

    def im_delivery_exists(self, delivery_key: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM im_delivery_receipts WHERE delivery_key = ?",
            (delivery_key,),
        ).fetchone() is not None

    def record_im_approval_decision(
        self, approval_id: str, endpoint_key: str, actor_id: str, decision: str,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO im_approval_audit (id, approval_id, endpoint_key, actor_id, decision, decided_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (uid(), approval_id, endpoint_key, actor_id, decision, now()),
            )

    def record_im_approval_card(
        self, approval_id: str, provider: str, channel_id: str, endpoint_key: str,
        subject_type: str, subject_id: str, message_id: str, card_correlation_id: str,
    ) -> None:
        timestamp = now()
        with self.transaction() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO im_approval_cards
                   (id, approval_id, provider, channel_id, endpoint_key, subject_type,
                    subject_id, message_id, card_correlation_id, status, attempts,
                    last_error, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, NULL, ?, ?)""",
                (uid(), approval_id, provider, channel_id, endpoint_key, subject_type,
                 subject_id, message_id, card_correlation_id, timestamp, timestamp),
            )

    def im_approval_cards(self, approval_id: str, *, include_resolved: bool = False) -> list[dict[str, Any]]:
        where = "" if include_resolved else " AND status != 'resolved'"
        rows = self.conn.execute(
            f"""SELECT * FROM im_approval_cards
                WHERE approval_id = ?{where}
                ORDER BY created_at, id""",
            (approval_id,),
        )
        return [dict(row) for row in rows]

    def resolved_im_approval_syncs(self) -> list[tuple[str, str]]:
        rows = self.conn.execute(
            """SELECT DISTINCT c.approval_id, a.decision
                 FROM im_approval_cards c
                 JOIN approvals a ON a.id = c.approval_id
                WHERE c.status != 'resolved' AND a.status != 'pending' AND a.decision IS NOT NULL""",
        )
        return [(str(row["approval_id"]), str(row["decision"])) for row in rows]

    def update_im_approval_card(
        self, card_id: str, status: str, *, decision: str | None = None,
        error: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """UPDATE im_approval_cards
                      SET status = ?, decision = COALESCE(?, decision),
                          attempts = attempts + 1, last_error = ?, updated_at = ?
                    WHERE id = ?""",
                (status, decision, error, now(), card_id),
            )

    def im_delivery_receipts(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT delivery_key, conversation_id, endpoint_key, generation, kind, status, error,
                      attempts, next_attempt_at, sent_at, updated_at, created_at
               FROM im_delivery_receipts WHERE run_id = ? ORDER BY created_at, id""",
            (run_id,),
        )
        return [dict(row) for row in rows]

    def im_delivery_metrics(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT status, COUNT(*) AS count, COALESCE(MAX(attempts), 0) AS max_attempts
                 FROM im_delivery_receipts
                GROUP BY status
                ORDER BY status""",
        )
        return [dict(row) for row in rows]

    def im_delivery_error_categories(self) -> dict[str, int]:
        rows = self.conn.execute(
            """SELECT error, COUNT(*) AS count
                 FROM im_delivery_receipts
                WHERE error LIKE 'category=% %'
                GROUP BY error""",
        )
        categories: dict[str, int] = {}
        for row in rows:
            error = str(row["error"] or "")
            category = error.split(" ", 1)[0].removeprefix("category=")
            if category:
                categories[category] = categories.get(category, 0) + int(row["count"])
        return categories

    def latest_model_usage(self, conversation_id: str) -> dict[str, Any] | None:
        """Return the latest provider token usage captured after the last compaction."""

        row = self.conn.execute(
            """WITH latest_compaction AS (
                 SELECT MAX(created_at) AS created_at
                   FROM compactions
                  WHERE conversation_id = ?
               )
               SELECT events.payload_json
               FROM events
               JOIN runs ON runs.id = events.run_id
               CROSS JOIN latest_compaction
               WHERE runs.conversation_id = ?
                 AND events.kind = 'model_usage'
                 AND json_extract(events.payload_json, '$.agent_role') = 'parent'
                 AND (
                   latest_compaction.created_at IS NULL
                   OR events.occurred_at > latest_compaction.created_at
                 )
               ORDER BY runs.sequence DESC, events.sequence DESC
               LIMIT 1""",
            (conversation_id, conversation_id),
        ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["payload_json"])
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def prune_terminal_assistant_deltas(self, *, max_age: timedelta = timedelta(days=1)) -> int:
        """Compact old stream chunks into durable text segments without losing order."""

        cutoff = (datetime.now(UTC) - max_age).isoformat()
        terminal = (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED)
        placeholders = ", ".join("?" for _ in terminal)
        with self.transaction() as conn:
            run_rows = conn.execute(
                f"""SELECT DISTINCT events.run_id
                    FROM events
                    JOIN runs ON runs.id = events.run_id
                    WHERE events.kind = 'assistant_delta'
                      AND runs.status IN ({placeholders})
                      AND runs.finished_at IS NOT NULL
                      AND runs.finished_at <= ?""",
                (*terminal, cutoff),
            ).fetchall()
            compacted = 0
            for run_row in run_rows:
                rows = conn.execute(
                    "SELECT id, sequence, kind, payload_json FROM events WHERE run_id = ? ORDER BY sequence",
                    (run_row["run_id"],),
                ).fetchall()
                group: list[Any] = []

                def compact_group() -> None:
                    nonlocal compacted, group
                    if not group:
                        return
                    text = ""
                    model_call_id = None
                    for row in group:
                        try:
                            payload = json.loads(row["payload_json"])
                        except json.JSONDecodeError:
                            payload = {}
                        if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                            text += payload["text"]
                        if model_call_id is None and isinstance(payload, dict):
                            candidate = payload.get("model_call_id")
                            if isinstance(candidate, str):
                                model_call_id = candidate
                    first, *rest = group
                    if text:
                        compacted_payload = {"text": text, "compacted": True}
                        if model_call_id is not None:
                            compacted_payload["model_call_id"] = model_call_id
                        conn.execute(
                            "UPDATE events SET kind = 'assistant.segment', payload_json = ? WHERE id = ?",
                            (json.dumps(compacted_payload), first["id"]),
                        )
                    else:
                        conn.execute("DELETE FROM events WHERE id = ?", (first["id"],))
                    if rest:
                        conn.executemany("DELETE FROM events WHERE id = ?", ((row["id"],) for row in rest))
                    compacted += len(group)
                    group = []

                for row in rows:
                    if row["kind"] == "assistant_delta":
                        try:
                            payload = json.loads(row["payload_json"])
                        except json.JSONDecodeError:
                            payload = {}
                        model_call_id = payload.get("model_call_id") if isinstance(payload, dict) else None
                        if group:
                            try:
                                previous_payload = json.loads(group[-1]["payload_json"])
                            except json.JSONDecodeError:
                                previous_payload = {}
                            previous_model_call_id = (
                                previous_payload.get("model_call_id")
                                if isinstance(previous_payload, dict)
                                else None
                            )
                            if previous_model_call_id != model_call_id:
                                compact_group()
                        group.append(row)
                    else:
                        compact_group()
                compact_group()
        return compacted

    def reconcile_terminal_pending_approvals(self) -> int:
        """Close approvals that can no longer be decided because their Run is terminal."""

        terminal = (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED)
        placeholders = ", ".join("?" for _ in terminal)
        timestamp = now()
        with self.transaction() as conn:
            cursor = conn.execute(
                f"""UPDATE approvals
                   SET status = ?, decision = COALESCE(decision, 'run_terminal'), decided_at = COALESCE(decided_at, ?)
                   WHERE status = 'pending'
                     AND run_id IN (SELECT id FROM runs WHERE status IN ({placeholders}))""",
                (ApprovalStatus.REJECTED, timestamp, *terminal),
            )
        return cursor.rowcount

    def events_for_run(self, run_id: str) -> list[tuple[str, dict[str, Any]]]:
        rows = self.conn.execute("SELECT kind, payload_json FROM events WHERE run_id = ? ORDER BY sequence", (run_id,))
        return [(row["kind"], json.loads(row["payload_json"])) for row in rows]

    def side_effect_event_count_for_run(self, run_id: str) -> int:
        row = self.conn.execute(
            """SELECT COUNT(*) AS count FROM events
               WHERE run_id = ?
                 AND kind IN ('tool.started', 'tool.completed', 'tool.failed', 'approval_required', 'approval_resolved', 'vision_input_rejected')""",
            (run_id,),
        ).fetchone()
        return int(row["count"] if row else 0)

    def reasoning_event_count_for_run(self, run_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS count FROM events WHERE run_id = ? AND kind = 'assistant_reasoning'",
            (run_id,),
        ).fetchone()
        return int(row["count"] if row else 0)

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
            rows = conn.execute(f"SELECT id, status, trigger_message_id FROM runs WHERE status IN ({placeholders})", tuple(active)).fetchall()
            if rows:
                logger.warning("Interrupting %d incomplete runs from previous Runtime session", len(rows))
            timestamp = now()
            interrupted_run_ids = [row["id"] for row in rows]
            interrupted_sources = []
            if interrupted_run_ids:
                run_placeholders = ", ".join("?" for _ in interrupted_run_ids)
                interrupted_sources = [
                    row["source_run_id"]
                    for row in conn.execute(
                        f"""SELECT DISTINCT source_run_id FROM run_interjections
                             WHERE target_run_id IN ({run_placeholders}) AND status IN ('pending', 'claimed')""",
                        interrupted_run_ids,
                    )
                ]
            conn.execute(
                f"UPDATE runs SET status = ?, finished_at = ?, error_code = ?, error_message = ? WHERE status IN ({placeholders})",
                (RunStatus.INTERRUPTED, timestamp, "runtime_restarted", message, *active),
            )
            conn.execute(
                """UPDATE run_interjections SET status = 'failed'
                     WHERE target_run_id IN (
                         SELECT id FROM runs WHERE status = ? AND error_code = 'runtime_restarted'
                     ) AND status IN ('pending', 'claimed')""",
                (RunStatus.INTERRUPTED,),
            )
            for run_id in interrupted_run_ids:
                self._release_direct_interjections_to_queue(conn, run_id)
            for source_run_id in interrupted_sources:
                conn.execute(
                    """UPDATE runs SET status = ?, error_code = NULL, error_message = NULL, finished_at = NULL
                         WHERE id = ? AND status = ? AND error_code = 'input_interjected'""",
                    (RunStatus.QUEUED, source_run_id, RunStatus.INTERRUPTED),
                )
            for run_row in rows:
                if run_row["status"] != RunStatus.QUEUED:
                    continue
                queued_messages = conn.execute(
                    """SELECT id FROM messages
                         WHERE role = 'user' AND state <> 'discarded'
                           AND (run_id = ? OR id = ?)
                         ORDER BY created_at, id""",
                    (run_row["id"], run_row["trigger_message_id"]),
                ).fetchall()
                for message_row in queued_messages:
                    existing = conn.execute(
                        "SELECT 1 FROM run_interjections WHERE message_id = ?",
                        (message_row["id"],),
                    ).fetchone()
                    if existing:
                        continue
                    sequence = conn.execute(
                        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM run_interjections WHERE target_run_id = ?",
                        (run_row["id"],),
                    ).fetchone()[0]
                    conn.execute(
                        """INSERT INTO run_interjections
                           (message_id, source_run_id, target_run_id, sequence, status, created_at, applied_at)
                           VALUES (?, ?, ?, ?, 'failed', ?, NULL)""",
                        (message_row["id"], run_row["id"], run_row["id"], sequence, timestamp),
                    )
            conn.execute(
                """UPDATE run_interjection_windows SET accepting = 0, updated_at = ?
                     WHERE run_id IN (
                         SELECT id FROM runs WHERE status = ? AND error_code = 'runtime_restarted'
                     )""",
                (timestamp, RunStatus.INTERRUPTED),
            )
            conn.execute(
                f"""UPDATE approvals
                   SET status = ?, decision = ?, decided_at = ?
                   WHERE status = 'pending'
                     AND run_id IN (SELECT id FROM runs WHERE status = ? AND error_code = ?)""",
                (ApprovalStatus.REJECTED, "runtime_restarted", timestamp, RunStatus.INTERRUPTED, "runtime_restarted"),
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

        note = "The Run was cancelled by the user"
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

    def prune_terminal_reasoning(self, *, max_age: timedelta = timedelta(days=1)) -> int:
        """Drop reasoning of old finished Runs.

        Unlike assistant text, reasoning has no durable counterpart to compact
        into: it is model scratch that only decorates the process view. Old Runs
        therefore release it rather than keep it forever.
        """

        cutoff = (datetime.now(UTC) - max_age).isoformat()
        terminal = (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED)
        placeholders = ", ".join("?" for _ in terminal)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"""DELETE FROM events
                    WHERE kind = 'assistant_reasoning'
                      AND run_id IN (
                        SELECT id FROM runs
                        WHERE status IN ({placeholders})
                          AND finished_at IS NOT NULL
                          AND finished_at < ?
                      )""",
                (*terminal, cutoff),
            )
            return cursor.rowcount or 0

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

    def schedule_runs(self, conversation_id: str, limit: int = 10) -> list[Run]:
        """The newest Runs of one task's conversation — the task's own run record.

        Every occurrence lands in the task's chat, so the existing Run table already
        is the history; no per-occurrence rows are needed to show it.
        """

        rows = self.conn.execute(
            "SELECT id FROM runs WHERE conversation_id = ? ORDER BY sequence DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
        return [self.run(row["id"]) for row in rows]

    def active_run_for_conversation(self, conversation_id: str) -> Run | None:
        """The Run still occupying a conversation, if any.

        A scheduled task skips its occurrence instead of joining the queue, so this
        answers "is the previous round still going?" without touching Run state.
        """

        placeholders = ", ".join("?" for _ in _ACTIVE_RUN_STATUSES)
        row = self.conn.execute(
            f"""SELECT id FROM runs WHERE conversation_id = ? AND status IN ({placeholders})
                ORDER BY sequence DESC LIMIT 1""",
            (conversation_id, *_ACTIVE_RUN_STATUSES),
        ).fetchone()
        return self.run(row["id"]) if row else None

    def schedule(self, schedule_id: str) -> Schedule:
        row = self.conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise KeyError("Scheduled task not found")
        return self._schedule_from_row(row)

    def schedules(self, project_id: str | None = None) -> list[Schedule]:
        if project_id is None:
            rows = self.conn.execute("SELECT * FROM schedules ORDER BY created_at, id").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM schedules WHERE project_id = ? ORDER BY created_at, id",
                (project_id,),
            ).fetchall()
        return [self._schedule_from_row(row) for row in rows]

    def schedule_for_conversation(self, conversation_id: str) -> Schedule | None:
        """The task attached to a chat, or None.

        A chat holds at most one task: its marker, its run record and the context its Runs
        build on all belong to one schedule, and two would blur all three.
        """

        row = self.conn.execute(
            "SELECT * FROM schedules WHERE conversation_id = ? ORDER BY created_at, id LIMIT 1",
            (conversation_id,),
        ).fetchone()
        return self._schedule_from_row(row) if row else None

    def due_schedules(self, now_iso: str) -> list[Schedule]:
        """Enabled tasks whose next occurrence has arrived, oldest first."""

        rows = self.conn.execute(
            "SELECT * FROM schedules WHERE enabled = 1 AND next_run_at <= ? ORDER BY next_run_at, id",
            (now_iso,),
        ).fetchall()
        return [self._schedule_from_row(row) for row in rows]

    @classmethod
    def validate_schedule_fields(
        cls,
        *,
        name: str,
        prompt: str,
        cron: str,
        timezone: str,
        capability_refs: tuple[str, ...] = (),
        agent_mode: str | None = None,
        skill_ref: str | None = None,
    ) -> tuple[str, str, str, str, list[str], str | None, str | None]:
        """Normalize one task's fields without writing anything.

        Exposed so a caller can reject a task *before* creating the chat it would
        run in, which keeps a validation failure from leaving an orphan chat.
        """

        return (
            cls._schedule_name(name),
            cls._schedule_prompt(prompt),
            cls._schedule_cron(cron),
            cls._schedule_timezone(timezone),
            cls._schedule_capability_refs(capability_refs),
            cls._schedule_agent_mode(agent_mode, capability_refs),
            cls._schedule_skill_ref(skill_ref),
        )

    @staticmethod
    def _project_schedule_count(conn: sqlite3.Connection, project_id: str) -> int:
        return int(
            conn.execute("SELECT COUNT(*) FROM schedules WHERE project_id = ?", (project_id,)).fetchone()[0]
        )

    @classmethod
    def _require_schedule_capacity(cls, count: int) -> None:
        if count >= MAX_SCHEDULES_PER_PROJECT:
            raise ValueError(f"A project can hold at most {MAX_SCHEDULES_PER_PROJECT} scheduled tasks")

    def assert_schedule_capacity(self, project_id: str) -> None:
        """Check a project's task count before the caller builds the chat for a new task.

        The insert checks again inside its transaction, which stays the authority; this
        exists so a rejected create does not leave an empty chat behind.
        """

        self.project(project_id)
        self._require_schedule_capacity(self._project_schedule_count(self.conn, project_id))

    def create_schedule(
        self,
        *,
        project_id: str,
        conversation_id: str,
        name: str,
        prompt: str,
        cron: str,
        timezone: str,
        next_run_at: str,
        enabled: bool = True,
        catch_up: bool = True,
        capability_refs: tuple[str, ...] = (),
        agent_mode: str | None = None,
        skill_ref: str | None = None,
    ) -> Schedule:
        """Persist one scheduled task. The caller parses `cron` and computes `next_run_at`."""

        (
            name,
            prompt,
            cron,
            timezone,
            refs,
            normalized_agent_mode,
            normalized_skill_ref,
        ) = self.validate_schedule_fields(
            name=name,
            prompt=prompt,
            cron=cron,
            timezone=timezone,
            capability_refs=capability_refs,
            agent_mode=agent_mode,
            skill_ref=skill_ref,
        )
        self.project(project_id)
        conversation = self.conversation_summary(conversation_id)
        if conversation.project_id != project_id:
            raise ValueError("A scheduled task must run in a chat of its own project")
        schedule_id, timestamp = uid(), now()
        with self.transaction() as conn:
            if conn.execute("SELECT 1 FROM schedules WHERE conversation_id = ?", (conversation_id,)).fetchone():
                raise ValueError("This chat already has a scheduled task")
            self._require_schedule_capacity(self._project_schedule_count(conn, project_id))
            conn.execute(
                "INSERT INTO schedules (id, project_id, conversation_id, name, prompt, cron, timezone, enabled, catch_up, capability_refs_json, agent_mode, skill_ref, next_run_at, last_run_at, last_run_id, last_status, last_error, consecutive_failures, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 0, ?, ?)",
                (
                    schedule_id,
                    project_id,
                    conversation_id,
                    name,
                    prompt,
                    cron,
                    timezone,
                    int(bool(enabled)),
                    int(bool(catch_up)),
                    json.dumps(refs),
                    normalized_agent_mode,
                    normalized_skill_ref,
                    next_run_at,
                    timestamp,
                    timestamp,
                ),
            )
        return self.schedule(schedule_id)

    def update_schedule(
        self,
        schedule_id: str,
        *,
        name: str | None = None,
        prompt: str | None = None,
        cron: str | None = None,
        timezone: str | None = None,
        enabled: bool | None = None,
        catch_up: bool | None = None,
        capability_refs: tuple[str, ...] | None = None,
        agent_mode: str | None = None,
        clear_agent_mode: bool = False,
        skill_ref: str | None = None,
        next_run_at: str | None = None,
    ) -> Schedule:
        """Edit a task; every argument defaults to "leave unchanged"."""

        assignments: list[str] = []
        values: list[Any] = []

        def assign(column: str, value: Any) -> None:
            assignments.append(f"{column} = ?")
            values.append(value)

        if name is not None:
            assign("name", self._schedule_name(name))
        if prompt is not None:
            assign("prompt", self._schedule_prompt(prompt))
        if cron is not None:
            assign("cron", self._schedule_cron(cron))
        if timezone is not None:
            assign("timezone", self._schedule_timezone(timezone))
        if enabled is not None:
            assign("enabled", int(bool(enabled)))
        if catch_up is not None:
            assign("catch_up", int(bool(catch_up)))
        if capability_refs is not None:
            assign("capability_refs_json", json.dumps(self._schedule_capability_refs(capability_refs)))
        if capability_refs is not None or agent_mode is not None or clear_agent_mode:
            current = self.schedule(schedule_id)
            refs = self._schedule_capability_refs(capability_refs) if capability_refs is not None else current.capability_refs
            assign("agent_mode", self._schedule_agent_mode(None if clear_agent_mode else agent_mode, tuple(refs)))
        if skill_ref is not None:
            assign("skill_ref", self._schedule_skill_ref(skill_ref))
        if next_run_at is not None:
            assign("next_run_at", next_run_at)
        if not assignments:
            return self.schedule(schedule_id)
        assign("updated_at", now())
        values.append(schedule_id)
        with self.transaction() as conn:
            updated = conn.execute(
                f"UPDATE schedules SET {', '.join(assignments)} WHERE id = ?",
                tuple(values),
            )
            if updated.rowcount == 0:
                raise KeyError("Scheduled task not found")
        return self.schedule(schedule_id)

    def set_schedule_enabled(self, schedule_id: str, enabled: bool) -> Schedule:
        return self.update_schedule(schedule_id, enabled=enabled)

    def delete_schedule(self, schedule_id: str) -> None:
        """Remove a task. Its chat and Run history stay readable."""

        with self.transaction() as conn:
            removed = conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            if removed.rowcount == 0:
                raise KeyError("Scheduled task not found")

    def claim_schedule_run(
        self,
        schedule_id: str,
        *,
        expected_next_run_at: str,
        next_run_at: str,
        claimed_at: str,
    ) -> bool:
        """Reserve one due occurrence for this Runtime instance.

        The update is conditional on the exact `next_run_at` the caller read, so a
        second Runtime (or a concurrent tick) cannot start the same occurrence twice.
        Returns whether this caller won the claim.
        """

        with self.transaction() as conn:
            claimed = conn.execute(
                """UPDATE schedules
                      SET next_run_at = ?, last_run_at = ?, last_run_id = NULL,
                          last_status = ?, last_error = NULL, updated_at = ?
                    WHERE id = ? AND next_run_at = ? AND enabled = 1""",
                (
                    next_run_at,
                    claimed_at,
                    ScheduleRunStatus.STARTING.value,
                    claimed_at,
                    schedule_id,
                    expected_next_run_at,
                ),
            )
            return (claimed.rowcount or 0) > 0

    def complete_schedule_run(
        self,
        schedule_id: str,
        *,
        run_id: str | None,
        status: ScheduleRunStatus | str,
        error: str | None = None,
    ) -> Schedule:
        """Record how one attempt ended; `next_run_at` was already advanced by the claim.

        A failed start counts toward the auto-disable threshold; reaching the
        threshold disables the task and leaves the reason on it. Anything that did
        start, or was skipped deliberately, resets the count.
        """

        resolved = ScheduleRunStatus(status)
        if resolved is ScheduleRunStatus.ERROR:
            statement = (
                "UPDATE schedules SET last_run_id = ?, last_status = ?, last_error = ?, "
                "consecutive_failures = consecutive_failures + 1, updated_at = ? WHERE id = ?"
            )
        else:
            statement = (
                "UPDATE schedules SET last_run_id = ?, last_status = ?, last_error = ?, "
                "consecutive_failures = 0, updated_at = ? WHERE id = ?"
            )
        with self.transaction() as conn:
            updated = conn.execute(statement, (run_id, resolved.value, error, now(), schedule_id))
            if updated.rowcount == 0:
                raise KeyError("Scheduled task not found")
        return self.schedule(schedule_id)

    def recover_claimed_schedules(self) -> int:
        """Close attempts a previous Runtime claimed but never started."""

        with self.transaction() as conn:
            recovered = conn.execute(
                "UPDATE schedules SET last_status = ?, last_error = ?, updated_at = ? WHERE last_status = ?",
                (
                    ScheduleRunStatus.INTERRUPTED.value,
                    "The Runtime restarted before this task started its Run.",
                    now(),
                    ScheduleRunStatus.STARTING.value,
                ),
            )
            return recovered.rowcount or 0

    @staticmethod
    def _schedule_name(name: str) -> str:
        normalized = (name or "").strip()
        if not normalized:
            raise ValueError("A scheduled task needs a name")
        if len(normalized) > 80:
            raise ValueError("A scheduled task name must be at most 80 characters")
        return normalized

    @staticmethod
    def _schedule_prompt(prompt: str) -> str:
        normalized = (prompt or "").strip()
        if not normalized:
            raise ValueError("A scheduled task needs a prompt to send")
        if len(normalized) > 4000:
            raise ValueError("A scheduled task prompt must be at most 4000 characters")
        return normalized

    @staticmethod
    def _schedule_cron(cron: str) -> str:
        normalized = (cron or "").strip()
        if not normalized:
            raise ValueError("A scheduled task needs a cron expression")
        if len(normalized) > 120:
            raise ValueError("A cron expression must be at most 120 characters")
        return normalized

    @staticmethod
    def _schedule_timezone(timezone: str) -> str:
        normalized = (timezone or "").strip()
        if not normalized:
            raise ValueError("A scheduled task needs a time zone")
        try:
            ZoneInfo(normalized)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown time zone '{normalized}'") from exc
        return normalized

    @staticmethod
    def _schedule_capability_refs(capability_refs: tuple[str, ...]) -> list[str]:
        refs = list(dict.fromkeys(ref for ref in capability_refs if ref))
        unsupported = [
            ref for ref in refs
            if ref not in SCHEDULE_CAPABILITY_REFS
            and not re.fullmatch(r"mcp:(?:global|project):[A-Za-z0-9_.-]+", ref)
            and not re.fullmatch(r"agent:[A-Za-z0-9_.-]+", ref)
            and not re.fullmatch(r"tool:(?:global|project)/[A-Za-z0-9_.-]+", ref)
        ]
        if unsupported:
            raise ValueError(
                f"Unsupported scheduled task capability: {', '.join(unsupported)}"
            )
        return refs

    @staticmethod
    def _schedule_agent_mode(agent_mode: str | None, capability_refs: tuple[str, ...]) -> str | None:
        if agent_mode is None:
            return None
        if agent_mode not in {"direct", "delegate"}:
            raise ValueError("Scheduled task Agent mode must be direct or delegate")
        if not any(ref.startswith("agent:") for ref in capability_refs):
            raise ValueError("Scheduled task Agent mode requires an Agent capability")
        if agent_mode == "direct" and sum(ref.startswith("agent:") for ref in capability_refs) != 1:
            raise ValueError("Direct Agent mode requires exactly one Agent capability")
        return agent_mode

    @staticmethod
    def _schedule_skill_ref(skill_ref: str | None) -> str | None:
        normalized = (skill_ref or "").strip()
        if not normalized:
            return None
        if not re.fullmatch(r"(?:global|project)/[a-z0-9]+(?:-[a-z0-9]+)*", normalized):
            raise ValueError("Invalid scheduled task Skill reference")
        return normalized

    def _schedule_from_row(self, row: sqlite3.Row) -> Schedule:
        capability_refs = json.loads(row["capability_refs_json"] or "[]")
        # Older versions allowed selecting built-in capabilities that a scheduled
        # Run no longer exposes. Keep persisted records runnable after an upgrade.
        capability_refs = [
            reference
            for reference in capability_refs
            if not reference.startswith("builtin:") or reference in SCHEDULE_CAPABILITY_REFS
        ]
        return Schedule(
            id=row["id"],
            project_id=row["project_id"],
            conversation_id=row["conversation_id"],
            name=row["name"],
            prompt=row["prompt"],
            cron=row["cron"],
            timezone=row["timezone"],
            enabled=bool(row["enabled"]),
            catch_up=bool(row["catch_up"]),
            capability_refs=capability_refs,
            agent_mode=row["agent_mode"],
            skill_ref=row["skill_ref"],
            next_run_at=dt(row["next_run_at"]),
            last_run_at=dt(row["last_run_at"]),
            last_run_id=row["last_run_id"],
            last_status=ScheduleRunStatus(row["last_status"]) if row["last_status"] else None,
            last_error=row["last_error"],
            consecutive_failures=int(row["consecutive_failures"] or 0),
            created_at=dt(row["created_at"]),
            updated_at=dt(row["updated_at"]),
        )

    def create_approval(self, run_id: str, action_kind: str, payload: dict[str, Any]) -> Approval:
        approval_id, timestamp = uid(), now()
        with self.transaction() as conn:
            conn.execute("INSERT INTO approvals VALUES (?, ?, ?, ?, ?, NULL, ?, NULL)", (approval_id, run_id, ApprovalStatus.PENDING, action_kind, json.dumps(payload), timestamp))
        return self.approval(approval_id)

    def decide_approval(
        self,
        approval_id: str,
        approved: bool,
        decision: str | None = None,
        *,
        run_permission_policy: PermissionPolicy | None = None,
    ) -> Approval:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE approvals SET status = ?, decision = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                (ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED, decision or ('approved' if approved else 'rejected'), now(), approval_id),
            )
            if cursor.rowcount == 1 and run_permission_policy is not None:
                approval = conn.execute("SELECT run_id FROM approvals WHERE id = ?", (approval_id,)).fetchone()
                updated_run = conn.execute(
                    "UPDATE runs SET permission_policy_json = ? WHERE id = ? AND status = ?",
                    (run_permission_policy.model_dump_json(), approval["run_id"], RunStatus.WAITING_APPROVAL),
                )
                if updated_run.rowcount != 1:
                    raise RuntimeError("Run is no longer waiting for approval")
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
        return self._message(row, self._message_attachments([message_id]).get(message_id, []))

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
        model_id = data.get("model", "").strip()
        if not model_id:
            raise ValueError("A model ID is required")
        profile_name = data.get("name", "").strip()
        if not profile_name:
            raise ValueError("A Model Profile name is required")
        profile_name_key = profile_name.casefold()
        profile_id, timestamp = data.get("id") or uid(), now()
        duplicate = self.conn.execute(
            "SELECT id FROM model_profiles WHERE name_key = ? AND id != ? LIMIT 1",
            (profile_name_key, profile_id),
        ).fetchone()
        if duplicate:
            raise ValueError(f"A Model Profile named '{profile_name}' already exists")
        existing = self.conn.execute(
            """SELECT provider, base_url, api_key_env, request_protocol, transport_mode, proxy_url,
                      temperature,
                      model_parameter_config_json
               FROM model_profiles WHERE id = ?""",
            (profile_id,),
        ).fetchone()
        provider = normalize_model_provider(data["provider"] if "provider" in data else (existing["provider"] if existing else ModelProvider.OPENAI_COMPATIBLE))
        api_key_env = data.get("api_key_env") or (existing["api_key_env"] if existing else f"{TECHNICAL_PREFIX}_MODEL_{profile_id.replace('-', '_').upper()}_API_KEY")
        base_url = normalize_profile_base_url(data["base_url"] if "base_url" in data else (existing["base_url"] if existing else ""))
        transport_mode, proxy_url = normalize_transport_settings(
            data["transport_mode"] if "transport_mode" in data else (existing["transport_mode"] if existing else TransportMode.SYSTEM),
            data["proxy_url"] if "proxy_url" in data else (existing["proxy_url"] if existing else ""),
        )
        request_protocol = normalize_request_protocol_for_provider(
            provider,
            data["request_protocol"] if "request_protocol" in data else (existing["request_protocol"] if existing else RequestProtocol.CHAT_COMPLETIONS)
        )
        if provider is not ModelProvider.OPENAI_COMPATIBLE:
            if not base_url:
                base_url = official_base_url_for_provider(provider)
        raw_parameter_config = data.get("model_parameter_config")
        if raw_parameter_config is None and existing:
            raw_parameter_config = json.loads(existing["model_parameter_config_json"] or "{}")
        parameter_config = ModelParameterConfig.model_validate(raw_parameter_config or {})
        if provider is ModelProvider.OPENAI_COMPATIBLE:
            parameter_config = parameter_config.migrate_legacy_levels(request_protocol)
        elif provider is ModelProvider.ANTHROPIC:
            parameter_config = parameter_config.migrate_anthropic_shared_thinking()
            if parameter_config.temperature_supported:
                parameter_config = parameter_config.model_copy(update={"temperature_supported": False})
        if provider is ModelProvider.OPENAI_COMPATIBLE:
            parameter_config = parameter_config.migrate_legacy_levels(request_protocol)
        try:
            with self.transaction() as conn:
                if data.get("is_default"):
                    conn.execute("UPDATE model_profiles SET is_default = 0")
                conn.execute(
                    """INSERT INTO model_profiles
                       (id, name, name_key, provider, base_url, model, api_key_env, temperature, request_protocol, transport_mode, proxy_url, model_parameter_config_json, is_default, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name, name_key=excluded.name_key, provider=excluded.provider, base_url=excluded.base_url,
                    model=excluded.model, api_key_env=excluded.api_key_env, temperature=excluded.temperature,
                    request_protocol=excluded.request_protocol, transport_mode=excluded.transport_mode, proxy_url=excluded.proxy_url,
                    model_parameter_config_json=excluded.model_parameter_config_json,
                    is_default=excluded.is_default, updated_at=excluded.updated_at""",
                    (
                        profile_id,
                        profile_name,
                        profile_name_key,
                        provider.value,
                        base_url,
                        model_id,
                        api_key_env,
                        data.get("temperature", existing["temperature"] if existing else 0.2),
                        request_protocol.value,
                        transport_mode.value,
                        proxy_url,
                        parameter_config.model_dump_json(),
                        bool(data.get("is_default")),
                        timestamp,
                        timestamp,
                    ),
                )
                if "discovered_models" in data:
                    self._replace_models_for_profile(conn, profile_id, data["discovered_models"])
        except sqlite3.IntegrityError as exc:
            if "model_profiles.name_key" in str(exc):
                raise ValueError(f"A Model Profile named '{profile_name}' already exists") from exc
            raise
        row = self.conn.execute("SELECT * FROM model_profiles WHERE id = ?", (profile_id,)).fetchone()
        return self._profile(row)

    def save_profile_model_parameters(
        self,
        profile_id: str,
        *,
        temperature: float,
        parameter_config: ModelParameterConfig,
    ) -> ModelProfile:
        profile = self._profile_or_raise(profile_id)
        if profile.provider is ModelProvider.OPENAI_COMPATIBLE:
            parameter_config = parameter_config.migrate_legacy_levels(profile.request_protocol)
        elif profile.provider is ModelProvider.GOOGLE_GENAI:
            parameter_config = parameter_config.migrate_google_shared_parameters()
        elif profile.provider is ModelProvider.ANTHROPIC:
            parameter_config = parameter_config.migrate_anthropic_shared_thinking()
            if parameter_config.temperature_supported:
                parameter_config = parameter_config.model_copy(update={"temperature_supported": False})
        if parameter_config.temperature_supported and not parameter_config.temperature_min <= temperature <= parameter_config.temperature_max:
            raise ValueError("Temperature is outside the supplier's supported range")
        timestamp = now()
        with self.transaction() as conn:
            conn.execute(
                """UPDATE model_profiles
                   SET temperature = ?, model_parameter_config_json = ?, updated_at = ?
                   WHERE id = ?""",
                (temperature, parameter_config.model_dump_json(), timestamp, profile.id),
            )
            protocol = profile.request_protocol
            protocol_key = protocol.value if protocol in {RequestProtocol.CHAT_COMPLETIONS, RequestProtocol.RESPONSES} else None
            level_ids_by_protocol = {
                RequestProtocol.CHAT_COMPLETIONS.value: {
                    level.id for level in parameter_config.reasoning_levels_for_protocol(RequestProtocol.CHAT_COMPLETIONS)
                },
                RequestProtocol.RESPONSES.value: {
                    level.id for level in parameter_config.reasoning_levels_for_protocol(RequestProtocol.RESPONSES)
                },
            }
            level_ids = level_ids_by_protocol[protocol_key] if protocol_key else {
                level.id for level in parameter_config.reasoning_levels_for_protocol(protocol)
            }
            catalog_rows = conn.execute(
                "SELECT model_id, reasoning_levels_by_protocol_json, reasoning_level_exclusions_by_protocol_json, reasoning_level, reasoning_level_exclusions_json FROM model_catalog WHERE profile_id = ?",
                (profile.id,),
            ).fetchall()
            for row in catalog_rows:
                if protocol_key:
                    level_map = json.loads(row["reasoning_levels_by_protocol_json"] or "{}")
                    exclusions_map = json.loads(row["reasoning_level_exclusions_by_protocol_json"] or "{}")
                    for key, protocol_level_ids in level_ids_by_protocol.items():
                        if level_map.get(key) not in protocol_level_ids:
                            level_map.pop(key, None)
                        exclusions_map[key] = [
                            item for item in exclusions_map.get(key, []) if item in protocol_level_ids
                        ]
                    conn.execute(
                        "UPDATE model_catalog SET reasoning_levels_by_protocol_json = ?, reasoning_level_exclusions_by_protocol_json = ?, updated_at = ? WHERE profile_id = ? AND model_id = ?",
                        (json.dumps(level_map, ensure_ascii=False), json.dumps(exclusions_map, ensure_ascii=False), timestamp, profile.id, row["model_id"]),
                    )
                else:
                    if row["reasoning_level"] not in level_ids:
                        conn.execute("UPDATE model_catalog SET reasoning_level = NULL, updated_at = ? WHERE profile_id = ? AND model_id = ?", (timestamp, profile.id, row["model_id"]))
                    native_exclusions = json.loads(row["reasoning_level_exclusions_json"] or "[]")
                    kept = [item for item in native_exclusions if item in level_ids]
                    if kept != native_exclusions:
                        conn.execute("UPDATE model_catalog SET reasoning_level_exclusions_json = ?, updated_at = ? WHERE profile_id = ? AND model_id = ?", (json.dumps(kept, ensure_ascii=False), timestamp, profile.id, row["model_id"]))
        row = self.conn.execute("SELECT * FROM model_profiles WHERE id = ?", (profile.id,)).fetchone()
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
            "SELECT auto_compact_threshold, office_document_max_size_mib FROM context_settings WHERE singleton = 1"
        ).fetchone()
        if not row:
            raise RuntimeError("Context settings are unavailable")
        return ContextSettings(
            auto_compact_threshold=row["auto_compact_threshold"],
            office_document_max_size_mib=row["office_document_max_size_mib"],
        )

    def save_context_settings(
        self,
        auto_compact_threshold: float | int,
        office_document_max_size_mib: int | None = None,
    ) -> ContextSettings:
        current = self.context_settings()
        settings = ContextSettings(
            auto_compact_threshold=auto_compact_threshold,
            office_document_max_size_mib=(
                current.office_document_max_size_mib
                if office_document_max_size_mib is None
                else office_document_max_size_mib
            ),
        )
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO context_settings (singleton, auto_compact_threshold, office_document_max_size_mib, updated_at)
                   VALUES (1, ?, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                     auto_compact_threshold = excluded.auto_compact_threshold,
                     office_document_max_size_mib = excluded.office_document_max_size_mib,
                     updated_at = excluded.updated_at""",
                (settings.auto_compact_threshold, settings.office_document_max_size_mib, now()),
            )
        return settings

    def application_settings(self) -> ApplicationSettings:
        row = self.conn.execute(
            "SELECT default_web_url, web_search_max_calls_per_run, web_search_provider, "
            "enable_general_purpose_subagent, enable_run_completion_voice_reminder, "
            "run_completion_voice_reminder_text_zh, run_completion_voice_reminder_text_en, persist_im_bindings "
            "FROM application_settings WHERE singleton = 1"
        ).fetchone()
        if not row:
            raise RuntimeError("Application settings are unavailable")
        settings = ApplicationSettings(
            default_web_url=row["default_web_url"],
            web_search_max_calls_per_run=row["web_search_max_calls_per_run"],
            web_search_provider=row["web_search_provider"],
            enable_general_purpose_subagent=bool(row["enable_general_purpose_subagent"]),
            enable_run_completion_voice_reminder=bool(row["enable_run_completion_voice_reminder"]),
            run_completion_voice_reminder_text_zh=row["run_completion_voice_reminder_text_zh"],
            run_completion_voice_reminder_text_en=row["run_completion_voice_reminder_text_en"],
            persist_im_bindings=bool(row["persist_im_bindings"]),
        )
        return settings

    def _builtin_reasoning_template_defaults(self) -> list[dict[str, Any]]:
        defaults_path = Path(__file__).resolve().parent / "data" / "reasoning_templates.json"
        with defaults_path.open(encoding="utf-8") as stream:
            defaults = json.load(stream)
        if not isinstance(defaults, list):
            raise RuntimeError("Built-in reasoning templates must be a JSON array")
        for template in defaults:
            if not isinstance(template, dict) or not isinstance(template.get("id"), str):
                raise RuntimeError("A built-in reasoning template has an invalid definition")
        return defaults

    def seed_builtin_reasoning_templates(self) -> None:
        timestamp = now()
        with self.transaction() as conn:
            for builtin_order, template in enumerate(self._builtin_reasoning_template_defaults()):
                existing = conn.execute(
                    "SELECT * FROM reasoning_templates WHERE id = ?",
                    (template["id"],),
                ).fetchone()
                values = (
                    template["name"],
                    template["provider"],
                    template["request_protocol"],
                    json.dumps(template["levels"], ensure_ascii=False),
                    json.dumps(template.get("shared_parameters", {}), ensure_ascii=False),
                )
                if existing is None:
                    conn.execute(
                        """INSERT INTO reasoning_templates
                           (id, name, provider, request_protocol, levels_json, shared_parameters_json,
                            is_builtin, builtin_modified, builtin_order, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?)""",
                        (template["id"], *values, builtin_order, timestamp, timestamp),
                    )
                    continue
                if not existing["is_builtin"]:
                    raise RuntimeError(f"Built-in reasoning template ID conflicts with a custom template: {template['id']}")
                if existing["builtin_modified"]:
                    continue
                current_values = (
                    existing["name"],
                    existing["provider"],
                    existing["request_protocol"],
                    existing["levels_json"],
                    existing["shared_parameters_json"],
                )
                if current_values != values:
                    conn.execute(
                        """UPDATE reasoning_templates
                           SET name = ?, provider = ?, request_protocol = ?, levels_json = ?,
                               shared_parameters_json = ?, builtin_order = ?, updated_at = ?
                           WHERE id = ?""",
                        (*values, builtin_order, timestamp, template["id"]),
                    )

    def reasoning_templates(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT id, name, provider, request_protocol, levels_json, shared_parameters_json,
                      is_builtin, builtin_modified
               FROM reasoning_templates ORDER BY is_builtin DESC, builtin_order, created_at, id"""
        ).fetchall()
        templates = []
        for row in rows:
            template = {
                "id": row["id"],
                "name": row["name"],
                "provider": row["provider"],
                "request_protocol": row["request_protocol"],
                "levels": json.loads(row["levels_json"]),
            }
            shared_parameters = json.loads(row["shared_parameters_json"])
            if shared_parameters or row["provider"] in {"google_genai", "anthropic"}:
                template["shared_parameters"] = shared_parameters
            if row["is_builtin"]:
                template["is_builtin"] = True
                template["builtin_modified"] = bool(row["builtin_modified"])
            templates.append(template)
        return templates

    def restore_builtin_reasoning_template(self, template_id: str) -> dict[str, Any]:
        defaults = {template["id"]: template for template in self._builtin_reasoning_template_defaults()}
        default = defaults.get(template_id)
        if default is None:
            raise KeyError(template_id)

        timestamp = now()
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT is_builtin FROM reasoning_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
            if existing is None or not existing["is_builtin"]:
                raise KeyError(template_id)
            conn.execute(
                """UPDATE reasoning_templates
                   SET name = ?, provider = ?, request_protocol = ?, levels_json = ?,
                       shared_parameters_json = ?, builtin_modified = 0, updated_at = ?
                   WHERE id = ?""",
                (
                    default["name"],
                    default["provider"],
                    default["request_protocol"],
                    json.dumps(default["levels"], ensure_ascii=False),
                    json.dumps(default.get("shared_parameters", {}), ensure_ascii=False),
                    timestamp,
                    template_id,
                ),
            )
        return next(template for template in self.reasoning_templates() if template["id"] == template_id)

    def replace_reasoning_templates(self, templates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        timestamp = now()
        builtin_defaults = {
            template["id"]: template
            for template in self._builtin_reasoning_template_defaults()
        }
        with self.transaction() as conn:
            existing = {row["id"]: row for row in conn.execute("SELECT * FROM reasoning_templates")}
            incoming = {template["id"]: dict(template) for template in templates}
            for template_id, row in existing.items():
                if row["is_builtin"] and template_id not in incoming:
                    incoming[template_id] = {
                        "id": row["id"],
                        "name": row["name"],
                        "provider": row["provider"],
                        "request_protocol": row["request_protocol"],
                        "levels": json.loads(row["levels_json"]),
                        "shared_parameters": json.loads(row["shared_parameters_json"]),
                        "builtin_order": row["builtin_order"],
                    }
            conn.execute("DELETE FROM reasoning_templates")
            for template in incoming.values():
                previous = existing.get(template["id"])
                is_builtin = bool(previous and previous["is_builtin"])
                builtin_modified = False
                shared_parameters = template.get("shared_parameters")
                if shared_parameters is None and is_builtin:
                    shared_parameters = json.loads(previous["shared_parameters_json"])
                if is_builtin:
                    next_content = (
                        template["name"],
                        template["provider"],
                        template["request_protocol"],
                        json.dumps(template["levels"], ensure_ascii=False),
                        json.dumps(shared_parameters or {}, ensure_ascii=False),
                    )
                    default = builtin_defaults.get(template["id"])
                    if default is not None:
                        comparison_content = (
                            default["name"],
                            default["provider"],
                            default["request_protocol"],
                            json.dumps(default["levels"], ensure_ascii=False),
                            json.dumps(default.get("shared_parameters", {}), ensure_ascii=False),
                        )
                    else:
                        comparison_content = (
                            previous["name"],
                            previous["provider"],
                            previous["request_protocol"],
                            previous["levels_json"],
                            previous["shared_parameters_json"],
                        )
                        builtin_modified = bool(previous["builtin_modified"])
                    builtin_modified = builtin_modified or next_content != comparison_content
                conn.execute(
                    """INSERT INTO reasoning_templates
                       (id, name, provider, request_protocol, levels_json, shared_parameters_json,
                        is_builtin, builtin_modified, builtin_order, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        template["id"], template["name"], template["provider"], template["request_protocol"],
                        json.dumps(template["levels"], ensure_ascii=False),
                        json.dumps(shared_parameters or {}, ensure_ascii=False),
                        int(is_builtin), int(builtin_modified),
                        previous["builtin_order"] if previous and is_builtin else 0,
                        previous["created_at"] if previous else timestamp, timestamp,
                    ),
                )
        return self.reasoning_templates()

    def _builtin_model_configuration_template_defaults(self) -> list[dict[str, Any]]:
        defaults_path = Path(__file__).resolve().parent / "data" / "model_configuration_templates.json"
        with defaults_path.open(encoding="utf-8") as stream:
            defaults = json.load(stream)
        if not isinstance(defaults, list):
            raise RuntimeError("Built-in model configuration templates must be a JSON array")
        for template in defaults:
            if not isinstance(template, dict) or not isinstance(template.get("id"), str):
                raise RuntimeError("A built-in model configuration template has an invalid definition")
        return defaults

    def seed_builtin_model_configuration_templates(self) -> None:
        timestamp = now()
        with self.transaction() as conn:
            conn.execute(
                "DELETE FROM model_configuration_templates WHERE id = ? AND is_builtin = 1",
                ("glm-official",),
            )
            for builtin_order, template in enumerate(self._builtin_model_configuration_template_defaults()):
                existing = conn.execute(
                    "SELECT * FROM model_configuration_templates WHERE id = ?",
                    (template["id"],),
                ).fetchone()
                definition = {key: value for key, value in template.items() if key not in {"is_builtin", "builtin_modified"}}
                encoded = json.dumps(definition, ensure_ascii=False, sort_keys=True)
                if existing is None:
                    conn.execute(
                        """INSERT INTO model_configuration_templates
                           (id, definition_json, is_builtin, builtin_modified, builtin_order, created_at, updated_at)
                           VALUES (?, ?, 1, 0, ?, ?, ?)""",
                        (template["id"], encoded, builtin_order, timestamp, timestamp),
                    )
                    continue
                if not existing["is_builtin"]:
                    raise RuntimeError(f"Built-in model configuration template ID conflicts with a custom template: {template['id']}")
                if existing["builtin_modified"]:
                    continue
                if existing["definition_json"] != encoded:
                    conn.execute(
                        """UPDATE model_configuration_templates
                           SET definition_json = ?, builtin_order = ?, updated_at = ?
                           WHERE id = ?""",
                        (encoded, builtin_order, timestamp, template["id"]),
                    )

    def model_configuration_templates(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT definition_json, is_builtin, builtin_modified
               FROM model_configuration_templates
               ORDER BY is_builtin DESC, builtin_order, created_at, id"""
        ).fetchall()
        templates = []
        for row in rows:
            template = json.loads(row["definition_json"])
            if row["is_builtin"]:
                template["is_builtin"] = True
                template["builtin_modified"] = bool(row["builtin_modified"])
            templates.append(template)
        return templates

    def replace_model_configuration_templates(self, templates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        timestamp = now()
        builtin_defaults = {
            template["id"]: {key: value for key, value in template.items() if key not in {"is_builtin", "builtin_modified"}}
            for template in self._builtin_model_configuration_template_defaults()
        }
        with self.transaction() as conn:
            existing = {
                row["id"]: row
                for row in conn.execute("SELECT * FROM model_configuration_templates")
            }
            incoming = {template["id"]: dict(template) for template in templates}
            for template_id, row in existing.items():
                if row["is_builtin"] and template_id not in incoming:
                    incoming[template_id] = json.loads(row["definition_json"])

            conn.execute("DELETE FROM model_configuration_templates")
            for builtin_order, template in enumerate(incoming.values()):
                previous = existing.get(template["id"])
                is_builtin = bool(previous and previous["is_builtin"])
                definition = {
                    key: value
                    for key, value in template.items()
                    if key not in {"is_builtin", "builtin_modified"}
                }
                encoded = json.dumps(definition, ensure_ascii=False, sort_keys=True)
                builtin_modified = False
                if is_builtin:
                    default = builtin_defaults.get(template["id"])
                    if default is not None:
                        builtin_modified = encoded != json.dumps(default, ensure_ascii=False, sort_keys=True)
                    else:
                        builtin_modified = bool(previous["builtin_modified"])
                elif template["id"] in builtin_defaults:
                    raise ValueError(f"Custom model configuration template ID conflicts with a built-in template: {template['id']}")
                conn.execute(
                    """INSERT INTO model_configuration_templates
                       (id, definition_json, is_builtin, builtin_modified, builtin_order, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        template["id"], encoded, int(is_builtin), int(builtin_modified),
                        previous["builtin_order"] if previous and is_builtin else builtin_order,
                        previous["created_at"] if previous else timestamp, timestamp,
                    ),
                )
        return self.model_configuration_templates()

    def save_application_settings(
        self,
        default_web_url: str | None = None,
        web_search_max_calls_per_run: int | None = None,
        web_search_provider: WebSearchProvider | str | None = None,
        enable_general_purpose_subagent: bool | None = None,
        enable_run_completion_voice_reminder: bool | None = None,
        run_completion_voice_reminder_text_zh: str | None = None,
        run_completion_voice_reminder_text_en: str | None = None,
        persist_im_bindings: bool | None = None,
    ) -> ApplicationSettings:
        current = self.application_settings()
        settings = ApplicationSettings(
            default_web_url=default_web_url if default_web_url is not None else current.default_web_url,
            web_search_max_calls_per_run=(
                web_search_max_calls_per_run
                if web_search_max_calls_per_run is not None
                else current.web_search_max_calls_per_run
            ),
            web_search_provider=web_search_provider or current.web_search_provider,
            enable_general_purpose_subagent=(
                current.enable_general_purpose_subagent
                if enable_general_purpose_subagent is None
                else enable_general_purpose_subagent
            ),
            enable_run_completion_voice_reminder=(
                current.enable_run_completion_voice_reminder
                if enable_run_completion_voice_reminder is None
                else enable_run_completion_voice_reminder
            ),
            run_completion_voice_reminder_text_zh=(
                current.run_completion_voice_reminder_text_zh
                if run_completion_voice_reminder_text_zh is None
                else run_completion_voice_reminder_text_zh
            ),
            run_completion_voice_reminder_text_en=(
                current.run_completion_voice_reminder_text_en
                if run_completion_voice_reminder_text_en is None
                else run_completion_voice_reminder_text_en
            ),
            persist_im_bindings=(
                current.persist_im_bindings
                if persist_im_bindings is None
                else persist_im_bindings
            ),
        )
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO application_settings
                   (singleton, default_web_url, default_project_permission_preset, web_search_max_calls_per_run, web_search_provider, enable_general_purpose_subagent, persist_im_bindings, enable_run_completion_voice_reminder, run_completion_voice_reminder_text_zh, run_completion_voice_reminder_text_en, updated_at)
                   VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                      default_web_url = excluded.default_web_url,
                      web_search_max_calls_per_run = excluded.web_search_max_calls_per_run,
                      web_search_provider = excluded.web_search_provider,
                      enable_general_purpose_subagent = excluded.enable_general_purpose_subagent,
                      persist_im_bindings = excluded.persist_im_bindings,
                      enable_run_completion_voice_reminder = excluded.enable_run_completion_voice_reminder,
                      run_completion_voice_reminder_text_zh = excluded.run_completion_voice_reminder_text_zh,
                      run_completion_voice_reminder_text_en = excluded.run_completion_voice_reminder_text_en,
                      updated_at = excluded.updated_at""",
                (
                    settings.default_web_url,
                    DEFAULT_PROJECT_PERMISSION_PRESET,
                    settings.web_search_max_calls_per_run,
                    settings.web_search_provider,
                    int(settings.enable_general_purpose_subagent),
                    int(settings.persist_im_bindings),
                    int(settings.enable_run_completion_voice_reminder),
                    settings.run_completion_voice_reminder_text_zh,
                    settings.run_completion_voice_reminder_text_en,
                    now(),
                ),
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
        with self.transaction() as conn:
            self._replace_models_for_profile(conn, profile_id, models)
        return self.models_for_profile(profile_id)

    def _replace_models_for_profile(self, conn: sqlite3.Connection, profile_id: str, models: list[str | DiscoveredModel]) -> None:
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
                provider_output_limit=discovered.provider_output_limit or (existing.provider_output_limit if existing else None),
                vision_input=discovered.vision_input if discovered.vision_input is not None else (existing.vision_input if existing else None),
            )

        timestamp = now()
        model_ids = sorted(discovered_by_id)
        manual_source = ModelCapabilitySource.MANUAL.value
        if model_ids:
            placeholders = ", ".join("?" for _ in model_ids)
            conn.execute(
                f"""DELETE FROM model_catalog
                    WHERE profile_id = ? AND capability_source != ? AND vision_source != ?
                    AND max_output_tokens IS NULL AND manual_output_limit IS NULL AND model_id NOT IN ({placeholders})""",
                (profile_id, manual_source, manual_source, *model_ids),
            )
        else:
            conn.execute(
                """DELETE FROM model_catalog WHERE profile_id = ? AND capability_source != ?
                   AND vision_source != ? AND max_output_tokens IS NULL AND manual_output_limit IS NULL""",
                (profile_id, manual_source, manual_source),
            )

        for discovered in discovered_by_id.values():
            source = (
                ModelCapabilitySource.PROVIDER.value
                if discovered.context_window is not None
                else ModelCapabilitySource.UNKNOWN.value
            )
            vision_source = (
                ModelCapabilitySource.PROVIDER.value
                if discovered.vision_input is not None
                else ModelCapabilitySource.UNKNOWN.value
            )
            conn.execute(
                """INSERT INTO model_catalog
                   (profile_id, model_id, context_window, provider_output_limit, vision_input, capability_source, vision_source, discovered_at, updated_at)
                   VALUES (?, ?, ?, ?, COALESCE(?, 0), ?, ?, ?, ?)
                   ON CONFLICT(profile_id, model_id) DO UPDATE SET
                     provider_output_limit = excluded.provider_output_limit,
                     context_window = CASE WHEN model_catalog.capability_source = ? THEN model_catalog.context_window ELSE excluded.context_window END,
                     vision_input = CASE
                       WHEN model_catalog.vision_source = ? THEN model_catalog.vision_input
                       WHEN ? IS NULL THEN model_catalog.vision_input
                       ELSE excluded.vision_input END,
                     capability_source = CASE WHEN model_catalog.capability_source = ? THEN model_catalog.capability_source ELSE excluded.capability_source END,
                     vision_source = CASE
                       WHEN model_catalog.vision_source = ? THEN model_catalog.vision_source
                       WHEN ? IS NULL THEN model_catalog.vision_source
                       ELSE excluded.vision_source END,
                     discovered_at = excluded.discovered_at,
                     updated_at = CASE WHEN model_catalog.capability_source = ? THEN model_catalog.updated_at ELSE excluded.updated_at END""",
                (
                    profile_id,
                    discovered.model_id,
                    discovered.context_window,
                    discovered.provider_output_limit,
                    None if discovered.vision_input is None else int(discovered.vision_input),
                    source,
                    vision_source,
                    timestamp,
                    timestamp,
                    manual_source,
                    manual_source,
                    None if discovered.vision_input is None else int(discovered.vision_input),
                    manual_source,
                    manual_source,
                    None if discovered.vision_input is None else int(discovered.vision_input),
                    manual_source,
                ),
            )

    def save_model_capability(
        self,
        profile_id: str,
        model_id: str,
        *,
        context_window: int | None | object = _UNCHANGED,
        max_output_tokens: int | None | object = _UNCHANGED,
        provider_output_limit: int | None | object = _UNCHANGED,
        manual_output_limit: int | None | object = _UNCHANGED,
        vision_state: VisionInputState | object = _UNCHANGED,
        source: ModelCapabilitySource = ModelCapabilitySource.MANUAL,
        vision_source: ModelCapabilitySource | None = None,
        temperature: float | None | object = _UNCHANGED,
        reasoning_level: str | None | object = _UNCHANGED,
        reasoning_level_exclusions: list[str] | object = _UNCHANGED,
        request_protocol: RequestProtocol | None = None,
    ) -> ModelCapability:
        """Store one model's limits.

        Explicit context and vision values default to `MANUAL`; restoring values
        advertised by the endpoint passes `PROVIDER`. Omitted fields retain both
        their values and sources. An unjudged vision value uses `UNKNOWN`.
        """

        profile = self._profile_or_raise(profile_id)
        normalized_model_id = model_id.strip()
        if not normalized_model_id:
            raise ValueError("A model ID is required")
        for value in (max_output_tokens, manual_output_limit, provider_output_limit):
            if value is not _UNCHANGED and value is not None:
                if type(value) is not int or not 1 <= value <= 2**53 - 1:
                    raise ValueError("Output token limits must be positive safe integers")
        if temperature is not _UNCHANGED and temperature is not None:
            parameter_config = profile.model_parameter_config
            if not parameter_config.temperature_supported:
                raise ValueError("This supplier configuration does not support temperature")
            if not parameter_config.temperature_min <= temperature <= parameter_config.temperature_max:
                raise ValueError("Temperature is outside the supplier's supported range")
        active_protocol = request_protocol or profile.request_protocol
        if request_protocol is not None and (
            profile.provider is not ModelProvider.OPENAI_COMPATIBLE
            or request_protocol not in {RequestProtocol.CHAT_COMPLETIONS, RequestProtocol.RESPONSES}
        ):
            raise ValueError("An explicit reasoning protocol is only valid for OpenAI-compatible profiles")
        known_levels = {option.id for option in profile.model_parameter_config.reasoning_levels}
        protocol_key = active_protocol.value if active_protocol in {RequestProtocol.CHAT_COMPLETIONS, RequestProtocol.RESPONSES} else None
        active_levels = profile.model_parameter_config.reasoning_levels_for_protocol(active_protocol)
        known_active_levels = {option.id for option in active_levels}
        if protocol_key:
            known_levels = known_active_levels
        if reasoning_level is not _UNCHANGED and reasoning_level is not None and reasoning_level not in known_levels:
            raise ValueError("The selected reasoning level is not configured for this supplier protocol")
        if reasoning_level_exclusions is not _UNCHANGED:
            if not isinstance(reasoning_level_exclusions, list):
                raise ValueError("Excluded reasoning levels must be a list")
            if len(reasoning_level_exclusions) != len(set(reasoning_level_exclusions)):
                raise ValueError("Excluded reasoning levels must be unique")
            if not set(reasoning_level_exclusions).issubset(known_levels):
                raise ValueError("An excluded reasoning level is not configured for this supplier")
        timestamp = now()
        existing = self.conn.execute(
            """SELECT context_window, vision_input, capability_source, vision_source,
                      discovered_at, temperature, reasoning_level, reasoning_level_exclusions_json,
                      reasoning_levels_by_protocol_json, reasoning_level_exclusions_by_protocol_json
               FROM model_catalog WHERE profile_id = ? AND model_id = ?""",
            (profile_id, normalized_model_id),
        ).fetchone()
        resolved_context_window = (
            existing["context_window"] if context_window is _UNCHANGED and existing else
            None if context_window is _UNCHANGED else context_window
        )
        resolved_source = (
            ModelCapabilitySource(existing["capability_source"]) if context_window is _UNCHANGED and existing else
            ModelCapabilitySource.UNKNOWN if context_window is _UNCHANGED else source
        )
        resolved_vision_input = (
            bool(existing["vision_input"]) if vision_state is _UNCHANGED and existing else
            False if vision_state is _UNCHANGED else vision_state is VisionInputState.SUPPORTED
        )
        resolved_vision_source = (
            ModelCapabilitySource(existing["vision_source"]) if vision_state is _UNCHANGED and existing else
            ModelCapabilitySource.UNKNOWN if vision_state is _UNCHANGED else
            ModelCapabilitySource.UNKNOWN if vision_state is VisionInputState.UNKNOWN else
            (source if vision_source is None else vision_source)
        )
        resolved_temperature = (
            existing["temperature"] if temperature is _UNCHANGED and existing else
            None if temperature is _UNCHANGED else temperature
        )
        resolved_reasoning_level = existing["reasoning_level"] if reasoning_level is _UNCHANGED and existing else None if reasoning_level is _UNCHANGED else reasoning_level
        resolved_reasoning_level_exclusions = json.loads(existing["reasoning_level_exclusions_json"] or "[]") if reasoning_level_exclusions is _UNCHANGED and existing else [] if reasoning_level_exclusions is _UNCHANGED else reasoning_level_exclusions
        resolved_levels_by_protocol = json.loads(existing["reasoning_levels_by_protocol_json"] or "{}") if existing else {}
        resolved_exclusions_by_protocol = json.loads(existing["reasoning_level_exclusions_by_protocol_json"] or "{}") if existing else {}
        if protocol_key:
            if reasoning_level is not _UNCHANGED:
                if reasoning_level is None:
                    resolved_levels_by_protocol.pop(protocol_key, None)
                else:
                    resolved_levels_by_protocol[protocol_key] = reasoning_level
                resolved_reasoning_level = None
            if reasoning_level_exclusions is not _UNCHANGED:
                resolved_exclusions_by_protocol[protocol_key] = reasoning_level_exclusions
            active_exclusions = resolved_exclusions_by_protocol.get(protocol_key, [])
            if reasoning_level is not _UNCHANGED and reasoning_level is not None and reasoning_level in active_exclusions:
                raise ValueError("The selected reasoning level is excluded for this model")
            if resolved_levels_by_protocol.get(protocol_key) not in known_active_levels:
                resolved_levels_by_protocol.pop(protocol_key, None)
            if resolved_levels_by_protocol.get(protocol_key) in active_exclusions:
                resolved_levels_by_protocol.pop(protocol_key, None)
            resolved_exclusions_by_protocol[protocol_key] = [item for item in active_exclusions if item in known_active_levels]
        elif reasoning_level is not _UNCHANGED and reasoning_level is not None and reasoning_level in resolved_reasoning_level_exclusions:
            raise ValueError("The selected reasoning level is excluded for this model")
        if not protocol_key and (resolved_reasoning_level not in known_levels or resolved_reasoning_level in resolved_reasoning_level_exclusions):
            resolved_reasoning_level = None
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO model_catalog
                   (profile_id, model_id, context_window, max_output_tokens, provider_output_limit, manual_output_limit,
                    vision_input, capability_source, vision_source, temperature, reasoning_level, reasoning_level_exclusions_json,
                    reasoning_levels_by_protocol_json, reasoning_level_exclusions_by_protocol_json, discovered_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(profile_id, model_id) DO UPDATE SET
                     context_window = excluded.context_window,
                     max_output_tokens = CASE WHEN ? THEN model_catalog.max_output_tokens ELSE excluded.max_output_tokens END,
                     provider_output_limit = CASE WHEN ? THEN model_catalog.provider_output_limit ELSE excluded.provider_output_limit END,
                     manual_output_limit = CASE WHEN ? THEN model_catalog.manual_output_limit ELSE excluded.manual_output_limit END,
                     vision_input = excluded.vision_input,
                     capability_source = excluded.capability_source,
                     vision_source = excluded.vision_source,
                     temperature = excluded.temperature,
                     reasoning_level = excluded.reasoning_level,
                     reasoning_level_exclusions_json = excluded.reasoning_level_exclusions_json,
                     reasoning_levels_by_protocol_json = excluded.reasoning_levels_by_protocol_json,
                     reasoning_level_exclusions_by_protocol_json = excluded.reasoning_level_exclusions_by_protocol_json,
                     updated_at = excluded.updated_at""",
                (
                    profile_id,
                    normalized_model_id,
                    resolved_context_window,
                    None if max_output_tokens is _UNCHANGED else max_output_tokens,
                    None if provider_output_limit is _UNCHANGED else provider_output_limit,
                    None if manual_output_limit is _UNCHANGED else manual_output_limit,
                    int(resolved_vision_input),
                    resolved_source.value,
                    resolved_vision_source.value,
                    resolved_temperature,
                    resolved_reasoning_level,
                    json.dumps(resolved_reasoning_level_exclusions, ensure_ascii=False),
                    json.dumps(resolved_levels_by_protocol, ensure_ascii=False),
                    json.dumps(resolved_exclusions_by_protocol, ensure_ascii=False),
                    existing["discovered_at"] if existing else timestamp,
                    timestamp,
                    max_output_tokens is _UNCHANGED,
                    provider_output_limit is _UNCHANGED,
                    manual_output_limit is _UNCHANGED,
                ),
            )
            # Check the merged row under the write lock. A failed partial edit rolls back atomically.
            saved = self.model_capability_for_profile(profile_id, normalized_model_id)
            if manual_output_limit is not _UNCHANGED and saved.provider_output_limit is not None:
                raise ValueError("The endpoint reports an output limit. It is read-only.")
            # Discovery may lower the ceiling. Keep the preference and cap outgoing requests.
            if provider_output_limit is _UNCHANGED or max_output_tokens is not _UNCHANGED:
                if saved.output_limit is not None and saved.max_output_tokens is not None and saved.max_output_tokens > saved.output_limit:
                    raise ValueError(f"Maximum output tokens cannot exceed the model limit of {saved.output_limit}")
        return saved

    def delete_model_capability(self, profile_id: str, model_id: str) -> list[str]:
        """Remove one model from a profile's catalog. Idempotent for unknown IDs."""

        profile = self._profile_or_raise(profile_id)
        normalized_model_id = model_id.strip()
        if not normalized_model_id:
            raise ValueError("A model ID is required")
        with self.transaction() as conn:
            conn.execute(
                "DELETE FROM model_catalog WHERE profile_id = ? AND model_id = ?",
                (profile_id, normalized_model_id),
            )
            if profile.model == normalized_model_id:
                replacement = conn.execute(
                    "SELECT model_id FROM model_catalog WHERE profile_id = ? ORDER BY model_id LIMIT 1",
                    (profile_id,),
                ).fetchone()
                conn.execute(
                    "UPDATE model_profiles SET model = ?, updated_at = ? WHERE id = ?",
                    (replacement["model_id"] if replacement else "", now(), profile_id),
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
    def _pause_schedules(
        conn: sqlite3.Connection,
        *,
        conversation_id: str | None = None,
        project_id: str | None = None,
    ) -> int:
        """Turn off the tasks of a chat (or a whole project) that left the active workspace.

        A task must not keep running once its chat is archived, and a task left
        `enabled` would claim to run while the scheduler skips it. Re-enabling stays a
        deliberate act, and recomputes `next_run_at` from that moment.
        """

        if conversation_id is not None:
            clause, value = "conversation_id = ?", conversation_id
        elif project_id is not None:
            clause, value = "project_id = ?", project_id
        else:
            raise ValueError("A pause target is required")
        paused = conn.execute(
            f"UPDATE schedules SET enabled = 0, updated_at = ? WHERE {clause} AND enabled = 1",
            (now(), value),
        )
        return paused.rowcount or 0

    @staticmethod
    def _project(r: sqlite3.Row) -> Project:
        return Project(id=r["id"], canonical_path=r["canonical_path"], display_name=r["display_name"], trust_state=r["trust_state"], archived=bool(r["archived_at"]), removed=bool(r["removed_at"]), created_at=dt(r["created_at"]), last_opened_at=dt(r["last_opened_at"]))

    @staticmethod
    def _conversation(r: sqlite3.Row) -> ConversationSummary:
        return ConversationSummary(id=r["id"], project_id=r["project_id"], title=r["title"], lifecycle_state=r["lifecycle_state"], model_profile_id=r["model_profile_id"], model_id=r["model_id"], updated_at=dt(r["updated_at"]), active_run_status=r["active_run_status"])

    @staticmethod
    def _message(r: sqlite3.Row, attachments: list[Any] | None = None) -> Message:
        source = None
        if "source_provider" in r.keys() and r["source_provider"]:
            metadata = json.loads(r["source_metadata_json"] or "{}")
            source = ImMessageSource(
                provider=r["source_provider"],
                subject_type=r["source_subject_type"],
                subject_id=r["source_subject_id"],
                channel_name=metadata.get("channel_name"),
                subject_name=metadata.get("subject_name"),
                display_name=metadata.get("display_name"),
                sender_id=metadata.get("sender_id"),
                sender_name=metadata.get("sender_name"),
            )
        return Message(
            id=r["id"],
            conversation_id=r["conversation_id"],
            run_id=r["run_id"],
            role=r["role"],
            content=r["content"],
            state=r["state"],
            created_at=dt(r["created_at"]),
            completed_at=dt(r["completed_at"]),
            attachments=attachments or [],
            source=source,
            queue_state=r["queue_state"] if "queue_state" in r.keys() else None,
            interjection_run_id=r["interjection_run_id"] if "interjection_run_id" in r.keys() else None,
        )

    @staticmethod
    def _stored_attachment(r: sqlite3.Row) -> StoredAttachment:
        return StoredAttachment(
            id=r["id"],
            conversation_id=r["conversation_id"],
            message_id=r["message_id"],
            original_name=r["original_name"],
            media_type=r["media_type"],
            byte_size=r["byte_size"],
            width=r["width"] if r["media_type"].startswith("image/") else None,
            height=r["height"] if r["media_type"].startswith("image/") else None,
            sha256=r["sha256"],
            storage_key=r["storage_key"],
            created_at=dt(r["created_at"]),
        )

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
            max_output_tokens=r["max_output_tokens"],
            provider_output_limit=r["provider_output_limit"],
            manual_output_limit=r["manual_output_limit"],
            vision_input=bool(r["vision_input"]),
            temperature=r["temperature"],
            reasoning_level=r["reasoning_level"],
            reasoning_level_exclusions=json.loads(r["reasoning_level_exclusions_json"] or "[]"),
            reasoning_levels_by_protocol=json.loads(r["reasoning_levels_by_protocol_json"] or "{}"),
            reasoning_level_exclusions_by_protocol=json.loads(r["reasoning_level_exclusions_by_protocol_json"] or "{}"),
            source=r["capability_source"],
            vision_source=r["vision_source"],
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
            model_parameter_config=ModelParameterConfig.model_validate(json.loads(r["model_parameter_config_json"] or "{}")),
            request_protocol=r["request_protocol"],
            transport_mode=r["transport_mode"],
            proxy_url=r["proxy_url"],
            is_default=bool(r["is_default"]),
            created_at=dt(r["created_at"]),
            updated_at=dt(r["updated_at"]),
        )
