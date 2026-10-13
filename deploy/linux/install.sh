#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root, for example: sudo ./install.sh" >&2
  exit 1
fi

PACKAGE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${HYDROAGENT_WEB_PREFIX:-/opt/hydroagent-web}"
STATE_ROOT="${HYDROAGENT_WEB_STATE_ROOT:-/var/lib/hydroagent-web}"
LOG_ROOT="${HYDROAGENT_WEB_LOG_ROOT:-/var/log/hydroagent-web}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required (Python 3.11 or newer)." >&2
  exit 1
fi
if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemd is required by this deployment package." >&2
  exit 1
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required")
try:
    import venv
except ImportError as exc:
    raise SystemExit("Python venv module is required (install the matching python3.X-venv package)") from exc
PY

if ! id hydroagent-web >/dev/null 2>&1; then
  useradd --system --home-dir "${STATE_ROOT}" --shell /usr/sbin/nologin hydroagent-web
fi
mkdir -p "${PREFIX}" "${STATE_ROOT}/data" "${STATE_ROOT}/projects" "${LOG_ROOT}"
cp -a "${PACKAGE_ROOT}/backend" "${PACKAGE_ROOT}/frontend" "${PACKAGE_ROOT}/packages" "${PACKAGE_ROOT}/product.config.json" "${PREFIX}/"
cp -a "${PACKAGE_ROOT}/bin" "${PREFIX}/"
if ! python3 -m venv --clear "${PREFIX}/venv"; then
  echo "Python could not bootstrap ensurepip. Install the matching python3.X-venv package and rerun ./install.sh." >&2
  exit 1
fi
"${PREFIX}/venv/bin/python" -m pip install --upgrade pip
"${PREFIX}/venv/bin/python" -m pip install "${PREFIX}/packages/hydroagent-runtime"
"${PREFIX}/venv/bin/python" -m pip install "${PREFIX}/backend[deepagents]"
chown -R hydroagent-web:hydroagent-web "${STATE_ROOT}" "${LOG_ROOT}"
install -d -m 0755 /etc/hydroagent-web /etc/systemd/system
if [[ ! -f /etc/hydroagent-web/web.env ]]; then
  install -m 0640 -o root -g hydroagent-web "${PACKAGE_ROOT}/config/web.env.example" /etc/hydroagent-web/web.env
fi
install -m 0644 "${PACKAGE_ROOT}/systemd/hydroagent-web.service" /etc/systemd/system/hydroagent-web.service
systemctl daemon-reload
systemctl enable --now hydroagent-web.service
echo "HydroAgent Web installed at ${PREFIX}."
echo "Configuration: /etc/hydroagent-web/web.env"
echo "Data: ${STATE_ROOT}/data"
