#!/usr/bin/env bash
# 后台守护进程：监控 8710 上的 uvicorn，进程挂掉或持续不健康时自动重新拉起。
# 用法:
#   nohup bash watchdog.sh >/dev/null 2>&1 &
# 可调环境变量: PORT(默认8710) INTERVAL(巡检秒数, 默认5) FAIL_LIMIT(健康检查连续失败次数, 默认3)
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1

PORT="${PORT:-8710}"
INTERVAL="${INTERVAL:-5}"
FAIL_LIMIT="${FAIL_LIMIT:-3}"

LOG="$DIR/watchdog-${PORT}.log"
PIDFILE="$DIR/watchdog-${PORT}.pid"
API_PIDFILE="$DIR/uvicorn-${PORT}.pid"

log() { echo "[$(date -Is)] $*" >>"$LOG"; }

# ---- 单实例保护 ----
if [[ -f "$PIDFILE" ]]; then
  OLD="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [[ -n "$OLD" && "$OLD" != "$$" ]] && kill -0 "$OLD" 2>/dev/null; then
    echo "[watchdog] already running pid=$OLD"
    exit 0
  fi
fi
echo "$$" >"$PIDFILE"
trap 'log "watchdog $$ exiting"; rm -f "$PIDFILE"' EXIT

# ---- 探针 ----
api_pid() { [[ -f "$API_PIDFILE" ]] && cat "$API_PIDFILE" 2>/dev/null || true; }
api_alive() {
  local p
  p="$(api_pid)"
  [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null
}
health_ok() {
  curl -fsS -m 3 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1
}

port_listener_pids() {
  ss -ltnpH "sport = :${PORT}" 2>/dev/null \
    | grep -oP 'pid=\K[0-9]+' | sort -u
}

# 清理仍占着端口但已不受本脚本管理的残留进程
kill_port_listener() {
  local p
  for p in $(port_listener_pids); do
    log "killing stale listener pid=$p on port $PORT"
    kill -TERM "$p" 2>/dev/null || true
  done
  sleep 2
  for p in $(port_listener_pids); do
    log "force killing pid=$p"
    kill -KILL "$p" 2>/dev/null || true
  done
}

start_api() {
  log "starting backend on port $PORT"
  bash "$DIR/start_backend.sh" >>"$LOG" 2>&1
  local rc=$?
  [[ $rc -eq 0 ]] || log "start_backend.sh failed (exit=$rc)"
  sleep 2
  if api_alive && health_ok; then
    log "backend up pid=$(api_pid)"
  else
    log "backend still DOWN after start attempt"
  fi
}

restart_api() {
  local p
  p="$(api_pid)"
  if [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null; then
    log "terminating unhealthy pid=$p"
    kill -TERM "$p" 2>/dev/null || true
    sleep 2
    kill -KILL "$p" 2>/dev/null || true
  fi
  kill_port_listener
  start_api
}

# ---- 首次启动 ----
log "watchdog $$ started (port=$PORT interval=${INTERVAL}s)"
if ! api_alive || ! health_ok; then
  if api_alive; then
    log "startup: pid alive but health check failed; restarting"
    restart_api
  else
    log "startup: backend not running"
    kill_port_listener
    start_api
  fi
fi

# ---- 主循环 ----
fails=0
while true; do
  if api_alive && health_ok; then
    fails=0
  elif api_alive; then
    fails=$((fails + 1))
    log "health check failed ($fails/$FAIL_LIMIT)"
    if (( fails >= FAIL_LIMIT )); then
      log "backend unhealthy for $FAIL_LIMIT checks -> restarting"
      restart_api
      fails=0
    fi
  else
    log "backend process is gone -> restarting"
    kill_port_listener
    start_api
    fails=0
  fi
  sleep "$INTERVAL"
done
