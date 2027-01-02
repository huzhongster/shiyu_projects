#!/usr/bin/env bash
# -*- coding: utf-8 -*-
# start.sh —— 统一启动入口（测试 / 生产环境一键切换）
#
# 环境决定四件事（全部集中在 skills/_shared/jac_paths.py 一处解析）：
#   1. 读哪个 dotenv      .env.{env} 覆盖 .env（shell 里已有的变量永远优先）
#   2. 读哪份配置         config/{name}.json 为底，config/env/{env}/{name}.json 覆盖
#   3. 怎么校验           prod 配置缺项/占位符/演示口令 → 直接拒绝启动（退出码 2）
#   4. 子进程继承         JAC_ENV 与 --env 一起向下传，技能脚本与工具脚本同环境
#
# 用法
# ----
#   ./start.sh                       # test 环境，后台守护启动 api(:8012) + web(:5174)
#   ./start.sh --env prod            # 生产环境，后台守护启动
#   ./start.sh --env prod restart    # 生产环境重启守护
#   ./start.sh --env test api        # 只前台跑后端（Ctrl-C 退出，便于看日志）
#   ./start.sh --env prod check      # 只做配置校验（0=通过，2=不通过）
#   ./start.sh status | stop
#
# 可选环境变量
#   JAC_PY        指定 python 解释器（默认取 PATH 里的 python）
#   JAC_HOST/PORT 后端监听地址与端口（默认 0.0.0.0:8012）
#
# 退出码
#   0 成功 / 2 环境或配置错误（含未知环境名）
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || exit 2

ENV_NAME="${JAC_ENV:-}"
PYTHON="${JAC_PY:-python}"
TARGET="all"
EXTRA=()

while [ $# -gt 0 ]; do
  case "$1" in
    --env) ENV_NAME="${2:-}"; shift 2 ;;
    --env=*) ENV_NAME="${1#--env=}"; shift ;;
    api|web|all|start|stop|restart|status|check|run) TARGET="$1"; shift ;;
    -h|--help) sed -n '1,32p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) EXTRA+=("$1"); shift ;;   # 其余参数原样透传给 server.py
  esac
done

# 归一环境名（别名 → test/prod）。拼错环境名绝不静默回退：连错库比起不来更糟。
if ! ENV_NAME="$("$PYTHON" - "$ENV_NAME" <<'PY'
import sys
sys.path.insert(0, "skills/_shared")
import jac_paths
try:
    print(jac_paths.resolve_env(sys.argv[1] or None))
except ValueError as exc:
    sys.stderr.write(f"[start.sh] {exc}\n")
    raise SystemExit(1)
PY
)"; then
  exit 2
fi
export JAC_ENV="$ENV_NAME"

echo "[start.sh] env=${ENV_NAME} target=${TARGET} python=${PYTHON}"
# 启动决策留痕（日志文件本身按日期命名；失败不影响启动）
_logs_dir="${JAC_LOG_DIR:-$ROOT/logs}"
mkdir -p "$_logs_dir" 2>/dev/null || true
printf '%s [start.sh] env=%s target=%s python=%s argv=%s\n' \
  "$(date '+%Y-%m-%d %H:%M:%S')" "$ENV_NAME" "$TARGET" "$PYTHON" "$*" \
  >>"$_logs_dir/start-$(date +%Y%m%d).log" 2>/dev/null || true

case "$TARGET" in
  check)
    exec "$PYTHON" server.py --env "$ENV_NAME" --check-config
    ;;
  api|run)
    exec "$PYTHON" server.py --env "$ENV_NAME" "${EXTRA[@]+"${EXTRA[@]}"}"
    ;;
  web)
    cd "$ROOT/fronted/jac_poc_web" || exit 2
    exec "${JAC_NODE:-node}" node_modules/vite/bin/vite.js --config vite.5174.config.mjs
    ;;
  *)
    # start / stop / restart / status / all 全部交给守护进程（它自己处理环境传递）
    exec "$PYTHON" tools/supervise_web.py --env "$ENV_NAME" "$TARGET" "${EXTRA[@]+"${EXTRA[@]}"}"
    ;;
esac
