#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 目标虚机侧：加载镜像 + 启动服务
# =============================================================================
# 这个脚本在**目标虚机**上执行（由 deploy_to_vm.sh 通过 ssh 调用，
# 也可以在虚机上手工执行，二者完全等价，可重复执行）。
#
# 目录约定（缺一不可）：
#   <本脚本所在目录>/
#     docker-dist/huaxiang-mes-agent_YYYYMMDD.tar.gz(+.sha256)   # 镜像包
#     config/            # 含真实数据库口令 / api-key，只读挂载
#     .env               # LLM_KEY 等环境变量
#     .secrets/          # 可选
#     run_docker_container.sh
#     load_docker_image.sh
#
# 用法：
#   ./remote_start_service.sh                          # 自动挑 docker-dist/ 里最新的包，全流程
#   ./remote_start_service.sh docker-dist/xxx.tar.gz   # 指定包
#   ./remote_start_service.sh --load-only              # 只校验 + 加载镜像
#   ./remote_start_service.sh --start-only             # 只启动（镜像已加载过）
#   HOST_PORT=9000 ./remote_start_service.sh           # 换宿主端口
#   DB_PROFILE=production ./remote_start_service.sh    # 切换连生产库（本地库用 local）
#   ./remote_start_service.sh --db-profile production  # 同上（参数形式，推荐写进自己的 start.sh）
#   SKIP_SHA=1 ./remote_start_service.sh               # 跳过校验（不推荐）
#
# ⚠️ 注意：自己包一层 start.sh 时，写成
#       DB_PROFILE=production          ← 单独一行，只是普通 shell 变量，**不会传给子进程**
#       ./remote_start_service.sh ...
#    必须写成同一行 `DB_PROFILE=production ./remote_start_service.sh ...`，
#    或 `export DB_PROFILE=production`，或直接用 `--db-profile production`。
#
# 说明：
#   1) 启动逻辑完全复用 run_docker_container.sh（bind mount / 环境变量 / 健康检查），
#      这里只负责「校验 + docker load + 补齐 latest 标签」。
#   2) 目标机需要 SQL Server 可达；容器内 127.0.0.1 指向容器自身，
#      所以默认把 MES_DB_SERVER 改成 host.docker.internal（由 run 脚本处理）。
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

IMAGE_NAME="${IMAGE_NAME:-huaxiang-mes-agent}"
OUT_DIR="${OUT_DIR:-docker-dist}"
SKIP_SHA="${SKIP_SHA:-0}"

log()  { printf '\033[1;34m[remote]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[remote][warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[remote][error]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '2,37p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit "${1:-0}"
}

PKG=""
DO_LOAD=1
DO_START=1
PASS_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --load-only)    DO_START=0 ;;
        --start-only)   DO_LOAD=0 ;;
        --db-profile)   [[ -n "${2:-}" ]] || die "--db-profile 需要参数"
                        DB_PROFILE="$2"; PASS_ARGS+=(--db-profile "$2"); shift ;;
        --db-profile=*) DB_PROFILE="${1#*=}"; PASS_ARGS+=(--db-profile "${1#*=}") ;;
        -h|--help)      usage 0 ;;
        -*)             die "未知参数：$1（-h 查看用法）" ;;
        *)              [[ -z "${PKG}" ]] || die "只能指定一个镜像包"; PKG="$1" ;;
    esac
    shift
done

# 兜底：环境变量没传进来（常见于自己写的 start.sh 里分行赋值），但同目录有
# .db_profile 文件时按文件走，省得每次手动 export。
if [[ -z "${DB_PROFILE:-}" && -f .db_profile ]]; then
    DB_PROFILE="$(tr -d '[:space:]' < .db_profile)"
    PASS_ARGS+=(--db-profile "${DB_PROFILE}")
fi

# ---------------------------------------------------------------------------
# 0. 预检
# ---------------------------------------------------------------------------
command -v docker >/dev/null 2>&1 || die "目标机未安装 docker（System has not been booted with systemd / docker 未安装）"
docker info >/dev/null 2>&1 || die "docker 守护进程不可用或无权限（试试 sudo usermod -aG docker \$USER 后重新登录）"
[[ -x ./run_docker_container.sh ]] || die "缺少可执行的 run_docker_container.sh（请用 deploy_to_vm.sh 重新上传）"

log "目标机架构：$(uname -m) ｜ Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
log "部署目录：${SCRIPT_DIR}"

# ---------------------------------------------------------------------------
# 1. 选包 + 校验
# ---------------------------------------------------------------------------
if [[ "${DO_LOAD}" == "1" ]]; then
    if [[ -z "${PKG}" ]]; then
        PKG="$(ls -1t "${OUT_DIR}"/*.tar.gz 2>/dev/null | head -n1 || true)"
        [[ -n "${PKG}" ]] || die "${OUT_DIR}/ 下没有 *.tar.gz，请先把镜像包上传到该目录"
        log "未指定安装包，自动选择最新：${PKG}"
    fi
    [[ -f "${PKG}" ]] || die "镜像包不存在：${PKG}"

    if [[ -f "${PKG}.sha256" && "${SKIP_SHA}" != "1" ]]; then
        log "校验 SHA256…"
        ( cd "$(dirname "${PKG}")" && sha256sum -c "$(basename "${PKG}").sha256" ) \
            || die "校验失败：压缩包在传输中损坏，请重新上传"
    else
        warn "跳过 SHA256 校验（无 .sha256 或 SKIP_SHA=1）"
    fi

    # 磁盘空间：解包后 ≈ 压缩包的 4~5 倍
    AVAIL_KB=$(df -Pk "$(docker info --format '{{.DockerRootDir}}')" | awk 'NR==2{print $4}')
    PKG_KB=$(du -k "${PKG}" | awk '{print $1}')
    NEED_KB=$(( PKG_KB * 5 ))
    log "Docker 可用磁盘 $(( AVAIL_KB / 1024 / 1024 )) GB，预计需要 $(( NEED_KB / 1024 / 1024 )) GB"
    (( AVAIL_KB > NEED_KB )) || die "磁盘空间不足（docker 根目录），请先清理 docker system prune -a"

    # -----------------------------------------------------------------------
    # 2. 加载镜像
    # -----------------------------------------------------------------------
    log "加载镜像（docker load，约 1~3 分钟）…"
    LOAD_TS=$(date +%s)
    docker load -i "${PKG}"
    log "加载完成，耗时 $(( $(date +%s) - LOAD_TS ))s"
fi

# ---------------------------------------------------------------------------
# 3. 补齐 latest 标签（docker save 通常已包含，这里做兜底）
# ---------------------------------------------------------------------------
if ! docker image inspect "${IMAGE_NAME}:latest" >/dev/null 2>&1; then
    NEWEST="$(docker images --format '{{.Repository}}:{{.Tag}}' "${IMAGE_NAME}" \
              | grep -v ':latest$' | head -n1 || true)"
    [[ -n "${NEWEST}" ]] || die "未找到 ${IMAGE_NAME} 的任何标签，镜像加载可能失败"
    log "补打 latest 标签：${NEWEST} → ${IMAGE_NAME}:latest"
    docker tag "${NEWEST}" "${IMAGE_NAME}:latest"
fi

log "当前镜像："
docker images --format 'table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}\t{{.CreatedSince}}' \
    | awk 'NR==1 || $1 ~ /'"${IMAGE_NAME//\//\\/}"'/'

[[ "${DO_START}" == "1" ]] || { log "仅加载模式，跳过启动"; exit 0; }

# ---------------------------------------------------------------------------
# 4. 启动（复用 run_docker_container.sh）
# ---------------------------------------------------------------------------
log "启动服务（HOST_PORT=${HOST_PORT:-8080}，DB_PROFILE=${DB_PROFILE:-<镜像内置默认>}）…"
if [[ -z "${DB_PROFILE:-}" ]]; then
    warn "未指定数据库标记位：容器会沿用镜像 ENV 里的 MES_DB_PROFILE（=local）"
    warn "  切生产：DB_PROFILE=production ./remote_start_service.sh"
    warn "  或      ./remote_start_service.sh --db-profile production"
    warn "  （分行写 DB_PROFILE=production 不 export 是无效的）"
fi
exec ./run_docker_container.sh "${PASS_ARGS[@]}"
