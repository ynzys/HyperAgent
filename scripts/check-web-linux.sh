#!/usr/bin/env bash
set -euo pipefail

fail=0
if [[ "$(uname -s)" != "Linux" ]]; then
  echo "FAIL: this checker must run on Linux"; fail=1
fi
arch="$(uname -m)"
if [[ "${arch}" != "x86_64" && "${arch}" != "amd64" && "${arch}" != "aarch64" && "${arch}" != "arm64" ]]; then
  echo "FAIL: Web package supports Linux x86_64 and aarch64; detected ${arch}"; fail=1
else
  echo "OK: Linux ${arch}"
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "FAIL: python3 is not installed"; fail=1
else
  if python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "OK: Python $(python3 --version)"
  else
    echo "FAIL: Python 3.11 or newer is required"; fail=1
  fi
fi
if python3 -c 'import sqlite3; raise SystemExit(0 if sqlite3.sqlite_version_info >= (3, 35) else 1)' 2>/dev/null; then
  echo "OK: SQLite $(python3 -c 'import sqlite3; print(sqlite3.sqlite_version)')"
else
  echo "FAIL: Python SQLite 3.35 or newer is required"; fail=1
fi
if command -v systemctl >/dev/null 2>&1; then echo "OK: systemd available"; else echo "FAIL: systemd is required by the first Linux package"; fail=1; fi
if python3 -c 'import venv' 2>/dev/null; then
  probe_dir="$(mktemp -d)"
  probe_log="${probe_dir}.log"
  trap 'rm -rf "$probe_dir" "$probe_log"' EXIT
  if python3 -m venv "$probe_dir" >"$probe_log" 2>&1; then
    echo "OK: Python venv and ensurepip"
  else
    echo "FAIL: Python venv cannot bootstrap ensurepip (install the matching python3.X-venv package)"
    sed -n '1,6p' "$probe_log"
    fail=1
  fi
else
  echo "FAIL: Python venv module is required (install the matching python3.X-venv package)"
  fail=1
fi
if command -v clamscan >/dev/null 2>&1; then
  if clamscan --version >/dev/null 2>&1; then
    echo "OK: ClamAV $(clamscan --version | head -n 1)"
  else
    echo "WARN: clamscan is installed but cannot start; install.sh will try to repair ClamAV"
  fi
else
  echo "WARN: ClamAV is not installed; install.sh will attempt automatic installation"
fi
if [[ "${fail}" -ne 0 ]]; then exit 1; fi
echo "Linux Web deployment prerequisites are satisfied."
