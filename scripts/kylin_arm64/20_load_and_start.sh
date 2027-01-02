#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 20 · 目标机导入镜像并启动
#
# 在**目标机**（麒麟 V10 aarch64）部署目录内执行：
#   ./20_load_and_start.sh
#
# 做四件事：
#   1. 校验归档 SHA256 并合并成单个 tar.gz
#   2. docker load 导入镜像，断言 tag 与 compose 一致
#   3. 校验 .env.prod（占位符/空口令直接拦下）
#   4. docker compose up -d，**实时打印启动日志**，并轮询 /health
#
# 子命令：
#   ./20_load_and_start.sh          导入 + 启动（默认）
#   ./20_load_and_start.sh logs     跟踪容器日志（Ctrl-C 退出，不影响服务）
#   ./20_load_and_start.sh status   compose ps + 最近 40 行日志（一屏看完）
#
# 幂等：可重复执行。同 tag 已存在时会先删旧镜像再导入。
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

IMAGE="${JAC_IMAGE:-jac-paint}"
VERSION="${JAC_VERSION:-1.0.0}"
TAG="${IMAGE}:${VERSION}"
# 对外端口优先级：shell 环境 > .env.prod > 5176（真正的解析在下面资产检查之后）
APP_PORT="${APP_PORT:-}"
# 启动后持续打印容器日志的额外秒数（默认等到 /health 就绪后再跟 10s）
LOG_TAIL_SECONDS="${LOG_TAIL_SECONDS:-10}"
WORK="$DIR/.load-tmp"

log()  { printf '\n\033[1;34m[load]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[fail]\033[0m %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null || die "未安装 docker"

# ── 子命令：只看日志（不重启、不导入）──
case "${1:-}" in
    logs|log)
        [ -f docker-compose.yml ] || die "请在离线包解压后的目录内执行"
        shift || true
        printf '\033[1;34m[load]\033[0m 跟踪容器日志（Ctrl-C 退出，不影响服务）\n'
        exec docker compose logs -f --tail "${TAIL:-200}" --timestamps "$@"
        ;;
    status|ps)
        [ -f docker-compose.yml ] || die "请在离线包解压后的目录内执行"
        printf '\033[1;34m[load]\033[0m docker compose ps\n'
        docker compose ps
        printf '\n\033[1;34m[load]\033[0m 最近 40 行日志\n'
        docker compose logs --tail 40 --timestamps
        exit 0
        ;;
esac

# ── 0. 资产检查 ──
[ -f docker-compose.yml ] || die "缺少 docker-compose.yml（请在离线包解压后的目录内执行）"
# 离线包里的 .env.prod.example 已按生产环境填写完毕，缺 .env.prod 时直接生成
if [ ! -f .env.prod ]; then
    [ -f .env.prod.example ] \
        || die "缺少 .env.prod 与 .env.prod.example，无法确定连接信息"
    cp .env.prod.example .env.prod
    chmod 600 .env.prod
    ok ".env.prod 不存在，已由 .env.prod.example 自动生成"
fi
if grep -q 'PROD_CHANGE_ME' .env.prod; then
    die ".env.prod 里仍有 PROD_CHANGE_ME，请填写真实值（容器会以退出码 2 拒绝启动）"
fi

# compose 里的 ${APP_PORT} 变量插值**只认 shell 环境和 compose 目录下的 .env**，
# `env_file: .env.prod` 只把变量注入容器内部。所以现场把 APP_PORT 写在 .env.prod
# 里时必须在这里提到 shell 再 export，否则改端口"没生效"却查不出原因。
if [ -z "${APP_PORT:-}" ]; then
    _p="$(sed -n 's/^[[:space:]]*APP_PORT[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 \
          | tr -d '"'"'"' \r')"
    [ -n "$_p" ] && APP_PORT="$_p"
fi
APP_PORT="${APP_PORT:-5176}"
export APP_PORT

# split -d 产出 .part00/.part01…；单文件模式则直接是 xxx.tar.gz。
# 两种都要支持：现场若有同时存在，优先单文件 tar.gz（不需合并）。
mapfile -t PARTS < <(ls -1 image/*.part* 2>/dev/null | sort)
mapfile -t WHOLE < <(ls -1 image/*.tar.gz 2>/dev/null | sort)
if [ "${#WHOLE[@]}" -gt 0 ]; then
    [ "${#PARTS[@]}" -gt 0 ] && warn "image/ 下同时存在分片与整包，只使用整包 $(basename "${WHOLE[0]}")"
    PARTS=()
elif [ "${#PARTS[@]}" -eq 0 ]; then
    die "image/ 下没有任何归档（应为 *.tar.gz 或 *.part00 / *.part01 …）"
fi

# ── 1. 校验 + 合并 ──
# SHA256SUMS 是 02_export_tar.sh 在**包根**生成的，路径形如 image/xxx.part00，
# 所以这里必须在包根目录执行，不能 cd 到 image/ 里。
if [ -f SHA256SUMS ]; then
    log "校验归档完整性（$(wc -l < SHA256SUMS | tr -d ' ') 个文件）"
    sha256sum -c SHA256SUMS --status || die "校验失败：文件损坏或下载不全"
    ok "SHA256 全部匹配"
else
    warn "缺少 SHA256SUMS，跳过完整性校验"
fi

rm -rf "$WORK"; mkdir -p "$WORK"
TAR_GZ="$WORK/${IMAGE}-${VERSION}-linux-arm64.tar.gz"

if [ "${#WHOLE[@]}" -gt 0 ]; then
    TAR_GZ="${WHOLE[0]}"
    log "使用整包 $(basename "$TAR_GZ")（$(du -h "$TAR_GZ" | awk '{print $1}')）"
else
    log "合并 ${#PARTS[@]} 个分片 → $(basename "$TAR_GZ")"
    cat "${PARTS[@]}" > "$TAR_GZ"

    if ! gzip -t "$TAR_GZ" 2>/dev/null; then
        die "合并后的 gz 流校验失败（常见原因：缺分片 / 分片顺序错乱）"
    fi
    ok "合并完成（$(du -h "$TAR_GZ" | awk '{print $1}')）"
fi

# ── 2. 导入 ──
if docker image inspect "$TAG" >/dev/null 2>&1; then
    log "本机已存在 ${TAG}，先删除旧镜像再导入"
    # 旧镜像可能仍被运行中的容器占用：先停服务
    docker compose down --remove-orphans >/dev/null 2>&1 || true
    docker rmi -f "$TAG" >/dev/null 2>&1 || true
fi

log "docker load（约 1–3 分钟）"
docker load -i "$TAR_GZ" | tee "$WORK/load.log"

REPO_TAG="$(awk -F'Loaded image: ' '/Loaded image: /{print $2; exit}' "$WORK/load.log" | tr -d '\r')"
[ -n "$REPO_TAG" ] || die "docker load 输出里没有 'Loaded image'，检查 tar 是否完整"
if [ "$REPO_TAG" != "$TAG" ]; then
    warn "导入的 tag 是 ${REPO_TAG}，与期望 ${TAG} 不一致"
    warn "compose 会按 tag 找镜像，将用 JAC_IMAGE=${REPO_TAG} 覆盖"
    export JAC_IMAGE="$REPO_TAG"
fi

ARCH="$(docker inspect --format '{{.Architecture}}' "${JAC_IMAGE:-$TAG}")"
[ "$ARCH" = "arm64" ] || die "导入的镜像架构是 ${ARCH}，不是 arm64"
ok "镜像已导入：${JAC_IMAGE:-$TAG}（linux/${ARCH}）"

# ── 3. 目录与权限 ──
log "准备数据卷目录"
mkdir -p runtime/data runtime/work runtime/logs audit-logs
chown -R 10001:10001 runtime audit-logs
chmod 750 runtime runtime/data runtime/work runtime/logs audit-logs
ok "runtime/ 与 audit-logs/ 就绪（应用代码只读，运行目录 750）"

# ── 4. 启动 ──
log "docker compose up -d"
docker compose up -d --no-build

# 启动日志直接在终端刷出来：
#   --follow 让日志边写边打，由后台 pid 控制，前台继续跑 /health 轮询；
#   就绪（或失败）后用 LOG_TAIL_SECONDS 再跟一段时间，然后只 kill 掉这个
#   日志进程 —— 不碰容器本身。
LOG_FILE="$WORK/startup.log"
log "启动日志（实时，同时保存到 ${LOG_FILE}）："
docker compose logs -f --tail 0 --timestamps 2>&1 | tee -a "$LOG_FILE" &
LOG_PID=$!
stop_log() {
    kill "$LOG_PID" 2>/dev/null || true
    wait "$LOG_PID" 2>/dev/null || true
}
trap 'stop_log' EXIT

# ── 5. 等 /health（期间日志持续滚动）──
URL="http://127.0.0.1:${APP_PORT}/health"
log "等待就绪：${URL}（最多 240s）"
ready=0
for i in $(seq 1 120); do
    if curl -fsS --max-time 3 "$URL" >/dev/null 2>&1; then ready=1; break; fi
    if ! docker compose ps --status running --quiet 2>/dev/null | grep -q .; then
        sleep 2; stop_log
        printf '\n'
        die "容器已退出，最后 60 行日志：\n$(docker compose logs --tail 60 --timestamps 2>&1)"
    fi
    sleep 2
    if [ $((i % 15)) -eq 0 ]; then printf '.'; fi
done
printf '\n'

if [ "$ready" -ne 1 ]; then
    stop_log
    printf '\n\033[1;31m[fail]\033[0m 240s 内 /health 未就绪，最后 80 行日志：\n'
    docker compose logs --tail 80 --timestamps 2>&1
    exit 1
fi

ok "服务已就绪：http://<本机IP>:${APP_PORT}/"
log "继续跟踪 ${LOG_TAIL_SECONDS}s 启动日志后退出（只要日志可重跑 ./20_load_and_start.sh logs）"
sleep "$LOG_TAIL_SECONDS"
stop_log

echo
log "本次启动日志已存档：${LOG_FILE}"
printf '\n常用命令：\n'
printf '  ./20_load_and_start.sh logs           # 实时跟踪日志（Ctrl-C 退出）\n'
printf '  ./20_load_and_start.sh status         # 一屏看状态 + 最近日志\n'
printf '  tail -f logs/api-$(date +%%Y%%m%%d).log  # 直接看挂载出来的业务日志\n'
printf '  ./40_collect_logs.sh                  # 收集日志 → diagnostics/*.tar.gz\n'
printf '  docker compose logs -f --tail 100     # 同上（原生命令）\n'
printf '  docker compose restart                # 重启\n'
printf '  docker compose down                   # 停止\n'
printf '  ./30_verify.sh                        # 冒烟验证\n'

# 保留日志，只清理临时合并产物
rm -f "$WORK"/*.tar.gz 2>/dev/null || true
