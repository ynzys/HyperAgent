"""Copy service-level configuration from a Desktop state root to Web state.

Project and runtime data are intentionally excluded. The migrator is kept
independent from ``app.main`` so it can run while the Web server is stopped.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .env_store import LocalEnvStore


CONFIG_TABLES = (
    "model_profiles",
    "model_catalog",
    "context_settings",
    "application_settings",
    "audio_transcription_profiles",
    "realtime_speech_profiles",
    "video_understanding_profiles",
)


@dataclass(frozen=True)
class ConfigMigrationReport:
    source_root: Path
    destination_root: Path
    env_variables: int
    table_rows: dict[str, int]
    backup_path: Path | None


def _database(root: Path) -> Path:
    return root / "foundation.sqlite3"


def _table_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    if not rows:
        raise ValueError(f"Configuration table is missing: {table}")
    return [str(row[1]) for row in rows]


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone() is not None


def _backup_database(database: Path) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup = database.with_name(f"{database.name}.pre-config-migration-{timestamp}.bak")
    source = sqlite3.connect(database)
    target = sqlite3.connect(backup)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return backup


def _copy_table(
    source: sqlite3.Connection,
    destination: sqlite3.Connection,
    table: str,
    *,
    replace_singleton: bool = False,
) -> int:
    source_columns = _table_columns(source, table)
    destination_columns = _table_columns(destination, table)
    columns = [column for column in source_columns if column in destination_columns]
    if not columns:
        raise ValueError(f"No compatible columns found for configuration table: {table}")
    rows = source.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
    if not rows:
        return 0
    if replace_singleton:
        destination.execute(f"DELETE FROM {table}")
    elif table == "model_catalog":
        profile_ids = [row[columns.index("profile_id")] for row in rows]
        if profile_ids:
            placeholders = ", ".join("?" for _ in profile_ids)
            destination.execute(
                f"DELETE FROM {table} WHERE profile_id IN ({placeholders})",
                profile_ids,
            )
    elif table == "model_profiles":
        # Keep Web-only profiles, but ensure copied profiles have Desktop values.
        pass
    elif table == "audio_transcription_profiles":
        # A freshly initialized Web database contains these built-in templates.
        # Desktop profiles use generated IDs, so an ID-only upsert would leave
        # both sets visible after migration.
        destination.execute(
            f"DELETE FROM {table} WHERE id IN (?, ?)",
            ("audio-siliconflow", "audio-qianwen"),
        )
        profile_id_index = columns.index("id")
        rows = [row for row in rows if row[profile_id_index] != "audio-siliconflow"]
    elif table in {"audio_transcription_profiles", "video_understanding_profiles"}:
        profile_ids = [row[columns.index("id")] for row in rows]
        if profile_ids:
            placeholders = ", ".join("?" for _ in profile_ids)
            destination.execute(
                f"DELETE FROM {table} WHERE id IN ({placeholders})",
                profile_ids,
            )

    placeholders = ", ".join("?" for _ in columns)
    update_columns = [column for column in columns if column not in {"id", "singleton", "profile_id", "model_id"}]
    conflict_clause = (
        "DO UPDATE SET " + ", ".join(f"{column}=excluded.{column}" for column in update_columns)
        if update_columns
        else "DO NOTHING"
    )
    destination.executemany(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) ON CONFLICT {conflict_clause}",
        rows,
    )
    return len(rows)


def migrate_desktop_configuration(
    source_root: Path,
    destination_root: Path,
    *,
    dry_run: bool = False,
) -> ConfigMigrationReport:
    """Migrate Desktop service configuration into an isolated Web state root."""

    source_root = source_root.expanduser().resolve()
    destination_root = destination_root.expanduser().resolve()
    if source_root == destination_root:
        raise ValueError("Desktop and Web state roots must be different")
    source_database = _database(source_root)
    destination_database = _database(destination_root)
    source_env_path = source_root / ".env"
    destination_root.mkdir(parents=True, exist_ok=True)
    if not source_database.is_file():
        raise FileNotFoundError(f"Desktop database not found: {source_database}")
    if not destination_database.is_file():
        raise FileNotFoundError(f"Web database not found: {destination_database}; start Web once first")

    source_env = LocalEnvStore(source_env_path)
    source = sqlite3.connect(source_database)
    source.row_factory = sqlite3.Row
    destination = sqlite3.connect(destination_database)
    destination.row_factory = sqlite3.Row
    backup: Path | None = None
    table_rows: dict[str, int] = {}
    try:
        for table in CONFIG_TABLES:
            table_rows[table] = len(source.execute(f"SELECT 1 FROM {table}").fetchall()) if _has_table(source, table) else 0
        if dry_run:
            return ConfigMigrationReport(source_root, destination_root, len(source_env.values), table_rows, None)

        backup = _backup_database(destination_database)
        destination.execute("PRAGMA foreign_keys = ON")
        # Catalog rows reference profiles, so profiles are inserted first.
        for table in ("model_profiles", "model_catalog"):
            _copy_table(source, destination, table)
        for table in ("context_settings", "application_settings"):
            _copy_table(source, destination, table, replace_singleton=True)
        for table in ("audio_transcription_profiles", "video_understanding_profiles"):
            _copy_table(source, destination, table)
        if _has_table(source, "realtime_speech_profiles"):
            _copy_table(source, destination, "realtime_speech_profiles", replace_singleton=True)
        destination.commit()

        target_env = LocalEnvStore(destination_root / ".env")
        for name, value in source_env.values.items():
            target_env.set(name, value)
    except Exception:
        destination.rollback()
        raise
    finally:
        destination.close()
        source.close()
    return ConfigMigrationReport(source_root, destination_root, len(source_env.values), table_rows, backup)
