#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 容器入口
# =============================================================================
# 由 tini 以 PID 1 的父进程身份调用，负责：
#   1) 补齐运行期目录（挂载空数据卷时宿主目录可能是空的）；
#   2) 先起 FastAPI（8021），轮询等端口就绪（避免 Nginx 在启动窗口里大量 502）；
#   3) 再起 Nginx（前台 80）；
#   4) 任一子进程退出 → 转发 SIGTERM 给另一个 → 以退出码退出（交给 restart 策略）。
# 注意：不要在这里 set -x，会把环境变量（含 API Key）打进日志。
# =============================================================================
set -Eeuo pipefail

log() { printf '[entrypoint] %s | %s\n' "$(date '+%F %T')" "$*"; }

APP_DIR="/app"
export MES_HOST="${MES_HOST:-0.0.0.0}"
export MES_PORT="${MES_PORT:-8021}"

mkdir -p \
    "${APP_DIR}/data/uploads" \
    "${APP_DIR}/data/exports" \
    "${APP_DIR}/data/store" \
    "${APP_DIR}/log/output" \
    "${APP_DIR}/log/reports" \
    "${APP_DIR}/tmp" \
    "${APP_DIR}/conversation_history" \
    "${APP_DIR}/.secrets"

log "Python: $(python -V 2>&1) | 监听 ${MES_HOST}:${MES_PORT} | Nginx: 80"

# ---- 1. 启动后端 -----------------------------------------------------------
cd "${APP_DIR}"
python "${APP_DIR}/server.py" &
APP_PID=$!

# ---- 2. 等待后端端口就绪（最长 90s） ---------------------------------------
wait_for_backend() {
    local deadline=$(( SECONDS + 90 ))
    while (( SECONDS < deadline )); do
        if ! kill -0 "${APP_PID}" 2>/dev/null; then
            log "后端进程已退出（启动失败），放弃启动 Nginx"
            return 1
        fi
        if python - "${MES_PORT}" <<'PY' >/dev/null 2>&1
import socket, sys
sock = socket.socket()
sock.settimeout(1)
try:
    sock.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
PY
        then
            return 0
        fi
        sleep 1
    done
    log "等待后端 ${MES_PORT} 超时（90s）"
    return 1
}

if ! wait_for_backend; then
    log "启动失败，容器退出。请查看上方 Python 堆栈定位原因。"
    kill -TERM "${APP_PID}" 2>/dev/null || true
    wait "${APP_PID}" 2>/dev/null || true
    exit 1
fi
log "后端就绪（pid=${APP_PID}）"

# ---- 3. 校验并启动 Nginx ---------------------------------------------------
nginx -t
nginx -g 'daemon off;' &
NGINX_PID=$!
log "Nginx 已启动（pid=${NGINX_PID}），对外入口 http://0.0.0.0:80"

# ---- 4. 信号处理与子进程回收 -----------------------------------------------
shutdown() {
    log "收到终止信号，正在优雅关闭…"
    kill -TERM "${NGINX_PID}" "${APP_PID}" 2>/dev/null || true
}
trap shutdown TERM INT

set +e
wait -n "${NGINX_PID}" "${APP_PID}"
EXIT_CODE=$?
set -e

log "有子进程退出（status=${EXIT_CODE}），关闭其余进程"
kill -TERM "${NGINX_PID}" "${APP_PID}" 2>/dev/null || true
wait 2>/dev/null || true
exit "${EXIT_CODE}"
