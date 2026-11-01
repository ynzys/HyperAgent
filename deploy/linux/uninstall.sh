#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this uninstaller as root, for example: sudo ./uninstall.sh" >&2
  exit 1
fi
systemctl disable --now hydroagent-publisher.service hydroagent-web.service 2>/dev/null || true
rm -f /etc/systemd/system/hydroagent-web.service /etc/systemd/system/hydroagent-publisher.service
systemctl daemon-reload
rm -rf "${HYDROAGENT_WEB_PREFIX:-/opt/hydroagent-web}"
echo "HydroAgent Web binaries removed. Data under /var/lib/hydroagent-web was preserved."
