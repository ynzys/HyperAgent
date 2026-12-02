"""Migrate Desktop service configuration into the local Web profile."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config_migration import migrate_desktop_configuration  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path.home() / ".hyperagent",
        help="Desktop state root",
    )
    parser.add_argument(
        "--destination",
        type=Path,
        default=Path.home() / ".hyperagent-web-dev" / "data",
        help="Web state root",
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect without changing Web state")
    args = parser.parse_args()
    report = migrate_desktop_configuration(args.source, args.destination, dry_run=args.dry_run)
    print(json.dumps({
        "source": str(report.source_root),
        "destination": str(report.destination_root),
        "env_variables": report.env_variables,
        "table_rows": report.table_rows,
        "backup": str(report.backup_path) if report.backup_path else None,
        "dry_run": args.dry_run,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
