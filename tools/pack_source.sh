#!/usr/bin/env bash
# =============================================================================
# pack_source.sh —— 打「源码包」（区别于 02_export_tar.sh 的「镜像包」）
#
# 为什么要这个脚本：
#   docker save 导出的是 **OCI 镜像归档**（oci-layout / index.json / manifest.json
#   / blobs/sha256/*），里面是**层的 tar 流**，不是项目目录树。解压后看不到
#   server.py / routes/ 是完全正常的 —— 源码在某个 blob 里，要以层的形式展开。
#
# 本脚本直接打工作副本的源码，产出可直接阅读/评审/二次开发的 tar.gz。
#
# 用法：
#   tools/pack_source.sh                       # → out/source/jac-src-v1.0.0-<ts>.tar.gz
#   OUT_DIR=/tmp/s tools/pack_source.sh
#   WITH_FRONTEND_DIST=1 tools/pack_source.sh  # 额外带上已构建的 dist/
#   WITH_ENV=1 tools/pack_source.sh            # 带上 .env.example（不含真实 .env）
#
# 排除：node_modules / __pycache__ / .pytest_cache / logs / log / data / out /
#       db_dump / large_tool_results / .env / .env.test / .env.prod
# =============================================================================
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VERSION="${VERSION:-1.0.0}"
OUT_DIR="${OUT_DIR:-$ROOT/out/source}"
STAMP="$(date '+%Y%m%d-%H%M%S')"
NAME="jac-source-v${VERSION}-${STAMP}"

log() { printf '\n\033[1;34m[src]\033[0m %s\n' "$*"; }
ok()  { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[fail]\033[0m %s\n' "$*" >&2; exit 1; }

mkdir -p "$OUT_DIR"

EXCLUDES=(
  --exclude='./node_modules'
  --exclude='*/node_modules'
  --exclude='*/node_modules/*'
  --exclude='__pycache__'
  --exclude='*.pyc'
  --exclude='.pytest_cache'
  --exclude='.mypy_cache'
  --exclude='.ruff_cache'
  --exclude='./logs'
  --exclude='./log'
  --exclude='./data'
  --exclude='./out'
  --exclude='./db_dump'
  --exclude='./large_tool_results'
  --exclude='./poc_demo_data'
  --exclude='./python_driver'
  --exclude='./.git'
  --exclude='.env'
  --exclude='.env.local'
  --exclude='.env.test'
  --exclude='.env.prod'
  --exclude='*.log'
  --exclude='.DS_Store'
  --exclude='./poc_demo_data.zip'
  --exclude='./fronted/jac_poc_web.zip'
  --exclude='*/dist_e2e'
  --exclude='*/.shots'
  --exclude='*/.vite'
)
[ "${WITH_FRONTEND_DIST:-0}" = "1" ] || EXCLUDES+=(--exclude='*/dist')

log "打包工作副本源码 → ${OUT_DIR}/${NAME}.tar.gz"
tar -czf "$OUT_DIR/${NAME}.tar.gz" "${EXCLUDES[@]}" \
    --transform "s,^\.,${NAME}," .

[ -s "$OUT_DIR/${NAME}.tar.gz" ] || die "打包失败"
SIZE="$(du -h "$OUT_DIR/${NAME}.tar.gz" | awk '{print $1}')"
FILES="$(tar -tzf "$OUT_DIR/${NAME}.tar.gz" | wc -l | tr -d ' ')"
ok "源码包：${SIZE}，${FILES} 个条目"

printf '\n关键目录已包含：\n'
LIST="$(tar -tzf "$OUT_DIR/${NAME}.tar.gz")"
for d in server.py core routes services dao skills subagents prompts conf dict \
         db_schema docker fronted/jac_poc_web/src docs tests tools; do
    if printf '%s\n' "$LIST" | grep -q "^${NAME}/${d}"; then
        printf '  \033[1;32m✓\033[0m %s\n' "$d"
    else
        printf '  \033[1;31m✗\033[0m %s（缺失）\n' "$d"
    fi
done

printf '\n'
( cd "$OUT_DIR" && sha256sum "${NAME}.tar.gz" > "${NAME}.tar.gz.sha256" )
ok "校验和：$(cat "$OUT_DIR/${NAME}.tar.gz.sha256")"
printf '\n解压查看：tar -xzf %s/%s.tar.gz -C /tmp && ls /tmp/%s\n' "$OUT_DIR" "$NAME" "$NAME"
