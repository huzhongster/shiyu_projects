#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 启动容器
# =============================================================================
# 用法：
#   ./run_docker_container.sh                 # 宿主 8080 → 容器 80，数据库标记位用镜像默认（local）
#   HOST_PORT=9000 ./run_docker_container.sh
#   DB_PROFILE=production ./run_docker_container.sh   # 切生产库（profiles.production 的远程 IP）
#   ./run_docker_container.sh --db-profile production # 同上（参数形式，不受 export 影响）
#   DB_PROFILE=local ./run_docker_container.sh        # 切本地库（自动映射 host.docker.internal）
#
# 设计说明：
#   * 只映射 80（Nginx），8021 仅容器内可达，避免绕过反代直连后端；
#   * .env 以 --env-file 注入；config/*.json 目前也打进镜像（挂载会覆盖镜像内版本）；
#   * host.docker.internal 让容器能访问宿主上的 SQL Server（config/db_config.json 里是 127.0.0.1）；
#   * data/log/tmp/conversation_history/.secrets/config 全部 bind mount，容器重建不丢数据；
#   * .secrets 与 config 以只读方式挂载（里面是数据库口令 / api-key）。
#     注意：config/*.json 已打进镜像；若镜像是不带凭据的版本，则**必须**靠这个挂载提供，
#     否则容器会退回环境变量 / 内置默认值。
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

IMAGE_NAME="${IMAGE_NAME:-huaxiang-mes-agent}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
CONTAINER_NAME="${CONTAINER_NAME:-huaxiang-mes-agent}"
HOST_PORT="${HOST_PORT:-8080}"
DB_HOST_FOR_CONTAINER="${DB_HOST_FOR_CONTAINER:-host.docker.internal}"
RESTART_POLICY="${RESTART_POLICY:-unless-stopped}"

# ---- 参数 ----------------------------------------------------------------
# --db-profile NAME 与 DB_PROFILE 环境变量等价，但不受「忘了 export」影响。
while [[ $# -gt 0 ]]; do
    case "$1" in
        --db-profile)   [[ -n "${2:-}" ]] || { printf '\033[1;31m[run][error]\033[0m --db-profile 需要参数\n' >&2; exit 1; }
                        DB_PROFILE="$2"; shift 2 ;;
        --db-profile=*) DB_PROFILE="${1#*=}"; shift ;;
        -h|--help)      sed -n '3,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)              printf '\033[1;31m[run][error]\033[0m 未知参数：%s（-h 查看用法）\n' "$1" >&2; exit 1 ;;
    esac
done

# 数据库环境标记位：留空 = 继承镜像里烧入的默认值（Dockerfile ARG DB_PROFILE，默认 local）。
# 标记位只决定 config/db_config.json 的 profiles[profile] 里那套 server/port 生效。
DB_PROFILE_LC="$(printf '%s' "${DB_PROFILE:-}" | tr '[:upper:]' '[:lower:]')"
case "${DB_PROFILE_LC}" in
    prod|prd|product) DB_PROFILE_LC="production" ;;
esac

log()  { printf '\033[1;34m[run]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[run][warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[run][error]\033[0m %s\n' "$*" >&2; exit 1; }

docker image inspect "${IMAGE_NAME}:${IMAGE_TAG}" >/dev/null 2>&1 \
    || die "镜像不存在：${IMAGE_NAME}:${IMAGE_TAG}（先 build 或 load）"

[[ -f .env ]] || warn "未找到 .env：LLM_API_KEY 等将使用默认值，/chat 可能不可用"

# 宿主端口占用检查
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${HOST_PORT}\$"; then
    die "宿主端口 ${HOST_PORT} 已被占用，请用 HOST_PORT=xxxx ./run_docker_container.sh 换一个"
fi

# 运行期目录（挂载源不存在时 Docker 会建成 root:root，先建好更可控）
mkdir -p data log tmp conversation_history .secrets config frontend/dist

if docker ps -a --format '{{.Names}}' | grep -qx "${CONTAINER_NAME}"; then
    log "移除同名容器 ${CONTAINER_NAME}"
    docker rm -f "${CONTAINER_NAME}" >/dev/null
fi

ENV_ARGS=()
[[ -f .env ]] && ENV_ARGS+=(--env-file .env)

SECRET_ARGS=()
[[ -d .secrets ]] && SECRET_ARGS+=(-v "${SCRIPT_DIR}/.secrets:/app/.secrets:ro")

# config/ 里有真实口令与 api-key（已被 .dockerignore 排除，镜像里没有）。
# 只读挂载进去，以后改配置只需 restart，不用重新 build 镜像。
CONFIG_ARGS=()
if [[ -f config/db_config.json ]]; then
    CONFIG_ARGS+=(-v "${SCRIPT_DIR}/config:/app/config:ro")
else
    warn "未找到 config/db_config.json：容器将退回环境变量 / 内置默认配置"
fi

# ---- 数据库标记位 → 容器环境变量 -------------------------------------------
# 标记位只负责「选 profiles 里的哪一套 server/port」，凭据仍走原有链路。
DB_ENV_ARGS=()
if [[ -n "${DB_PROFILE_LC}" ]]; then
    DB_ENV_ARGS+=(-e "MES_DB_PROFILE=${DB_PROFILE_LC}")
    log "数据库标记位：DB_PROFILE=${DB_PROFILE_LC}"
else
    # 留空 → 容器继承镜像 ENV 里的 MES_DB_PROFILE（构建时的 DB_PROFILE，通常 local）。
    warn "未指定数据库标记位：沿用镜像内置默认值（见下方「生效数据库」的 profile）"
    warn "  要切换请显式指定：DB_PROFILE=production ./run_docker_container.sh"
    warn "  （在脚本里分行写 DB_PROFILE=production 而不 export，子进程收不到）"
fi
case "${DB_PROFILE_LC}" in
    ""|local)
        # 本地库跑在宿主机/内网；容器里的 127.0.0.1 是容器自己，必须改写。
        DB_ENV_ARGS+=(-e "MES_DB_SERVER=${DB_HOST_FOR_CONTAINER}")
        ;;
    production)
        # 生产 profile 自带远程 IP。这里**绝不能**再注入 MES_DB_SERVER：
        # 环境变量优先级最高，会把 profiles.production.server 压掉。
        ;;
    *)
        warn "未知 DB_PROFILE=${DB_PROFILE_LC}：按配置文件顶层 server 处理（/health 会标 profile_known=false）"
        ;;
esac

# 隐蔽的坑：.env 里若写死了 MES_DB_SERVER/PORT，会经 --env-file 压掉 profile 块。
if [[ -n "${DB_PROFILE_LC}" && -f .env ]] && grep -qE '^[[:space:]]*MES_DB_(SERVER|PORT)=' .env; then
    warn ".env 里有 MES_DB_SERVER/MES_DB_PORT：环境变量优先级最高，会覆盖 profile=${DB_PROFILE_LC} 的地址"
fi

log "启动 ${CONTAINER_NAME}：宿主 ${HOST_PORT} → 容器 80（API 在 /api、/chat、/health）"
docker run -d \
    --name "${CONTAINER_NAME}" \
    --restart "${RESTART_POLICY}" \
    -p "${HOST_PORT}:80" \
    "${ENV_ARGS[@]}" \
    -e "TZ=Asia/Shanghai" \
    -e "MES_HOST=0.0.0.0" \
    -e "MES_PORT=8021" \
    "${DB_ENV_ARGS[@]}" \
    --add-host "host.docker.internal:host-gateway" \
    -v "${SCRIPT_DIR}/data:/app/data" \
    -v "${SCRIPT_DIR}/log:/app/log" \
    -v "${SCRIPT_DIR}/tmp:/app/tmp" \
    -v "${SCRIPT_DIR}/conversation_history:/app/conversation_history" \
    "${CONFIG_ARGS[@]}" \
    "${SECRET_ARGS[@]}" \
    "${IMAGE_NAME}:${IMAGE_TAG}" >/dev/null

# ---- 等待健康检查 ----------------------------------------------------------
log "等待服务就绪（最长 120s）…"
HEALTHY=0
for _ in $(seq 1 60); do
    if docker inspect --format '{{.State.Health.Status}}' "${CONTAINER_NAME}" 2>/dev/null | grep -q healthy; then
        HEALTHY=1; break
    fi
    if ! docker inspect --format '{{.State.Running}}' "${CONTAINER_NAME}" 2>/dev/null | grep -q true; then
        warn "容器已退出，日志如下："
        docker logs --tail 60 "${CONTAINER_NAME}" || true
        exit 1
    fi
    sleep 2
done

if [[ "${HEALTHY}" == "1" ]]; then
    log "服务健康 ✔"
    # 把实际生效的数据库目标打出来：切错环境（以为连生产其实是本地）当场可见。
    DB_SUMMARY="$(docker exec "${CONTAINER_NAME}" python -c '
import json, urllib.request
db = json.load(urllib.request.urlopen("http://127.0.0.1/health", timeout=5))["db"]
print("profile=%s(%s,known=%s) server=%s:%s database=%s configured=%s" % (
    db.get("profile"), db.get("profile_source"), db.get("profile_known"),
    db.get("server"), db.get("port"), db.get("database"), db.get("configured"),
))
' 2>/dev/null)" && log "生效数据库：${DB_SUMMARY}" || warn "未能读取 /health 的 db 段（容器内 python 异常）"
else
    warn "健康检查尚未通过，可能仍在初始化。查看日志：docker logs -f ${CONTAINER_NAME}"
fi

log "访问地址："
log "  前端    http://<本机IP>:${HOST_PORT}/"
log "  API 文档 http://<本机IP>:${HOST_PORT}/docs"
log "  健康检查 http://<本机IP>:${HOST_PORT}/health"
log "查看日志： docker logs -f ${CONTAINER_NAME}"
log "进入容器： docker exec -it ${CONTAINER_NAME} bash"
