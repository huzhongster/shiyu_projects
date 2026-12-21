#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 30 · 部署后冒烟验证
#
# 在目标机部署目录内执行：
#   ./30_verify.sh
#   APP_PORT=5176 HOST_IP=10.120.35.50 ./30_verify.sh
#
# 覆盖六层：
#   1. 容器状态与内置 HEALTHCHECK
#   2. 轻量 /health（进程内，<5ms）
#   3. 深度 /health?deep=1（真实 ping GaussDB / TDengine / Neo4j）
#   4. /api/v1/ping 路由树自检
#   5. 前端首页与静态资源（经 nginx）
#   6. 启动日志关键行（agent 是否就绪、库初始化结果）
# ─────────────────────────────────────────────────────────────
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

APP_PORT="${APP_PORT:-}"
if [ -z "$APP_PORT" ] && [ -f .env.prod ]; then
    APP_PORT="$(sed -n 's/^[[:space:]]*APP_PORT[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 \
                | tr -d '"'"'"' \r')"
fi
APP_PORT="${APP_PORT:-5176}"
BASE="http://127.0.0.1:${APP_PORT}"

FAILED=0
pass() { printf '\033[1;32m[ PASS ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[ WARN ]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[ FAIL ]\033[0m %s\n' "$*"; FAILED=$((FAILED + 1)); }
title() { printf '\n\033[1m── %s ──\033[0m\n' "$*"; }

# 从 JSON 里取一个值（优先 python3，退化到 grep —— 麒麟最小安装可能没有 jq）
jget() {
    local path="$1"
    if command -v python3 >/dev/null 2>&1; then
        python3 -c "
import json,sys
try:
    d=json.load(sys.stdin)
    for k in sys.argv[1].split('.'):
        d=d[k] if isinstance(d,dict) else None
    print('' if d is None else d)
except Exception:
    print('')
" "$path"
    else
        grep -o "\"${path##*.}\"[[:space:]]*:[[:space:]]*[^,}]*" | head -1 | sed 's/.*:[[:space:]]*//' | tr -d '"'
    fi
}

printf '江淮涂装平台 · 部署冒烟验证\n目标: %s\n' "$BASE"

# ── 1. 容器 ──
title "容器状态"
if ! docker compose ps --status running --quiet 2>/dev/null | grep -q .; then
    fail "容器未运行（docker compose ps / docker compose logs --tail 80）"
else
    pass "容器运行中"
    state="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' jac-paint 2>/dev/null || echo none)"
    case "$state" in
        healthy) pass "内置 HEALTHCHECK = healthy" ;;
        starting) warn "HEALTHCHECK = starting（启动预热中，稍后再看）" ;;
        none) warn "无 HEALTHCHECK 状态" ;;
        *) fail "HEALTHCHECK = ${state}（docker inspect --format '{{json .State.Health}}' jac-paint）" ;;
    esac
fi

# ── 2. 轻量健康检查 ──
title "轻量 /health"
body="$(curl -fsS --max-time 5 "${BASE}/health" 2>/dev/null || true)"
if [ -z "$body" ]; then
    fail "GET /health 无响应或非 2xx"
else
    pass "GET /health 200"
    printf '        %s\n' "$(printf '%s' "$body" | head -c 400)"
    st="$(printf '%s' "$body" | jget status)"
    [ "$st" = "ok" ] && pass "status=ok" || fail "status=${st:-<空>}"
    agent="$(printf '%s' "$body" | jget agent_ready)"
    if [ "$agent" = "True" ] || [ "$agent" = "true" ]; then
        pass "agent_ready=true（对话/分析可用）"
    else
        warn "agent_ready=false：对话接口会 503，其余接口正常（多半是 LLM_API_KEY 未配）"
    fi
    envn="$(printf '%s' "$body" | jget env)"
    [ "$envn" = "prod" ] && pass "运行环境 prod" || warn "运行环境 ${envn:-?}（生产应为 prod）"

    # 构建指纹：防止“新镜像里跑旧 skills/prompts”。与 MANIFEST.txt 对比。
    build_sk="$(printf '%s' "$body" | jget build.skills_sha256)"
    build_pr="$(printf '%s' "$body" | jget build.prompts_sha256)"
    build_pv="$(printf '%s' "$body" | jget build.prompt_version)"
    if [ -n "$build_sk" ]; then
        pass "构建指纹 prompt=${build_pv:-?} skills=${build_sk:0:16}…"
        exp_sk="$(sed -n 's/^skills 指纹[[:space:]]*:[[:space:]]*//p' MANIFEST.txt 2>/dev/null | head -1)"
        exp_pr="$(sed -n 's/^prompts 指纹[[:space:]]*:[[:space:]]*//p' MANIFEST.txt 2>/dev/null | head -1)"
        # 构建机没有 python3 时 MANIFEST 会写“未计算”，不能当成真实指纹去比对
        [ "$exp_sk" = "未计算" ] && exp_sk=""
        [ "$exp_pr" = "未计算" ] && exp_pr=""
        if [ -n "$exp_sk" ] && [ "$exp_sk" != "$build_sk" ]; then
            fail "skills 指纹不一致：包=${exp_sk:0:16}… 运行中=${build_sk:0:16}…（镜像里是旧技能）"
        elif [ -n "$exp_sk" ]; then
            pass "skills 指纹与 MANIFEST 一致"
        fi
        if [ -n "$exp_pr" ] && [ "$exp_pr" != "$build_pr" ]; then
            fail "prompts 指纹不一致：包=${exp_pr:0:16}… 运行中=${build_pr:0:16}…"
        elif [ -n "$exp_pr" ]; then
            pass "prompts 指纹与 MANIFEST 一致"
        fi
    else
        warn "响应没有 build 指纹（旧镜像）；无法确认 skills/prompts 版本"
    fi
fi

# ── 3. 深度健康检查 ──
title "深度 /health?deep=1（真实连三个数据源）"
deep="$(curl -fsS --max-time 30 "${BASE}/health?deep=1" 2>/dev/null || true)"
if [ -z "$deep" ]; then
    fail "GET /health?deep=1 无响应（可能超过 30s，检查网络策略）"
else
    # 用容器内的 python 解析（宿主麒麟最小安装不一定有 python3，
    # 而镜像内一定有）—— 四个数据源：mysql / archive_mysql / tdengine / neo4j
    stores="$(printf '%s' "$deep" | docker compose exec -T app python -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception as exc:
    print("PARSE_FAIL", exc); raise SystemExit(0)
stores = d.get("stores") or {}
if not stores:
    print("NO_STORES")
for name, info in stores.items():
    if not isinstance(info, dict):
        print("FAIL", name, "非法结构"); continue
    print("OK" if info.get("ok") else "FAIL", name,
          info.get("dsn") or info.get("error") or "")
' 2>/dev/null || true)"

    if [ -z "$stores" ]; then
        fail "无法解析深度检查结果（docker compose exec 失败？）"
        printf '%s\n' "$deep" | head -c 1500
    elif printf '%s' "$stores" | grep -q 'NO_STORES'; then
        fail "响应里没有 stores 段：后端未执行 ping_all（检查 JAC_ENV 与 /health 实现）"
    else
        while read -r verdict name detail; do
            [ -z "${verdict:-}" ] && continue
            case "$verdict" in
                OK)   pass "${name} 连通 ${detail}" ;;
                FAIL) fail "${name} 不通 ${detail}" ;;
                *)    warn "${name}: ${verdict} ${detail}" ;;
            esac
        done <<< "$stores"
    fi
    printf '\n原始响应（截断 1200 字节）：\n%s\n' "$(printf '%s' "$deep" | head -c 1200)"
fi

# ── 4. v1 路由树自检 ──
title "路由树 /api/v1/ping"
ping_body="$(curl -fsS --max-time 10 "${BASE}/api/v1/ping" 2>/dev/null || true)"
if [ -z "$ping_body" ]; then
    fail "GET /api/v1/ping 失败（说明 nginx → 后端 /api 反代不通）"
else
    pass "GET /api/v1/ping 200"
    printf '        %s\n' "$(printf '%s' "$ping_body" | head -c 300)"
fi

# ── 5. 前端静态页 ──
title "前端（经 nginx）"
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${BASE}/" 2>/dev/null)"
[ "$code" = "200" ] && pass "GET / → 200" || fail "GET / → ${code}"
ctype="$(curl -sI --max-time 10 "${BASE}/" 2>/dev/null | tr -d '\r' | awk -F': ' 'tolower($1)=="content-type"{print $2}')"
case "$ctype" in
    text/html*) pass "Content-Type ${ctype}" ;;
    *) fail "Content-Type ${ctype:-<空>}（应为 text/html）" ;;
esac
if curl -fsS --max-time 10 "${BASE}/" 2>/dev/null | grep -q 'id="app"'; then
    pass "首页含挂载点 <div id=\"app\">"
else
    fail "首页不含挂载点，可能 nginx 根目录指错（应为 /usr/share/nginx/html）"
fi
asset="$(curl -fsS --max-time 10 "${BASE}/" 2>/dev/null | grep -o 'assets/[^"]*\.js' | head -1)"
if [ -n "$asset" ]; then
    acode="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${BASE}/${asset}")"
    [ "$acode" = "200" ] && pass "静态资源 ${asset} → 200" || fail "静态资源 ${asset} → ${acode}"
else
    warn "首页未引用 assets/*.js（构建产物异常？）"
fi
hcode="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${BASE}/nginx-health")"
[ "$hcode" = "200" ] && pass "nginx 自身存活" || fail "nginx /nginx-health → ${hcode}"

# ── 6. 启动日志关键行 ──
title "启动日志"
logs="$(docker compose logs --tail 400 2>&1 || true)"
check_log() {
    if printf '%s' "$logs" | grep -q "$1"; then pass "$2"; else warn "$2（未在日志中找到 ${1}）"; fi
}
# server.py 启动期实际打印的是「[startup] 配置校验通过 | env=prod …」
check_log "配置校验通过" "生产配置校验通过（无 PROD_CHANGE_ME / 空口令）"
check_log "应用装配完成" "FastAPI 应用装配完成"
check_log "Deep Agent 创建成功" "Deep Agent 装配成功"
if printf '%s' "$logs" | grep -q "Deep Agent 创建失败"; then
    warn "Deep Agent 创建失败（对话接口 503，其余接口不受影响）"
fi
if printf '%s' "$logs" | grep -q "端点数与契约基线不一致"; then
    warn "路由端点数与基线 153 不一致（可能是本版本预期的变更）"
fi

# ── 汇总 ──
printf '\n'
if [ "$FAILED" -eq 0 ]; then
    printf '\033[1;32m冒烟验证通过\033[0m —— 浏览器访问 http://<本机IP>:%s/\n' "$APP_PORT"
    exit 0
fi
printf '\033[1;31m冒烟验证发现 %d 项 FAIL\033[0m\n' "$FAILED"
printf '排障顺序：docker compose logs --tail 100 → 检查 .env.prod 连接信息 → curl -v %s/health?deep=1\n' "$BASE"
exit 1
