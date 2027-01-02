#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 容器一键启动（ENTRYPOINT）
#
#   1. 打印环境摘要（数据源/模型/目录，密钥只显示长度）
#   2. 替换 nginx 配置里的后端端口占位符
#   3. python server.py --env prod --check-config   配置不合格 → 退出码 2
#   4. nginx -t                                     语法不合格 → 退出码 1
#   5. 后台起 uvicorn（只听 127.0.0.1）
#   6. 轮询 /health 直到就绪（每 10 秒打一次进度，就绪后打印 health 快照）
#   7. nginx 前台跑；任一进程退出则整体退出（容器状态即服务状态）
#
# 每行日志都带时间戳与相对秒数，便于判断卡在哪个阶段：
#   [entrypoint 10:31:07 +12s] [6/7] 等待后端就绪（/health）
#
# 带参数执行时跳过全部流程，直接 exec —— 便于：
#   docker run --rm jac-paint:1.0.0 python -c "import psycopg2"
#   docker run --rm -it jac-paint:1.0.0 bash
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

# 阶段编号 + 相对秒数，例：
#   [entrypoint 10:31:07 +00s] [1/7] 环境检查
T0=$(date +%s)
STEP=0
log() {
    local now elapsed
    now=$(date '+%H:%M:%S')
    elapsed=$(( $(date +%s) - T0 ))
    printf '[entrypoint %s +%02ds] %s\n' "$now" "$elapsed" "$*"
}
step() { STEP=$((STEP + 1)); printf '\n'; log "[${STEP}/7] $*"; }

# 带参数：直接执行（排障/自检模式）──
if [ "$#" -gt 0 ]; then
    log "跳过启动流程，直接执行：$*"
    exec "$@"
fi

ENV_NAME="${JAC_ENV:-prod}"
BACKEND_HOST="${JAC_HOST:-127.0.0.1}"
BACKEND_PORT="${JAC_PORT:-8012}"
HEALTH_PATH="/health"
WAIT_SECONDS="${JAC_STARTUP_WAIT:-240}"
UPSTREAM_ETL_ENABLED="${JAC_UPSTREAM_ETL_ENABLED:-1}"
UPSTREAM_PID=""
PUBLIC_HTTPS_PORT="${JAC_HTTPS_PORT:-5443}"

cd /app

# ── 0. 环境摘要（不输出任何密钥明文）──
step "环境检查"
log "JAC_ENV=${ENV_NAME} | 时区=$(date +%Z%z) | python=$(python -V 2>&1 | awk '{print $2}')"
log "后端监听 ${BACKEND_HOST}:${BACKEND_PORT} | nginx 8080 | 就绪超时 ${WAIT_SECONDS}s"
log "数据源：GaussDB=${JAC_DB_HOST:-?}:${JAC_DB_PORT:-?}/${JAC_GAUSS_DB_NAME:-?} | TDengine=${JAC_TDENGINE_URL:-?} | Neo4j=${JAC_NEO4J_URI:-?}"
# GaussDB 驱动是官方离线包（镜像内置），不是 pip 的 psycopg2-binary。
# 这一行能一眼区分「连不上库」到底是网络/口令问题还是驱动没加载对。
GV="$(python -c 'import psycopg2; print(psycopg2.__version__.split()[0])' 2>/dev/null || echo '<导入失败>')"
GL="$(readlink -f /opt/gaussdb/lib/libpq.so.5.5 2>/dev/null || true)"
log "GaussDB 驱动：psycopg2=${GV} | libpq=$( [ -n "$GL" ] && echo "$GL" || echo '<缺失>' )"
log "大模型：model=${LLM_MODEL:-<未设置>} base_url=${LLM_BASE_URL:-<未设置>} key=$( [ -n "${LLM_API_KEY:-}" ] && echo "已设置(${#LLM_API_KEY}字符)" || echo '<未设置>' )"
log "多模态：enabled=${MM_ENABLED:-<未设置>} model=${MM_MODEL:-<回落 LLM_MODEL>} base_url=${MM_BASE_URL:-<回落 LLM_BASE_URL>}"
log "目录：data=$( [ -d /app/data ] && echo ok || echo 缺失 ) log=$( [ -d /app/log ] && echo ok || echo 缺失 ) logs=$( [ -d /app/logs ] && echo ok || echo 缺失 )"
log "upstream_etl：enabled=${UPSTREAM_ETL_ENABLED} interval=${JAC_UPSTREAM_REFRESH_INTERVAL_SECONDS:-900}s log=/var/lib/jac/upstream_etl/logs"

# ── 1. nginx 端口占位符 ──
step "渲染 nginx 配置"
NGINX_CONF=/etc/nginx/conf.d/default.conf
# 镜像内配置模板在 /etc/nginx/templates；conf.d 在只读根文件系统下是 tmpfs。
cp /etc/nginx/templates/default.conf "$NGINX_CONF"

# Host 头白名单：未配置时保持兼容（default 1），配置后未知 Host 一律 421。
# 用 $host 匹配，nginx 已去掉端口；只接受主机名/IP，避免配置注入。
ALLOWED_HOSTS_FILE=/etc/nginx/conf.d/allowed_hosts.inc
ALLOWED_HOSTS="${JAC_ALLOWED_HOSTS:-}"
: > "$ALLOWED_HOSTS_FILE"
if [ -n "$ALLOWED_HOSTS" ]; then
    printf 'default 0;\n' >> "$ALLOWED_HOSTS_FILE"
    IFS=',' read -ra _allowed_hosts <<< "$ALLOWED_HOSTS"
    allowed_count=0
    for raw_host in "${_allowed_hosts[@]}"; do
        host="$(printf '%s' "$raw_host" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
        [ -n "$host" ] || continue
        # nginx 的 $host 不含端口；配置里即使误带 :端口 也先归一化
        if [[ "$host" =~ ^([a-z0-9._-]+):[0-9]+$ ]]; then
            host="${BASH_REMATCH[1]}"
        elif [[ "$host" =~ ^(\[[0-9a-f:]+\]):[0-9]+$ ]]; then
            host="${BASH_REMATCH[1]}"
        fi
        if [[ ! "$host" =~ ^[a-z0-9._:-]+$ ]] && [[ ! "$host" =~ ^\[[0-9a-f:]+\]$ ]]; then
            log "JAC_ALLOWED_HOSTS 含有非法主机名：${raw_host}"
            exit 1
        fi
        printf '"%s" 1;\n' "$host" >> "$ALLOWED_HOSTS_FILE"
        allowed_count=$((allowed_count + 1))
    done
    if [ "$allowed_count" -eq 0 ]; then
        log "JAC_ALLOWED_HOSTS 已设置但没有任何有效主机名"
        exit 1
    fi
    # 健康检查与本机排障固定允许回环地址
    printf '"localhost" 1;\n"127.0.0.1" 1;\n"::1" 1;\n"[::1]" 1;\n' >> "$ALLOWED_HOSTS_FILE"
    log "已启用 Host 白名单：${ALLOWED_HOSTS}"
else
    printf 'default 1;\n' >> "$ALLOWED_HOSTS_FILE"
    log "未配置 JAC_ALLOWED_HOSTS，Host 头白名单未启用（生产环境请显式配置）"
fi
# 外部 TLS 代理白名单：只把受信上游地址写入 nginx geo 文件，避免任意客户端
# 通过 X-Forwarded-Proto: https 把明文连接伪装成 HTTPS。
: > /etc/nginx/conf.d/trusted_upstreams.inc
if [ -n "${JAC_TRUSTED_UPSTREAM_CIDRS:-}" ]; then
    if ! printf '%s' "$JAC_TRUSTED_UPSTREAM_CIDRS" | grep -Eq '^[0-9A-Fa-f:.,/ -]+$'; then
        log "JAC_TRUSTED_UPSTREAM_CIDRS 含有非法字符"
        exit 1
    fi
    IFS=',' read -ra _cidrs <<< "$JAC_TRUSTED_UPSTREAM_CIDRS"
    for cidr in "${_cidrs[@]}"; do
        cidr="$(printf '%s' "$cidr" | tr -d ' ')"
        [ -n "$cidr" ] && printf '%s 1;\n' "$cidr" >> /etc/nginx/conf.d/trusted_upstreams.inc
    done
    log "已配置受信上游 TLS 代理: ${JAC_TRUSTED_UPSTREAM_CIDRS}"
fi
if [ "${JAC_TLS_ENABLED:-0}" = "1" ]; then
    if [ ! -s /etc/nginx/tls/fullchain.pem ] || [ ! -s /etc/nginx/tls/privkey.pem ]; then
        log "JAC_TLS_ENABLED=1 但 /etc/nginx/tls/{fullchain,privkey}.pem 缺失"
        exit 1
    fi
    case "$PUBLIC_HTTPS_PORT" in
        ''|*[!0-9]*)
            log "JAC_HTTPS_PORT 必须是 1-65535 的整数：${PUBLIC_HTTPS_PORT}"
            exit 1
            ;;
    esac
    if [ "$PUBLIC_HTTPS_PORT" -lt 1 ] || [ "$PUBLIC_HTTPS_PORT" -gt 65535 ]; then
        log "JAC_HTTPS_PORT 超出范围：${PUBLIC_HTTPS_PORT}"
        exit 1
    fi
    if [ "$PUBLIC_HTTPS_PORT" = "443" ]; then
        HTTPS_PORT_SUFFIX=""
    else
        HTTPS_PORT_SUFFIX=":${PUBLIC_HTTPS_PORT}"
    fi
    cp /etc/nginx/templates/nginx-tls.conf "$NGINX_CONF"
    sed -i "s/__HTTPS_PORT_SUFFIX__/${HTTPS_PORT_SUFFIX}/g" "$NGINX_CONF"
    log "已启用容器内 TLS（443；HTTP 入口跳转 → 外部端口 ${PUBLIC_HTTPS_PORT}）"
fi
if grep -q '__BACKEND_PORT__' "$NGINX_CONF" 2>/dev/null; then
    sed -i "s/__BACKEND_PORT__/${BACKEND_PORT}/g" "$NGINX_CONF"
    log "反代端口占位符 → 127.0.0.1:${BACKEND_PORT}"
else
    log "无反代占位符（已提前渲染）"
fi

# ── 2. 生产配置 fail-fast ──
# PROD_CHANGE_ME / 空口令 / 误设 JAC_NOW 都会在这里被拦住，比等运维发现
# "/health 里 db_ok=false" 早得多。演练需要放行时设 JAC_ALLOW_PLACEHOLDER=1。
step "生产配置校验（--check-config）"
if ! python server.py --env "$ENV_NAME" --check-config; then
    log "配置自检未通过，容器退出（退出码 2）"
    log "常见原因：.env.prod 里仍有 PROD_CHANGE_ME / 口令为空 / 误设 JAC_NOW"
    exit 2
fi
log "配置校验通过"

# ── 3. nginx 语法自检 ──
step "nginx 语法自检"
if ! nginx -t 2>/dev/null; then
    log "nginx 配置语法错误："
    nginx -t || true
    exit 1
fi
log "nginx 配置语法 OK"

# ── 4. 后端 ──
# 只监听回环：对外一律走 nginx，避免 8012 被容器外直接访问
step "启动后端 uvicorn"
log "python -u server.py --env ${ENV_NAME} --host ${BACKEND_HOST} --port ${BACKEND_PORT}"
T_BACKEND=$(date +%s)
# 应用以非 root 用户运行；只有 /var/lib/jac 与 /tmp 可写，代码/配置为只读。
if [ "$(id -u)" = "0" ] && id jac >/dev/null 2>&1; then
    mkdir -p /var/lib/jac/data /var/lib/jac/work /var/lib/jac/logs \
        /var/lib/jac/upstream_etl/logs /var/lib/jac/upstream_etl/out /var/log/jac-audit
    chown -R jac:jac /var/lib/jac /var/log/jac-audit
    chmod 750 /var/lib/jac /var/lib/jac/data /var/lib/jac/work /var/lib/jac/logs \
        /var/lib/jac/upstream_etl /var/lib/jac/upstream_etl/logs /var/lib/jac/upstream_etl/out /var/log/jac-audit
    setpriv --reuid=jac --regid=jac --init-groups \
        python -u server.py --env "$ENV_NAME" --host "$BACKEND_HOST" --port "$BACKEND_PORT" &
else
    python -u server.py --env "$ENV_NAME" --host "$BACKEND_HOST" --port "$BACKEND_PORT" &
fi
BACKEND_PID=$!
log "后端 pid=${BACKEND_PID}（日志随下方实时输出）"

# ── 5. 等待 /health ──
# 只等「进程还活着且 /health 可答」：/health 永不 500，所以能答即代表路由与
# 运行时符号已就绪；数据源连通性属于 /health?deep=1，不在启动路径上阻塞。
step "等待后端就绪（${HEALTH_PATH}）"
ready=0
elapsed=0
while [ "$elapsed" -lt "$WAIT_SECONDS" ]; do
    if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
        log "后端进程在启动过程中退出，容器退出"
        wait "$BACKEND_PID" || true
        exit 1
    fi
    if curl -fsS --max-time 3 "http://${BACKEND_HOST}:${BACKEND_PORT}${HEALTH_PATH}" >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 2
    elapsed=$((elapsed + 2))
    if [ $((elapsed % 10)) -eq 0 ]; then log "仍在启动… 已等 ${elapsed}s / ${WAIT_SECONDS}s"; fi
done

if [ "$ready" -ne 1 ]; then
    log "等待 /health 超时（${WAIT_SECONDS}s），继续启动 nginx 以便查看 502 与日志"
else
    log "后端就绪（耗时 $(( $(date +%s) - T_BACKEND ))s）"
    # 只摘关键字段，避免把整段 JSON 刷进启动日志（截断后反而看不懂）
    health_json="$(curl -fsS --max-time 3 "http://${BACKEND_HOST}:${BACKEND_PORT}${HEALTH_PATH}" 2>/dev/null || true)"
    if [ -n "$health_json" ]; then
        health_summary="$(printf '%s' "$health_json" | python -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    print("解析失败"); raise SystemExit(0)
for k in ("status", "agent_ready", "port", "version"):
    if k in d:
        print("%s=%s" % (k, d[k]))
' 2>/dev/null | tr '\n' ' ' | sed 's/ $//')"
        [ -n "$health_summary" ] || health_summary="$(printf '%s' "$health_json" | head -c 200)"
    else
        health_summary="<无响应>"
    fi
    log "health: ${health_summary}"
fi

# ── 6. nginx 前台 + 互相看护 ──
# SIGTERM 先转给子进程，再由 wait -n 收尾，保证 compose stop 不产生僵尸
term() {
    log "收到退出信号，停止子进程"
    kill -TERM "$BACKEND_PID" 2>/dev/null || true
    if [ -n "${NGINX_PID:-}" ]; then kill -TERM "$NGINX_PID" 2>/dev/null || true; fi
    if [ -n "${UPSTREAM_PID:-}" ]; then kill -TERM "$UPSTREAM_PID" 2>/dev/null || true; fi
}
trap term TERM INT QUIT

start_upstream_etl() {
    local enabled
    enabled="$(printf '%s' "$UPSTREAM_ETL_ENABLED" | tr '[:upper:]' '[:lower:]')"
    case "$enabled" in
        0|false|no|off)
            log "upstream_etl 调度已关闭（JAC_UPSTREAM_ETL_ENABLED=${UPSTREAM_ETL_ENABLED}）"
            return 0
            ;;
    esac
    if [ ! -x /app/upstream_etl/start.sh ]; then
        log "警告：/app/upstream_etl/start.sh 不存在或不可执行，跳过 upstream_etl 调度"
        return 0
    fi
    log "启动 upstream_etl 调度：每 ${JAC_UPSTREAM_REFRESH_INTERVAL_SECONDS:-900}s 回捞最近 2 天 + 刷新当日画像"
    if [ "$(id -u)" = "0" ] && id jac >/dev/null 2>&1; then
        setpriv --reuid=jac --regid=jac --init-groups /app/upstream_etl/start.sh &
    else
        /app/upstream_etl/start.sh &
    fi
    UPSTREAM_PID=$!
    log "upstream_etl pid=${UPSTREAM_PID}（日志随下方实时输出）"
}

step "启动 nginx 前台"
log "0.0.0.0:8080 → 反代 127.0.0.1:${BACKEND_PORT}"
nginx -g 'daemon off;' &
NGINX_PID=$!
log "nginx pid=${NGINX_PID}"

start_upstream_etl
log "启动完成，总耗时 $(( $(date +%s) - T0 ))s；下方为运行日志"

# wait -n：任一进程退出即返回，容器随之退出，交给 compose 的 restart 策略
wait_targets=("$BACKEND_PID" "$NGINX_PID")
if [ -n "${UPSTREAM_PID:-}" ]; then
    wait_targets+=("$UPSTREAM_PID")
fi
set +e
wait -n "${wait_targets[@]}"
status=$?
set -e
log "子进程退出（status=${status}），容器将结束"
term
exit "$status"
