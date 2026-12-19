#!/usr/bin/env bash
# =============================================================================
# EMQX —— 启动 MQTT 数据消费者（实时打印 + 落盘），后台常驻管理
# -----------------------------------------------------------------------------
# 包装 mqtt_dump_consumer.py：后台 nohup 常驻、写 PID、日志可在 .out 里 tail。
# 订阅全部 topic（默认 #），把收到的每条消息打印出来并写入文件。
#
# 用法:
#   ./03_start_consumer.sh [start|stop|restart|status|tail|list] [选项]
#
#   start    （默认）后台启动消费者
#   stop      停止消费者
#   restart   重启消费者
#   status    查看进程状态 + 已落盘文件 + 最近统计
#   tail      跟踪消费者输出（tail -f，Ctrl+C 退出）
#   list      只列出历史落盘文件
#
# 选项:
#   -H, --host HOST        Broker 地址，默认 127.0.0.1
#   -p, --port PORT        Broker 端口，默认 1883
#   -t, --topic TOPIC      订阅主题，可重复，支持通配符，默认 '#'（全部）
#   -q, --qos N            订阅 QoS，默认 0
#   -u, --username USER    用户名
#   -P, --password PASS    密码
#       --python PATH      Python 解释器，默认自动探测（优先 paho-mqtt 可用者）
#       --out-dir DIR      落盘目录，默认 <脚本目录>/runtime/mqtt_dump
#       --out-file FILE    指定固定输出文件名
#       --max-payload N    单条载荷最大保存字节，默认 1048576
#       --compact          紧凑输出
#       --merge            jsonl 与 log 合并为一个文件
#   -n, --max-messages N   收满 N 条自动退出（默认 0=常驻）
#       --duration SEC     运行 SEC 秒自动退出（默认 0=常驻）
#   -f, --foreground       前台运行（能看到实时输出，Ctrl+C 退出）
#       --install          缺少 paho-mqtt 时自动 pip install
#   -h, --help             显示帮助
#
# 文件位置:
#   runtime/consumer.pid          进程号
#   runtime/consumer.out          标准输出/错误（nohup 捕获）
#   runtime/mqtt_dump/*.jsonl     每条消息的完整 JSON 记录
#   runtime/mqtt_dump/*.log       人读日志
#
# 退出码: 0=成功  1=失败  2=用法/环境错误
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
RUNTIME_DIR="${SCRIPT_DIR}/runtime"
PID_FILE="${RUNTIME_DIR}/consumer.pid"
OUT_LOG="${RUNTIME_DIR}/consumer.out"

CONSUMER_PY="${SCRIPT_DIR}/mqtt_dump_consumer.py"

ACTION="start"
HOST="127.0.0.1"
PORT="1883"
TOPICS=()
QOS="0"
USERNAME=""
PASSWORD=""
PYTHON_BIN=""
OUT_DIR="${RUNTIME_DIR}/mqtt_dump"
OUT_FILE=""
MAX_PAYLOAD="1048576"
COMPACT=0
MERGE=0
MAX_MESSAGES="0"
DURATION="0"
FOREGROUND=0
AUTO_INSTALL=0

info() { printf '[INFO] %s\n' "$*"; }
ok()   { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '4,/^# =====================/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }

# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    start|stop|restart|status|tail|list) ACTION="$1"; shift ;;
    -H|--host)         HOST="${2:?--host 需要参数}"; shift 2 ;;
    -p|--port)         PORT="${2:?--port 需要参数}"; shift 2 ;;
    -t|--topic)        TOPICS+=("${2:?--topic 需要参数}"); shift 2 ;;
    -q|--qos)          QOS="${2:?--qos 需要参数}"; shift 2 ;;
    -u|--username)     USERNAME="${2:?--username 需要参数}"; shift 2 ;;
    -P|--password)     PASSWORD="${2:?--password 需要参数}"; shift 2 ;;
    --python)          PYTHON_BIN="${2:?--python 需要参数}"; shift 2 ;;
    --out-dir)         OUT_DIR="${2:?--out-dir 需要参数}"; shift 2 ;;
    --out-file)        OUT_FILE="${2:?--out-file 需要参数}"; shift 2 ;;
    --max-payload)     MAX_PAYLOAD="${2:?--max-payload 需要参数}"; shift 2 ;;
    --compact)         COMPACT=1; shift ;;
    --merge)           MERGE=1; shift ;;
    -n|--max-messages) MAX_MESSAGES="${2:?--max-messages 需要参数}"; shift 2 ;;
    --duration)        DURATION="${2:?--duration 需要参数}"; shift 2 ;;
    -f|--foreground)   FOREGROUND=1; shift ;;
    --install)         AUTO_INSTALL=1; shift ;;
    -h|--help)         usage ;;
    *) die "未知参数: $1（用 --help 查看用法）" ;;
  esac
done

[ ${#TOPICS[@]} -eq 0 ] && TOPICS=("#")

# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------
pid_alive() {
  local pid="$1"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

current_pid() {
  [ -f "$PID_FILE" ] || return 1
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null | tr -d '[:space:]')"
  pid_alive "$pid" || return 1
  printf '%s' "$pid"
}

# 找一个装了 paho-mqtt 的 python
pick_python() {
  local cand
  if [ -n "$PYTHON_BIN" ]; then
    [ -x "$PYTHON_BIN" ] || command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "指定的 python 不存在: $PYTHON_BIN"
    printf '%s' "$PYTHON_BIN"
    return 0
  fi
  for cand in \
    "/root/anaconda3/envs/shiyu/bin/python" \
    "$(command -v python3 2>/dev/null)" \
    "$(command -v python 2>/dev/null)"; do
    [ -n "$cand" ] || continue
    [ -x "$cand" ] || continue
    if "$cand" -c 'import paho.mqtt' >/dev/null 2>&1; then
      printf '%s' "$cand"
      return 0
    fi
  done
  return 1
}

ensure_python() {
  local py
  if py="$(pick_python)"; then
    printf '%s' "$py"
    return 0
  fi
  # 没有可用的 paho，尝试安装
  py="${PYTHON_BIN:-$(command -v python3 2>/dev/null || command -v python 2>/dev/null)}"
  [ -n "$py" ] || die "未找到 python3，请先安装 Python 3.8+"

  if [ "$AUTO_INSTALL" -eq 1 ]; then
    warn "未检测到 paho-mqtt，正在安装到 ${py} ..."
    "$py" -m pip install --quiet 'paho-mqtt>=2.0' || die "pip 安装 paho-mqtt 失败（可加国内源：-i https://pypi.tuna.tsinghua.edu.cn/simple）"
    "$py" -c 'import paho.mqtt' >/dev/null 2>&1 || die "安装后仍无法导入 paho.mqtt"
    ok "paho-mqtt 安装成功"
    printf '%s' "$py"
    return 0
  fi
  die "未检测到 paho-mqtt。请执行 ${py} -m pip install 'paho-mqtt>=2.0'，或加 --install 让脚本自动安装"
}

build_cmd() {
  local py="$1"
  CMD=("$py" "$CONSUMER_PY" -H "$HOST" -p "$PORT" -q "$QOS"
       --out-dir "$OUT_DIR" --max-payload "$MAX_PAYLOAD"
       --max-messages "$MAX_MESSAGES" --duration "$DURATION")
  local t
  for t in "${TOPICS[@]}"; do CMD+=(-t "$t"); done
  [ -n "$USERNAME" ] && CMD+=(-u "$USERNAME")
  [ -n "$PASSWORD" ] && CMD+=(-P "$PASSWORD")
  [ -n "$OUT_FILE" ] && CMD+=(-o "$OUT_FILE")
  [ "$COMPACT" -eq 1 ] && CMD+=(--compact)
  [ "$MERGE" -eq 1 ] && CMD+=(--merge)
  [ "$FOREGROUND" -eq 0 ] && CMD+=(--no-color)
  CMD_REPR="$*"
}

# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
do_start() {
  [ -f "$CONSUMER_PY" ] || die "找不到消费者脚本: $CONSUMER_PY"

  local pid
  if pid="$(current_pid)"; then
    warn "消费者已在运行 (PID ${pid})，如需重启请用 ./03_start_consumer.sh restart"
    do_status
    return 0
  fi

  mkdir -p "$RUNTIME_DIR" "$OUT_DIR" || die "无法创建运行时目录"

  local py
  py="$(ensure_python)" || exit 1
  ok "Python: ${py}"

  # Broker 连通性预检
  if ! (exec 3<>"/dev/tcp/${HOST}/${PORT}") 2>/dev/null; then
    warn "无法连接 ${HOST}:${PORT}，仍会启动（paho 会持续重连）"
    warn "若 Broker 未启动，请先执行 ./02_start_emqx.sh up"
  else
    ok "Broker ${HOST}:${PORT} 可连接"
  fi

  build_cmd "$py"

  if [ "$FOREGROUND" -eq 1 ]; then
    info "前台运行（Ctrl+C 退出）:"
    printf '    %s\n\n' "${CMD[*]}"
    exec "${CMD[@]}"
  fi

  info "后台启动消费者 ..."
  info "订阅: ${TOPICS[*]}"
  info "落盘: ${OUT_DIR}"

  (
    cd "$SCRIPT_DIR" || exit 1
    nohup setsid "${CMD[@]}" >> "$OUT_LOG" 2>&1 &
    echo $! > "$PID_FILE"
  )

  sleep 2
  if pid="$(current_pid)"; then
    ok "已启动，PID ${pid}"
    printf '\n'
    info "实时输出 : ./03_start_consumer.sh tail"
    info "输出文件 : ${OUT_LOG}"
    info "数据落盘 : ${OUT_DIR}/"
    info "停止     : ./03_start_consumer.sh stop"
    printf '\n'
    sleep 2
    info "── 启动日志 ──"
    tail -n 15 "$OUT_LOG" 2>/dev/null | sed 's/^/  /'
    return 0
  fi

  warn "进程未存活，最近输出："
  tail -n 30 "$OUT_LOG" 2>/dev/null | sed 's/^/  /'
  rm -f "$PID_FILE"
  return 1
}

do_stop() {
  local pid
  if ! pid="$(current_pid)"; then
    ok "消费者未在运行"
    rm -f "$PID_FILE"
    return 0
  fi
  info "停止消费者 (PID ${pid}) ..."
  kill -TERM "$pid" 2>/dev/null
  local i
  for i in $(seq 1 10); do
    pid_alive "$pid" || break
    sleep 1
  done
  if pid_alive "$pid"; then
    warn "优雅退出超时，强制 kill -9"
    kill -9 "$pid" 2>/dev/null
    sleep 1
  fi
  rm -f "$PID_FILE"
  ok "已停止"
  return 0
}

do_restart() {
  do_stop
  sleep 1
  do_start
}

do_status() {
  local pid
  printf '\n── 进程状态 ──\n'
  if pid="$(current_pid)"; then
    printf '  运行中  PID=%s\n' "$pid"
    ps -p "$pid" -o pid,etime,rss,cmd --no-headers 2>/dev/null | sed 's/^/  /'
  else
    printf '  未运行\n'
  fi

  printf '\n── 落盘文件 ──\n'
  if [ -d "$OUT_DIR" ]; then
    local f any=0
    while IFS= read -r f; do
      [ -e "$f" ] || continue
      any=1
      printf '  %-46s %7s  %s 行\n' "$(basename "$f")" \
        "$(du -h "$f" | cut -f1)" "$(wc -l < "$f" 2>/dev/null | tr -d ' ')"
    done < <(ls -1t "$OUT_DIR"/*.jsonl "$OUT_DIR"/*.log 2>/dev/null)
    [ "$any" -eq 1 ] || printf '  （空）\n'
  else
    printf '  目录不存在: %s\n' "$OUT_DIR"
  fi

  printf '\n── 最近统计 ──\n'
  if [ -f "$OUT_LOG" ]; then
    grep -a -E '\[统计\]|\[汇总\]|订阅 |已连接|连接断开|FAIL|WARN' "$OUT_LOG" 2>/dev/null | tail -n 12 | sed 's/^/  /'
    [ -s "$OUT_LOG" ] || printf '  （输出为空）\n'
  else
    printf '  暂无输出文件\n'
  fi
  return 0
}

do_tail() {
  current_pid >/dev/null || warn "消费者当前未运行，仍会显示历史输出"
  [ -f "$OUT_LOG" ] || die "输出文件不存在: $OUT_LOG"
  info "跟踪 ${OUT_LOG}（Ctrl+C 退出）"
  tail -n 50 -f "$OUT_LOG"
}

do_list() {
  if [ ! -d "$OUT_DIR" ]; then
    info "落盘目录尚不存在: $OUT_DIR"
    return 0
  fi
  printf '\n── %s ──\n' "$OUT_DIR"
  ls -lht "$OUT_DIR" 2>/dev/null | sed 's/^/  /'
  return 0
}

case "$ACTION" in
  start)   do_start ;;
  stop)    do_stop ;;
  restart) do_restart ;;
  status)  do_status ;;
  tail)    do_tail ;;
  list)    do_list ;;
  *)       die "未知子命令: $ACTION" ;;
esac
