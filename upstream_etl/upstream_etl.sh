#!/usr/bin/env bash
# 上下游 8 接口采集统一入口脚本
#
# 用法：
#   ./upstream_etl.sh once                      # 例行运行一次（全部 8 接口，按水位计算窗口）
#   ./upstream_etl.sh daemon                    # 常驻，每 20 分钟执行一次 once（可 Ctrl+C 停止）
#   ./upstream_etl.sh backfill 2026-12-01 2026-12-25   # 一次性回捞 [start, end]
#   ./upstream_etl.sh backfill 2026-12-01 2026-12-25 --api srm_process_param,srm_quality_issue
#   ./upstream_etl.sh api srm_process_param     # 只跑某个接口（按水位窗口）
#   ./upstream_etl.sh dry-run                   # 预演窗口，不连库、不调用接口
#   ./upstream_etl.sh init-schema               # 建表
#   ./upstream_etl.sh verify-schema             # 校验表
#   ./upstream_etl.sh profile --snapshot 2026-12-25   # 供应商多维画像计算（只读，输出 JSON/CSV）
#   ./upstream_etl.sh profile-refresh --snapshot 2026-12-25  # 计算五维画像并落库 jac_supplier_profile_snapshot
#
# 环境变量：
#   PYTHON_BIN         python 解释器，默认 python3
#   RUN_INTERVAL_MIN   常驻模式间隔分钟，默认 20
#   BACKFILL_STEP      回捞分段粒度：day（按天，默认）| hour（按小时）| none（不分段）
#   LOG_FILE           脚本自身日志，默认 logs/upstream_etl_sh.log

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

PYTHON_BIN="${PYTHON_BIN:-python3}"
RUN_INTERVAL_MIN="${RUN_INTERVAL_MIN:-20}"
BACKFILL_STEP="${BACKFILL_STEP:-day}"
LOG_FILE="${LOG_FILE:-$SCRIPT_DIR/logs/upstream_etl_sh.log}"
ETL_DRY_RUN="${ETL_DRY_RUN:-0}"

# 统一调用 python 入口；ETL_DRY_RUN=1 时附加 --dry-run（不连库、不调接口）
py_etl() {
    if [[ "$ETL_DRY_RUN" == "1" ]]; then
        "$PYTHON_BIN" upstream_etl.py "$@" --dry-run
    else
        "$PYTHON_BIN" upstream_etl.py "$@"
    fi
}

DT_APIS="srm_process_param,srm_process_param_detail,srm_quality_issue,qms_incoming_record"
DATE_APIS="qms_incoming_badness,qms_allquestlist,qms_reject_disposition,qms_incoming_inspection"

mkdir -p "$SCRIPT_DIR/logs"

log() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] [sh] $*"
    echo "$msg" >&2
    echo "$msg" >> "$LOG_FILE"
}

usage() {
    cat >&2 <<'EOF'
用法:
  ./upstream_etl.sh once                               # 例行运行一次（全部 8 接口，按水位计算窗口）
  ./upstream_etl.sh daemon                             # 常驻，每 20 分钟执行一次 once（Ctrl+C 停止）
  ./upstream_etl.sh backfill <start> <end> [--api a,b] # 一次性回捞 [start, end]，自动分段、由旧到新
  ./upstream_etl.sh api <key>                          # 只跑某个接口（按水位窗口）
  ./upstream_etl.sh dry-run                            # 预演窗口，不连库、不调用接口
  ./upstream_etl.sh init-schema                        # 建表
  ./upstream_etl.sh verify-schema                      # 校验表
  ./upstream_etl.sh profile [参数...]                   # 供应商多维画像计算（只读，参数透传 profile_compute.py）
  ./upstream_etl.sh profile-refresh [参数...]           # 计算五维画像并落库（等价 profile_compute.py --persist）

画像示例:
  ./upstream_etl.sh profile --snapshot 2026-12-25 --days 28
  ./upstream_etl.sh profile --check-sources --dump-events
  ./upstream_etl.sh profile --supplier-code HW00123 --json-stdout
  ./upstream_etl.sh profile-refresh --snapshot 2026-12-25

回捞示例:
  # datetime 接口按天分段（默认同时包含 8 个接口，date 接口会自动归一到自然日）
  ./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-25 00:00:00"
  # 按小时分段
  BACKFILL_STEP=hour ./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-02 00:00:00"
  # date 风格接口按自然日回捞
  ./upstream_etl.sh backfill 2026-12-01 2026-12-25
  # 只回捞指定接口
  ./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-02 00:00:00" --api srm_process_param

环境变量:
  PYTHON_BIN        python 解释器，默认 python3
  RUN_INTERVAL_MIN  daemon 模式间隔分钟，默认 20
  BACKFILL_STEP     回捞分段粒度: day(默认) | hour | none(不分段)
  ETL_DRY_RUN       设为 1 时所有子命令附加 --dry-run
  LOG_FILE          脚本自身日志，默认 logs/upstream_etl_sh.log
EOF
    exit "${1:-0}"
}

cmd_once() {
    local rc=0
    log "开始例行运行 once ($*)"
    py_etl --once "$@"
    rc=$?
    log "例行运行结束 rc=$rc"
    return $rc
}

cmd_drain_interval() {
    local interval_sec=$((RUN_INTERVAL_MIN * 60))
    log "启动常驻模式，每 ${RUN_INTERVAL_MIN} 分钟执行一次；间隔=${interval_sec}s。Ctrl+C 停止。"
    # 对齐到整点开始，便于与 cron 的 0/20/40 对齐
    local now_epoch now_mod sleep_sec
    now_epoch=$(date +%s)
    now_mod=$((now_epoch % interval_sec))
    sleep_sec=$((now_mod == 0 ? 0 : interval_sec - now_mod))
    if (( sleep_sec > 0 && sleep_sec < interval_sec )); then
        log "等待 ${sleep_sec}s 后首次执行"
        sleep "$sleep_sec"
    fi
    while true; do
        "$PYTHON_BIN" upstream_etl.py --once
        local rc=$?
        log "本轮结束 rc=$rc，下次执行在 ${RUN_INTERVAL_MIN} 分钟后（$(date -d "+${RUN_INTERVAL_MIN} min" '+%H:%M:%S' 2>/dev/null || echo "+${RUN_INTERVAL_MIN}min")）"
        sleep "$interval_sec"
    done
}

cmd_daemon() {
    cmd_drain_interval "$@"
}

# 回捞：按分段循环执行，从旧到新，逐段失败不中断
cmd_backfill() {
    local start="${1:-}" end="${2:-}"
    shift 2 2>/dev/null || true
    local api_filter=""
    # 解析可选 --api
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --api) api_filter="${2:-}"; shift 2 ;;
            *) log "未知参数：$1"; usage 1 ;;
        esac
    done

    if [[ -z "$start" || -z "$end" ]]; then
        echo "用法：$0 backfill <start> <end> [--api a,b]" >&2
        usage 1
    fi

    # 判断日期格式：含空格或 T 视为 datetime（时分秒），否则为 date
    local is_datetime=0
    if [[ "$start" =~ [[:space:]T] ]]; then
        is_datetime=1
    fi

    # 默认：datetime 分段时 8 个接口一起；date 分段时只跑 date 风格接口
    local apis="$api_filter"
    if [[ -z "$apis" ]]; then
        if [[ "$is_datetime" == "1" ]]; then
            apis="$DT_APIS,$DATE_APIS"
        else
            apis="$DATE_APIS"
        fi
    fi

    log "回捞开始 start=$start end=$end apis=$apis step=$BACKFILL_STEP datetime=$is_datetime"
    local rc=0
    local seg_start seg_end
    local step_unit="$BACKFILL_STEP"
    if [[ "$is_datetime" == "0" && "$step_unit" == "hour" ]]; then
        log "date 风格接口不支持按小时分段，自动改用 day"
        step_unit="day"
    fi

    if [[ "$step_unit" == "none" ]]; then
        py_etl --once --api "$apis" --start "$start" --end "$end" || rc=$?
        log "回捞结束 rc=$rc"
        return $rc
    fi

    # 逐个分段：从 start 开始，每次推进 step_unit 直到覆盖 end（使用 epoch 运算，避免 date -d 字符串歧义）
    local cur_ts start_ts end_ts step_sec fmt
    start_ts=$(date -d "$start" +%s) || { log "无法解析 start=$start"; return 2; }
    end_ts=$(date -d "$end" +%s) || { log "无法解析 end=$end"; return 2; }
    if (( start_ts > end_ts )); then
        log "开始时间晚于结束时间：$start > $end"; return 2
    fi

    if [[ "$is_datetime" == "1" ]]; then
        fmt="%Y-%m-%d %H:%M:%S"
        if [[ "$step_unit" == "hour" ]]; then step_sec=3600; else step_sec=86400; fi
        # 所有段共用同一组 api：datetime + date 一起传入，date 接口的 sync 会把区间归一到自然日
        cur_ts="$start_ts"
        while true; do
            local next_ts=$((cur_ts + step_sec))
            seg_start=$(date -d "@$cur_ts" "+$fmt")
            if (( next_ts >= end_ts )); then
                seg_end=$(date -d "@$end_ts" "+$fmt")
                next_ts=$end_ts
            else
                seg_end=$(date -d "@$next_ts" "+$fmt")
            fi
            log "分段 $seg_start ~ $seg_end"
            py_etl --once --api "$apis" --start "$seg_start" --end "$seg_end" || rc=$?
            if (( next_ts >= end_ts )); then
                break
            fi
            cur_ts=$next_ts
        done
    else
        fmt="%Y-%m-%d"
        # date 风格：按自然日逐段（每段 start=end=当天），由旧到新
        cur_ts="$start_ts"
        while true; do
            seg_start=$(date -d "@$cur_ts" "+$fmt")
            seg_end="$seg_start"
            log "分段 $seg_start ~ $seg_end"
            py_etl --once --api "$apis" --start "$seg_start" --end "$seg_end" || rc=$?
            if (( cur_ts >= end_ts )); then
                break
            fi
            cur_ts=$((cur_ts + 86400))
        done
    fi

    log "回捞结束 rc=$rc"
    return $rc
}

cmd_api() {
    local key="${1:-}"
    if [[ -z "$key" ]]; then
        echo "用法：$0 api <接口key>" >&2
        usage 1
    fi
    "$PYTHON_BIN" upstream_etl.py --once --api "$key" "${@:2}"
}

cmd_profile() {
    "$PYTHON_BIN" profile_compute.py "$@" 2>&1 | tee -a "$LOG_FILE"
}

cmd_profile_refresh() {
    "$PYTHON_BIN" profile_compute.py --persist "$@" 2>&1 | tee -a "$LOG_FILE"
    return ${PIPESTATUS[0]}
}

# ===== 主入口 =====
if [[ $# -lt 1 ]]; then
    usage 0
fi

sub="$1"; shift
case "$sub" in
    once)           cmd_once "$@" ;;
    daemon)         cmd_daemon "$@" ;;
    backfill)       cmd_backfill "$@" ;;
    api)            cmd_api "$@" ;;
    dry-run)        "$PYTHON_BIN" upstream_etl.py --once --dry-run "$@" ;;
    init-schema)    "$PYTHON_BIN" upstream_etl.py --init-schema "$@" ;;
    verify-schema)  "$PYTHON_BIN" upstream_etl.py --verify-schema "$@" ;;
    profile)        cmd_profile "$@" ;;
    profile-refresh) cmd_profile_refresh "$@" ;;
    -h|--help|help) usage 0 ;;
    *)              echo "未知子命令：$sub" >&2; usage 1 ;;
esac
