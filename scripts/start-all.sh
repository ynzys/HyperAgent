#!/usr/bin/env bash
# 一键启动：后端 + Vite + Tauri App（macOS/Linux）
# 与 scripts/start-ds.ps1 等价的 shell 版本
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$SCRIPT_DIR")"

if command -v python3 >/dev/null 2>&1; then
  PRODUCT_PYTHON="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PRODUCT_PYTHON="$(command -v python)"
else
  printf "未找到 python3/python。\n" >&2
  exit 1
fi

PRODUCT_NAME="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" productName)"
TECHNICAL_PREFIX="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" technicalPrefix)"
DATA_DIR_NAME="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" paths.dataDirName)"
RUNTIME_PORT="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" ports.developmentRuntime)"
VITE_PORT="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" ports.viteDevelopment)"
DATA_DIR_ENV="${TECHNICAL_PREFIX}_DATA_DIR"
LOG_DIR_ENV="${TECHNICAL_PREFIX}_LOG_DIR"
RUNTIME_PORT_ENV="${TECHNICAL_PREFIX}_RUNTIME_PORT"
CLAMAV_DIR_ENV="${TECHNICAL_PREFIX}_CLAMAV_DIR"
CLAMAV_DB_DIR_ENV="${TECHNICAL_PREFIX}_CLAMAV_DB_DIR"
CLAMAV_CONFIG_ENV="${TECHNICAL_PREFIX}_CLAMAV_CONFIG"
CLAMAV_SOCKET_ENV="${TECHNICAL_PREFIX}_CLAMAV_SOCKET"

# The development launcher always uses a profile separate from installed
# releases. This intentionally overrides any inherited DATA_DIR value.
DATA_ROOT="$HOME/${DATA_DIR_NAME}-dev"
STATE_ROOT="$DATA_ROOT"
LOG_ROOT="$STATE_ROOT/logs"
mkdir -p "$LOG_ROOT"

export "${DATA_DIR_ENV}=${DATA_ROOT}"
export "${LOG_DIR_ENV}=${LOG_ROOT}"
export "${RUNTIME_PORT_ENV}=${RUNTIME_PORT}"

BACKEND_LOG="$LOG_ROOT/backend.log"
BACKEND_ERR="$LOG_ROOT/backend.error.log"
VITE_LOG="$LOG_ROOT/vite.log"
VITE_ERR="$LOG_ROOT/vite.error.log"
CLAMAV_LOG="$LOG_ROOT/clamd.log"

# ANSI 颜色
C_RED=$'\033[0;31m'
C_GREEN=$'\033[0;32m'
C_YELLOW=$'\033[0;33m'
C_CYAN=$'\033[0;36m'
C_GRAY=$'\033[0;90m'
C_NC=$'\033[0m'

BACKEND_PID=""
VITE_PID=""
CLAMD_PID=""
OWNS_BACKEND=0
OWNS_VITE=0
OWNS_CLAMD=0

# 依次尝试候选命令，返回首个可用的绝对路径
resolve_cmd() {
  for c in "$@"; do
    if command -v "$c" >/dev/null 2>&1; then
      command -v "$c"
      return 0
    fi
  done
  return 1
}

ensure_clamav() {
  local brew_path=""
  local clamav_prefix=""
  local clamscan_path=""
  local freshclam_path=""
  local clamd_path=""
  local clamdscan_path=""
  local db_root=""
  local config_root=""
  local config_file=""
  local database_present=""

  clamscan_path="$(command -v clamscan 2>/dev/null || true)"
  if [ -z "$clamscan_path" ]; then
    brew_path="$(command -v brew 2>/dev/null || true)"
    if [ -z "$brew_path" ]; then
      printf "${C_RED}未找到 ClamAV。请先安装 Homebrew，然后重新启动。${C_NC}\n" >&2
      return 1
    fi
    printf "${C_YELLOW}未找到 ClamAV，正在通过 Homebrew 自动安装...${C_NC}\n"
    if ! "$brew_path" install clamav; then
      printf "${C_RED}ClamAV 自动安装失败。${C_NC}\n" >&2
      return 1
    fi
  fi

  brew_path="${brew_path:-$(command -v brew 2>/dev/null || true)}"
  if [ -n "$brew_path" ]; then
    clamav_prefix="$("$brew_path" --prefix clamav 2>/dev/null || true)"
    if [ -n "$clamav_prefix" ] && [ -x "$clamav_prefix/bin/clamscan" ]; then
      PATH="$clamav_prefix/bin:$PATH"
      export PATH
      clamscan_path="$clamav_prefix/bin/clamscan"
      freshclam_path="$clamav_prefix/bin/freshclam"
      clamdscan_path="$clamav_prefix/bin/clamdscan"
      clamd_path="$clamav_prefix/sbin/clamd"
    fi
  fi

  clamscan_path="$(command -v clamscan 2>/dev/null || true)"
  if [ -z "$clamscan_path" ]; then
    printf "${C_RED}ClamAV 安装后仍未找到 clamscan。${C_NC}\n" >&2
    return 1
  fi

  if [ -n "$clamav_prefix" ] && [ -x "$freshclam_path" ]; then
    db_root="$DATA_ROOT/runtime/clamav-db"
    config_root="$DATA_ROOT/runtime/clamav"
    config_file="$config_root/freshclam.conf"
    local clamd_config="$config_root/clamd.conf"
    local clamd_socket="$config_root/clamd.sock"
    mkdir -p "$db_root" "$config_root"
    export "${CLAMAV_DIR_ENV}=${clamav_prefix}"
    export "${CLAMAV_DB_DIR_ENV}=${db_root}"
    export "${CLAMAV_CONFIG_ENV}=${clamd_config}"
    export "${CLAMAV_SOCKET_ENV}=${clamd_socket}"

    if [ ! -f "$config_file" ]; then
      cat >"$config_file" <<EOF
DatabaseDirectory $db_root
DatabaseMirror database.clamav.net
Checks 24
Foreground yes
EOF
    fi

    database_present="$(find "$db_root" -maxdepth 1 -type f \( -name '*.cvd' -o -name '*.cld' -o -name '*.db' \) -print -quit 2>/dev/null || true)"
    if [ -z "$database_present" ]; then
      printf "${C_YELLOW}ClamAV 病毒库不存在，正在自动初始化...${C_NC}\n"
      if ! "$freshclam_path" --config-file="$config_file" --datadir="$db_root"; then
        printf "${C_YELLOW}病毒库初始化失败，附件会暂时按安全策略拒绝，稍后可重试。${C_NC}\n" >&2
      fi
    fi

    if [ -x "$clamd_path" ] && [ -x "$clamdscan_path" ]; then
      if [ ! -S "$clamd_socket" ]; then
        rm -f "$clamd_socket"
        cat >"$clamd_config" <<EOF
DatabaseDirectory $db_root
LocalSocket $clamd_socket
PidFile $config_root/clamd.pid
LogFile $CLAMAV_LOG
Foreground yes
EOF
        printf "${C_YELLOW}正在启动 ClamAV 常驻扫描服务...${C_NC}\n"
        "$clamd_path" --config-file="$clamd_config" >"$CLAMAV_LOG" 2>&1 &
        CLAMD_PID=$!
        OWNS_CLAMD=1
        for _ in $(seq 1 30); do
          [ -S "$clamd_socket" ] && break
          sleep 0.5
        done
      fi
      if [ ! -S "$clamd_socket" ]; then
        printf "${C_RED}ClamAV 常驻扫描服务启动失败。${C_NC}\n" >&2
        return 1
      fi
    else
      printf "${C_YELLOW}未找到 clamd/clamdscan，将使用 clamscan 兼容模式。${C_NC}\n"
    fi
  fi
}

port_in_use() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

# 递归终止进程树（父进程 -> 子进程）
kill_tree() {
  local pid="$1"
  [ -z "$pid" ] && return 0
  local child
  for child in $(pgrep -P "$pid" 2>/dev/null); do
    kill_tree "$child"
  done
  kill "$pid" 2>/dev/null
}

show_log_tail() {
  if [ -f "$1" ]; then
    printf "\n--- %s (last 30 lines) ---\n" "$1"
    tail -n 30 "$1" 2>/dev/null || true
  fi
}

# 等待后端 /health 就绪，成功后输出响应 JSON
wait_for_runtime() {
  local port="$1" timeout="$2"
  local deadline=$(( $(date +%s) + timeout ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    local resp
    resp="$(curl -s --max-time 2 "http://127.0.0.1:${port}/health" 2>/dev/null)" || resp=""
    if printf '%s' "$resp" | grep -q '"ok"'; then
      printf '%s' "$resp"
      return 0
    fi
    sleep 0.5
  done
  return 1
}

# 等待端口进入监听状态
wait_for_port() {
  local port="$1" timeout="$2"
  local deadline=$(( $(date +%s) + timeout ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    if port_in_use "$port"; then return 0; fi
    sleep 0.5
  done
  return 1
}

clear_stale_tauri_target() {
  local src_tauri="$ROOT/frontend/src-tauri"
  local dep_file="$src_tauri/target/debug/hyperagent.d"
  [ -f "$dep_file" ] || return 0
  if grep -F "$src_tauri" "$dep_file" >/dev/null 2>&1; then
    return 0
  fi
  printf "${C_YELLOW}  检测到 Tauri 构建缓存仍指向旧目录，正在清理...${C_NC}\n"
  (cd "$src_tauri" && cargo clean)
}

cleanup() {
  printf "\n${C_CYAN}=== 关闭中 ===${C_NC}\n"
  if [ "$OWNS_VITE" = "1" ] && [ -n "$VITE_PID" ] && kill -0 "$VITE_PID" 2>/dev/null; then
    kill_tree "$VITE_PID"
    printf "  ${C_GRAY}已停止本次启动的 Vite${C_NC}\n"
  fi
  if [ "$OWNS_BACKEND" = "1" ] && [ -n "$BACKEND_PID" ] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill_tree "$BACKEND_PID"
    printf "  ${C_GRAY}已停止本次启动的 Runtime${C_NC}\n"
  fi
  if [ "$OWNS_CLAMD" = "1" ] && [ -n "$CLAMD_PID" ] && kill -0 "$CLAMD_PID" 2>/dev/null; then
    kill_tree "$CLAMD_PID"
    printf "  ${C_GRAY}已停止本次启动的 ClamAV 服务${C_NC}\n"
  fi
}
trap cleanup EXIT

printf "${C_CYAN}=== %s 一键启动 ===${C_NC}\n" "$PRODUCT_NAME"
printf "${C_GRAY}数据目录: %s${C_NC}\n" "$DATA_ROOT"
printf "${C_GRAY}日志目录: %s${C_NC}\n" "$LOG_ROOT"

if ! ensure_clamav; then
  exit 1
fi

HEALTH=""
if port_in_use ${RUNTIME_PORT}; then
  printf "${C_YELLOW}[1/3] 端口 ${RUNTIME_PORT} 已被占用，复用已有后端...${C_NC}\n"
  HEALTH="$(wait_for_runtime ${RUNTIME_PORT} 10)"
else
  printf "${C_YELLOW}[1/3] 启动后端 (port ${RUNTIME_PORT})...${C_NC}\n"
  # 优先使用后端 venv（含 uvicorn），再回退到系统 python3/python
  if [ -x "$ROOT/backend/.venv/bin/python" ]; then
    PYTHON="$ROOT/backend/.venv/bin/python"
  else
    PYTHON="$(resolve_cmd python3 python)"
  fi
  if [ -z "$PYTHON" ]; then
    printf "${C_RED}未找到 python3/python（或 backend/.venv）。${C_NC}\n"
    exit 1
  fi
  (
    cd "$ROOT" || exit 1
    # Watch only the app package and bound graceful shutdown: open SSE streams
    # otherwise make the reloader wait forever while still holding the port.
    exec "$PYTHON" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port ${RUNTIME_PORT} \
      --reload --reload-dir "$ROOT/backend/app" --timeout-graceful-shutdown 3
  ) >"$BACKEND_LOG" 2>"$BACKEND_ERR" &
  BACKEND_PID=$!
  OWNS_BACKEND=1
  HEALTH="$(wait_for_runtime ${RUNTIME_PORT} 60)"
fi

if [ -z "$HEALTH" ]; then
  show_log_tail "$BACKEND_LOG"
  show_log_tail "$BACKEND_ERR"
  printf "${C_RED}%s Runtime 启动失败或超时。${C_NC}\n" "$PRODUCT_NAME"
  exit 1
fi
printf "  ${C_GREEN}后端已就绪 ✅${C_NC}\n"
printf '%s' "$HEALTH" \
  | sed -nE 's/.*"data_root"[[:space:]]*:[[:space:]]*"([^"]*)".*/  Runtime data_root: \1/p'
printf '%s' "$HEALTH" \
  | sed -nE 's/.*"log_root"[[:space:]]*:[[:space:]]*"([^"]*)".*/  Runtime log_root: \1/p'

NPM="$(resolve_cmd npm)"
if [ -z "$NPM" ]; then
  printf "${C_RED}未找到 npm。${C_NC}\n"
  exit 1
fi

if port_in_use ${VITE_PORT}; then
  printf "${C_YELLOW}[2/3] 端口 ${VITE_PORT} 已被占用，复用已有前端...${C_NC}\n"
else
  printf "${C_YELLOW}[2/3] 启动前端 Vite (port ${VITE_PORT})...${C_NC}\n"
  (
    cd "$ROOT/frontend" || exit 1
    exec "$NPM" run dev
  ) >"$VITE_LOG" 2>"$VITE_ERR" &
  VITE_PID=$!
  OWNS_VITE=1
  if ! wait_for_port ${VITE_PORT} 30; then
    show_log_tail "$VITE_LOG"
    show_log_tail "$VITE_ERR"
    printf "${C_RED}Vite 启动失败或超时。${C_NC}\n"
    exit 1
  fi
fi
printf "  ${C_GREEN}前端已就绪 ✅${C_NC}\n"

printf "${C_YELLOW}[3/3] 启动 Tauri App...${C_NC}\n"
clear_stale_tauri_target
(
  cd "$ROOT/frontend" || exit 1
  "$NPM" run tauri:dev
)
TAURI_EXIT=$?
if [ "$TAURI_EXIT" -ne 0 ]; then
  printf "${C_RED}Tauri App 退出，代码: ${TAURI_EXIT}${C_NC}\n"
  exit 1
fi

printf "${C_GREEN}已停止本次启动的服务。${C_NC}\n"
