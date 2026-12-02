#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this uninstaller as root, for example: sudo ./uninstall.sh" >&2
  exit 1
fi
systemctl disable --now hyperagent-publisher.service hyperagent-web.service 2>/dev/null || true
rm -f /etc/systemd/system/hyperagent-web.service /etc/systemd/system/hyperagent-publisher.service
systemctl daemon-reload
rm -rf "${HYPERAGENT_WEB_PREFIX:-/opt/hyperagent-web}"
echo "HyperAgent Web binaries removed. Data under /var/lib/hyperagent-web was preserved."
