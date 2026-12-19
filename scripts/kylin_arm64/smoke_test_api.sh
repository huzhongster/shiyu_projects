#!/usr/bin/env bash
# =============================================================================
# DeepAgent PLC —— 接口冒烟测试（只读，可反复执行，不修改任何服务/数据）
# -----------------------------------------------------------------------------
# 用法:
#   ./smoke_test_api.sh [BASE_URL] [选项]
#
# 选项:
#   --base-url URL      被测后端地址，默认 http://127.0.0.1:8000
#   --container NAME    附加容器层检查（运行状态 / 镜像架构 / 日志异常扫描）
#   --user USER         提供后做一次「真实登录成功」验证
#   --password PASS     --user 的密码
#   --stack             附加依赖服务检查（MySQL / InfluxDB / TDengine / nginx:8001）
#   --expect-db         声明本环境数据库应当可用：数据库相关项不通过即判 FAIL
#   --timeout SEC       单请求超时，默认 10
#   -h | --help         显示帮助
#
# 结果分级:
#   PASS  符合预期
#   FAIL  不符合预期（退出码 1）
#   WARN  不符合预期但属已知可接受情形（如单镜像试跑时数据库未启动）
#   SKIP  前置条件缺失，未执行
#
# 退出码: 0=无 FAIL  1=存在 FAIL  2=用法或环境错误
# =============================================================================

set -uo pipefail

BASE_URL="http://127.0.0.1:8000"
CONTAINER=""
LOGIN_USER=""
LOGIN_PASS=""
WITH_STACK=0
EXPECT_DB=0
TIMEOUT=10

MYSQL_CONTAINER="${MYSQL_CONTAINER:-deepagent-plc-mysql}"
INFLUX_CONTAINER="${INFLUX_CONTAINER:-deepagent-plc-influxdb}"
TD_URL="${TD_URL:-http://127.0.0.1:6041}"
FRONT_URL="${FRONT_URL:-http://127.0.0.1:8001}"
OPENAPI_MIN_PATHS="${OPENAPI_MIN_PATHS:-80}"

RESULT_LINES=()
PASS_N=0; FAIL_N=0; WARN_N=0; SKIP_N=0

# ── 输出 ─────────────────────────────────────────────────────────────────────
c_red()   { printf '\033[31m%s\033[0m' "$*"; }
c_green() { printf '\033[32m%s\033[0m' "$*"; }
c_yellow(){ printf '\033[33m%s\033[0m' "$*"; }
c_gray()  { printf '\033[90m%s\033[0m' "$*"; }

record() {  # record <PASS|FAIL|WARN|SKIP> <编号+名称> <详情>
    local st="$1" name="$2" detail="${3:-}"
    case "$st" in
        PASS) PASS_N=$((PASS_N + 1)); printf '[%s] %s%s\n' "$(c_green PASS)" "$name" "$([ -n "$detail" ] && printf '  → %s' "$detail")" ;;
        FAIL) FAIL_N=$((FAIL_N + 1)); printf '[%s] %s%s\n' "$(c_red FAIL)" "$name" "$([ -n "$detail" ] && printf '  → %s' "$detail")" ;;
        WARN) WARN_N=$((WARN_N + 1)); printf '[%s] %s%s\n' "$(c_yellow WARN)" "$name" "$([ -n "$detail" ] && printf '  → %s' "$detail")" ;;
        SKIP) SKIP_N=$((SKIP_N + 1)); printf '[%s] %s%s\n' "$(c_gray SKIP)" "$name" "$([ -n "$detail" ] && printf '  → %s' "$detail")" ;;
    esac
    RESULT_LINES+=("$st|$name|$detail")
}

say() { printf '%s\n' "$*"; }
hr()  { printf '%s\n' "------------------------------------------------------------------------"; }

die() { printf '[ERROR] %s\n' "$*" >&2; exit 2; }

usage() { sed -n '4,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0; }

# ── 参数解析 ─────────────────────────────────────────────────────────────────
while [ $# -gt 0 ]; do
    case "$1" in
        --base-url)  BASE_URL="${2:?--base-url 需要参数}"; shift 2 ;;
        --container) CONTAINER="${2:?--container 需要参数}"; shift 2 ;;
        --user)      LOGIN_USER="${2:?--user 需要参数}"; shift 2 ;;
        --password)  LOGIN_PASS="${2:?--password 需要参数}"; shift 2 ;;
        --stack)     WITH_STACK=1; shift ;;
        --expect-db) EXPECT_DB=1; shift ;;
        --timeout)   TIMEOUT="${2:?--timeout 需要参数}"; shift 2 ;;
        -h|--help)   usage ;;
        http://*|https://*) BASE_URL="$1"; shift ;;
        *) die "未知参数: $1（-h 查看用法）" ;;
    esac
done
BASE_URL="${BASE_URL%/}"

# ── HTTP 客户端选择 ──────────────────────────────────────────────────────────
HTTP_CLIENT=""
if command -v curl >/dev/null 2>&1; then
    HTTP_CLIENT="curl"
elif command -v python3 >/dev/null 2>&1; then
    HTTP_CLIENT="python3"
else
    die "需要 curl 或 python3 之一来发 HTTP 请求"
fi

BODY_FILE="$(mktemp /tmp/dplc_smoke_body.XXXXXX)"
HDR_FILE="$(mktemp /tmp/dplc_smoke_hdr.XXXXXX)"
cleanup() { rm -f "$BODY_FILE" "$HDR_FILE"; }
trap cleanup EXIT

# http_request <METHOD> <URL> [JSON_DATA] [EXTRA_HEADER]
# 响应体写入 $BODY_FILE，返回 HTTP 状态码（连接失败返回 000）
http_request() {
    local method="$1" url="$2" data="${3:-}" extra_hdr="${4:-}" code=""
    : > "$BODY_FILE"
    if [ "$HTTP_CLIENT" = "curl" ]; then
        local args=(-sS -m "$TIMEOUT" -o "$BODY_FILE" -w '%{http_code}' -X "$method")
        [ -n "$extra_hdr" ] && args+=(-H "$extra_hdr")
        if [ -n "$data" ]; then
            code=$(curl "${args[@]}" -H 'Content-Type: application/json' -d "$data" "$url" 2>/dev/null) || code="000"
        else
            code=$(curl "${args[@]}" "$url" 2>/dev/null) || code="000"
        fi
    else
        code=$(python3 - "$method" "$url" "$data" "$extra_hdr" "$BODY_FILE" "$TIMEOUT" <<'PY' 2>/dev/null
import sys, urllib.request, urllib.error
method, url, data, extra_hdr, out, timeout = sys.argv[1:7]
hdr = {}
if data:
    hdr["Content-Type"] = "application/json"
if extra_hdr and ":" in extra_hdr:
    k, v = extra_hdr.split(":", 1)
    hdr[k.strip()] = v.strip()
req = urllib.request.Request(url, method=method,
                             data=data.encode() if data else None, headers=hdr)
try:
    with urllib.request.urlopen(req, timeout=float(timeout)) as r:
        open(out, "wb").write(r.read()); print(r.status)
except urllib.error.HTTPError as e:
    open(out, "wb").write(e.read()); print(e.code)
except Exception:
    print("000")
PY
        )
        [ -z "$code" ] && code="000"
    fi
    [ -z "$code" ] && code="000"
    printf '%s' "$code"
}

# body 摘要（截断，压成单行，便于打印）
body_brief() {
    local n="${1:-160}"
    tr -d '\r\n' < "$BODY_FILE" | cut -c1-"$n"
}

# json_get <key>  —— 从 $BODY_FILE 取顶层字段（字符串/数字），取不到输出空
json_get() {
    local key="$1"
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$BODY_FILE" "$key" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print(""); sys.exit(0)
v = d
for p in sys.argv[2].split("."):
    if isinstance(v, dict) and p in v:
        v = v[p]
    else:
        print(""); sys.exit(0)
print("" if v is None else (v if isinstance(v, (str, int, float)) else json.dumps(v, ensure_ascii=False)))
PY
    else
        sed -n 's/.*"'"$key"'"\:[[:space:]]*"\{0,1\}\([^",}]*\)"\{0,1\}.*/\1/p' "$BODY_FILE" | head -1
    fi
}

# =============================================================================
say ""
say "DeepAgent PLC 接口冒烟测试"
say "被测地址: $BASE_URL     HTTP 客户端: $HTTP_CLIENT     超时: ${TIMEOUT}s"
hr

# ── 0. 端口/连通性 ───────────────────────────────────────────────────────────
code=$(http_request GET "$BASE_URL/health")
if [ "$code" = "000" ]; then
    record FAIL "0.1 服务可达性 (GET /health)" "连接失败：$BASE_URL 无响应（容器是否已启动？端口是否映射？）"
    say ""
    hr
    say "结论: $(c_red 不通过) —— 服务不可达，后续检查全部跳过"
    exit 1
fi
record PASS "0.1 服务可达性 (GET /health)" "HTTP $code"

# =============================================================================
say ""
say "── 1. 基础存活与元信息（不依赖任何数据库）──"

code=$(http_request GET "$BASE_URL/health")
status_val=$(json_get status)
service_val=$(json_get service)
model_val=$(json_get model)
if [ "$code" = "200" ] && [ "$status_val" = "ok" ]; then
    record PASS "1.1 GET /health 返回 200 且 status=ok" "service=${service_val:-?} model=${model_val:-空}"
else
    record FAIL "1.1 GET /health 返回 200 且 status=ok" "HTTP $code status=${status_val:-无} body=$(body_brief 120)"
fi

if [ -n "$service_val" ]; then
    record PASS "1.2 /health 返回服务标识" "service=$service_val"
else
    record WARN "1.2 /health 返回服务标识" "未取到 service 字段"
fi

code=$(http_request GET "$BASE_URL/docs")
[ "$code" = "200" ] && record PASS "1.3 GET /docs（Swagger UI）" "HTTP 200" \
                    || record FAIL "1.3 GET /docs（Swagger UI）" "HTTP $code"

code=$(http_request GET "$BASE_URL/openapi.json")
if [ "$code" = "200" ]; then
    paths_n=""
    if command -v python3 >/dev/null 2>&1; then
        paths_n=$(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1],encoding="utf-8")).get("paths",{})))' "$BODY_FILE" 2>/dev/null)
    fi
    [ -z "$paths_n" ] && paths_n=$(grep -o '"operationId"' "$BODY_FILE" | wc -l | tr -d ' ')
    if [ -n "$paths_n" ] && [ "$paths_n" -ge "$OPENAPI_MIN_PATHS" ] 2>/dev/null; then
        record PASS "1.4 GET /openapi.json 路由表完整" "paths=$paths_n（阈值 ≥$OPENAPI_MIN_PATHS）"
    else
        record FAIL "1.4 GET /openapi.json 路由表完整" "paths=${paths_n:-0} 少于阈值 $OPENAPI_MIN_PATHS，路由注册可能不完整"
    fi
else
    record FAIL "1.4 GET /openapi.json 路由表完整" "HTTP $code"
fi

code=$(http_request GET "$BASE_URL/__definitely_not_exist__")
[ "$code" = "404" ] && record PASS "1.5 未知路径返回 404（路由兜底正常）" "HTTP 404" \
                    || record WARN "1.5 未知路径返回 404（路由兜底正常）" "HTTP $code"

# =============================================================================
say ""
say "── 2. 鉴权链路（不查库也能验证）──"

code=$(http_request GET "$BASE_URL/api/portal/status")
if [ "$code" = "401" ]; then
    record PASS "2.1 GET /api/portal/status 未带 token 应 401" "HTTP 401（鉴权生效）"
elif [ "$code" = "403" ]; then
    record WARN "2.1 GET /api/portal/status 未带 token 应 401" "HTTP 403（拦截生效，但预期 401）"
elif [ "$code" = "200" ]; then
    record FAIL "2.1 GET /api/portal/status 未带 token 应 401" "HTTP 200 —— 鉴权未生效，任何人不带 token 即可读取"
elif [ "$code" = "500" ]; then
    record FAIL "2.1 GET /api/portal/status 未带 token 应 401" "HTTP 500 —— 鉴权依赖的数据库/缓存可能不可用"
else
    record FAIL "2.1 GET /api/portal/status 未带 token 应 401" "HTTP $code"
fi

# =============================================================================
say ""
say "── 3. 数据库可用性探针（用登录接口反查）──"
say "   说明: 401=账号不存在/密码错但库可查 → 库通; 500=库连不上; 200=登录成功"

LOGIN_BODY_OK=0
if [ -n "$LOGIN_USER" ]; then
    code=$(http_request POST "$BASE_URL/auth/login/password" "{\"username\":\"$LOGIN_USER\",\"password\":\"$LOGIN_PASS\"}")
    token=$(json_get access_token)
    if [ "$code" = "200" ] && [ -n "$token" ]; then
        LOGIN_BODY_OK=1
        record PASS "3.1 真实账号登录 (POST /auth/login/password)" "HTTP 200，已取得 access_token（长度 ${#token}）"
        code2=$(http_request GET "$BASE_URL/api/portal/status" "" "Authorization: Bearer $token")
        st2=$(json_get status)
        if [ "$code2" = "200" ] && [ "$st2" = "ok" ]; then
            record PASS "3.2 带 token 访问 /api/portal/status" "HTTP 200 status=ok model=$(json_get model) skills=$(json_get skills_count)"
        else
            record FAIL "3.2 带 token 访问 /api/portal/status" "HTTP $code2 body=$(body_brief 160)"
        fi
    elif [ "$code" = "401" ]; then
        record FAIL "3.1 真实账号登录 (POST /auth/login/password)" "HTTP 401 —— 账号/口令错误，或 user_roles 未初始化（见手册 §10.5）"
    elif [ "$code" = "500" ]; then
        record FAIL "3.1 真实账号登录 (POST /auth/login/password)" "HTTP 500 —— 数据库不可用或无表：$(body_brief 120)"
    else
        record FAIL "3.1 真实账号登录 (POST /auth/login/password)" "HTTP $code body=$(body_brief 120)"
    fi
else
    code=$(http_request POST "$BASE_URL/auth/login/password" '{"username":"__smoke_probe__","password":"__wrong__"}')
    case "$code" in
        401|400)
            record PASS "3.1 数据库可查（探测登录返回 $code）" "库连接与 users 表正常；如需真实登录验证请加 --user/--password" ;;
        500)
            if [ "$EXPECT_DB" -eq 1 ]; then
                record FAIL "3.1 数据库可查（探测登录）" "HTTP 500 —— 数据库不可用：$(body_brief 120)"
            else
                record WARN "3.1 数据库可查（探测登录）" "HTTP 500 —— 数据库未就绪（单镜像试跑属正常；全栈部署应加 --expect-db 复测）"
            fi ;;
        000) record FAIL "3.1 数据库可查（探测登录）" "请求失败/超时" ;;
        *)   record WARN "3.1 数据库可查（探测登录）" "HTTP $code body=$(body_brief 120)" ;;
    esac
fi

# =============================================================================
say ""
say "── 4. 容器层检查 ──"
if [ -z "$CONTAINER" ]; then
    record SKIP "4.x 容器状态 / 镜像架构 / 日志扫描" "未指定 --container"
elif ! command -v docker >/dev/null 2>&1; then
    record SKIP "4.x 容器状态 / 镜像架构 / 日志扫描" "本机无 docker 命令"
else
    if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
        c_state=$(docker container inspect --format '{{.State.Status}}' "$CONTAINER")
        c_health=$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}无健康检查{{end}}' "$CONTAINER")
        c_img=$(docker container inspect --format '{{.Config.Image}}' "$CONTAINER")
        if [ "$c_state" = "running" ]; then
            record PASS "4.1 容器运行状态" "state=$c_state health=$c_health"
        else
            record FAIL "4.1 容器运行状态" "state=$c_state health=$c_health"
        fi
        c_arch=$(docker image inspect --format '{{.Architecture}}/{{.Os}}' "$c_img" 2>/dev/null)
        if [ "$c_arch" = "arm64/linux" ]; then
            record PASS "4.2 镜像架构" "$c_img → $c_arch"
        else
            record FAIL "4.2 镜像架构" "$c_img → ${c_arch:-未知}（应为 arm64/linux）"
        fi
        c_restarts=$(docker container inspect --format '{{.RestartCount}}' "$CONTAINER")
        if [ "${c_restarts:-0}" -le 2 ] 2>/dev/null; then
            record PASS "4.3 重启次数" "RestartCount=$c_restarts"
        else
            record WARN "4.3 重启次数" "RestartCount=$c_restarts —— 反复重启，请查 docker logs"
        fi
        tb=$(docker logs --tail 500 "$CONTAINER" 2>&1 | grep -c -Ei 'traceback \(most recent call last\)' || true)
        errs=$(docker logs --tail 500 "$CONTAINER" 2>&1 | grep -c -E '\b(ERROR|CRITICAL)\b' || true)
        if [ "${tb:-0}" -eq 0 ]; then
            record PASS "4.4 容器日志无 Python 堆栈" "Traceback=0，ERROR 行=$errs"
        else
            record WARN "4.4 容器日志无 Python 堆栈" "Traceback=$tb 处，ERROR 行=$errs（首次启动的建表告警可能属正常，请人工确认）"
        fi
    else
        record FAIL "4.1 容器运行状态" "容器 $CONTAINER 不存在"
    fi
fi

# =============================================================================
say ""
say "── 5. 依赖服务与前端入口 ──"
if [ "$WITH_STACK" -eq 0 ]; then
    record SKIP "5.x MySQL / InfluxDB / TDengine / nginx" "未指定 --stack（单镜像试跑时不检查）"
else
    # 优先用容器自带健康检查（与 compose healthcheck 一致，最权威）；
    # 没有 healthcheck 时再退化为容器内探活命令
    container_healthy() {  # <容器名>，返回 0=健康 1=不健康 3=容器不存在
        local c="$1" hs
        docker container inspect "$c" >/dev/null 2>&1 || return 3
        hs=$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{end}}' "$c" 2>/dev/null)
        [ "$hs" = "healthy" ] && return 0
        [ -n "$hs" ] && return 1
        return 2   # 无 healthcheck
    }

    mysql_state=3
    container_healthy "$MYSQL_CONTAINER"; mysql_state=$?
    if [ "$mysql_state" -eq 0 ]; then
        record PASS "5.1 MySQL 健康状态" "$MYSQL_CONTAINER → healthy"
    elif [ "$mysql_state" -eq 2 ] || [ "$mysql_state" -eq 1 ]; then
        if docker exec "$MYSQL_CONTAINER" mysqladmin ping -h127.0.0.1 -uroot \
                -p"${MYSQL_ROOT_PASSWORD:-123456}" --silent >/dev/null 2>&1; then
            record PASS "5.1 MySQL ping" "$MYSQL_CONTAINER → 可连接"
        else
            [ "$EXPECT_DB" -eq 1 ] && record FAIL "5.1 MySQL ping" "$MYSQL_CONTAINER 无响应" \
                                   || record WARN "5.1 MySQL ping" "$MYSQL_CONTAINER 无响应"
        fi
    else
        [ "$EXPECT_DB" -eq 1 ] && record FAIL "5.1 MySQL 健康状态" "容器 $MYSQL_CONTAINER 不存在" \
                               || record WARN "5.1 MySQL 健康状态" "容器 $MYSQL_CONTAINER 不存在"
    fi

    influx_state=3
    container_healthy "$INFLUX_CONTAINER"; influx_state=$?
    if [ "$influx_state" -eq 0 ]; then
        record PASS "5.2 InfluxDB 健康状态" "$INFLUX_CONTAINER → healthy"
    elif docker exec "$INFLUX_CONTAINER" influx ping >/dev/null 2>&1; then
        record PASS "5.2 InfluxDB ping" "$INFLUX_CONTAINER → 可连接"
    else
        record WARN "5.2 InfluxDB ping" "$INFLUX_CONTAINER 无响应或容器不存在"
    fi
    code=$(http_request GET "$TD_URL/-/ping")
    case "$code" in 200|204) record PASS "5.3 TDengine taosAdapter /-/ping" "HTTP $code" ;;
                    *) record WARN "5.3 TDengine taosAdapter /-/ping" "HTTP $code" ;; esac
    code=$(http_request GET "$FRONT_URL/")
    case "$code" in 200) record PASS "5.4 前端入口 $FRONT_URL/" "HTTP 200" ;;
                    *) record WARN "5.4 前端入口 $FRONT_URL/" "HTTP $code（nginx 未启动或端口未映射）" ;; esac
    code=$(http_request GET "$FRONT_URL/dev/health")
    case "$code" in 200) record PASS "5.5 nginx → 后端反代 /dev/health" "HTTP 200" ;;
                    *) record WARN "5.5 nginx → 后端反代 /dev/health" "HTTP $code" ;; esac
fi

# =============================================================================
hr
say ""
say "检查项统计:  $(c_green "PASS $PASS_N") / $(c_red "FAIL $FAIL_N") / $(c_yellow "WARN $WARN_N") / $(c_gray "SKIP $SKIP_N")"
say ""

if [ "$FAIL_N" -eq 0 ]; then
    if [ "$WARN_N" -eq 0 ] && [ "$SKIP_N" -le 1 ]; then
        say "结论: $(c_green "通过") —— 服务启动正常，核心接口全部符合预期。"
    else
        say "结论: $(c_green "基本通过") —— 无失败项，但有 $WARN_N 项告警 / $SKIP_N 项跳过，请逐条确认是否属预期。"
        say "      单镜像试跑（无 MySQL/InfluxDB/TDengine）时出现数据库相关 WARN 属正常；"
        say "      全栈部署请加 --stack --expect-db 复测，并要求 0 告警。"
    fi
    if [ "$LOGIN_BODY_OK" -eq 0 ] && [ -z "$LOGIN_USER" ]; then
        say "      提示: 加 --user admin --password <口令> 可进一步验证登录 + 菜单 + 模型配置。"
    fi
    exit 0
else
    say "结论: $(c_red "不通过") —— 存在 $FAIL_N 项失败，按下列顺序排查："
    say "      1) docker logs --tail 200 $([ -n "$CONTAINER" ] && echo "$CONTAINER" || echo deepagent-plc)"
    say "      2) 手册 §10.2（期望状态与等待时间）、§13（踩坑表）"
    say "      3) 若报 exec format error → 镜像架构错误，回手册 §8.3"
    exit 1
fi
