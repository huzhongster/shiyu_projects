#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 构建镜像
# =============================================================================
# 用法：
#   ./build_docker_image.sh                      # 默认 linux/amd64 + 当天 tag
#   REFRESH_REQUIREMENTS=1 ./build_docker_image.sh   # 先从 conda shiyu 重导依赖
#   NO_CACHE=1 ./build_docker_image.sh           # 全量重装（依赖大改后用）
#   PLATFORM=linux/arm64 ./build_docker_image.sh # 交叉构建
#   DB_PROFILE=production ./build_docker_image.sh # 默认连生产的镜像（默认 local）
#
# 产物：${IMAGE_NAME}:${IMAGE_TAG} 与 ${IMAGE_NAME}:latest
# 耗时参考：首次 6~12 分钟（186 个包），命中依赖层缓存后 20~40 秒。
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

IMAGE_NAME="${IMAGE_NAME:-huaxiang-mes-agent}"
IMAGE_TAG="${IMAGE_TAG:-$(date +%Y%m%d)}"
BASE_IMAGE="${BASE_IMAGE:-python:3.12-slim-bookworm}"
PLATFORM="${PLATFORM:-linux/amd64}"

PIP_INDEX_URL="${PIP_INDEX_URL:-https://mirrors.cloud.aliyuncs.com/pypi/simple/}"
PIP_TRUSTED_HOST="${PIP_TRUSTED_HOST:-mirrors.cloud.aliyuncs.com}"
APT_MIRROR="${APT_MIRROR:-https://mirrors.aliyun.com/debian}"
APT_SECURITY_MIRROR="${APT_SECURITY_MIRROR:-https://mirrors.aliyun.com/debian-security}"
INSTALL_PLAYWRIGHT_BROWSERS="${INSTALL_PLAYWRIGHT_BROWSERS:-0}"
# 镜像内烧入的默认数据库标记位；启动时 -e MES_DB_PROFILE=xxx 仍可覆盖。
DB_PROFILE="${DB_PROFILE:-local}"

PYTHON_BIN="${PYTHON_BIN:-/root/anaconda3/envs/shiyu/bin/python}"
REFRESH_REQUIREMENTS="${REFRESH_REQUIREMENTS:-0}"
NO_CACHE="${NO_CACHE:-0}"
PULL_BASE="${PULL_BASE:-0}"

REQ_FILE="docs/requirements.txt"

log()  { printf '\033[1;34m[build]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[build][warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[build][error]\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# 0. 预检
# ---------------------------------------------------------------------------
log "项目目录：${SCRIPT_DIR}"
command -v docker >/dev/null 2>&1 || die "未找到 docker 命令"
docker info >/dev/null 2>&1 || die "Docker 守护进程不可用（检查 systemctl status docker / 当前用户权限）"

[[ -f Dockerfile ]]                    || die "缺少 Dockerfile"
[[ -f docker/nginx.conf ]]             || die "缺少 docker/nginx.conf"
[[ -f docker/entrypoint.sh ]]          || die "缺少 docker/entrypoint.sh"
[[ -f ${REQ_FILE} ]]                   || die "缺少 ${REQ_FILE}（先跑 REFRESH_REQUIREMENTS=1）"
[[ -f frontend/dist/index.html ]]      || die "缺少前端构建产物 frontend/dist/index.html（先在 frontend/ 执行 npm run build）"

AVAIL_KB=$(df -Pk "$(docker info --format '{{.DockerRootDir}}')" | awk 'NR==2{print $4}')
log "Docker 可用磁盘：$(( AVAIL_KB / 1024 / 1024 )) GB"
(( AVAIL_KB > 8*1024*1024 )) || warn "可用磁盘不足 8GB，镜像 + 导出包可能失败"

# 凭据入镜像检查：.dockerignore 里 config/*.json 若被 `!` 放行，会把真实 api-key /
# 数据库口令一起烤进镜像层（docker save 不加密，拿到 tar.gz 就能读出来）。
BAKED_CONFIGS=()
for f in config/db_config.json config/llm_config.json config/notify_config.json; do
    [[ -f "${f}" ]] || continue
    # 该文件被显式 `!` 放行？最后一条匹配规则生效，所以看最后一条提到的规则。
    last_rule="$(grep -E "^!?${f}\$|^!?config/$(basename "${f}")\$" .dockerignore 2>/dev/null | tail -1)"
    [[ "${last_rule}" == "!"* ]] && BAKED_CONFIGS+=("${f}")
done
if (( ${#BAKED_CONFIGS[@]} > 0 )); then
    warn "镜像将包含真实凭据：${BAKED_CONFIGS[*]}"
    warn "  镜像 tar.gz 不加密，任何拿到它的人都能读出 api-key / 数据库口令"
    warn "  如需不带凭据的镜像：去掉 .dockerignore 里对应行的 \"!\" 前缀，改为运行时挂载 config/"
fi

# ---------------------------------------------------------------------------
# 1. 可选：从 conda 环境重导全量依赖
# ---------------------------------------------------------------------------
if [[ "${REFRESH_REQUIREMENTS}" == "1" ]]; then
    [[ -x "${PYTHON_BIN}" ]] || die "PYTHON_BIN 不存在或不可执行：${PYTHON_BIN}"
    log "从 ${PYTHON_BIN} 重新导出全量依赖 → ${REQ_FILE}"
    "${PYTHON_BIN}" -V

    TMP_FREEZE="$(mktemp)"
    TMP_HEADER="$(mktemp)"
    trap 'rm -f "${TMP_FREEZE}" "${TMP_HEADER}"' EXIT

    "${PYTHON_BIN}" -m pip freeze 2>/dev/null \
        | grep -v '^-e ' \
        | grep -v '@ file://' \
        | sort -f > "${TMP_FREEZE}"

    # 保留原文件的注释头（第一条包依赖行之前的内容）
    awk '/^[[:space:]]*#/ || /^[[:space:]]*$/ {print; next} {exit}' "${REQ_FILE}" > "${TMP_HEADER}"

    cat "${TMP_HEADER}" "${TMP_FREEZE}" > "${REQ_FILE}"
    log "依赖导出完成：$(wc -l < "${TMP_FREEZE}") 个包"
fi

# ---------------------------------------------------------------------------
# 2. 可选：拉取基础镜像
# ---------------------------------------------------------------------------
if [[ "${PULL_BASE}" == "1" ]]; then
    log "拉取基础镜像 ${BASE_IMAGE} (${PLATFORM})"
    docker pull --platform "${PLATFORM}" "${BASE_IMAGE}"
fi

# ---------------------------------------------------------------------------
# 3. 构建
# ---------------------------------------------------------------------------
BUILD_ARGS=(
    build
    --progress=plain
    --platform "${PLATFORM}"
    -f Dockerfile
    -t "${IMAGE_NAME}:${IMAGE_TAG}"
    -t "${IMAGE_NAME}:latest"
    --build-arg "BASE_IMAGE=${BASE_IMAGE}"
    --build-arg "PIP_INDEX_URL=${PIP_INDEX_URL}"
    --build-arg "PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST}"
    --build-arg "APT_MIRROR=${APT_MIRROR}"
    --build-arg "APT_SECURITY_MIRROR=${APT_SECURITY_MIRROR}"
    --build-arg "INSTALL_PLAYWRIGHT_BROWSERS=${INSTALL_PLAYWRIGHT_BROWSERS}"
    --build-arg "DB_PROFILE=${DB_PROFILE}"
)
[[ "${NO_CACHE}" == "1" ]] && BUILD_ARGS+=(--no-cache)

log "开始构建：${IMAGE_NAME}:${IMAGE_TAG}（platform=${PLATFORM}, no_cache=${NO_CACHE}, db_profile=${DB_PROFILE}）"
START_TS=$(date +%s)
docker "${BUILD_ARGS[@]}" .
ELAPSED=$(( $(date +%s) - START_TS ))

# ---------------------------------------------------------------------------
# 4. 结果
# ---------------------------------------------------------------------------
log "构建完成，耗时 $(( ELAPSED / 60 ))m$(( ELAPSED % 60 ))s"
docker images --format 'table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}\t{{.CreatedSince}}' \
    | awk 'NR==1 || $1 ~ /'"${IMAGE_NAME//\//\\/}"'/'

log "下一步："
log "  本地运行  ./run_docker_container.sh"
log "  导出交付  ./export_docker_image.sh"
