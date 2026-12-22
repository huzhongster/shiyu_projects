#!/usr/bin/env bash
# 后台启动 Faurecia PMS API（nohup），幂等：已在运行则直接返回。
# 用法: bash start_backend.sh
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1

PORT="${PORT:-8710}"
PIDFILE="$DIR/uvicorn-${PORT}.pid"
LOGFILE="$DIR/uvicorn-${PORT}.log"

if [[ -x /root/anaconda3/envs/shiyu/bin/python ]]; then
  PYTHON="${PYTHON:-/root/anaconda3/envs/shiyu/bin/python}"
else
  PYTHON="${PYTHON:-python3}"
fi

pid_alive() { [[ -n "${1:-}" ]] && kill -0 "$1" 2>/dev/null; }

# 1) 已有本脚本启动的实例且存活 -> 不重复启动
if [[ -f "$PIDFILE" ]]; then
  OLD="$(cat "$PIDFILE" 2>/dev/null || true)"
  if pid_alive "$OLD"; then
    echo "[start] backend already running pid=$OLD port=$PORT"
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
  echo "===== start $(date -Is) port=$PORT python=$PYTHON ====="
} >>"$LOGFILE"

nohup "$PYTHON" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" \
  >>"$LOGFILE" 2>&1 &
NEW=$!
echo "$NEW" >"$PIDFILE"
echo "[start] launched pid=$NEW on port=$PORT (log: $LOGFILE)"
