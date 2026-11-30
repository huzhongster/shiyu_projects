#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 加载镜像压缩包
# =============================================================================
# 用法：
#   ./load_docker_image.sh                                  # 自动挑 docker-dist/ 里最新的包
#   ./load_docker_image.sh docker-dist/xxx.tar.gz           # 指定文件
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

IMAGE_NAME="${IMAGE_NAME:-huaxiang-mes-agent}"
OUT_DIR="${OUT_DIR:-docker-dist}"

log() { printf '\033[1;34m[load]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[load][error]\033[0m %s\n' "$*" >&2; exit 1; }

FILE="${1:-}"
if [[ -z "${FILE}" ]]; then
    FILE="$(ls -1t "${OUT_DIR}"/*.tar.gz 2>/dev/null | head -n1 || true)"
    [[ -n "${FILE}" ]] || die "${OUT_DIR}/ 下没有找到 *.tar.gz，请先执行 ./export_docker_image.sh"
    log "未指定文件，自动选择最新包：${FILE}"
fi
[[ -f "${FILE}" ]] || die "文件不存在：${FILE}"

# ---- 校验（.sha256 存在则强制校验）-----------------------------------------
SHA_FILE="${FILE}.sha256"
if [[ -f "${SHA_FILE}" ]]; then
    log "校验 SHA256…"
    ( cd "$(dirname "${FILE}")" && sha256sum -c "$(basename "${SHA_FILE}")" ) || die "校验失败，压缩包可能损坏，请重新传输"
else
    log "未找到 ${SHA_FILE}，跳过校验（建议随身带上 .sha256 文件）"
fi

log "加载镜像：${FILE}"
docker load -i "${FILE}"

log "完成。当前镜像："
docker images --format 'table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}' \
    | awk 'NR==1 || $1 ~ /'"${IMAGE_NAME//\//\\/}"'/'

log "启动容器： ./run_docker_container.sh"
