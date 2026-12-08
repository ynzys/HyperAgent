#!/usr/bin/env bash
# 一键停止：后端 + Tauri App + 前端（macOS/Linux）
# macOS/Linux shell 版本；Windows 桌面开发使用 scripts/stop-ds.ps1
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
RUNTIME_PORT="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" ports.developmentRuntime)"
VITE_PORT="$("$PRODUCT_PYTHON" "$ROOT/scripts/product-config.py" ports.viteDevelopment)"

C_RED=$'\033[0;31m'
C_GREEN=$'\033[0;32m'
C_YELLOW=$'\033[0;33m'
C_CYAN=$'\033[0;36m'
C_GRAY=$'\033[0;90m'
C_NC=$'\033[0m'

STOP_FAILED=0

port_in_use() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

# 递归终止进程树
kill_tree() {
  local pid="$1"
  [ -z "$pid" ] && return 0
  local child
  for child in $(pgrep -P "$pid" 2>/dev/null); do
    kill_tree "$child"
  done
  kill "$pid" 2>/dev/null
}

printf "${C_CYAN}=== %s 停止 ===${C_NC}\n" "$PRODUCT_NAME"

# 1. 停止后端 uvicorn (port ${RUNTIME_PORT})
printf "${C_YELLOW}[1/3] 停止后端 (port ${RUNTIME_PORT})...${C_NC}\n"
if port_in_use ${RUNTIME_PORT}; then
  # 先按命令匹配 uvicorn（含 --reload 的父进程），再兜底按端口清理监听者
  UVICORN_PIDS="$(pgrep -f "uvicorn.*${RUNTIME_PORT}" 2>/dev/null || true)"
  for pid in $UVICORN_PIDS; do
    kill_tree "$pid"
    printf "  ${C_GRAY}停止 PID %s (uvicorn)${C_NC}\n" "$pid"
  done
  for pid in $(lsof -nP -iTCP:${RUNTIME_PORT} -sTCP:LISTEN -t 2>/dev/null); do
    kill_tree "$pid"
    printf "  ${C_GRAY}停止 PID %s (监听 ${RUNTIME_PORT})${C_NC}\n" "$pid"
  done
  sleep 1
  if port_in_use ${RUNTIME_PORT}; then
    printf "  ${C_RED}后端端口 ${RUNTIME_PORT} 仍被占用${C_NC}\n"
    STOP_FAILED=1
  else
    printf "  ${C_GREEN}后端已停止 ✅${C_NC}\n"
  fi
else
  printf "  ${C_GRAY}后端未在运行${C_NC}\n"
fi

# 2. 停止 Tauri App（mac 上 dev 模式二进制名为 app）+ tauri dev 进程链
printf "${C_YELLOW}[2/3] 停止 Tauri App...${C_NC}\n"
APP_PIDS="$(pgrep -x app 2>/dev/null || true)"
TAURI_DEV_PIDS="$(pgrep -f 'tauri dev' 2>/dev/null || true)"
if [ -n "$APP_PIDS" ] || [ -n "$TAURI_DEV_PIDS" ]; then
  for pid in $TAURI_DEV_PIDS; do
    kill_tree "$pid"
    printf "  ${C_GRAY}停止 PID %s (tauri dev)${C_NC}\n" "$pid"
  done
  for pid in $APP_PIDS; do
    kill_tree "$pid"
    printf "  ${C_GRAY}停止 PID %s (Tauri App)${C_NC}\n" "$pid"
  done
  sleep 0.5
  REMAIN="$(pgrep -x app 2>/dev/null || true)"
  if [ -n "$REMAIN" ]; then
    printf "  ${C_RED}Tauri App 仍有进程残留${C_NC}\n"
    STOP_FAILED=1
  else
    printf "  ${C_GREEN}Tauri App 已停止 ✅${C_NC}\n"
  fi
else
  printf "  ${C_GRAY}Tauri App 未在运行${C_NC}\n"
fi

# 3. 停止 Vite dev server (port ${VITE_PORT})
printf "${C_YELLOW}[3/3] 停止前端 Vite (port ${VITE_PORT})...${C_NC}\n"
if port_in_use ${VITE_PORT}; then
  for pid in $(lsof -nP -iTCP:${VITE_PORT} -sTCP:LISTEN -t 2>/dev/null); do
    kill_tree "$pid"
    printf "  ${C_GRAY}停止 PID %s (Vite)${C_NC}\n" "$pid"
  done
  sleep 0.5
  if port_in_use ${VITE_PORT}; then
    printf "  ${C_RED}前端端口 ${VITE_PORT} 仍被占用${C_NC}\n"
    STOP_FAILED=1
  else
    printf "  ${C_GREEN}前端已停止 ✅${C_NC}\n"
  fi
else
  printf "  ${C_GRAY}前端未在运行${C_NC}\n"
fi

if [ "$STOP_FAILED" -ne 0 ]; then
  printf "\n${C_RED}=== 停止未完全成功，请检查占用进程 ===${C_NC}\n"
  exit 1
fi

printf "\n${C_GREEN}=== 所有服务已停止 ===${C_NC}\n"
