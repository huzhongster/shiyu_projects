#!/usr/bin/env bash
# =============================================================================
# EMQX —— 从 docker.1panel.live 拉取 arm64 镜像（实时进度）→ 打 tag → 压缩成离线包
# -----------------------------------------------------------------------------
# 面向：麒麟 V10 (aarch64) 目标机 / 任意 Linux。国内网络下 Docker Hub 直连会超时，
#       脚本默认走镜像加速源 docker.1panel.live，并按「arm64 清单 digest」精确拉取，
#       避免 --platform 误抓到 attestation（4KB 空壳镜像）这个已知坑。
#
# 用法:
#   ./01_pull_emqx_arm64.sh [选项]
#
# 选项:
#   --version VER        EMQX 版本，默认 6.3.3（该版本 latest 指向它，含 linux/arm64）
#   --registry HOST      镜像源，默认 docker.1panel.live
#   --fallback           源拉取失败时依次尝试 docker.m.daocloud.io / docker.1ms.run
#   --arch ARCH          目标 CPU 架构，默认 arm64（可选 amd64）
#   --out-dir DIR        离线包输出目录，默认 <脚本目录>/dist
#   --name NAME          归档文件名前缀，默认 emqx-<VER>-<ARCH>
#   --force              本地已有同名镜像也强制重新拉取
#   --resolve-only       只解析并打印各平台 digest，不拉取
#   --no-progress        关闭进度条，输出精简日志（适合 CI / 写文件）
#   --keep-tar           gzip 后保留未压缩的 .tar
#   -h | --help          显示帮助
#
# 产出:
#   <out-dir>/<name>.tar.gz   可直接拷到内网/麒麟 ARM 机器 docker load 的离线包
#   <out-dir>/<name>.tar.gz.sha256
#
# 退出码: 0=成功  1=失败  2=用法/环境错误
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

VERSION="6.3.3"
REGISTRY="docker.1panel.live"
FALLBACK_REGISTRIES=("docker.m.daocloud.io" "docker.1ms.run")
IMAGE_REPO="emqx/emqx"
ARCH="arm64"
OUT_DIR="${SCRIPT_DIR}/dist"
ARCHIVE_NAME=""
FORCE=0
RESOLVE_ONLY=0
SHOW_PROGRESS=1
KEEP_TAR=0
USE_FALLBACK=0

info() { printf '[INFO] %s\n' "$*"; }
ok()   { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '4,/^# =====================/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }

# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    --version)      VERSION="${2:?--version 需要参数}"; shift 2 ;;
    --registry)     REGISTRY="${2:?--registry 需要参数}"; shift 2 ;;
    --fallback)     USE_FALLBACK=1; shift ;;
    --arch)         ARCH="${2:?--arch 需要参数}"; shift 2 ;;
    --out-dir)      OUT_DIR="${2:?--out-dir 需要参数}"; shift 2 ;;
    --name)         ARCHIVE_NAME="${2:?--name 需要参数}"; shift 2 ;;
    --force)        FORCE=1; shift ;;
    --resolve-only) RESOLVE_ONLY=1; shift ;;
    --no-progress)  SHOW_PROGRESS=0; shift ;;
    --keep-tar)     KEEP_TAR=1; shift ;;
    -h|--help)      usage ;;
    *) die "未知参数: $1（用 --help 查看用法）" ;;
  esac
done

case "$ARCH" in
  arm64) PLATFORM_ARCH="arm64" ;;
  amd64) PLATFORM_ARCH="amd64" ;;
  *) die "不支持的 --arch: $ARCH（仅 arm64 / amd64）" ;;
esac

[ -z "$ARCHIVE_NAME" ] && ARCHIVE_NAME="emqx-${VERSION}-${PLATFORM_ARCH}"

# ---------------------------------------------------------------------------
# 前置检查
# ---------------------------------------------------------------------------
command -v docker >/dev/null 2>&1 || die "未找到 docker，请先安装 Docker"
docker info >/dev/null 2>&1 || die "Docker 守护进程不可用（尝试 systemctl start docker）"

# 解析 manifest 需要 JSON 工具，优先 jq，退化到 python3
if command -v jq >/dev/null 2>&1; then
  JSON_TOOL="jq"
elif command -v python3 >/dev/null 2>&1; then
  JSON_TOOL="python3"
else
  JSON_TOOL=""
  warn "未找到 jq / python3，无法精确解析 arm64 digest，将退回 --platform 方式（可能抓到 attestation 空壳）"
fi

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
  x86_64|amd64) HOST_ARCH_NORM="amd64" ;;
  aarch64|arm64) HOST_ARCH_NORM="arm64" ;;
  *) HOST_ARCH_NORM="$HOST_ARCH" ;;
esac

# ---------------------------------------------------------------------------
# 解析指定架构的 manifest digest
#   docker manifest inspect --verbose 会返回多平台条目，其中混有
#   os=unknown/architecture=unknown 的 attestation 清单，必须按 OS+ARCH 精确匹配。
# ---------------------------------------------------------------------------
parse_digest() {
  local json="$1" want="$2"
  if [ "$JSON_TOOL" = "jq" ]; then
    printf '%s' "$json" | jq -r --arg a "$want" '
      (if type=="array" then .[] else . end)
      | select((.Descriptor.platform.os // "") == "linux")
      | select((.Descriptor.platform.architecture // "") == $a)
      | .Descriptor.digest' 2>/dev/null | head -1
  else
    printf '%s' "$json" | python3 -c '
import sys, json
want = sys.argv[1]
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
if isinstance(data, dict):
    data = [data]
for m in data:
    p = (m.get("Descriptor") or {}).get("platform") or {}
    if p.get("os") == "linux" and p.get("architecture") == want:
        print((m.get("Descriptor") or {}).get("digest", ""))
        break
' "$want" 2>/dev/null
  fi
}

resolve_digest() {
  local registry="$1" json digest
  json="$(docker manifest inspect --verbose "${registry}/${IMAGE_REPO}:${VERSION}" 2>/dev/null)" || return 1
  [ -n "$json" ] || return 1
  digest="$(parse_digest "$json" "$PLATFORM_ARCH")"
  [ -n "$digest" ] || return 1
  printf '%s' "$digest"
}

# ---------------------------------------------------------------------------
# 带实时进度地执行 docker pull
#   docker 的进度条只在 TTY 下输出。脚本被重定向到文件/CI 时用 script(1)
#   伪造一个伪终端，进度依然能实时刷出来。
# ---------------------------------------------------------------------------
do_pull() {
  local ref="$1"
  local -a cmd=(docker pull "$ref")

  if [ "$SHOW_PROGRESS" -eq 0 ]; then
    info "拉取: ${cmd[*]}"
    "${cmd[@]}"
    return $?
  fi

  if [ -t 1 ]; then
    "${cmd[@]}"
    return $?
  fi

  if command -v script >/dev/null 2>&1; then
    info "拉取（实时进度）: ${cmd[*]}"
    script -qec "$(printf '%q ' "${cmd[@]}")" /dev/null
    return $?
  fi

  warn "未找到 script 命令，进度条可能不显示"
  "${cmd[@]}"
}

# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
printf '\n'
info "目标镜像 : ${IMAGE_REPO}:${VERSION}  (linux/${PLATFORM_ARCH})"
info "首选源   : ${REGISTRY}"
info "本机架构 : ${HOST_ARCH}"
printf '\n'

TARGET_TAG="${IMAGE_REPO}:${VERSION}-${PLATFORM_ARCH}"

# 已在本地且架构匹配则跳过（--force 除外）
if [ "$FORCE" -eq 0 ] && [ "$RESOLVE_ONLY" -eq 0 ]; then
  EXIST_ARCH="$(docker image inspect --format '{{.Architecture}}' "$TARGET_TAG" 2>/dev/null)"
  if [ "$EXIST_ARCH" = "$PLATFORM_ARCH" ]; then
    ok "本地已存在 ${TARGET_TAG}（arch=${EXIST_ARCH}），跳过拉取（--force 可强制重拉）"
    SKIP_PULL=1
  else
    SKIP_PULL=0
  fi
else
  SKIP_PULL=0
fi

if [ "$RESOLVE_ONLY" -eq 1 ]; then
  for reg in "$REGISTRY" "${FALLBACK_REGISTRIES[@]}"; do
    printf '=== %s ===\n' "$reg"
    json="$(docker manifest inspect --verbose "${reg}/${IMAGE_REPO}:${VERSION}" 2>/dev/null)" || { warn "无法访问 ${reg}"; continue; }
    if [ "$JSON_TOOL" = "jq" ]; then
      printf '%s' "$json" | jq -r '(if type=="array" then .[] else . end)
        | "\(.Descriptor.platform.os // "?")\t\(.Descriptor.platform.architecture // "?")\t\(.Descriptor.digest)"'
    else
      printf '%s' "$json" | python3 -c '
import sys, json
for m in json.load(sys.stdin):
    p = (m.get("Descriptor") or {}).get("platform") or {}
    print("%s\t%s\t%s" % (p.get("os"), p.get("architecture"), (m.get("Descriptor") or {}).get("digest")))
'
    fi
    printf '\n'
  done
  exit 0
fi

PULLED=0
if [ "$SKIP_PULL" -eq 1 ]; then
  PULLED=1
else
  REGISTRIES_TO_TRY=("$REGISTRY")
  [ "$USE_FALLBACK" -eq 1 ] && REGISTRIES_TO_TRY+=("${FALLBACK_REGISTRIES[@]}")

  for reg in "${REGISTRIES_TO_TRY[@]}"; do
    info "── 使用镜像源: ${reg} ──"

    DIGEST=""
    if [ -n "$JSON_TOOL" ]; then
      DIGEST="$(resolve_digest "$reg")" || DIGEST=""
    fi

    if [ -n "$DIGEST" ]; then
      ok "解析到 ${PLATFORM_ARCH} 清单 digest: ${DIGEST}"
      if do_pull "${reg}/${IMAGE_REPO}@${DIGEST}"; then
        docker tag "${reg}/${IMAGE_REPO}@${DIGEST}" "$TARGET_TAG" || { warn "打 tag 失败"; continue; }
        PULLED=1
      else
        warn "按 digest 拉取失败，尝试 --platform 方式"
      fi
    else
      warn "无法解析 digest（manifest inspect 不可用或源不支持），改用 --platform ${PLATFORM_ARCH}"
    fi

    if [ "$PULLED" -eq 0 ]; then
      if do_pull --platform "linux/${PLATFORM_ARCH}" "${reg}/${IMAGE_REPO}:${VERSION}"; then
        docker tag "${reg}/${IMAGE_REPO}:${VERSION}" "$TARGET_TAG" 2>/dev/null
        PULLED=1
      fi
    fi

    [ "$PULLED" -eq 1 ] && break
  done
fi

[ "$PULLED" -eq 1 ] || die "所有镜像源均拉取失败，请检查网络 / docker 代理配置"

# ---------------------------------------------------------------------------
# 校验架构：防止把一个 4KB 的 attestation 空壳当成镜像
# ---------------------------------------------------------------------------
FINAL_ARCH="$(docker image inspect --format '{{.Architecture}}' "$TARGET_TAG" 2>/dev/null)"
FINAL_SIZE="$(docker image inspect --format '{{.Size}}' "$TARGET_TAG" 2>/dev/null)"
[ -n "$FINAL_ARCH" ] || die "镜像 ${TARGET_TAG} 不存在，拉取流程异常"

if [ "$FINAL_ARCH" != "$PLATFORM_ARCH" ]; then
  die "架构不符：期望 ${PLATFORM_ARCH}，实际 '${FINAL_ARCH:-空}'（很可能抓到 attestation 空壳）"
fi
if [ "${FINAL_SIZE:-0}" -lt 10000000 ]; then
  die "镜像体积异常（${FINAL_SIZE} 字节，疑似 attestation 空壳），请用 --resolve-only 排查"
fi
ok "镜像校验通过: ${TARGET_TAG}  arch=${FINAL_ARCH}  size=$((FINAL_SIZE/1024/1024))MB"

# ---------------------------------------------------------------------------
# 导出 + 压缩
# ---------------------------------------------------------------------------
mkdir -p "$OUT_DIR" || die "无法创建输出目录: $OUT_DIR"

TAR_PATH="${OUT_DIR}/${ARCHIVE_NAME}.tar"
GZ_PATH="${OUT_DIR}/${ARCHIVE_NAME}.tar.gz"

info "导出镜像到 ${TAR_PATH} ..."
docker save -o "$TAR_PATH" "$TARGET_TAG" || die "docker save 失败"
ok "已导出 $(du -h "$TAR_PATH" | cut -f1)"

info "压缩为 ${GZ_PATH} ..."
if ! gzip -c "$TAR_PATH" > "$GZ_PATH"; then
  rm -f "$GZ_PATH"
  die "gzip 压缩失败（检查磁盘空间）"
fi
ok "已压缩 $(du -h "$GZ_PATH" | cut -f1)"

if [ "$KEEP_TAR" -eq 0 ]; then
  rm -f "$TAR_PATH"
  info "已删除未压缩的 .tar（--keep-tar 可保留）"
fi

( cd "$OUT_DIR" && sha256sum "${ARCHIVE_NAME}.tar.gz" > "${ARCHIVE_NAME}.tar.gz.sha256" )
ok "校验文件: ${GZ_PATH}.sha256"

printf '\n'
printf '══════════════════════════════════════════════════════════════\n'
ok "离线包已生成: ${GZ_PATH}"
info "sha256      : $(cut -d' ' -f1 "${GZ_PATH}.sha256")"
printf '\n'
info "拷到麒麟 ARM 机器后执行:"
printf '    gunzip -c %s.tar.gz | docker load\n' "$ARCHIVE_NAME"
printf '    ./02_start_emqx.sh up\n'
printf '══════════════════════════════════════════════════════════════\n'
