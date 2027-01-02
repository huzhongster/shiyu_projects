#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 02 · 把 arm64 镜像导出成可直接拷到麒麟现场的离线包
#
# 产物目录（整个目录拷走即可，不要再套一层 tar）：
#   out/jac-paint-1.0.0-linux-arm64/
#     ├── image/jac-paint-1.0.0-linux-arm64.tar.gz.aa …  分片镜像包（每片 190MB）
#     ├── docker-compose.yml        现场编排
#     ├── .env.prod.example         生产变量模板
#     ├── 10_preflight.sh           目标机体检
#     ├── 20_load_and_start.sh      导入 + 启动
#     ├── 30_verify.sh              冒烟验证
#     ├── 40_collect_logs.sh        一键收集日志 → diagnostics/*.tar.gz
#     ├── MANIFEST.txt              版本/架构/校验说明
#     └── SHA256SUMS                分片校验和
#
# 用法：scripts/kylin_arm64/02_export_tar.sh
#   VERSION / IMAGE 与 01_build_image.sh 保持一致即可。
#   SHARD_SIZE（默认 190M）单片大小；U 盘/FAT32 请设 1800M 以下。
#   SINGLE_FILE=1  不分片，只产出一个 jac-paint-1.0.0-linux-arm64.tar.gz
#   KEEP_PLAIN_TAR=1  额外保留未压缩的 .tar（体积约 3~4 倍，一般不用）
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

IMAGE="${IMAGE:-jac-paint}"
VERSION="${VERSION:-1.0.0}"
TAG="${IMAGE}:${VERSION}"
SHARD_SIZE="${SHARD_SIZE:-190M}"
OUT_DIR="${OUT_DIR:-$ROOT/out/${IMAGE}-${VERSION}-linux-arm64}"

log()  { printf '\n\033[1;34m[pack]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[fail]\033[0m %s\n' "$*" >&2; exit 1; }

docker image inspect "$TAG" >/dev/null 2>&1 || die "本机没有镜像 ${TAG}，先跑 01_build_image.sh"

ARCH="$(docker inspect --format '{{.Architecture}}' "$TAG")"
[ "$ARCH" = "arm64" ] || die "镜像架构是 ${ARCH}，不是 arm64，导出没有意义"

log "准备输出目录 ${OUT_DIR}"
rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/image"

# ── 1. docker save（单条命令导出，避免多镜像 tar 互相覆盖）──
TAR_PATH="$OUT_DIR/image/${IMAGE}-${VERSION}-linux-arm64.tar"
log "docker save → $(basename "$TAR_PATH")"
docker save -o "$TAR_PATH" "$TAG"

# ── 2. 断言包内 RepoTags 与 compose 的 image: 完全一致 ──
# 不一致时现场 docker load 出来的 tag 对不上，compose 会去 registry 找镜像（离线必失败）。
# 注意两端都要去掉引号：grep -o 会把 RepoTags 数组里的闭合双引号一起匹配进来。
REPO_TAG="$(tar -xOf "$TAR_PATH" manifest.json | tr -d '\n' \
    | grep -o '"RepoTags":\["[^"]*"' | head -1 \
    | sed 's/.*\["//; s/"$//')"
[ "$REPO_TAG" = "$TAG" ] || die "包内 RepoTags=${REPO_TAG} 与期望 ${TAG} 不一致"
ok "RepoTags 校验通过：${REPO_TAG}"

# ── 3. gzip -1（+ 可选分片）──
# -1 而不是 -9：压缩速度差 5 倍以上，体积只差几个百分点（镜像层已是压缩过的）
# split -d 产出的是 .part00/.part01…（两位数字后缀），因此下面所有通配符都用
# *.part*，写成 *.part 会什么都匹配不到。
SINGLE_FILE="${SINGLE_FILE:-0}"
IMG_GZ="$OUT_DIR/image/${IMAGE}-${VERSION}-linux-arm64.tar.gz"

[ "${KEEP_PLAIN_TAR:-0}" = "1" ] && log "保留未压缩 tar（$(du -h "$TAR_PATH" | awk '{print $1}')）" || true

log "gzip -1 压缩 → $(basename "$IMG_GZ")"
gzip -1 -c "$TAR_PATH" > "$IMG_GZ"
[ "${KEEP_PLAIN_TAR:-0}" = "1" ] || rm -f "$TAR_PATH"
ok "已压缩（$(du -h "$IMG_GZ" | awk '{print $1}')）"

if [ "$SINGLE_FILE" = "1" ]; then
    log "单文件模式：不分片"
    NUM_PARTS=1
    SHARD_DESC="单文件（未分片）"
else
    log "分片（每片 ${SHARD_SIZE}）"
    ( cd "$OUT_DIR/image" && split -d -b "$SHARD_SIZE" -a 2 "$(basename "$IMG_GZ")" "$(basename "$IMG_GZ").part" )
    rm -f "$IMG_GZ"
    NUM_PARTS="$(ls -1 "$OUT_DIR"/image/*.part* 2>/dev/null | wc -l | tr -d ' ')"
    [ "$NUM_PARTS" -gt 0 ] || die "split 未产出任何分片"
    SHARD_DESC="${NUM_PARTS} 片（每片 ${SHARD_SIZE}）"
fi

# ── 4. 拷入部署资产 ──
log "拷入部署脚本与配置模板"
cp docker/docker-compose.yml          "$OUT_DIR/"
cp docker/docker-compose.tls.yml      "$OUT_DIR/"
cp docker/.env.prod.example           "$OUT_DIR/"
cp scripts/kylin_arm64/10_preflight.sh    "$OUT_DIR/"
cp scripts/kylin_arm64/20_load_and_start.sh "$OUT_DIR/"
cp scripts/kylin_arm64/30_verify.sh       "$OUT_DIR/"
cp scripts/kylin_arm64/40_collect_logs.sh "$OUT_DIR/"
chmod +x "$OUT_DIR"/*.sh

# ── 5. 校验和与清单 ──
log "生成 SHA256SUMS 与 MANIFEST.txt"
# 必须在包根目录生成、且路径带 image/ 前缀，现场才能在包根直接
#   sha256sum -c SHA256SUMS
# 校验。若在 image/ 里生成（路径为 ./xxx.part00），从包根校验会报
# “No such file or directory”，现场会以为包坏了。
# 用 find 而不是通配符：单文件模式/保留 tar 时 shell 通配不到文件会直接报错。
( cd "$OUT_DIR" && find image -maxdepth 1 -type f \
    \( -name '*.part*' -o -name '*.tar.gz' -o -name '*.tar' \) \
    | sort | xargs -r sha256sum > SHA256SUMS )
# 注意：校验文件在 $OUT_DIR 里，判定时必须带路径 —— 不带路径就是在脚本的当前
# 目录（仓库根）找，永远找不到，于是“生成成功却报失败”。
[ -s "$OUT_DIR/SHA256SUMS" ] \
    && ok "SHA256SUMS：$(wc -l < "$OUT_DIR/SHA256SUMS" | tr -d ' ') 个文件" \
    || die "SHA256SUMS 生成失败或为空"

SIZE_HUMAN="$(du -sh "$OUT_DIR" | awk '{print $1}')"

# 构建指纹：与 /health.build 使用同一算法（core.build_info.tree_sha256）。
# 现场 30_verify.sh 会对比这两个值，防止“新镜像里跑旧 skills/prompts”。
SKILLS_SHA=""
PROMPTS_SHA=""
PY_FOR_HASH="${PYTHON:-python3}"
if command -v "$PY_FOR_HASH" >/dev/null 2>&1; then
    hash_out="$("$PY_FOR_HASH" - "$ROOT" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from core.build_info import tree_sha256
from core.paths import SKILL_BASE_DIR, PROMPTS_DIR

print(tree_sha256(SKILL_BASE_DIR), tree_sha256(PROMPTS_DIR))
PY
)" || hash_out=""
    if [ -n "${hash_out:-}" ]; then
        SKILLS_SHA="${hash_out%% *}"
        PROMPTS_SHA="${hash_out##* }"
    fi
fi

cat > "$OUT_DIR/MANIFEST.txt" <<EOF
江淮涂装车间工艺质量分析平台 —— 离线镜像包
============================================================
镜像名        : ${IMAGE}
版本          : ${VERSION}
完整 tag      : ${TAG}
目标平台      : linux/arm64（aarch64 / 麒麟 V10 SP1-SP3）
构建时间(UTC) : $(date -u '+%Y-%m-%dT%H:%M:%SZ')
构建主机      : $(uname -srm)
skills 指纹   : ${SKILLS_SHA:-未计算}
prompts 指纹  : ${PROMPTS_SHA:-未计算}

镜像大小      : $(docker inspect --format '{{.Size}}' "$TAG" | awk '{printf "%.0f MB", $1/1024/1024}')
归档形式      : ${SHARD_DESC}
包总大小      : ${SIZE_HUMAN}

------------------------------------------------------------
现场部署顺序（root 账号，在解压后的目录内执行）
------------------------------------------------------------
  chmod +x ./*.sh
  sha256sum -c SHA256SUMS         # 校验归档完整性（缺片/损坏会在此暴露）
  cp .env.prod.example .env.prod && chmod 600 .env.prod
  vi .env.prod                    # 填数据库/时序库/图库/大模型地址与口令
  ./10_preflight.sh               # 体检：架构/磁盘/端口/compose
  ./20_load_and_start.sh          # 合并分片 → docker load → 启动 → 实时日志 → 等 /health
  # 启用容器内 TLS（证书放 docker/certs/，.env.prod 配 HTTPS_PORT/JAC_PUBLIC_ORIGIN/JAC_ALLOWED_HOSTS）：
  # docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d --no-build
  ./20_load_and_start.sh logs     # 随时再看启动日志（docker compose logs -f）
  ./30_verify.sh                  # 冒烟：/health?deep=1 + 首页 + 字典指纹
  ./40_collect_logs.sh            # 收集日志（logs/ + log/ + 控制台）→ diagnostics/
  tail -f logs/api-\$(date +%Y%m%d).log   # 直接看宿主机挂载出来的业务日志

------------------------------------------------------------
回滚
------------------------------------------------------------
  新旧两个版本包都保留，回滚 = docker compose down
    + 导入旧包（同 tag 会覆盖）
    + docker compose up -d
  .env.prod 一般不需要变。

------------------------------------------------------------
注意
------------------------------------------------------------
  * 分片必须**全部**下载完再合并，缺片时 gunzip 会报「unexpected end of file」。
  * 不要把本目录再套一层 tar.gz（分片已是 gzip 流，重复压缩没有收益）。
  * 数据库/时序库/图库/大模型均为远程服务，本包不含任何数据库。
EOF

ok "离线包已生成：${OUT_DIR}（${SIZE_HUMAN}，${SHARD_DESC}）"
printf '\n传输建议：直接拷整个目录（scp -r / rsync / U 盘），不要二次压缩\n'
printf '  scp -r %s user@10.120.x.x:/opt/\n' "$OUT_DIR"
