#!/usr/bin/env bash
# 一键启动：后端 + Vite + Tauri App（macOS/Linux）
# 与 scripts/start-all.ps1 等价的 shell 版本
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
LEGACY_DATA_DIR_NAME="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" migration.legacyDataDirName)"
DATA_DIR_ENV="${TECHNICAL_PREFIX}_DATA_DIR"
LOG_DIR_ENV="${TECHNICAL_PREFIX}_LOG_DIR"
RUNTIME_PORT_ENV="${TECHNICAL_PREFIX}_RUNTIME_PORT"
LEGACY_PREFIX="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" migration.legacyTechnicalPrefix)"
LEGACY_DATA_DIR_ENV="${LEGACY_PREFIX}_DATA_DIR"

CURRENT_DEFAULT="$HOME/$DATA_DIR_NAME"
LEGACY_DEFAULT="$HOME/$LEGACY_DATA_DIR_NAME"
if [ -n "${!DATA_DIR_ENV:-}" ]; then
  DATA_ROOT="${!DATA_DIR_ENV}"
elif [ -n "${!LEGACY_DATA_DIR_ENV:-}" ]; then
  DATA_ROOT="${!LEGACY_DATA_DIR_ENV}"
else
  if [ ! -e "$CURRENT_DEFAULT" ] && [ -e "$LEGACY_DEFAULT" ]; then
    mv "$LEGACY_DEFAULT" "$CURRENT_DEFAULT"
  fi
  DATA_ROOT="$CURRENT_DEFAULT"
fi
if [ "$DATA_ROOT" = "$LEGACY_DEFAULT" ]; then
  if [ ! -e "$CURRENT_DEFAULT" ] && [ -e "$LEGACY_DEFAULT" ]; then
    mv "$LEGACY_DEFAULT" "$CURRENT_DEFAULT"
  fi
  DATA_ROOT="$CURRENT_DEFAULT"
fi
STATE_ROOT="$DATA_ROOT"
LOG_ROOT="${!LOG_DIR_ENV:-$STATE_ROOT/logs}"
mkdir -p "$LOG_ROOT"

export "${DATA_DIR_ENV}=${DATA_ROOT}"
export "${LOG_DIR_ENV}=${LOG_ROOT}"
export "${RUNTIME_PORT_ENV}=8765"

BACKEND_LOG="$LOG_ROOT/backend.log"
BACKEND_ERR="$LOG_ROOT/backend.error.log"
VITE_LOG="$LOG_ROOT/vite.log"
VITE_ERR="$LOG_ROOT/vite.error.log"

# ANSI 颜色
C_RED=$'\033[0;31m'
C_GREEN=$'\033[0;32m'
C_YELLOW=$'\033[0;33m'
C_CYAN=$'\033[0;36m'
C_GRAY=$'\033[0;90m'
C_NC=$'\033[0m'

BACKEND_PID=""
VITE_PID=""
OWNS_BACKEND=0
OWNS_VITE=0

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
  local dep_file="$src_tauri/target/debug/app.d"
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
}
trap cleanup EXIT

printf "${C_CYAN}=== %s 一键启动 ===${C_NC}\n" "$PRODUCT_NAME"
printf "${C_GRAY}数据目录: %s${C_NC}\n" "$DATA_ROOT"
printf "${C_GRAY}日志目录: %s${C_NC}\n" "$LOG_ROOT"

HEALTH=""
if port_in_use 8765; then
  printf "${C_YELLOW}[1/3] 端口 8765 已被占用，复用已有后端...${C_NC}\n"
  HEALTH="$(wait_for_runtime 8765 10)"
else
  printf "${C_YELLOW}[1/3] 启动后端 (port 8765)...${C_NC}\n"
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
    exec "$PYTHON" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765 --reload
  ) >"$BACKEND_LOG" 2>"$BACKEND_ERR" &
  BACKEND_PID=$!
  OWNS_BACKEND=1
  HEALTH="$(wait_for_runtime 8765 60)"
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

if port_in_use 7173; then
  printf "${C_YELLOW}[2/3] 端口 7173 已被占用，复用已有前端...${C_NC}\n"
else
  printf "${C_YELLOW}[2/3] 启动前端 Vite (port 7173)...${C_NC}\n"
  (
    cd "$ROOT/frontend" || exit 1
    exec "$NPM" run dev
  ) >"$VITE_LOG" 2>"$VITE_ERR" &
  VITE_PID=$!
  OWNS_VITE=1
  if ! wait_for_port 7173 30; then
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
  "$NPM" run tauri dev
)
TAURI_EXIT=$?
if [ "$TAURI_EXIT" -ne 0 ]; then
  printf "${C_RED}Tauri App 退出，代码: ${TAURI_EXIT}${C_NC}\n"
  exit 1
fi

printf "${C_GREEN}已停止本次启动的服务。${C_NC}\n"
