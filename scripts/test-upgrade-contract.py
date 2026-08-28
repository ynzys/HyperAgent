"""Validate release update metadata and user-data preservation contracts."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def assert_update_manifest(path: Path) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise AssertionError("Update manifest must be an object")
    version = document.get("version")
    platforms = document.get("platforms")
    if not isinstance(version, str) or not version.strip():
        raise AssertionError("Update manifest must contain a version")
    if not isinstance(platforms, dict) or not platforms:
        raise AssertionError("Update manifest must contain platform entries")
    for target, entry in platforms.items():
        if not isinstance(target, str) or not target.strip():
            raise AssertionError("Update platform target must be a non-empty string")
        if not isinstance(entry, dict):
            raise AssertionError(f"Update entry for {target} must be an object")
        for field in ("url", "signature"):
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                raise AssertionError(f"Update entry for {target} must contain {field}")


def assert_user_data_preserved(before: Path, after: Path) -> None:
    before_connection = sqlite3.connect(before)
    after_connection = sqlite3.connect(after)
    try:
        before_tables = {
            row[0]
            for row in before_connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        after_tables = {
            row[0]
            for row in after_connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        missing = sorted(before_tables - after_tables)
        if missing:
            raise AssertionError(f"Upgrade removed user-data tables: {', '.join(missing)}")
        before_projects = before_connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        after_projects = after_connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        if before_projects != after_projects:
            raise AssertionError("Upgrade changed the number of registered projects")
    finally:
        before_connection.close()
        after_connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--before-db", type=Path)
    parser.add_argument("--after-db", type=Path)
    args = parser.parse_args()
    if args.manifest:
        assert_update_manifest(args.manifest)
    if bool(args.before_db) != bool(args.after_db):
        raise SystemExit("--before-db and --after-db must be provided together")
    if args.before_db and args.after_db:
        assert_user_data_preserved(args.before_db, args.after_db)
    if not args.manifest and not args.before_db:
        raise SystemExit("Provide --manifest or a database pair")
    print("Upgrade contract passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
