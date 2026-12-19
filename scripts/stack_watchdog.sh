#!/usr/bin/env bash
# =============================================================================
# DeepAgent PLC —— 服务看门狗（常驻监控，异常自动拉起）
# -----------------------------------------------------------------------------
# 由 scripts/stack_ctl.sh start 以 nohup/setsid 方式后台启动，一般无需手工运行。
#
# 监控项:
#   1) 后端 Python 进程（runtime/stack/backend.pid）是否存在
#   2) 后端 HTTP 健康检查 http://127.0.0.1:8000/health 是否连续失败
#   3) nginx systemd 服务是否存活（挂了就 systemctl restart nginx）
#
# 防抖策略:
#   - 后端刚启动后 WATCH_BACKEND_GRACE 秒内只做进程存活检查（首启要建表 + 起调度器）
#   - 健康检查连续失败 WATCH_FAIL_THRESHOLD 次才重启，避免偶发抖动误杀
#   - flock 单实例锁，重复启动会静默退出
#
# 可调环境变量:
#   WATCH_INTERVAL        巡检间隔秒数，默认 15
#   WATCH_FAIL_THRESHOLD  健康检查连续失败次数阈值，默认 3
#   WATCH_BACKEND_GRACE   后端启动宽限秒数，默认 90
#   WATCH_LOG_MAX_LINES   看门狗日志超过多少行就裁剪，默认 3000
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

CTL="$SCRIPT_DIR/stack_ctl.sh"
STATE_DIR="$ROOT/runtime/stack"
LOG_DIR="$ROOT/runtime/log"
WATCH_LOG="$LOG_DIR/watchdog.log"
HEARTBEAT="$STATE_DIR/watchdog.heartbeat"
LOCK="$STATE_DIR/watchdog.lock"

INTERVAL="${WATCH_INTERVAL:-15}"
FAIL_THRESHOLD="${WATCH_FAIL_THRESHOLD:-3}"
GRACE="${WATCH_BACKEND_GRACE:-90}"
MAX_LOG_LINES="${WATCH_LOG_MAX_LINES:-3000}"

mkdir -p "$STATE_DIR" "$LOG_DIR"

log() { printf '%s | %s\n' "$(date '+%F %T')" "$*" >>"$WATCH_LOG"; }

rotate_log() {
    [ -f "$WATCH_LOG" ] || return 0
    local lines
    lines=$(wc -l <"$WATCH_LOG" 2>/dev/null || echo 0)
    if [ "$lines" -gt "$MAX_LOG_LINES" ]; then
        tail -n 1000 "$WATCH_LOG" >"$WATCH_LOG.tmp" 2>/dev/null && mv -f "$WATCH_LOG.tmp" "$WATCH_LOG"
        log "看门狗日志已裁剪（原 $lines 行，保留最后 1000 行）"
    fi
}

# 单实例锁
exec 9>"$LOCK" || { echo "无法打开锁文件 $LOCK" >&2; exit 1; }
if ! flock -n 9; then
    echo "已有看门狗实例在运行（$LOCK 被占用），本实例退出"
    exit 0
fi

trap 'log "看门狗收到退出信号，结束守护"; exit 0' TERM INT

log "================ 看门狗启动 ================"
log "项目: $ROOT"
log "参数: interval=${INTERVAL}s threshold=${FAIL_THRESHOLD} grace=${GRACE}s"

backend_fails=0
nginx_fails=0

while :; do
    rotate_log

    # ── 1) nginx（前端 8001） ──
    if systemctl is-active --quiet nginx 2>/dev/null; then
        nginx_fails=0
    else
        nginx_fails=$((nginx_fails + 1))
        log "[nginx] 未运行（连续 $nginx_fails 次）→ systemctl restart nginx"
        if systemctl restart nginx >/dev/null 2>&1; then
            log "[nginx] 重启成功"
            nginx_fails=0
            sleep 2
        else
            log "[nginx] 重启失败，下一轮重试"
        fi
    fi

    # ── 2) 后端进程 + 健康检查 ──
    pid="$("$CTL" _pid-backend 2>/dev/null)"
    if [ -z "$pid" ]; then
        log "[backend] 进程不存在 → 立即拉起"
        if "$CTL" _start-backend >/dev/null 2>&1; then
            log "[backend] 已拉起，PID=$(cat "$STATE_DIR/backend.pid" 2>/dev/null)"
        else
            log "[backend] 拉起命令失败，下一轮重试"
        fi
        backend_fails=0
        sleep 5
    else
        started=$(cat "$STATE_DIR/backend.started" 2>/dev/null || echo 0)
        now=$(date +%s)
        age=$(( now - started ))
        if [ "$age" -lt "$GRACE" ]; then
            : # 启动宽限期内，只确认进程存活
        elif "$CTL" _health >/dev/null 2>&1; then
            if [ "$backend_fails" -gt 0 ]; then
                log "[backend] 健康检查恢复正常（PID=$pid）"
            fi
            backend_fails=0
        else
            backend_fails=$((backend_fails + 1))
            log "[backend] /health 失败（$backend_fails/$FAIL_THRESHOLD，PID=$pid，已运行 ${age}s）"
            if [ "$backend_fails" -ge "$FAIL_THRESHOLD" ]; then
                log "[backend] 连续失败达阈值 → 停止并重启"
                "$CTL" _stop-backend >/dev/null 2>&1 || log "[backend] 停止失败"
                if "$CTL" _start-backend >/dev/null 2>&1; then
                    log "[backend] 重启完成，PID=$(cat "$STATE_DIR/backend.pid" 2>/dev/null)"
                else
                    log "[backend] 重启失败，下一轮重试"
                fi
                backend_fails=0
                sleep 5
            fi
        fi
    fi

    date +%s >"$HEARTBEAT"
    sleep "$INTERVAL"
done
