#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 导出镜像为压缩包
# =============================================================================
# 用法：
#   ./export_docker_image.sh                 # 导出 latest，文件名带当天日期
#   IMAGE_TAG=20261125 ./export_docker_image.sh
#   OUT_DIR=/mnt/usb ./export_docker_image.sh
#
# 产物：docker-dist/${IMAGE_NAME}_${STAMP}.tar.gz（gzip -1，兼顾速度与体积）
#       docker-dist/${IMAGE_NAME}_${STAMP}.tar.gz.sha256
# 说明：用 gzip -1 而不是 -9 —— 镜像里大都是已压缩的 whl/字体，
#       高压缩比只多花时间、少省几个百分点。
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

IMAGE_NAME="${IMAGE_NAME:-huaxiang-mes-agent}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
OUT_DIR="${OUT_DIR:-docker-dist}"

log() { printf '\033[1;34m[export]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[export][error]\033[0m %s\n' "$*" >&2; exit 1; }

docker image inspect "${IMAGE_NAME}:${IMAGE_TAG}" >/dev/null 2>&1 \
    || die "镜像不存在：${IMAGE_NAME}:${IMAGE_TAG}（先执行 ./build_docker_image.sh）"

mkdir -p "${OUT_DIR}"

STAMP="$(date +%Y%m%d)"
OUT_FILE="${OUT_DIR}/${IMAGE_NAME}_${STAMP}.tar.gz"
if [[ -e "${OUT_FILE}" ]]; then
    OUT_FILE="${OUT_DIR}/${IMAGE_NAME}_${STAMP}_$(date +%H%M%S).tar.gz"
fi

IMAGE_SIZE=$(docker image inspect "${IMAGE_NAME}:${IMAGE_TAG}" --format '{{.Size}}')
log "镜像 ${IMAGE_NAME}:${IMAGE_TAG} 大小：$(awk -v b="${IMAGE_SIZE}" 'BEGIN{printf "%.2f GB", b/1024/1024/1024}')"
log "开始导出 → ${OUT_FILE}（流式 save | gzip，不落地中间 tar）"

START_TS=$(date +%s)
docker save "${IMAGE_NAME}:${IMAGE_TAG}" | gzip -1 > "${OUT_FILE}"
ELAPSED=$(( $(date +%s) - START_TS ))

log "计算校验值…"
( cd "${OUT_DIR}" && sha256sum "$(basename "${OUT_FILE}")" > "$(basename "${OUT_FILE}").sha256" )

log "导出完成，耗时 $(( ELAPSED / 60 ))m$(( ELAPSED % 60 ))s"
ls -lh "${OUT_FILE}" "${OUT_FILE}.sha256"
cat "${OUT_FILE}.sha256"

log "目标机（Linux）："
log "  ./load_docker_image.sh ${OUT_FILE}"
log "目标机（Windows PowerShell）："
log "  docker load -i ${OUT_FILE}"
