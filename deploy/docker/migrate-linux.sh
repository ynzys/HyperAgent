#!/bin/bash
set -eu
cd "$(dirname "$0")"
exec python3 -I migrate_linux.py "$@"
