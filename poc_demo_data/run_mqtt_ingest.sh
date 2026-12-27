#!/usr/bin/env bash
# =============================================================================
# MQTT → TDengine 采集进程启动脚本（默认参数按「高吞吐 + 低卡顿」调好）
#
#   ./poc_demo_data/run_mqtt_ingest.sh                     # 前台启动，Ctrl-C 退出
#   ./poc_demo_data/run_mqtt_ingest.sh -d                  # 后台启动（nohup）
#   ./poc_demo_data/run_mqtt_ingest.sh stop                # 优雅停止（先落盘再退）
#   ./poc_demo_data/run_mqtt_ingest.sh status              # 看是否在跑
#   ./poc_demo_data/run_mqtt_ingest.sh logs                # tail 日志文件
#   ./poc_demo_data/run_mqtt_ingest.sh --replay poc_demo_data/real_data/real_data.txt
#   ./poc_demo_data/run_mqtt_ingest.sh --env prod -d      # 用生产环境的 db_config 启动
#
# 运行环境（test / prod）：--env 可写在任意位置，缺省取 JAC_ENV，再缺省 test。
# 先读 .env（不覆盖已 export 的变量）再读 .env.{env}，Python 侧再按
# config/env/{env}/db_config.json 覆盖 TDengine 连接参数。
#
# 任何 Python 参数都可以直接往后传（同名的以后传的为准）：
#   ./poc_demo_data/run_mqtt_ingest.sh --dry-run --print-sql
#   ./poc_demo_data/run_mqtt_ingest.sh --strict-registry --limit 100
#
# 也可以用环境变量覆盖默认值（不必改脚本）：
#   MQTT_HOST=10.0.0.5 FLUSH_INTERVAL=1 QUEUE_SIZE=500000 \
#     ./poc_demo_data/run_mqtt_ingest.sh -d
#
# 字典生成器（工段白名单/测点映射/子表命名规则）自动探测：<仓库根>/tools/、
# 脚本同级、当前目录。现场只部署了 poc_demo_data/ 时回落到脚本内置快照（会告警）；
# 要用仓库里的版本就指定：
#   GEN_DICT=/path/to/gen_tdengine_dictionary.py ./poc_demo_data/run_mqtt_ingest.sh -d
#
# 性能相关的默认值为什么是这个数：
#   FLUSH_INTERVAL=2        攒批越久吞吐越高，但同 (子表,ts) 的测点合并窗口
#                           也越久；实测 2 s 足够收齐一轮 6 个测点。
#   MAX_ROWS_PER_FLUSH=20000 单次最多写 2 万行——积压时不会一次 flush 卡几十秒。
#   QUEUE_SIZE=200000       收→写队列；5 万点/秒的现场也能扛 4 s 尖峰。
#   TD_TIMEOUT=5            单条 SQL 5 s 超时（默认 30 s 会把写线程钉死）。
#   BREAKER_THRESHOLD=5     TDengine 连不上 5 次即熔断 20 s，不再无效重试。
#   REPORT_INTERVAL=60      每分钟一行「车间/产线/设备/测点」统计，写日志文件。
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
APP="$ROOT/poc_demo_data/mqtt_to_tdengine.py"
cd "$ROOT"

# ── 运行环境（test / prod）─────────────────────────────────────────────────
# 决定读哪份配置：``config/{name}.json`` 为底，``config/env/{env}/{name}.json`` 覆盖。
# ``--env X`` 可写在任意位置；缺省取 JAC_ENV，再缺省 test。
# 环境值会 export 给 Python（子进程与技能脚本继承同一环境）。
ENV_NAME="${JAC_ENV:-test}"
_prev=""
for arg in "$@"; do
    case "$arg" in
        --env=*) ENV_NAME="${arg#--env=}" ;;
    esac
    if [[ "$_prev" == "--env" ]]; then ENV_NAME="$arg"; fi
    _prev="$arg"
done
export JAC_ENV="$ENV_NAME"

# 只读 KEY=VALUE 行；**已存在的 shell 变量不覆盖**——手工 export 的值永远优先。
load_dotenv() {
    local file="$1" line key val
    [[ -f "$file" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line#"${line%%[![:space:]]*}"}"
        [[ -z "$line" || "$line" == \#* || "$line" != *=* ]] && continue
        key="${line%%=*}"; val="${line#*=}"
        key="${key#export }"; key="${key// /}"
        val="${val%\"}"; val="${val#\"}"; val="${val%\'}"; val="${val#\'}"
        if [[ -n "$key" && -z "${!key:-}" ]]; then export "$key=$val"; fi
    done < "$file"
}

load_dotenv "$ROOT/.env"
load_dotenv "$ROOT/.env.$ENV_NAME"

# ── 可覆盖的默认值 ────────────────────────────────────────────────────────────
LOG_DIR="${LOG_DIR:-$ROOT/logs}"
# auto = Python 侧按日写 logs/mqtt-YYYYMMDD.log（跨日自动滚动）
LOG_FILE="${LOG_FILE:-auto}"
CONSOLE_LOG="${CONSOLE_LOG:-$LOG_DIR/mqtt-console-$(date +%Y%m%d).log}"
PID_FILE="${PID_FILE:-$ROOT/log/mqtt_ingest.pid}"

resolve_log_file() {
    if [[ "$LOG_FILE" == "auto" ]]; then
        echo "$LOG_DIR/mqtt-$(date +%Y%m%d).log"
    else
        echo "$LOG_FILE"
    fi
}

MQTT_HOST="${MQTT_HOST:-127.0.0.1}"
MQTT_PORT="${MQTT_PORT:-1883}"
MQTT_TOPIC="${MQTT_TOPIC:-YUCE/#}"
MQTT_QOS="${MQTT_QOS:-0}"

TD_DATABASE="${TD_DATABASE:-${JAC_TDENGINE_DATABASE:-paint_ts}}"
TD_TIMEOUT="${TD_TIMEOUT:-5}"

FLUSH_INTERVAL="${FLUSH_INTERVAL:-2}"
MAX_ROWS_PER_FLUSH="${MAX_ROWS_PER_FLUSH:-20000}"
QUEUE_SIZE="${QUEUE_SIZE:-200000}"
REPORT_INTERVAL="${REPORT_INTERVAL:-60}"
REPORT_TOP="${REPORT_TOP:-8}"
BREAKER_THRESHOLD="${BREAKER_THRESHOLD:-5}"
BREAKER_COOLDOWN="${BREAKER_COOLDOWN:-20}"

LOG_MAX_MB="${LOG_MAX_MB:-32}"
LOG_BACKUPS="${LOG_BACKUPS:-5}"
NOFILE_LIMIT="${NOFILE_LIMIT:-65535}"
# 生成器（17 个工段白名单 / 六测点映射 / 子表命名规则的来源）。
# 默认自动找：<仓库根>/tools/、脚本同级、当前目录；也可直指文件或所在目录。
GEN_DICT="${GEN_DICT:-}"

usage() {
    # 打印脚本顶部的注释块（跳过 shebang，遇到第一行非注释即停）
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "${BASH_SOURCE[0]}"
}

die() { echo "✗ $*" >&2; exit 1; }

# ── 解析第一个位置参数（命令），其余原样传给 Python ───────────────────────────
CMD="start"
DAEMON=0
ARGS=()
for arg in "$@"; do
    case "$arg" in
        start|run)          CMD="start" ;;
        daemon)             CMD="start"; DAEMON=1 ;;
        stop)               CMD="stop" ;;
        restart)            CMD="restart" ;;
        status)             CMD="status" ;;
        logs|tail)          CMD="logs" ;;
        help|--help)        usage; exit 0 ;;
        -d|--daemon)        DAEMON=1 ;;
        *)                  ARGS+=("$arg") ;;
    esac
done

# ── 命令：stop / status / logs 不需要 python ─────────────────────────────────
case "$CMD" in
    status)
        if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
            echo "running  pid=$(cat "$PID_FILE")  log=$(resolve_log_file)"
            exit 0
        fi
        echo "stopped"
        exit 1
        ;;
    logs)
        [[ -f "$(resolve_log_file)" ]] || die "还没有日志文件：$(resolve_log_file)"
        exec tail -n 100 -f "$(resolve_log_file)"
        ;;
    stop)
        if [[ ! -f "$PID_FILE" ]]; then
            echo "没有 pid 文件，视为未运行：$PID_FILE"
            exit 0
        fi
        pid="$(cat "$PID_FILE")"
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "进程已不存在（pid=$pid），清理 pid 文件"
            rm -f "$PID_FILE"
            exit 0
        fi
        echo "发送 SIGTERM 给 pid=$pid（进程会先把队列写空再退出）"
        kill -TERM "$pid" 2>/dev/null || true
        for _ in $(seq 1 300); do          # 最多等 30 s
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.1
        done
        if kill -0 "$pid" 2>/dev/null; then
            echo "⚠ 30 s 未退出，SIGKILL" >&2
            kill -KILL "$pid" 2>/dev/null || true
        fi
        rm -f "$PID_FILE"
        echo "已停止"
        exit 0
        ;;
    restart)
        "$0" stop || true
        CMD="start"
        DAEMON=1
        ;;
esac

# ── 前置检查 ─────────────────────────────────────────────────────────────────
[[ -f "$APP" ]] || die "找不到 $APP"
mkdir -p "$LOG_DIR"

# 生成器只是“口径来源”，找不到时 Python 侧会用内置快照，所以这里只提示不拦。
if [[ -n "$GEN_DICT" ]]; then
    if [[ -d "$GEN_DICT" ]]; then
        GEN_DICT="$GEN_DICT/gen_tdengine_dictionary.py"
    fi
    [[ -f "$GEN_DICT" ]] || die "GEN_DICT 指向的文件不存在：$GEN_DICT"
    export JAC_GEN_DICT="$GEN_DICT"
elif [[ -f "$ROOT/tools/gen_tdengine_dictionary.py" ]]; then
    true
else
    echo "⚠ 未找到 tools/gen_tdengine_dictionary.py，入库将使用脚本内置的字典快照" >&2
    echo "  如需用仓库里的最新口径：GEN_DICT=/path/to/gen_tdengine_dictionary.py $0 ..." >&2
fi

if [[ -z "${PYTHON_BIN:-}" ]]; then
    if command -v python3 >/dev/null 2>&1; then PYTHON_BIN=python3; else PYTHON_BIN=python; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "找不到 Python：$PYTHON_BIN"

is_replay=0
is_dry_run=0
for arg in ${ARGS[@]+"${ARGS[@]}"}; do
    [[ "$arg" == "--replay" || "$arg" == --replay=* ]] && is_replay=1
    [[ "$arg" == "--dry-run" ]] && is_dry_run=1
done

if [[ "$is_replay" -eq 0 ]]; then
    "$PYTHON_BIN" -c "import paho.mqtt.client" 2>/dev/null \
        || die "缺少依赖 paho-mqtt：$PYTHON_BIN -m pip install paho-mqtt"
    if command -v timeout >/dev/null 2>&1; then
        timeout 2 bash -c ": > /dev/tcp/$MQTT_HOST/$MQTT_PORT" 2>/dev/null \
            || echo "⚠ broker $MQTT_HOST:$MQTT_PORT 当前连不上（启动后仍会自动重连）" >&2
    fi
fi

# ── 进程级性能环境 ───────────────────────────────────────────────────────────
export PYTHONUNBUFFERED=1          # 日志立刻可见，不攒在用户态缓冲里
export PYTHONIOENCODING=utf-8
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"   # 长跑多线程进程别让 glibc 无限开 arena
ulimit -n "$NOFILE_LIMIT" 2>/dev/null || true      # 连接数上限（非 root 可能改不动）

# ── 组装命令（Python 侧的同名参数会覆盖这里的值）─────────────────────────────
CMD_LINE=(
    "$PYTHON_BIN" "$APP"
    -h "$MQTT_HOST" -p "$MQTT_PORT"
    -t "$MQTT_TOPIC" -q "$MQTT_QOS"
    --td-database "$TD_DATABASE"
    --td-timeout "$TD_TIMEOUT"
    --flush-interval "$FLUSH_INTERVAL"
    --max-rows-per-flush "$MAX_ROWS_PER_FLUSH"
    --queue-size "$QUEUE_SIZE"
    --report-interval "$REPORT_INTERVAL"
    --report-top "$REPORT_TOP"
    --breaker-threshold "$BREAKER_THRESHOLD"
    --breaker-cooldown "$BREAKER_COOLDOWN"
    --log-file "$LOG_FILE"
    --log-max-mb "$LOG_MAX_MB"
    --log-backups "$LOG_BACKUPS"
)
if (( ${#ARGS[@]} )); then
    CMD_LINE+=("${ARGS[@]}")
fi

banner() {
    cat <<EOF
── MQTT → TDengine ─────────────────────────────────────────────
 环境        : $ENV_NAME（config/env/$ENV_NAME/db_config.json 优先）
 broker      : $MQTT_HOST:$MQTT_PORT   topic=$MQTT_TOPIC qos=$MQTT_QOS
 目标库      : $TD_DATABASE
 攒批/单次   : ${FLUSH_INTERVAL}s / ≤${MAX_ROWS_PER_FLUSH} 行 / 队列 ${QUEUE_SIZE}
 统计        : 每 ${REPORT_INTERVAL}s（车间/产线/设备/测点，设备列前 ${REPORT_TOP} 台），SQL 超时 ${TD_TIMEOUT}s
 熔断        : ${BREAKER_THRESHOLD} 次失败 → 冷却 ${BREAKER_COOLDOWN}s
 字典        : ${GEN_DICT:-$( [[ -f "$ROOT/tools/gen_tdengine_dictionary.py" ]] && echo "$ROOT/tools/gen_tdengine_dictionary.py" || echo "内置快照（tools/ 未部署）" )}
 日志        : $(resolve_log_file)（${LOG_MAX_MB} MB × ${LOG_BACKUPS}）
EOF
    if (( ${#ARGS[@]} )); then
        echo " 额外参数    : ${ARGS[*]}   ← 同名项以此为准"
    fi
    echo " 实际命令    : ${CMD_LINE[*]}"
    echo "────────────────────────────────────────────────────────────────"
}

if [[ "$DAEMON" -eq 0 ]]; then
    banner
    exec "${CMD_LINE[@]}"              # exec：Ctrl-C 直达 Python，无中间 shell
fi

if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    die "已经在运行：pid=$(cat "$PID_FILE")（先 $0 stop）"
fi

banner
nohup "${CMD_LINE[@]}" >>"$CONSOLE_LOG" 2>&1 &
pid=$!
echo "$pid" >"$PID_FILE"
sleep 1
if kill -0 "$pid" 2>/dev/null; then
    echo "✓ 已后台启动 pid=$pid"
    echo "  日志  : tail -f $(resolve_log_file)"
    echo "  控制台: tail -f $CONSOLE_LOG"
else
    rm -f "$PID_FILE"
    die "启动即退出，请看 $CONSOLE_LOG"
fi
