#!/bin/bash
# ─────────────────────────────────────────────────────────────
# 长城压铸项目 —— 前端(3000) / 后端(8221) 守护服务控制脚本
#
# 用法：
#   bash bin/services.sh start     # 后台启动守护进程（幂等）
#   bash bin/services.sh stop      # 停止守护进程及其子服务
#   bash bin/services.sh restart   # 重启
#   bash bin/services.sh status    # 查看进程 / 端口 / 健康状态
#   bash bin/services.sh logs [backend|frontend|supervisor]  # 查看最近日志
#
# 守护逻辑见 bin/services.py：子进程退出或健康检查连续失败会自动拉起。
# 注意：本脚本只管理 cwd 属于本项目的进程，不会影响其他项目的 server.py。
# ─────────────────────────────────────────────────────────────
set -u

ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
LOG_DIR="${ROOT}/log"
PIDFILE="${LOG_DIR}/supervisor.pid"
PY="${CC_SUP_PYTHON:-/root/anaconda3/envs/shiyu/bin/python}"
BACKEND_PORT="${CC_SUP_BACKEND_PORT:-8221}"
FRONTEND_PORT="${CC_SUP_FRONTEND_PORT:-3000}"

is_running() {
    [ -s "${PIDFILE}" ] || return 1
    local pid
    pid="$(cat "${PIDFILE}" 2>/dev/null)"
    [ -n "${pid}" ] && kill -0 "${pid}" 2>/dev/null
}

http_ok() {
    local url="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -fsS --max-time 3 "${url}" >/dev/null 2>&1
    else
        "${PY}" - "$url" <<'EOF' >/dev/null 2>&1
import sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=3)
EOF
    fi
}

cmd_start() {
    if is_running; then
        echo "守护进程已在运行：pid=$(cat "${PIDFILE}")"
        return 0
    fi
    mkdir -p "${LOG_DIR}"
    # setsid：脱离当前终端会话，关闭终端也不影响；nohup 兜底忽略 SIGHUP
    setsid nohup "${PY}" "${ROOT}/bin/services.py" \
        >> "${LOG_DIR}/supervisor.console.log" 2>&1 < /dev/null &
    for _ in $(seq 1 40); do
        is_running && break
        sleep 0.25
    done
    if is_running; then
        echo "守护进程已启动：pid=$(cat "${PIDFILE}")"
        echo "  前端 : http://0.0.0.0:${FRONTEND_PORT}/  （开发机访问 http://127.0.0.1:${FRONTEND_PORT}/）"
        echo "  后端 : http://0.0.0.0:${BACKEND_PORT}/health"
        echo "  日志 : ${LOG_DIR}/supervisor.log"
        echo "  查看 : bash bin/services.sh status"
    else
        echo "启动失败，请查看：${LOG_DIR}/supervisor.console.log"
        return 1
    fi
}

cmd_stop() {
    if ! is_running; then
        echo "守护进程未在运行"
        rm -f "${PIDFILE}"
        return 0
    fi
    local pid
    pid="$(cat "${PIDFILE}")"
    echo "停止守护进程 pid=${pid}（等待子服务退出）..."
    kill -TERM "${pid}" 2>/dev/null
    for _ in $(seq 1 60); do
        kill -0 "${pid}" 2>/dev/null || break
        sleep 0.5
    done
    if kill -0 "${pid}" 2>/dev/null; then
        echo "守护进程未按时退出，强制 SIGKILL"
        kill -KILL "${pid}" 2>/dev/null
    fi
    rm -f "${PIDFILE}"
    echo "已停止"
}

cmd_status() {
    local overall=0
    if is_running; then
        echo "守护进程 : 运行中 (pid=$(cat "${PIDFILE}"))"
    else
        echo "守护进程 : 未运行"
        overall=1
    fi
    if http_ok "http://127.0.0.1:${BACKEND_PORT}/health"; then
        echo "后端     : 正常  http://127.0.0.1:${BACKEND_PORT}/health"
    else
        echo "后端     : 无响应  http://127.0.0.1:${BACKEND_PORT}/health"
        overall=1
    fi
    if http_ok "http://127.0.0.1:${FRONTEND_PORT}/"; then
        echo "前端     : 正常  http://127.0.0.1:${FRONTEND_PORT}/"
    else
        echo "前端     : 无响应  http://127.0.0.1:${FRONTEND_PORT}/"
        overall=1
    fi
    return "${overall}"
}

cmd_logs() {
    local which="${1:-supervisor}"
    case "${which}" in
        backend|frontend)
            echo "== ${LOG_DIR}/${which}.out.log (tail 80)"
            tail -n 80 "${LOG_DIR}/${which}.out.log" 2>/dev/null || true
            echo "== ${LOG_DIR}/${which}.err.log (tail 80)"
            tail -n 80 "${LOG_DIR}/${which}.err.log" 2>/dev/null || true
            ;;
        supervisor)
            tail -n 100 "${LOG_DIR}/supervisor.log" 2>/dev/null || echo "暂无日志"
            ;;
        *)
            echo "未知服务：${which}（可选 backend / frontend / supervisor）"
            return 1
            ;;
    esac
}

case "${1:-}" in
    start)   cmd_start ;;
    stop)    cmd_stop ;;
    restart) cmd_stop; cmd_start ;;
    status)  cmd_status ;;
    logs)    shift; cmd_logs "${1:-supervisor}" ;;
    *)
        echo "用法：bash bin/services.sh {start|stop|restart|status|logs [backend|frontend|supervisor]}"
        exit 1
        ;;
esac
