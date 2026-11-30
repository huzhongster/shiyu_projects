#!/bin/bash
# ─────────────────────────────────────────────────────────────
# 长城压铸时序分析 Agent — 启动脚本（先停旧进程，再起新服务）
#
# 用法：
#   bash start_monitor.sh                  # 后台运行（nohup）
#   RUN_IN_FOREGROUND=1 bash start_monitor.sh   # 前台运行（容器 / systemd）
#
# 环境变量：
#   PYTHON_BIN                  指定解释器（默认 /root/anaconda3/envs/shiyu/bin/python）
#   CC_PORT                     监听端口（默认 8000）
#   CC_INFLUXDB_TOKEN           InfluxDB token（必填，或写进 .env）
#   LLM_API_KEY                 LLM 密钥（必填，或写进 .env）
#
# 说明：本脚本**不含任何硬编码密钥**。敏感变量统一从项目根目录的 `.env`
#       （不入库）读取；`.env.example` 提供了模板。
# ─────────────────────────────────────────────────────────────

cd "$(dirname "$(readlink -f "$0")")" || exit 1
PROJECT_DIR="$(pwd)"

# ── 1) 停止已有服务 ──
echo "=== 停止旧服务 ==="
if pgrep -f "python server.py" > /dev/null 2>&1; then
    pkill -f "python server.py"
    for _ in $(seq 1 10); do
        pgrep -f "python server.py" > /dev/null 2>&1 || break
        sleep 1
    done
    echo "旧服务已停止"
else
    echo "未发现运行中的服务"
fi
echo ""

# ── 2) 加载 .env（存在则 source，权限应为 600）──
if [ -f "${PROJECT_DIR}/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "${PROJECT_DIR}/.env"
    set +a
    echo "已加载 ${PROJECT_DIR}/.env"
else
    echo "提示：未找到 .env，将依赖当前 shell 的环境变量"
fi

# ── 3) 运行参数 ──
export CC_HOST="${CC_HOST:-0.0.0.0}"
export CC_PORT="${CC_PORT:-8000}"
export CC_LOG_LEVEL="${CC_LOG_LEVEL:-INFO}"

# ── 4) 必填项校验（缺失时快速失败，不留后台僵尸）──
_missing=""
[ -z "${CC_INFLUXDB_TOKEN}" ] && _missing="${_missing} CC_INFLUXDB_TOKEN"
[ -z "${LLM_API_KEY}" ] && _missing="${_missing} LLM_API_KEY"
if [ -n "${_missing}" ]; then
    echo "!! 缺少必填环境变量:${_missing}"
    echo "   请复制 .env.example 为 .env 并填写，或直接 export 后重试。"
    exit 1
fi

# ── 5) 解释器 ──
# 优先显式 PYTHON_BIN；其次本机 shiyu 环境（**必须 3.12**：deepagents /
# langchain 1.x 只装在那里，base 环境 3.11 没有）；最后才回落 PATH。
if [ -z "${PYTHON_BIN}" ]; then
    for _cand in /root/anaconda3/envs/shiyu/bin/python \
                 "${PROJECT_DIR:-.}/.venv/bin/python" \
                 "$(command -v python3 2>/dev/null)" \
                 "$(command -v python 2>/dev/null)"; do
        if [ -n "${_cand}" ] && [ -x "${_cand}" ]; then
            PYTHON_BIN="${_cand}"
            break
        fi
    done
fi
if [ ! -x "${PYTHON_BIN}" ]; then
    echo "!! 找不到可执行的 Python 解释器: ${PYTHON_BIN:-<空>}"
    echo "   显式指定：PYTHON_BIN=/root/anaconda3/envs/shiyu/bin/python bash $0"
    exit 1
fi
export PYTHON_BIN

# 依赖自检：宁可在启动帧报错，也不要跑到一半 ModuleNotFoundError
if ! "${PYTHON_BIN}" -c "import deepagents, langgraph, langchain_openai" >/dev/null 2>&1; then
    echo "!! 当前解释器缺少 Agent 依赖: ${PYTHON_BIN}"
    echo "   deepagents / langgraph / langchain_openai 未装。"
    echo "   本项目需要 Python 3.12 + pip install -r requirements.txt；"
    echo "   推荐：PYTHON_BIN=/root/anaconda3/envs/shiyu/bin/python bash $0"
    exit 1
fi

# 子进程技能脚本的裸 `python` 解析（core/paths.py 也会兜底处理）
export PY_BIN_DIR="${PY_BIN_DIR:-$(dirname "${PYTHON_BIN}")}"

# ── 6) 启动 ──
echo "=== 长城压铸时序分析 Agent 启动 ==="
echo "项目目录 : ${PROJECT_DIR}"
echo "解释器   : ${PYTHON_BIN}"
echo "监听     : ${CC_HOST}:${CC_PORT}"
echo "MySQL    : ${CC_DB_HOST:-127.0.0.1}:${CC_DB_PORT:-3309}/${CC_DB_NAME:-changcheng_plc}"
echo "InfluxDB : ${CC_INFLUXDB_URL:-http://localhost:8086} bucket=${CC_INFLUXDB_BUCKET:-changcheng_line_ts}"
echo ""

if [ "${RUN_IN_FOREGROUND:-0}" = "1" ]; then
    echo "前台启动（容器 / systemd 模式）"
    exec "${PYTHON_BIN}" server.py
else
    nohup "${PYTHON_BIN}" server.py 1>out.server 2>err.server &
    echo "服务已启动，PID: $!"
    echo "日志: tail -f ${PROJECT_DIR}/out.server"
fi
