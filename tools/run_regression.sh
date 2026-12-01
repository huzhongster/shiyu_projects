#!/usr/bin/env bash
# -*- coding: utf-8 -*-
# tools/run_regression.sh —— 回归总控（未来 CI 门禁）
#
# 口径（与《回归方案》逐字对齐）
# ----------------------------
#   PASS      真的通过
#   PENDING   能力未交付（HTTP 501），**不算失败**
#   BLOCKED   库内无真实参数可填（归档库空表），**不算失败**
#   FAIL      真故障 → 整个门禁红
#   前端与数据契约都只跑**一条轨道：真实后端**（`src/mock/` 已删除）。
#
# 关键步骤不许静默降级
# --------------------
#   ``--full`` 承诺的是"全套真的跑过"。所以 smoke_api / pytest_slow / e2e_web /
#   pytest_llm 这些步骤，若是**因为环境缺失**（多半是后端没起）而被跳过，
#   一律计 FAIL 而非 SKIP；只有用户**显式**关掉（--no-e2e / --no-llm）才是 SKIP。
#   以前的 ``skip_step`` 不碰 ``FAILS``，于是"没起后端跑 --full"会跳过 4 步
#   然后 exit 0 —— 日志写着 SKIP，CI 却报成功，是最危险的假绿。
#
# 用法
# ----
#   bash tools/run_regression.sh --quick      # <30s：开放接口契约 + 离线 pytest + 数据契约
#   bash tools/run_regression.sh --full       # + 活体冒烟 + slow + e2e + llm
#   bash tools/run_regression.sh --full --no-llm    # 省掉 3 次真实大模型调用
#   bash tools/run_regression.sh --full --no-e2e    # 跳过 Chromium（CI 无头机）
#   JAC_TEST_BASE=http://127.0.0.1:8012 bash tools/run_regression.sh --full
#
# 产物
# ----
#   data/log/regression/run_manifest.tsv   步骤 × 结果 × 退出码 × 耗时
#   data/log/regression/<step>.log         每步完整 stdout/stderr
#   data/log/regression/*.json             各工具自身的结构化结果
#   docs/回归测试报告.md                    人读报告（report_regression.py 生成）
#
# 退出码
# ------
#   0  全部 PASS / PENDING / BLOCKED（无 FAIL）
#   1  任一步骤 FAIL
#   2  参数或环境错误（Python 解释器缺失等）

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2

OUT="$ROOT/data/log/regression"
MANIFEST="$OUT/run_manifest.tsv"
mkdir -p "$OUT" "$OUT/e2e"

MODE="quick"
USE_LLM=0
USE_E2E=1
BASE="${JAC_TEST_BASE:-http://127.0.0.1:8012}"

while [ $# -gt 0 ]; do
  case "$1" in
    --quick) MODE="quick" ;;
    --full)  MODE="full"; USE_LLM=1 ;;
    --no-llm) USE_LLM=0 ;;
    --no-e2e) USE_E2E=0 ;;
    --base) shift; BASE="${1:-$BASE}" ;;
    -h|--help) sed -n '1,30p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "[ERR] 未知参数 $1（--quick/--full/--no-llm/--no-e2e/--base）" >&2; exit 2 ;;
  esac
  shift
done
export JAC_TEST_BASE="$BASE"

# ---- 解释器：必须是有 fastapi/neo4j/pytest 的那个，裸 python 会假失败 ----
if [ -n "${PYTHON:-}" ] && [ -x "${PYTHON}" ]; then
  PY="$PYTHON"
elif [ -x /root/anaconda3/envs/shiyu/bin/python ]; then
  PY=/root/anaconda3/envs/shiyu/bin/python
else
  PY="$(command -v python3 || true)"
fi
if [ -z "${PY:-}" ] || ! command -v "$PY" >/dev/null 2>&1; then
  echo "[ERR] 找不到可用的 Python 解释器（可用 PYTHON=/path/to/python 覆盖）" >&2
  exit 2
fi
NODE="$(command -v node || true)"

# ---- 活体服务探针 ----
LIVE=0
if curl -fsS --max-time 5 "$BASE/api/v1/ping" >/dev/null 2>&1; then LIVE=1; fi

: >"$MANIFEST"
FAILS=0
SKIPS=0
declare -a SUMMARY
declare -a WHY_FAILED

record() { # name status exit secs log
  printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$5" >>"$MANIFEST"
  SUMMARY+=("$(printf '  %-26s %-7s exit=%s  %ss' "$1" "$2" "$3" "$4")")
  case "$2" in
    FAIL) FAILS=$((FAILS + 1)); WHY_FAILED+=("$1：$5") ;;
    SKIP) SKIPS=$((SKIPS + 1)) ;;
  esac
  return 0
}

run_step() { # name  cmd...
  local name="$1"; shift
  local log="$OUT/$name.log"
  local t0="$SECONDS"
  "$@" >"$log" 2>&1
  local rc=$?
  local secs=$((SECONDS - t0))
  if [ $rc -eq 0 ]; then
    printf '▶ %-24s PASS (%ss)\n' "$name" "$secs"
    record "$name" PASS "$rc" "$secs" "$(basename "$log")"
  else
    printf '▶ %-24s FAIL (%ss) → %s\n' "$name" "$secs" "$log"
    record "$name" FAIL "$rc" "$secs" "$(basename "$log")"
  fi
}

# ``critical=1`` 的步骤在 --full 下被跳过 → 直接计 FAIL，退出码非 0。
skip_step() { # name reason [critical]
  local critical="${3:-0}"
  if [ "$critical" = "1" ] && [ "$MODE" = "full" ]; then
    printf '▶ %-24s FAIL (关键步骤未执行：%s)\n' "$1" "$2"
    record "$1" FAIL "-" "0" "$2"
    return 0
  fi
  printf '▶ %-24s SKIP (%s)\n' "$1" "$2"
  record "$1" SKIP "-" "0" "$2"
}

need_live() { # name
  if [ "$LIVE" -eq 1 ]; then return 0; fi
  skip_step "$1" "后端未启动（$BASE）" 1
  return 1
}

# pytest 把**整组用例** skip 掉时仍 exit 0（如缺 LLM 密钥），会被记成 PASS。
# 那正是"全绿"里最容易被高估的一格，所以单独识别成 SKIP 并写明原因。
run_step_or_skip() { # name  cmd...
  local name="$1"; shift
  local log="$OUT/$name.log"
  local t0="$SECONDS"
  "$@" >"$log" 2>&1
  local rc=$?
  local secs=$((SECONDS - t0))
  if [ $rc -eq 0 ] && grep -qE '[0-9]+ skipped' "$log" && ! grep -qE '[0-9]+ passed' "$log"; then
    printf '▶ %-24s SKIP (%ss，pytest 全部 skip)\n' "$name" "$secs"
    record "$name" SKIP "-" "$secs" "pytest 全部 skip（多为未配置 LLM 密钥）"
    return 0
  fi
  if [ $rc -eq 0 ]; then
    printf '▶ %-24s PASS (%ss)\n' "$name" "$secs"
    record "$name" PASS "$rc" "$secs" "$(basename "$log")"
  else
    printf '▶ %-24s FAIL (%ss) → %s\n' "$name" "$secs" "$log"
    record "$name" FAIL "$rc" "$secs" "$(basename "$log")"
  fi
}

echo "=== 回归测试 $(date '+%F %T')  mode=$MODE  base=$BASE"
echo "    python=$PY"
echo "    node=${NODE:-<缺失>}"

# ============ 第一段：离线（不需要活体服务） ============
if [ "$LIVE" -eq 1 ]; then
  # 8012 已有本服务在跑：复用，不要报“将尝试启动新实例”的 WARN
  run_step preflight      "$PY" tools/preflight.py --json "$OUT/preflight.json" --allow-running
else
  run_step preflight      "$PY" tools/preflight.py --json "$OUT/preflight.json"
fi
run_step openapi_assert   "$PY" tools/openapi_assert.py --json "$OUT/openapi_assert.json"
run_step pytest_unit      "$PY" -m pytest -m "not slow and not llm and not e2e" -p no:cacheprovider
run_step contract_check   "$PY" tools/contract_check.py --base "$BASE"

if [ "$MODE" = "quick" ]; then
  echo
  echo "=== quick 模式完成（活体冒烟 / e2e / 慢用例未跑，用 --full 跑全套）"
else
  # ============ 第二段：活体接口 ============
  if need_live smoke_api; then
    run_step smoke_api "$PY" tools/smoke_api.py --no-skip-legacy --json "$OUT/api_smoke.json"
  fi
  if need_live pytest_slow; then
    run_step pytest_slow "$PY" -m pytest -m slow -p no:cacheprovider
  fi

  # ============ 第三段：前端 E2E（自带 build，只打真实后端） ============
  # ``--strict``：PENDING（能力未交付导致的 501 类）也算失败。门禁用严格口径 ——
  # 否则"11 页 PASS + 13 页 PENDING"同样 exit 0，等于页面大半没验过还说通过。
  if [ "$USE_E2E" -eq 0 ]; then
    skip_step e2e_web "显式 --no-e2e"
  elif [ -z "$NODE" ]; then
    skip_step e2e_web "node 缺失（装 node，或用 --no-e2e 显式关闭）" 1
  elif [ "$LIVE" -eq 1 ]; then
    run_step e2e_web "$NODE" tools/e2e_web.mjs --strict
  else
    skip_step e2e_web "后端未启动（页面靠 $BASE 渲染）" 1
  fi

  # pytest 侧只剩两条前置断言（脚本存在 + Chromium 可解析）。它们**此前从未被执行**：
  # pytest_unit 用 `-m "not … and not e2e"` 排除，--full 又只跑 node 脚本，
  # 于是"浏览器探测"这条断言长期躺在仓库里当装饰 —— 装机换环境时它本该报错。
  # 页面级断言不在此重复跑（e2e_web --strict 已覆盖；重复跑等于把 40s 变成 80s），
  # 用 `-k "not test_e2e_pages"` 显式排除，而不是让它悄悄跑两遍。
  if [ -n "$NODE" ]; then
    run_step pytest_e2e "$PY" -m pytest -m e2e -k "not test_e2e_pages" -p no:cacheprovider
  fi

  # ============ 第四段：真实大模型（默认关，限 3 次调用） ============
  if [ "$USE_LLM" -eq 0 ]; then
    skip_step pytest_llm "显式 --no-llm"
  elif [ "$LIVE" -ne 1 ]; then
    skip_step pytest_llm "后端未启动" 1
  else
    run_step_or_skip pytest_llm "$PY" -m pytest -m llm -p no:cacheprovider
  fi
fi

# ============ 报告 ============
if [ -f tools/report_regression.py ]; then
  "$PY" tools/report_regression.py >"$OUT/report_gen.log" 2>&1
  rg=$?
  if [ $rg -ne 0 ]; then
    echo "[WARN] 报告生成失败（exit=$rg），见 $OUT/report_gen.log" >&2
  fi
fi

echo
echo "=== 步骤汇总"
printf '%s\n' "${SUMMARY[@]}"
echo
if [ "$FAILS" -eq 0 ]; then
  echo "[RESULT] 无 FAIL（PENDING/BLOCKED 按方案不计失败；SKIP=$SKIPS）"
  exit 0
fi
echo "[RESULT] $FAILS 个步骤 FAIL，见上表与对应 log"
for w in ${WHY_FAILED[@]+"${WHY_FAILED[@]}"}; do echo "  - $w"; done
exit 1
