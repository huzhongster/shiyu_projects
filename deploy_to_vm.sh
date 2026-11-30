#!/usr/bin/env bash
# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 一键部署到其他虚机
# =============================================================================
# 在**构建机**上执行：上传镜像包 + 运行期配置 → 目标机校验 → docker load → 启动服务。
#
# 用法：
#   ./deploy_to_vm.sh root@192.168.1.50
#   ./deploy_to_vm.sh ops@10.0.0.21 -p 2222 --host-port 9000
#   ./deploy_to_vm.sh root@10.0.0.21 --dir /opt/huaxiang-mes-agent --db-host 10.0.0.9
#   ./deploy_to_vm.sh root@10.0.0.21 --skip-image      # 镜像已在虚机上，只同步配置并启动
#   ./deploy_to_vm.sh root@10.0.0.21 --db-profile production   # 启动时连生产库
#   ./deploy_to_vm.sh --bundle                         # 不打远端，只生成可手工拷贝的交付目录
#
# 参数：
#   <user@host>            目标虚机（--bundle 时可省略）
#   -p, --port N           ssh 端口，默认 22
#   -d, --dir PATH         目标机部署目录，默认 ~/huaxiang-mes-agent
#   -f, --file PATH        指定镜像包，默认 docker-dist/ 下最新的 *.tar.gz
#       --host-port N      目标机对外端口，默认 8080
#       --db-host HOST     容器内使用的数据库地址，默认 host.docker.internal
#       --db-profile NAME  数据库环境标记位 local|production，默认继承镜像（local）
#       --tag TAG          镜像标签，默认 latest
#       --skip-image       跳过镜像上传与加载（只同步配置 + 启动）
#       --no-env           不上传 .env（目标机已有）
#       --no-config        不上传 config/（目标机已有）
#       --keep-old         保留目标机旧的镜像包（默认删除，节省空间）
#       --sudo             目标机 docker 需要 sudo
#       --bundle           只生成交付目录 docker-dist/huaxiang-deploy-<日期>/，不连远端
#   -h, --help             帮助
#
# 环境变量：SSH_KEY（私钥路径）、SSH_OPTS（额外 ssh 参数）
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

IMAGE_NAME="${IMAGE_NAME:-huaxiang-mes-agent}"

REMOTE=""
SSH_PORT=22
REMOTE_DIR="huaxiang-mes-agent"
PKG_FILE=""
HOST_PORT=8080
DB_HOST="host.docker.internal"
DB_PROFILE=""
IMAGE_TAG="latest"
SKIP_IMAGE=0
SEND_ENV=1
SEND_CONFIG=1
KEEP_OLD=0
USE_SUDO=0
BUNDLE_ONLY=0

log()  { printf '\033[1;32m[deploy]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[deploy][warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[deploy][error]\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '2,36p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        -p|--port)     SSH_PORT="$2"; shift 2 ;;
        -d|--dir)      REMOTE_DIR="$2"; shift 2 ;;
        -f|--file)     PKG_FILE="$2"; shift 2 ;;
        --host-port)   HOST_PORT="$2"; shift 2 ;;
        --db-host)     DB_HOST="$2"; shift 2 ;;
        --db-profile)  DB_PROFILE="$2"; shift 2 ;;
        --tag)         IMAGE_TAG="$2"; shift 2 ;;
        --skip-image)  SKIP_IMAGE=1; shift ;;
        --no-env)      SEND_ENV=0; shift ;;
        --no-config)   SEND_CONFIG=0; shift ;;
        --keep-old)    KEEP_OLD=1; shift ;;
        --sudo)        USE_SUDO=1; shift ;;
        --bundle)      BUNDLE_ONLY=1; shift ;;
        -h|--help)     usage 0 ;;
        -*)            die "未知参数：$1（-h 查看用法）" ;;
        *)             [[ -z "${REMOTE}" ]] || die "只能指定一个目标主机"; REMOTE="$1"; shift ;;
    esac
done

[[ "${BUNDLE_ONLY}" == "1" || -n "${REMOTE}" ]] || usage 1

# ---------------------------------------------------------------------------
# 1. 找到镜像包并本地校验
# ---------------------------------------------------------------------------
if [[ -z "${PKG_FILE}" ]]; then
    PKG_FILE="$(ls -1t docker-dist/*.tar.gz 2>/dev/null | head -n1 || true)"
    [[ -n "${PKG_FILE}" ]] || die "docker-dist/ 下没有 *.tar.gz，请先执行 ./build_docker_image.sh + ./export_docker_image.sh"
fi
[[ -f "${PKG_FILE}" ]] || die "镜像包不存在：${PKG_FILE}"
PKG_NAME="$(basename "${PKG_FILE}")"
PKG_SIZE="$(du -h "${PKG_FILE}" | awk '{print $1}')"
log "镜像包：${PKG_FILE}（${PKG_SIZE}）"

if [[ -f "${PKG_FILE}.sha256" && "${SKIP_IMAGE}" == "0" ]]; then
    log "本地校验 SHA256…"
    ( cd "$(dirname "${PKG_FILE}")" && sha256sum -c "${PKG_NAME}.sha256" ) || die "本地镜像包已损坏"
fi

# 需要随包上传的运行期文件（含真实口令，镜像里没有，必须单独同步）
PAYLOAD=()
[[ "${SEND_ENV}" == "1" && -f .env ]] && PAYLOAD+=(.env)
[[ "${SEND_CONFIG}" == "1" && -d config ]] && PAYLOAD+=(config)
[[ -d .secrets ]] && PAYLOAD+=(.secrets)
for f in run_docker_container.sh load_docker_image.sh remote_start_service.sh docker-compose.yml; do
    [[ -f "${f}" ]] && PAYLOAD+=("${f}")
done
[[ ${#PAYLOAD[@]} -gt 0 ]] || die "没有可上传的运行期文件"

# ---------------------------------------------------------------------------
# 2. --bundle：生成可手工拷贝（WinSCP / U 盘）的交付目录
# ---------------------------------------------------------------------------
if [[ "${BUNDLE_ONLY}" == "1" ]]; then
    BUNDLE_DIR="docker-dist/huaxiang-deploy-$(date +%Y%m%d)"
    log "生成交付目录：${BUNDLE_DIR}"
    rm -rf "${BUNDLE_DIR}"
    mkdir -p "${BUNDLE_DIR}/docker-dist"
    # 硬链接代替复制：同一文件系统下不额外占 580MB；失败则退回普通复制
    cp -l "${PKG_FILE}" "${BUNDLE_DIR}/docker-dist/" 2>/dev/null \
        || cp -f "${PKG_FILE}" "${BUNDLE_DIR}/docker-dist/"
    [[ -f "${PKG_FILE}.sha256" ]] && cp -f "${PKG_FILE}.sha256" "${BUNDLE_DIR}/docker-dist/"
    cp -rf "${PAYLOAD[@]}" "${BUNDLE_DIR}/"
    chmod +x "${BUNDLE_DIR}"/*.sh 2>/dev/null || true
    cat > "${BUNDLE_DIR}/README-部署说明.txt" <<EOF
华翔 · 峰梅 MES 数据智能体 —— 离线交付包
生成时间：$(date '+%F %T')

一、把这个目录整个拷到目标虚机（例如 /root/huaxiang-mes-agent）
二、目标机执行：
      cd /root/huaxiang-mes-agent
      chmod +x ./*.sh
      ./remote_start_service.sh
三、浏览器访问 http://<虚机IP>:${HOST_PORT}/

常见参数：
      HOST_PORT=9000 ./remote_start_service.sh     # 换端口
      DB_PROFILE=production ./remote_start_service.sh   # 连生产库（默认 local）
      ./remote_start_service.sh --load-only        # 只导入镜像
      ./remote_start_service.sh --start-only       # 只启动

数据库环境切换：
  config/db_config.json 里的 profiles 块存了 local / production 两套 server+port，
  用标记位切换，不用改文件：
      DB_PROFILE=production ./remote_start_service.sh
  启动完成会打印「生效数据库：profile=… server=…」，或随时查 /health 的 db 段。

注意：
  * 镜像为 linux/${PLATFORM:-amd64}，目标机需 x86_64 + 已安装 Docker 20.10+；
  * ⚠️ 本镜像已内置 config/db_config.json、llm_config.json、notify_config.json，
    里面有真实数据库口令和 LLM api-key；镜像 tar.gz 不加密，任何人拿到都能读出，
    请走内网 / 加密介质流转，勿上传公网网盘或代码仓库；
  * 目标机上的 config/ 以只读卷挂载，会覆盖镜像内的同名文件，改配置只需改这里再重启；
  * 数据库（SQL Server）不在容器内，虚机需能访问 config/db_config.json 里的地址。
EOF
    log "交付包就绪：$(du -sh "${BUNDLE_DIR}" | awk '{print $1}')"
    ls -1 "${BUNDLE_DIR}"
    exit 0
fi

# ---------------------------------------------------------------------------
# 3. ssh/scp 基础命令
# ---------------------------------------------------------------------------
SSH_OPTS_ARR=(-o BatchMode=no -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new)
[[ -n "${SSH_KEY:-}" ]] && SSH_OPTS_ARR+=(-i "${SSH_KEY}")
[[ -n "${SSH_OPTS:-}" ]] && SSH_OPTS_ARR+=(${SSH_OPTS})

rsh() { ssh -T "${SSH_OPTS_ARR[@]}" -p "${SSH_PORT}" "${REMOTE}" "$@"; }

log "检查到 ${REMOTE} 的连通性…"
rsh 'true' || die "ssh 连接失败：${REMOTE}:${SSH_PORT}（检查网络 / 免密登录 / 端口）"

REMOTE_HOME="$(rsh 'printf %s "$HOME"')"
[[ "${REMOTE_DIR}" == /* ]] || REMOTE_DIR="${REMOTE_HOME}/${REMOTE_DIR}"
log "目标目录：${REMOTE}:${REMOTE_DIR}"

# ---------------------------------------------------------------------------
# 4. 目标机预检：docker / 权限 / 架构 / 磁盘
# ---------------------------------------------------------------------------
rsh 'command -v docker >/dev/null 2>&1' \
    || die "目标机未安装 docker，请先安装（Debian/Ubuntu: apt install -y docker.io）"

DOCKER_CMD="docker"
if ! rsh 'docker info >/dev/null 2>&1'; then
    if rsh 'sudo -n docker info >/dev/null 2>&1'; then
        warn "目标机当前用户无 docker 权限，改用 sudo"
        USE_SUDO=1
        DOCKER_CMD="sudo -n docker"
    else
        die "目标机 docker 不可用或无权限：请执行 sudo usermod -aG docker \$USER 后重新登录，或加 --sudo"
    fi
elif [[ "${USE_SUDO}" == "1" ]]; then
    DOCKER_CMD="sudo -n docker"
fi

REMOTE_ARCH="$(rsh 'uname -m')"
case "${REMOTE_ARCH}" in
    x86_64|amd64) : ;;
    aarch64|arm64)
        [[ "${REMOTE_ARCH_OK:-0}" == "1" ]] || die "目标机是 ${REMOTE_ARCH}，而镜像为 amd64；请用 PLATFORM=linux/arm64 重新构建（或设置 REMOTE_ARCH_OK=1 强制尝试）" ;;
    *) warn "未识别的目标机架构：${REMOTE_ARCH}，继续尝试" ;;
esac

log "预检通过：$(rsh "printf '%s | %s' \"\$(uname -m)\" \"\$(${DOCKER_CMD} version --format '{{.Server.Version}}')\"")"

# ---------------------------------------------------------------------------
# 5. 建目录 + 上传运行期文件（小文件走 tar over ssh）
# ---------------------------------------------------------------------------
rsh "mkdir -p '${REMOTE_DIR}/docker-dist'"
log "上传运行期配置：${PAYLOAD[*]}"
tar -czf - "${PAYLOAD[@]}" | rsh "tar -xzf - -C '${REMOTE_DIR}' && chmod +x '${REMOTE_DIR}'/*.sh 2>/dev/null || true"

# ---------------------------------------------------------------------------
# 6. 上传镜像包（大文件，优先 rsync 断点续传）
# ---------------------------------------------------------------------------
if [[ "${SKIP_IMAGE}" == "1" ]]; then
    warn "跳过镜像上传与加载（--skip-image）"
else
    log "上传镜像包 ${PKG_NAME}（${PKG_SIZE}，视带宽 1~20 分钟）…"
    UP_TS=$(date +%s)
    if command -v rsync >/dev/null 2>&1 && rsh 'command -v rsync >/dev/null 2>&1'; then
        log "使用 rsync（支持断点续传）"
        rsync -av --partial --inplace --progress \
            -e "ssh ${SSH_OPTS_ARR[*]} -p ${SSH_PORT}" \
            "${PKG_FILE}" ${PKG_FILE}.sha256 "${REMOTE}:${REMOTE_DIR}/docker-dist/"
    else
        log "使用 scp（目标机无 rsync 或本地无 rsync）"
        scp -P "${SSH_PORT}" "${SSH_OPTS_ARR[@]}" "${PKG_FILE}" ${PKG_FILE}.sha256 \
            "${REMOTE}:${REMOTE_DIR}/docker-dist/"
    fi
    log "上传完成，耗时 $(( ($(date +%s) - UP_TS) / 60 ))m$(( ($(date +%s) - UP_TS) % 60 ))s"
fi

# ---------------------------------------------------------------------------
# 7. 目标机：校验 → 加载 → 启动
# ---------------------------------------------------------------------------
RUN_PREFIX=""
[[ "${DOCKER_CMD}" != "docker" ]] && RUN_PREFIX="sudo -n "

START_ARGS=""
[[ "${SKIP_IMAGE}" == "1" ]] && START_ARGS="--start-only"
[[ "${KEEP_OLD}" == "0" ]] && CLEANUP="find '${REMOTE_DIR}/docker-dist' -maxdepth 1 -name '*.tar.gz*' ! -name '${PKG_NAME}*' -delete 2>/dev/null || true"

log "开始目标机部署（加载镜像 + 启动服务）…"
rsh "set -e; \
     cd '${REMOTE_DIR}'; \
     export HOST_PORT='${HOST_PORT}'; \
     export DB_HOST_FOR_CONTAINER='${DB_HOST}'; \
     export DB_PROFILE='${DB_PROFILE}'; \
     export IMAGE_NAME='${IMAGE_NAME}'; \
     export IMAGE_TAG='${IMAGE_TAG}'; \
     ${RUN_PREFIX}bash ./remote_start_service.sh ${START_ARGS}; \
     ${CLEANUP:-true}"

# ---------------------------------------------------------------------------
# 8. 结果
# ---------------------------------------------------------------------------
VM_HOST="${REMOTE#*@}"; VM_HOST="${VM_HOST%%:*}"
log "部署完成 ✔"
log "  前端      http://${VM_HOST}:${HOST_PORT}/"
log "  API 文档  http://${VM_HOST}:${HOST_PORT}/docs"
log "  健康检查  http://${VM_HOST}:${HOST_PORT}/health"
log "  查看日志  ssh -p ${SSH_PORT} ${REMOTE} '${RUN_PREFIX}docker logs -f ${IMAGE_NAME}'"
log "  停止服务  ssh -p ${SSH_PORT} ${REMOTE} '${RUN_PREFIX}docker rm -f ${IMAGE_NAME}'"
