#!/usr/bin/env bash
# =============================================================================
# DeepAgent PLC —— 宿主机后台服务管家（后端 8000 + 前端 8001 + 看门狗）
# -----------------------------------------------------------------------------
# 把「FastAPI 后端」和「nginx 前端」以 nohup/setsid 方式全部放到后台运行，
# 并由 stack_watchdog.sh 常驻守护：进程挂了 / 健康检查连续失败 会自动重新拉起。
#
#   ┌──────────────┐   8000    ┌─────────────────┐   8001   ┌──────────┐
#   │ uvicorn      │◀──────────│ nginx (/dev/ 反代)│◀────────│ 浏览器    │
#   │ server.py    │           │ 静态前端 + 反代   │         │ 远程访问  │
#   └──────────────┘           └─────────────────┘          └──────────┘
#            ▲                          ▲
#            └─────── stack_watchdog.sh 守护 ───────┘
#
# 用法:
#   ./scripts/stack_ctl.sh start            # 启动全部（默认动作）
#   ./scripts/stack_ctl.sh stop             # 停止后端 + 看门狗（nginx 保留）
#   ./scripts/stack_ctl.sh stop --with-nginx
#   ./scripts/stack_ctl.sh restart
#   ./scripts/stack_ctl.sh status           # 查看进程 / 端口 / 健康状态
#   ./scripts/stack_ctl.sh health           # 只做健康检查（退出码 0=正常）
#   ./scripts/stack_ctl.sh logs [backend|err|watchdog] [-f] [--tail N]
#
# 可调环境变量:
#   PYTHON_BIN              解释器路径（默认 conda shiyu 环境）
#   PUBLIC_BASE_URL         产物下载链接的对外地址（默认 http://<PUBLIC_HOST>:8001/dev）
#   PUBLIC_HOST             对外访问 IP/域名（默认 121.196.159.135）
#   STACK_ENV_FILE          额外环境变量文件（默认自动读取项目根目录 .env）
#   STACK_SKIP_FRONTEND=1   不同步前端静态文件（只启后端）
#   STACK_WAIT_SEC          等待后端 /health 就绪的秒数（默认 180）
#
# 日志/状态目录:
#   runtime/log/backend.out    后端 stdout
#   runtime/log/backend.err    后端 stderr
#   runtime/log/watchdog.log   看门狗日志
#   runtime/stack/*.pid        PID 文件
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

STATE_DIR="$ROOT/runtime/stack"
LOG_DIR="$ROOT/runtime/log"
BACKEND_PID_FILE="$STATE_DIR/backend.pid"
BACKEND_STARTED_FILE="$STATE_DIR/backend.started"
WATCHDOG_PID_FILE="$STATE_DIR/watchdog.pid"
WATCHDOG_LOCK="$STATE_DIR/watchdog.lock"
BACKEND_OUT="$LOG_DIR/backend.out"
BACKEND_ERR="$LOG_DIR/backend.err"
WATCHDOG_LOG="$LOG_DIR/watchdog.log"
WATCHDOG_CONSOLE="$LOG_DIR/watchdog.console"

PYTHON_BIN="${PYTHON_BIN:-/root/anaconda3/envs/shiyu/bin/python}"
BACKEND_PORT=8000
FRONT_PORT=8001
PUBLIC_HOST="${PUBLIC_HOST:-121.196.159.135}"
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-http://${PUBLIC_HOST}:${FRONT_PORT}/dev}"

SRC_FRONT="$ROOT/frontend/html/web.com/index"
NGINX_SITE_ROOT=/etc/nginx/html/web.com/index
STACK_WAIT_SEC="${STACK_WAIT_SEC:-180}"

say()  { printf '%s\n' "$*"; }
info() { printf '[INFO] %s\n' "$*"; }
ok()   { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

# ── PID 校验（防 PID 复用：存活 + 工作目录属于本项目） ───────────────────────
pid_of() {  # $1=pidfile $2=可选命令关键字
    local f="$1" pat="${2:-}" pid
    [ -r "$f" ] || return 1
    pid="$(tr -dc '0-9' < "$f" 2>/dev/null)"
    [ -n "$pid" ] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    [ -r "/proc/$pid/cmdline" ] || return 1
    [ "$(readlink -f "/proc/$pid/cwd" 2>/dev/null)" = "$ROOT" ] || return 1
    if [ -n "$pat" ]; then
        tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q -- "$pat" || return 1
    fi
    printf '%s' "$pid"
}
backend_pid()  { pid_of "$BACKEND_PID_FILE" "server.py"; }
watchdog_pid() { pid_of "$WATCHDOG_PID_FILE" "stack_watchdog.sh"; }

# ── 健康检查 ─────────────────────────────────────────────────────────────────
backend_health() {
    curl -fsS --max-time 8 "http://127.0.0.1:${BACKEND_PORT}/health" 2>/dev/null
}
frontend_health() {
    curl -fsS -o /dev/null -w '%{http_code}' --max-time 8 "http://127.0.0.1:${FRONT_PORT}/" 2>/dev/null
}
# 经 nginx 的端到端检查（浏览器真正走的链路）
public_health() {
    curl -fsS --max-time 10 "http://127.0.0.1:${FRONT_PORT}/dev/health" 2>/dev/null
}

# ── 启动：后端 ───────────────────────────────────────────────────────────────
start_backend_now() {
    local pid
    if pid="$(backend_pid)"; then
        ok "后端已在运行 (PID $pid)"
        return 0
    fi
    rm -f "$BACKEND_PID_FILE"
    [ -x "$PYTHON_BIN" ] || die "Python 解释器不可用: $PYTHON_BIN（可用 PYTHON_BIN=... 覆盖）"
    mkdir -p "$STATE_DIR" "$LOG_DIR"
    command -v ss >/dev/null 2>&1 && \
        ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ":${BACKEND_PORT}\$" && \
        warn "端口 ${BACKEND_PORT} 已被其它进程占用，后端可能启动失败"

    # setsid + 重定向 = 完全脱离终端（等价 nohup，且关掉终端不会被 SIGHUP 带走）
    (
        cd "$ROOT" || exit 1
        [ -f "$ROOT/.env" ] && set -a && . "$ROOT/.env" && set +a
        export PYTHONUNBUFFERED=1
        export PUBLIC_BASE_URL
        export SCM_MONITOR_ENABLED=1
        export QUALITY_MONITOR_ENABLED=1
        export METRIC_THRESHOLD_MONITOR_ENABLED=1
        export DOWNTIME_MONITOR_ENABLED=1
        exec setsid "$PYTHON_BIN" server.py
    ) >>"$BACKEND_OUT" 2>>"$BACKEND_ERR" &

    pid=$!
    printf '%s' "$pid" >"$BACKEND_PID_FILE"
    date +%s >"$BACKEND_STARTED_FILE"
    info "后端已后台启动 PID=$pid  PUBLIC_BASE_URL=$PUBLIC_BASE_URL"
    info "日志: runtime/log/backend.out | runtime/log/backend.err"
}

wait_backend() {
    local deadline status
    deadline=$(( $(date +%s) + STACK_WAIT_SEC ))
    info "等待后端 /health 就绪（最多 ${STACK_WAIT_SEC}s，首启需初始化数据库表与调度器）..."
    while [ "$(date +%s)" -lt "$deadline" ]; do
        if ! backend_pid >/dev/null; then
            say ''
            die "后端进程已退出，请查看: tail -40 runtime/log/backend.err"
        fi
        if status="$(backend_health)"; then
            ok "后端就绪: $status"
            return 0
        fi
        sleep 2
    done
    warn "等待超时（进程仍在运行，可能还在初始化）；稍后用 ./scripts/stack_ctl.sh status 确认"
    return 1
}

# ── 启动：前端（静态文件同步 + nginx） ───────────────────────────────────────
sync_frontend() {
    [ "${STACK_SKIP_FRONTEND:-0}" = "1" ] && { warn "已跳过前端同步 (STACK_SKIP_FRONTEND=1)"; return 0; }
    [ -d "$SRC_FRONT" ] || die "前端目录不存在: $SRC_FRONT"
    mkdir -p "$NGINX_SITE_ROOT" "$(dirname "$NGINX_SITE_ROOT")/log"
    rsync -a --delete "$SRC_FRONT/" "$NGINX_SITE_ROOT/" || die "同步前端静态文件失败"
    # nginx 以 www-data 运行，而 /root 是 700，故必须拷贝而不是指到项目目录
    chown -R www-data:www-data /etc/nginx/html/web.com 2>/dev/null || true
    ok "前端静态文件已同步 → $NGINX_SITE_ROOT"
}

ensure_nginx() {
    if ! systemctl is-active --quiet nginx 2>/dev/null; then
        info "nginx 未运行，正在启动..."
        systemctl start nginx 2>/dev/null || die "nginx 启动失败（systemctl status nginx 查看）"
        sleep 1
    fi
    if nginx -t >/dev/null 2>&1; then
        ok "nginx 运行中，监听 :${FRONT_PORT}"
    else
        warn "nginx 运行中但配置自检未通过（nginx -t 查看）"
    fi
}

# ── 启动：看门狗 ─────────────────────────────────────────────────────────────
start_watchdog_now() {
    local pid
    if pid="$(watchdog_pid)"; then
        ok "看门狗已在运行 (PID $pid)"
        return 0
    fi
    rm -f "$WATCHDOG_PID_FILE"
    mkdir -p "$STATE_DIR" "$LOG_DIR"
    (
        cd "$ROOT" || exit 1
        exec setsid bash "$SCRIPT_DIR/stack_watchdog.sh"
    ) >>"$WATCHDOG_CONSOLE" 2>&1 &
    pid=$!
    printf '%s' "$pid" >"$WATCHDOG_PID_FILE"
    info "看门狗已后台启动 PID=$pid（日志: runtime/log/watchdog.log）"
}

# ── 停止 ─────────────────────────────────────────────────────────────────────
stop_watchdog() {
    local pid
    if ! pid="$(watchdog_pid)"; then
        rm -f "$WATCHDOG_PID_FILE"
        info "看门狗未在运行"
        return 0
    fi
    info "停止看门狗 PID=$pid"
    kill "$pid" 2>/dev/null
    for _ in $(seq 1 15); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null
    rm -f "$WATCHDOG_PID_FILE"
    ok "看门狗已停止"
}

stop_backend() {
    local pid i
    if ! pid="$(backend_pid)"; then
        rm -f "$BACKEND_PID_FILE"
        info "后端未在运行"
        return 0
    fi
    info "停止后端 PID=$pid（优雅退出，等待调度器收尾）"
    kill "$pid" 2>/dev/null
    for i in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    if kill -0 "$pid" 2>/dev/null; then
        warn "优雅退出超时，强制结束"
        kill -9 "$pid" 2>/dev/null
        sleep 1
    fi
    rm -f "$BACKEND_PID_FILE"
    ok "后端已停止"
}

# ── 状态 ─────────────────────────────────────────────────────────────────────
human_uptime() {  # $1=pid
    local start now
    start="$(stat -c %Y "/proc/$1" 2>/dev/null)" || { printf '?'; return; }
    now="$(date +%s)"
    local s=$(( now - start ))
    printf '%dd%02dh%02dm%02ds' $(( s / 86400 )) $(( s % 86400 / 3600 )) $(( s % 3600 / 60 )) $(( s % 60 ))
}

cmd_status() {
    local pid wp hp php
    say "================================================================"
    say " DeepAgent PLC 服务状态"
    say "================================================================"
    if pid="$(backend_pid)"; then
        printf '  后端进程   : \033[32mRUNNING\033[0m PID=%s  uptime=%s\n' "$pid" "$(human_uptime "$pid")"
    else
        printf '  后端进程   : \033[31mSTOPPED\033[0m\n'
    fi
    if hp="$(backend_health)"; then
        printf '  后端健康   : \033[32mOK\033[0m %s\n' "$hp"
    else
        printf '  后端健康   : \033[31mFAIL\033[0m (127.0.0.1:%s/health)\n' "$BACKEND_PORT"
    fi
    if systemctl is-active --quiet nginx 2>/dev/null; then
        printf '  前端 nginx : \033[32mRUNNING\033[0m port=%s  http_code=%s\n' \
            "$FRONT_PORT" "$(frontend_health)"
    else
        printf '  前端 nginx : \033[31mSTOPPED\033[0m\n'
    fi
    if wp="$(watchdog_pid)"; then
        printf '  看门狗     : \033[32mRUNNING\033[0m PID=%s  uptime=%s\n' "$wp" "$(human_uptime "$wp")"
        [ -r "$STATE_DIR/watchdog.heartbeat" ] && \
            printf '  心跳       : %s（每 %ss 一次）\n' \
                "$(date -d "@$(cat "$STATE_DIR/watchdog.heartbeat")" '+%F %T' 2>/dev/null)" \
                "${WATCH_INTERVAL:-15}"
    else
        printf '  看门狗     : \033[31mSTOPPED\033[0m\n'
    fi
    if php="$(public_health)"; then
        printf '  端到端     : \033[32mOK\033[0m /dev/health → %s\n' "$php"
    else
        printf '  端到端     : \033[33mFAIL\033[0m http://127.0.0.1:%s/dev/health\n' "$FRONT_PORT"
    fi
    say '----------------------------------------------------------------'
    say "  本机访问   : http://127.0.0.1:${FRONT_PORT}/"
    say "  远程访问   : http://${PUBLIC_HOST}:${FRONT_PORT}/"
    say "  API 文档   : http://${PUBLIC_HOST}:${FRONT_PORT}/dev/docs"
    say '----------------------------------------------------------------'
    say "  日志: runtime/log/{backend.out,backend.err,watchdog.log}"
    say "  操作: $0 start|stop|restart|status|logs"
    say "================================================================"
}

cmd_health() {
    backend_health >/dev/null || { say "backend: FAIL"; return 1; }
    [ "$(frontend_health)" = "200" ] || { say "frontend: FAIL"; return 1; }
    say "backend: OK  frontend: OK"
    return 0
}

cmd_logs() {
    local what="backend" follow=0 tail_n=120 a
    for a in "$@"; do
        case "$a" in
            backend|err|watchdog) what="$a" ;;
            -f|--follow)          follow=1 ;;
            --tail)               : ;;
            [0-9]*)               tail_n="$a" ;;
        esac
    done
    case "$what" in
        backend)  file="$BACKEND_OUT" ;;
        err)      file="$BACKEND_ERR" ;;
        watchdog) file="$WATCHDOG_LOG" ;;
    esac
    [ -f "$file" ] || { warn "日志文件还不存在: $file"; return 0; }
    info "查看 $file（Ctrl+C 退出）"
    if [ "$follow" -eq 1 ]; then tail -n "$tail_n" -f "$file"; else tail -n "$tail_n" "$file"; fi
}

# ── 主流程 ───────────────────────────────────────────────────────────────────
ACTION="${1:-start}"
[ $# -gt 0 ] && shift

case "$ACTION" in
    start)
        say ">>> 启动 DeepAgent PLC 全栈服务（后台 nohup，看门狗守护）"
        sync_frontend
        ensure_nginx
        start_backend_now
        wait_backend || true
        start_watchdog_now
        say ''
        cmd_status
        ;;
    stop)
        stop_watchdog
        stop_backend
        if [ "${1:-}" = "--with-nginx" ]; then
            info "停止 nginx"
            systemctl stop nginx 2>/dev/null || warn "nginx 停止失败"
            ok "nginx 已停止"
        fi
        ;;
    restart)
        stop_watchdog; stop_backend
        say ''
        sync_frontend
        ensure_nginx
        start_backend_now
        wait_backend || true
        start_watchdog_now
        say ''
        cmd_status
        ;;
    status) cmd_status ;;
    health) cmd_health ;;
    logs)   cmd_logs "$@" ;;

    # ── 供看门狗调用的内部命令（静默） ──
    _pid-backend)   backend_pid ;;
    _health)        backend_health >/dev/null ;;
    _start-backend) start_backend_now >/dev/null ;;
    _stop-backend)  stop_backend >/dev/null ;;
    _ensure-nginx)  ensure_nginx >/dev/null ;;

    -h|--help|help) sed -n '2,/^# =====/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//' ;;
    *) die "未知命令: $ACTION（-h 查看用法）" ;;
esac
