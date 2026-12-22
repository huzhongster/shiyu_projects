#!/usr/bin/env bash
# 后台启动 Faurecia PMS 前端（Vite dev，默认对外 0.0.0.0:5173），幂等：已在运行则直接返回。
# 用法: bash start_frontend.sh
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-5173}"
PIDFILE="$DIR/vite-${PORT}.pid"
LOGFILE="$DIR/vite-${PORT}.log"

if [[ -x /usr/local/bin/node ]]; then
  NODE="${NODE:-/usr/local/bin/node}"
else
  NODE="${NODE:-node}"
fi

pid_alive() { [[ -n "${1:-}" ]] && kill -0 "$1" 2>/dev/null; }

# 1) 已有本脚本启动的实例且存活 -> 不重复启动
if [[ -f "$PIDFILE" ]]; then
  OLD="$(cat "$PIDFILE" 2>/dev/null || true)"
  if pid_alive "$OLD"; then
    echo "[start] frontend already running pid=$OLD port=$PORT"
    exit 0
  fi
fi

# 2) 端口被其他进程占用 -> 拒绝启动，避免误判
if ss -ltnH "sport = :${PORT}" 2>/dev/null | grep -q .; then
  echo "[start] ERROR: port $PORT is already in use by another process:" >&2
  ss -ltnpH "sport = :${PORT}" 2>/dev/null >&2
  exit 1
fi

# 3) nohup 后台启动
{
  echo "===== start $(date -Is) host=$HOST port=$PORT node=$NODE ====="
} >>"$LOGFILE"

nohup "$NODE" node_modules/vite/bin/vite.js --host "$HOST" --port "$PORT" --strictPort \
  >>"$LOGFILE" 2>&1 &
NEW=$!
echo "$NEW" >"$PIDFILE"
echo "[start] launched pid=$NEW on ${HOST}:${PORT} (log: $LOGFILE)"
