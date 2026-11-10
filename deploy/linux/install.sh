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
AUTO_INSTALL_CLAMAV="${HYDROAGENT_INSTALL_CLAMAV:-1}"
INSTALL_CSRF_ORIGINS="${HYDROAGENT_WEB_CSRF_ORIGINS:-}"

has_clamav_signatures() {
  local root
  for root in /var/lib/clamav /var/lib/clamav-data /var/lib/clamav/clamav; do
    if [[ -d "${root}" ]] && find "${root}" -maxdepth 1 -type f \
      \( -name '*.cvd' -o -name '*.cld' -o -name '*.db' -o -name '*.inc' \) \
      -print -quit 2>/dev/null | grep -q .; then
      return 0
    fi
  done
  return 1
}

install_clamav_packages() {
  if command -v clamscan >/dev/null 2>&1; then
    return 0
  fi
  if [[ "${AUTO_INSTALL_CLAMAV}" == "0" || "${AUTO_INSTALL_CLAMAV}" == "false" ]]; then
    echo "ClamAV is required for attachment uploads. Install it manually or rerun without HYDROAGENT_INSTALL_CLAMAV=0." >&2
    return 1
  fi
  echo "ClamAV scanner not found; attempting automatic installation..." >&2
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y clamav clamav-freshclam
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y clamav clamav-update
  elif command -v yum >/dev/null 2>&1; then
    yum install -y clamav clamav-update
  elif command -v pacman >/dev/null 2>&1; then
    pacman -Sy --noconfirm clamav
  else
    echo "Unable to install ClamAV automatically: supported package manager not found (apt-get, dnf, yum, or pacman)." >&2
    return 1
  fi
  command -v clamscan >/dev/null 2>&1 || {
    echo "ClamAV installation completed but clamscan is still unavailable." >&2
    return 1
  }
}

refresh_clamav_signatures() {
  if has_clamav_signatures; then
    return 0
  fi
  if command -v systemctl >/dev/null 2>&1; then
    for unit in clamav-freshclam.service freshclam.service; do
      if systemctl list-unit-files "${unit}" --no-legend 2>/dev/null | grep -q "${unit}"; then
        systemctl enable --now "${unit}" || true
        for _ in $(seq 1 30); do
          has_clamav_signatures && return 0
          sleep 2
        done
      fi
    done
  fi
  if command -v freshclam >/dev/null 2>&1; then
    echo "ClamAV signatures not found; downloading the initial database..." >&2
    freshclam --stdout || true
  fi
  has_clamav_signatures
}

verify_clamav() {
  local probe
  probe="$(mktemp)"
  printf 'HydroAgent ClamAV installation probe\n' > "${probe}"
  if ! clamscan --no-summary "${probe}" >/dev/null 2>&1; then
    rm -f "${probe}"
    echo "ClamAV is installed but its virus database is unavailable or unusable." >&2
    return 1
  fi
  rm -f "${probe}"
}

ensure_clamav() {
  install_clamav_packages
  refresh_clamav_signatures || {
    echo "Unable to initialize the ClamAV virus database. Attachment uploads will not work until ClamAV is fixed." >&2
    return 1
  }
  verify_clamav
  echo "ClamAV scanner and virus database are ready." >&2
}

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
if [[ -n "${INSTALL_CSRF_ORIGINS}" ]]; then
  python3 - "${INSTALL_CSRF_ORIGINS}" <<'PY'
import sys
from urllib.parse import urlsplit

for value in sys.argv[1].split(","):
    origin = value.strip()
    try:
        parsed = urlsplit(origin)
        valid_port = parsed.port is None or 1 <= parsed.port <= 65535
    except ValueError:
        valid_port = False
        parsed = urlsplit("")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not valid_port
    ):
        raise SystemExit(f"Invalid HTTPS origin in HYDROAGENT_WEB_CSRF_ORIGINS: {origin}")
PY
fi
ensure_clamav

if ! id hydroagent-web >/dev/null 2>&1; then
  useradd --system --home-dir "${STATE_ROOT}" --shell /usr/sbin/nologin hydroagent-web
fi
mkdir -p "${PREFIX}" "${STATE_ROOT}/data" "${STATE_ROOT}/projects" "${LOG_ROOT}"
# Stop a running instance before replacing files so an old process can never
# keep serving mixed old/new code, and drop stale files from prior versions.
if systemctl list-unit-files hydroagent-web.service --no-legend 2>/dev/null | grep -q hydroagent-web; then
  systemctl stop hydroagent-web.service 2>/dev/null || true
fi
systemctl stop hydroagent-publisher.service 2>/dev/null || true
rm -rf "${PREFIX}/backend" "${PREFIX}/frontend" "${PREFIX}/packages" "${PREFIX}/bin"
cp -a "${PACKAGE_ROOT}/backend" "${PACKAGE_ROOT}/frontend" "${PACKAGE_ROOT}/packages" "${PACKAGE_ROOT}/product.config.json" "${PREFIX}/"
cp -a "${PACKAGE_ROOT}/bin" "${PREFIX}/"
chmod 0755 "${PREFIX}/bin/hydroagent-publisher"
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
if [[ -n "${INSTALL_CSRF_ORIGINS}" ]]; then
  python3 - /etc/hydroagent-web/web.env "${INSTALL_CSRF_ORIGINS}" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
origins = ",".join(value.strip() for value in sys.argv[2].split(","))
content = path.read_text(encoding="utf-8")
lines = [
    line for line in content.splitlines()
    if not re.match(r"^\s*HYDROAGENT_WEB_CSRF_ORIGINS\s*=", line)
]
lines.append(f"HYDROAGENT_WEB_CSRF_ORIGINS={origins}")
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
  chown root:hydroagent-web /etc/hydroagent-web/web.env
  chmod 0640 /etc/hydroagent-web/web.env
fi
install -m 0644 "${PACKAGE_ROOT}/systemd/hydroagent-publisher.service" /etc/systemd/system/hydroagent-publisher.service
install -m 0644 "${PACKAGE_ROOT}/systemd/hydroagent-web.service" /etc/systemd/system/hydroagent-web.service
systemctl daemon-reload
systemctl enable hydroagent-web.service hydroagent-publisher.service
systemctl restart hydroagent-publisher.service
# Use restart instead of enable --now: enable --now is a no-op when the unit is
# already running, which silently left upgraded code unloaded on upgrades.
# restart both starts a fresh install and reloads new code on an upgrade.
systemctl restart hydroagent-web.service
echo "HydroAgent Web installed at ${PREFIX}."
echo "Configuration: /etc/hydroagent-web/web.env"
echo "Data: ${STATE_ROOT}/data"
