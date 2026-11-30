#!/usr/bin/env bash
# =============================================================================
# 长城压铸时序数据一键接入
#   build_dictionary → ingest_csv_to_tsdb → verify_ingest
#
# 设计原则
#   1) 三步串行，前一步失败立即中止（set -e），不用「假装成功」的空壳退出码
#   2) 凭据只从环境变量/systemd EnvironmentFile 注入，脚本里不出现 token
#   3) 环境变量统一 CC_ 前缀，避免与同机江淮项目的 INFLUXDB_* 串味
#
# 用法
#   ./start_ingest.sh                       # 全量灌库 + 校验
#   ./start_ingest.sh --dry-run             # 只跑通道，不落库
#   ./start_ingest.sh --limit 5000          # 小样本试跑
#   ./start_ingest.sh --rebuild-dict-only   # 只重建元信息词典
#   ./start_ingest.sh --verify-only         # 只跑校验（数据已在库）
#   ./start_ingest.sh --mqtt-replay 200     # 走 MQTT 通道回放 200 条并校验契约
#
# 凭据（必填，二选一）
#   export CC_INFLUXDB_TOKEN=...            # 直接给
#   echo 'CC_INFLUXDB_TOKEN=...' > conf/ingest.env && ./start_ingest.sh   # 走文件
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PY="${PYTHON:-python3}"

# ---------------------------------------------------------------- 参数解析
MODE="full"
LIMIT=""
INPUT=""
VERIFY_ONLY=0
DICT_ONLY=0
MQTT_REPLAY=""
SKIP_DICT=0

die() { echo "[FATAL] $*" >&2; exit 2; }
log() { echo "[$(date +%H:%M:%S)] $*"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)          MODE="dry-run"; shift ;;
    --mqtt)             MODE="mqtt"; shift ;;
    --limit)            LIMIT="${2:?--limit 需要数值}"; shift 2 ;;
    --input)            INPUT="${2:?--input 需要路径}"; shift 2 ;;
    --verify-only)      VERIFY_ONLY=1; shift ;;
    --rebuild-dict-only) DICT_ONLY=1; shift ;;
    --skip-dict)        SKIP_DICT=1; shift ;;
    --mqtt-replay)      MQTT_REPLAY="${2:?--mqtt-replay 需要条数}"; shift 2 ;;
    -h|--help)          sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)                  die "未知参数：$1（--help 查看用法）" ;;
  esac
done

cd "${PROJECT_ROOT}"

# ---------------------------------------------------------------- 环境装载
# 兼容两种用法：直接 export，或写到 conf/ingest.env（推荐，权限 600）
if [[ -f "${PROJECT_ROOT}/conf/ingest.env" ]]; then
  log "装载凭据文件 conf/ingest.env"
  set -a; . "${PROJECT_ROOT}/conf/ingest.env"; set +a
fi

# 兜底：本机与江淮同机部署时，可复用其 .env 里的 token（不覆盖已设值）
if [[ -z "${CC_INFLUXDB_TOKEN:-}" && -f /root/projects/jac_project/.env ]]; then
  log "CC_INFLUXDB_TOKEN 未设置，尝试复用 jac_project/.env（只取 token，其余全部 CC_ 覆盖）"
  set -a; . /root/projects/jac_project/.env; set +a
  export CC_INFLUXDB_TOKEN="${CC_INFLUXDB_TOKEN:-${INFLUXDB_TOKEN:-}}"
  # 江淮的 INFLUXDB_URL 是 host.docker.internal，宿主机不可解析，必须显式改回 localhost
  export CC_INFLUXDB_URL="${CC_INFLUXDB_URL:-http://localhost:8086}"
  export CC_INFLUXDB_ORG="${CC_INFLUXDB_ORG:-shiyu}"
  export CC_INFLUXDB_BUCKET="${CC_INFLUXDB_BUCKET:-changcheng_line_ts}"
fi

[[ -n "${CC_INFLUXDB_TOKEN:-}" ]] || die "CC_INFLUXDB_TOKEN 为空；请导出或用 conf/ingest.env 提供（不要写进脚本/镜像）"

export CC_INFLUXDB_URL="${CC_INFLUXDB_URL:-http://localhost:8086}"
export CC_INFLUXDB_ORG="${CC_INFLUXDB_ORG:-shiyu}"
export CC_INFLUXDB_BUCKET="${CC_INFLUXDB_BUCKET:-changcheng_line_ts}"
export CC_INFLUXDB_MEASUREMENT="${CC_INFLUXDB_MEASUREMENT:-equipment_ts}"

log "=============================================================="
log " 长城压铸时序数据接入"
log "   项目根目录 : ${PROJECT_ROOT}"
log "   InfluxDB   : ${CC_INFLUXDB_URL}  org=${CC_INFLUXDB_ORG}  bucket=${CC_INFLUXDB_BUCKET}"
log "   measurement: ${CC_INFLUXDB_MEASUREMENT}"
log "   模式       : ${MODE}${LIMIT:+  limit=${LIMIT}}"
log "=============================================================="

ING_ARGS=(--sink "${MODE}")
[[ -n "${LIMIT}"  ]] && ING_ARGS+=(--limit "${LIMIT}")
[[ -n "${INPUT}"  ]] && ING_ARGS+=(--input "${INPUT}")

DICT_ARGS=(--emit-doc)   # 顺手把 docs/压铸设备时序数据_字段字典.md 一起刷新，避免文档漂移
[[ -n "${INPUT}"  ]] && DICT_ARGS+=(--input "${INPUT}")

# ---------------------------------------------------------------- 步骤 1
if [[ "${DICT_ONLY}" == "1" ]]; then
  log "[1/1] 重建元信息词典"
  "${PY}" mqtt_project/build_dictionary.py "${DICT_ARGS[@]}"
  log "完成（仅词典）。"
  exit 0
fi

if [[ "${SKIP_DICT}" == "0" && "${VERIFY_ONLY}" == "0" ]]; then
  log "[1/3] 重建元信息词典（设备/点位/topic 映射）"
  "${PY}" mqtt_project/build_dictionary.py "${DICT_ARGS[@]}" \
    || die "词典构建失败"
else
  log "[1/3] 跳过词典重建"
fi

# ---------------------------------------------------------------- 步骤 2
if [[ "${VERIFY_ONLY}" == "1" ]]; then
  log "[2/3] 跳过灌库（--verify-only）"
else
  log "[2/3] 灌库（sink=${MODE}）"
  "${PY}" mqtt_project/ingest_csv_to_tsdb.py "${ING_ARGS[@]}" \
    || die "灌库失败，终止（不继续跑校验，避免用脏数据得出「通过」）"
fi

# ---------------------------------------------------------------- 步骤 3
if [[ "${VERIFY_ONLY}" == "1" || "${MODE}" != "dry-run" ]]; then
  log "[3/3] 结果校验（逐序列对账 / 时区 / 无效点 / 抽样取值 / 存储结构）"
  "${PY}" mqtt_project/verify_ingest.py --spot-check 50 \
    || die "校验未通过"
else
  log "[3/3] dry-run 跳过校验"
fi

# ---------------------------------------------------------------- 可选：MQTT 契约
if [[ -n "${MQTT_REPLAY}" ]]; then
  log "[+] MQTT 契约校验（订阅端 + 回放 ${MQTT_REPLAY} 条）"
  "${PY}" mqtt_project/verify_mqtt_contract.py \
      --expect "${MQTT_REPLAY}" --timeout 30 \
      --out "${PROJECT_ROOT}/tmp/mqtt_contract_live.json" &
  SUB_PID=$!
  sleep 2
  "${PY}" mqtt_project/ingest_csv_to_tsdb.py --sink mqtt --limit "${MQTT_REPLAY}" \
    || log "回放返回非 0（可能全为无效点，属正常）"
  wait "${SUB_PID}" || die "MQTT 契约校验未通过"
fi

log "全部完成 ✓"
