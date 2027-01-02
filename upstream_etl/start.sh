#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# upstream_etl 常驻调度脚本（容器启动 / 宿主机均可运行）
#
# 启动后立即执行一轮，之后每 15 分钟执行一轮：
#   1) backfill 最近 2 天（含当天 23:59:59，8 个接口全量回捞，不分段）
#   2) profile-refresh 刷新当天全量供应商画像快照（--persist）
#
# 日志：同时写 stderr（进入 docker logs）与 $LOG_DIR/start.log；
#       子命令日志继续写 upstream_etl/logs/upstream_etl*.log。
# 可用环境变量：
#   JAC_UPSTREAM_REFRESH_INTERVAL_SECONDS  轮询间隔秒，默认 900
#   JAC_UPSTREAM_RUN_ONCE=1                只跑一轮后退出（调试/验证）
#   JAC_UPSTREAM_BACKFILL_STEP             默认 none（整段回捞）
#   JAC_UPSTREAM_DB_SCHEMA                 默认 jac_archive schema / jac_paint_agent
#   JAC_PYTHON_DRIVER_LIB                  显式指定 GaussDB lib 目录
#   JAC_UPSTREAM_LOG_DIR                   覆盖日志目录
# ─────────────────────────────────────────────────────────────
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$SCRIPT_DIR" || exit 1

# 日志目录：容器内 /app/upstream_etl/logs 是指向 /var/lib/jac/upstream_etl/logs 的软链
LOG_DIR="${JAC_UPSTREAM_LOG_DIR:-$SCRIPT_DIR/logs}"
[ -d "$LOG_DIR" ] || mkdir -p "$LOG_DIR" 2>/dev/null || true
LOG_FILE="$LOG_DIR/start.log"
log() {
    local ts
    ts="$(date '+%Y-%m-%d %H:%M:%S')"
    printf '[upstream_etl/start %s] %s\n' "$ts" "$*" >&2
    printf '[upstream_etl/start %s] %s\n' "$ts" "$*" >> "$LOG_FILE" 2>/dev/null || true
}

# GaussDB 驱动 lib 路径：优先项目目录下解压的 python_driver，容器内回退 /opt/gaussdb/lib
_driver_lib=""
for _candidate in \
    "${JAC_PYTHON_DRIVER_LIB:-}" \
    "$PROJECT_ROOT/python_driver/python_driver/Kylinv10_arm_64/lib" \
    "$PROJECT_ROOT/python_driver/Kylinv10_arm_64/lib" \
    "${HOME:-}/python_driver/python_driver/Kylinv10_arm_64/lib" \
    "${HOME:-}/python_driver/Kylinv10_arm_64/lib" \
    "/opt/gaussdb/lib"; do
    if [ -n "$_candidate" ] && [ -d "$_candidate" ]; then
        _driver_lib="$_candidate"
        break
    fi
done
if [ -n "$_driver_lib" ]; then
    case ":${LD_LIBRARY_PATH:-}:" in
        *":$_driver_lib:"*) ;;
        *) export LD_LIBRARY_PATH="$_driver_lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ;;
    esac
fi

# upstream ETL 只能写归档 schema（ODS 表 + 画像快照），不能沿用主项目健康 ETL 的 jac_paint_mes
export JAC_ETL_DB_SCHEMA="${JAC_UPSTREAM_DB_SCHEMA:-${JAC_ARCHIVE_DB_SCHEMA:-jac_paint_agent}}"
export JAC_ETL_DB_MES_SCHEMA="${JAC_ETL_DB_MES_SCHEMA:-jac_paint_mes}"
export BACKFILL_STEP="${JAC_UPSTREAM_BACKFILL_STEP:-none}"
# 生产上游 API 默认配置：.env.prod 中未设置或为空时回退到默认值；非空环境变量仍优先
export JAC_UPSTREAM_API_BASE_URL="${JAC_UPSTREAM_API_BASE_URL:-http://192.168.20.115:8000}"
export JAC_UPSTREAM_TOKEN_GROUP_A="${JAC_UPSTREAM_TOKEN_GROUP_A:-38h93130zAd3585PiW250a82wAt2f319}"
export JAC_UPSTREAM_TOKEN_GROUP_B="${JAC_UPSTREAM_TOKEN_GROUP_B:-38h93130zAd3585PiW250a82wAt2f319}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
export PYTHON_BIN

INTERVAL="${JAC_UPSTREAM_REFRESH_INTERVAL_SECONDS:-900}"
case "$INTERVAL" in
    ''|*[!0-9]*|0) INTERVAL=900 ;;
esac
RUN_ONCE="${JAC_UPSTREAM_RUN_ONCE:-0}"

log "调度启动 | python=${PYTHON_BIN} driver_lib=${_driver_lib:-<未找到>} schema=${JAC_ETL_DB_SCHEMA} mes_schema=${JAC_ETL_DB_MES_SCHEMA} interval=${INTERVAL}s"

STOP=0
CHILD_PID=""
on_stop() {
    STOP=1
    if [ -n "${CHILD_PID:-}" ] && kill -0 "$CHILD_PID" 2>/dev/null; then
        kill -TERM "$CHILD_PID" 2>/dev/null || true
    fi
    log "收到停止信号，退出 upstream_etl 调度"
    exit 0
}
trap on_stop TERM INT QUIT

run_child() {
    "$@" &
    CHILD_PID=$!
    wait "$CHILD_PID"
    local rc=$?
    CHILD_PID=""
    return $rc
}

run_cycle() {
    local round="$1"
    local days_ago today
    local t0 t1 rc_backfill rc_profile
    days_ago="$(date -d '2 days ago' +%Y-%m-%d)"
    today="$(date -d '0 days ago' +%Y-%m-%d)"
    t0="$(date +%s)"
    log "第 ${round} 轮开始：backfill ${days_ago} 00:00:00 ~ ${today} 23:59:59（8 接口）"
    run_child bash "$SCRIPT_DIR/upstream_etl.sh" backfill \
        "$days_ago 00:00:00" "$today 23:59:59"
    rc_backfill=$?
    log "回捞结束 rc=${rc_backfill} 耗时=$(( $(date +%s) - t0 ))s"

    t1="$(date +%s)"
    log "画像刷新开始：profile-refresh --snapshot ${today}"
    run_child bash "$SCRIPT_DIR/upstream_etl.sh" profile-refresh --snapshot "$today"
    rc_profile=$?
    log "画像刷新结束 rc=${rc_profile} 耗时=$(( $(date +%s) - t1 ))s；本轮总耗时=$(( $(date +%s) - t0 ))s"
    return 0
}

ROUND=1
while [ "$STOP" -eq 0 ]; do
    run_cycle "$ROUND"
    if [ "$RUN_ONCE" = "1" ]; then
        log "JAC_UPSTREAM_RUN_ONCE=1，完成一轮后退出"
        break
    fi
    ROUND=$((ROUND + 1))
    log "等待 ${INTERVAL}s 后执行下一轮..."
    sleep "$INTERVAL" &
    CHILD_PID=$!
    wait "$CHILD_PID" 2>/dev/null || true
    CHILD_PID=""
done
