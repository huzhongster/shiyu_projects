#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 01 · 在 x86 构建机上交叉构建 linux/arm64 镜像
#
# 原理（与 shiyu_project/deepagent_plc 的麒麟方案一致）：
#   tonistiigi/binfmt 把 QEMU user-mode 解释器注册进宿主内核的 binfmt_misc，
#   于是 x86 机器可以执行 arm64 二进制；buildx 用 docker-container driver 在
#   容器里跑 RUN 指令，从而产出真正的 arm64 镜像层。
#
# 用法：
#   scripts/kylin_arm64/01_build_image.sh                 # 默认 1.0.0
#   VERSION=1.0.1 scripts/kylin_arm64/01_build_image.sh
#
# 可用环境变量：
#   IMAGE            镜像名（默认 jac-paint）
#   VERSION          标签（默认 1.0.0）
#   PLATFORM         目标平台（默认 linux/arm64）
#   BUILDER          buildx builder 名（默认 jac-arm-builder）
#   PY_BASE_IMAGE    覆盖 Python 基础镜像
#   NODE_BASE_IMAGE  覆盖 Node 基础镜像
#   NPM_REGISTRY     npm 镜像源
#   PIP_INDEX_URL    PyPI 镜像源
#   APT_MIRROR       Debian apt 镜像站
#   SKIP_BINFMT=1    跳过 binfmt 注册（已注册时）
#   SKIP_SELFTEST=1  跳过构建后的镜像自检
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

IMAGE="${IMAGE:-jac-paint}"
VERSION="${VERSION:-1.0.0}"
PLATFORM="${PLATFORM:-linux/arm64}"
BUILDER="${BUILDER:-jac-arm-builder}"
TAG="${IMAGE}:${VERSION}"

log()  { printf '\n\033[1;34m[build]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[fail]\033[0m %s\n' "$*" >&2; exit 1; }

# ── 0. 基本前置检查 ──
command -v docker >/dev/null || die "未找到 docker"
docker info >/dev/null 2>&1 || die "docker daemon 不可用（检查 /var/run/docker.sock 权限）"
docker buildx version >/dev/null 2>&1 || die "docker buildx 不可用（需要 Docker >= 19.03）"

HOST_ARCH="$(uname -m)"
log "构建机架构 ${HOST_ARCH} → 目标平台 ${PLATFORM}（镜像 ${TAG}）"

# ── 1. 注册 QEMU 解释器 ──
# binfmt_misc 注册在 /proc 里，**宿主机重启后失效**；本脚本每次都会检查/重装。
if [ "${SKIP_BINFMT:-0}" = "1" ]; then
    warn "SKIP_BINFMT=1：跳过 binfmt 注册"
else
    case "$PLATFORM" in
        *arm64*|*aarch64*)
            if [ "$HOST_ARCH" = "aarch64" ] || [ "$HOST_ARCH" = "arm64" ]; then
                ok "构建机本身就是 arm64，无需 QEMU"
            else
                log "注册 QEMU user-mode（tonistiigi/binfmt --install all）"
                docker run --privileged --rm tonistiigi/binfmt --install all
                if ! ls /proc/sys/fs/binfmt_misc 2>/dev/null | grep -q '^qemu-aarch64$'; then
                    die "binfmt_misc 里没有 qemu-aarch64：内核未开启 CONFIG_BINFMT_MISC 或被安全策略禁用"
                fi
                ok "qemu-aarch64 已注册"
            fi
            ;;
    esac
fi

# ── 2. 准备 buildx builder ──
# 关键坑：builder 的平台列表在**创建时**就固化了。如果先建 builder 后装 binfmt，
# 该 builder 永远不认识 linux/arm64 —— 症状是 `--platform linux/arm64` 报
# "no match for platform in manifest"。所以这里检测到不支持就删了重建。
need_recreate=0
if ! docker buildx inspect "$BUILDER" >/dev/null 2>&1; then
    need_recreate=1
else
    platforms="$(docker buildx inspect "$BUILDER" 2>/dev/null | tr -d '\r' || true)"
    if [ "$HOST_ARCH" != "aarch64" ] && [ "$HOST_ARCH" != "arm64" ]; then
        printf '%s\n' "$platforms" | grep -q 'linux/arm64' || need_recreate=1
    fi
fi

if [ "$need_recreate" = "1" ]; then
    log "创建 buildx builder：${BUILDER}（driver=docker-container）"
    docker buildx rm "$BUILDER" >/dev/null 2>&1 || true
    docker buildx create --name "$BUILDER" --driver docker-container --use
    docker buildx inspect --bootstrap "$BUILDER" >/dev/null
else
    docker buildx use "$BUILDER"
    docker buildx inspect --bootstrap "$BUILDER" >/dev/null
fi
ok "builder 就绪：$(docker buildx inspect "$BUILDER" | grep -i '^Platforms' | head -1)"

# ── 3. 构建 ──
# * --provenance=false：否则 docker load 后镜像会出现 <none> 附属 manifest
# * --load：单平台 + 本地导入（多平台 + load 不被支持）
# * 不加 --push：现场离线，镜像只留在本机供 02_export_tar.sh 导出
log "开始构建（首次会拉取基础镜像与依赖，QEMU 下约 8–20 分钟）"
time docker buildx build \
    --builder "$BUILDER" \
    --platform "$PLATFORM" \
    --provenance=false \
    --load \
    -f docker/Dockerfile \
    -t "$TAG" \
    --build-arg PY_BASE_IMAGE="${PY_BASE_IMAGE:-docker.m.daocloud.io/library/python:3.11-slim-bookworm}" \
    --build-arg NODE_BASE_IMAGE="${NODE_BASE_IMAGE:-docker.m.daocloud.io/library/node:20-slim}" \
    --build-arg NPM_REGISTRY="${NPM_REGISTRY:-https://registry.npmmirror.com}" \
    --build-arg PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}" \
    --build-arg APT_MIRROR="${APT_MIRROR:-mirrors.tuna.tsinghua.edu.cn}" \
    .
ok "构建完成：${TAG}"

# ── 4. 架构断言（最重要的一步：证明产物真的是 arm64）──
ARCH="$(docker inspect --format '{{.Architecture}}' "$TAG")"
OS="$(docker inspect --format '{{.Os}}' "$TAG")"
SIZE="$(docker inspect --format '{{.Size}}' "$TAG" | awk '{printf "%.0f MB", $1/1024/1024}')"
log "产物架构 = ${OS}/${ARCH}，镜像大小 ≈ ${SIZE}"
[ "$ARCH" = "arm64" ] || die "架构断言失败：期望 arm64，实际 ${ARCH}（说明用了本机 docker build 而非 buildx）"

# ── 5. 镜像内自检 ──
# 这一步能在构建机就抓出「忘了装 psycopg2 / APScheduler / PyYAML」这类
# 只有上现场才暴露的问题。
if [ "${SKIP_SELFTEST:-0}" = "1" ]; then
    warn "SKIP_SELFTEST=1：跳过镜像自检"
else
    log "镜像自检：Python 依赖导入"
    docker run --rm --platform "$PLATFORM" "$TAG" python -c "
import importlib, sys
mods = ['fastapi','uvicorn','pymysql','psycopg2','neo4j','apscheduler','yaml',
        'numpy','pandas','scipy','httpx','openpyxl','pypdf','docx','markdown2',
        'langchain','deepagents','langgraph','pyodbc']
bad = []
for m in mods:
    try:
        importlib.import_module(m)
    except Exception as exc:
        bad.append(f'{m}: {type(exc).__name__}: {exc}')
print('python', sys.version.split()[0], '| 依赖导入', 'OK' if not bad else 'FAIL')
for b in bad:
    print('  -', b)
sys.exit(1 if bad else 0)
"

    log "镜像自检：GaussDB 离线驱动"
    # 生产纯内网，驱动是随包内置的官方版本（docker/gaussdb_driver/），不是 pip 的
    # psycopg2-binary。这里断言三件事：能 import、libpq 来自内置目录、且不是
    # site-packages 里那份（否则上现场就是"能连 MySQL 连不上 GaussDB"）。
    docker run --rm --platform "$PLATFORM" "$TAG" python -c "
import os, subprocess, sys, psycopg2, psycopg2.extras
so = psycopg2._psycopg.__file__
ldd = subprocess.run(['ldd', so], capture_output=True, text=True).stdout
pq = [l.strip() for l in ldd.splitlines() if 'libpq' in l]
print('psycopg2 :', psycopg2.__version__)
print('_psycopg :', so)
print('libpq    :', pq)
print('PYTHONPATH      :', os.environ.get('PYTHONPATH'))
print('LD_LIBRARY_PATH :', os.environ.get('LD_LIBRARY_PATH'))
bad = []
if not so.startswith('/opt/gaussdb/'):
    bad.append('psycopg2 不是内置驱动：' + so)
if not any('/opt/gaussdb/lib/libpq' in l for l in pq):
    bad.append('libpq 未从 /opt/gaussdb/lib 解析')
if not os.path.exists('/opt/gaussdb/lib/libpq.so.5.5'):
    bad.append('/opt/gaussdb/lib/libpq.so.5.5 缺失')
print('GaussDB 驱动', 'OK' if not bad else 'FAIL')
for b in bad: print('  -', b)
sys.exit(1 if bad else 0)
"

    log "镜像自检：ToolsNet ODBC 驱动（拧紧质量分析）"
    # 缺驱动时容器内 import pyodbc 失败，拧紧页所有接口都是 50301，
    # 现场看起来像「数据库连不上」，所以必须在这里拦住。
    docker run --rm --platform "$PLATFORM" "$TAG" python -c "
import sys, pyodbc
drivers = pyodbc.drivers()
print('pyodbc :', pyodbc.version)
print('drivers:', drivers)
bad = []
if not any('ODBC Driver 18 for SQL Server' in d for d in drivers):
    bad.append('未发现 ODBC Driver 18 for SQL Server')
print('ToolsNet 驱动', 'OK' if not bad else 'FAIL')
for b in bad: print('  -', b)
sys.exit(1 if bad else 0)
"

    log "镜像自检：nginx 配置语法"
    # 镜像里的 nginx.conf 带 __BACKEND_PORT__ 占位符，由 entrypoint 在**启动时**
    # 用 JAC_PORT 替换。直接跑 `nginx -t` 会报
    #   invalid port in upstream "127.0.0.1:__BACKEND_PORT__"
    # 所以这里先按 entrypoint 同样的规则替换，再测试语法。
    docker run --rm --platform "$PLATFORM" "$TAG" sh -c '
        cp /etc/nginx/templates/default.conf /etc/nginx/conf.d/default.conf
        sed -i "s/__BACKEND_PORT__/${JAC_PORT:-8012}/g" /etc/nginx/conf.d/default.conf
        nginx -t
    '

    log "镜像自检：entrypoint 可执行且无语法错误"
    docker run --rm --platform "$PLATFORM" "$TAG" sh -c 'bash -n /usr/local/bin/jac-entrypoint && echo "entrypoint 语法 OK"'

    log "镜像自检：upstream_etl 调度脚本与软链"
    docker run --rm --platform "$PLATFORM" "$TAG" sh -c '
        set -e
        test -x /app/upstream_etl/start.sh
        test -f /app/upstream_etl/upstream_etl.py
        test -f /app/upstream_etl/profile_compute.py
        test -L /app/upstream_etl/logs
        test -L /app/upstream_etl/out
        bash -n /app/upstream_etl/start.sh
        bash -n /app/upstream_etl/upstream_etl.sh
        python -c "import sys; sys.path.insert(0, \"/app/upstream_etl\"); import upstream_etl; print(\"upstream_etl 导入 OK\")"
    '

    log "镜像自检：server.py 可导入（不建连接、不建表）"
    # 镜像里的 config/env/prod/*.json 是 PROD_CHANGE_ME 模板，prod 校验会拒绝启动；
    # 这里用 JAC_ALLOW_PLACEHOLDER=1 只为放行「导入」这一步，不代表生产可这样跑。
    docker run --rm --platform "$PLATFORM" \
        -e JAC_ENV=prod -e JAC_ALLOW_PLACEHOLDER=1 \
        -e JAC_AUTH_SECRET=build-selftest-auth-secret-only \
        -e JAC_LOG_HMAC_KEY=build-selftest-hmac-key-only \
        "$TAG" \
        python -c "import server; print('server.py 导入 OK, routes =', len(server.app.routes))"
fi

ok "全部完成，下一步：scripts/kylin_arm64/02_export_tar.sh"
