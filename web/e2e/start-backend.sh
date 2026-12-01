#!/usr/bin/env bash
# Playwright E2E 专用后端启动器。
#
# 三件事必须做对，否则用例会互相污染或跑不起来：
#   1. 用**独立的临时库**（默认 /tmp/blacklake-e2e.db），绝不碰 dev.db；
#   2. 每次启动前 `reset --yes` 重建并写演示数据，保证「产品/员工/账号」这些
#      用例依赖的种子数据是确定的，上一次跑崩留下的垃圾数据也不会累积；
#   3. 关掉登录限流与账单定时器——前者会让连续登录的用例 429，后者会在
#      用例跑到一半时发通知，扰乱断言。
#
# 另外把 `debug` 关掉：默认 DEBUG 会把每条 SQL 都打进 Playwright 的
# `[WebServer]` 输出，几万行日志足矣把真正的失败原因挤出屏幕。
#
# 代价：`APP_DEBUG=false` 只关 SQL，不动 ``app.access``（每个请求一行 info），
# 所以还要把 stdout/stderr 重定向到日志文件。Playwright 按 **端口** 探测就绪，
# 不读 stdout；真要查后端起不来的原因就去 ``/tmp/blacklake-e2e-api.log``。
#
# 端口与库路径可用环境变量覆盖（与 playwright.config.ts 里的 webServer.env 对应）。
set -euo pipefail

cd "$(dirname "$0")/../../backend"

PORT="${E2E_API_PORT:-8031}"
DB_PATH="${E2E_DB_PATH:-/tmp/blacklake-e2e.db}"
LOG_PATH="${E2E_API_LOG:-/tmp/blacklake-e2e-api.log}"
HOST="${E2E_API_HOST:-127.0.0.1}"

# `sqlite+aiosqlite:///` + 绝对路径 = 四个斜杠（SQLAlchemy 的绝对路径写法）
export APP_DATABASE_URL="sqlite+aiosqlite:///${DB_PATH}"
export APP_RATE_LIMIT_LOGIN=0
export APP_BILLING_SCHEDULER_ENABLED=false
export APP_DEBUG=false

rm -f "$DB_PATH"
python -m app.cli reset --yes

echo "[e2e] backend: http://${HOST}:${PORT}  db=${DB_PATH}  log=${LOG_PATH}"
exec python -m uvicorn app.main:app --host "$HOST" --port "$PORT" --log-level warning \
    >> "$LOG_PATH" 2>&1
