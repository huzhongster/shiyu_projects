#!/usr/bin/env bash
# =============================================================================
# start_mysql_docker.sh —— 离线导入 MySQL 镜像并启动服务（独立脚本，不依赖本仓库）
#
# 场景：麒麟 ARM 现场，无外网，只有 docker save 出来的 tar 包。
#       脚本自动 docker load，并按本项目 config/db_config.json 的口径启动 MySQL。
#
# 项目连接配置（与 config/db_config.json 一致，写死）：
#   host=127.0.0.1  port=3306  user=root  password=CHANGE_ME  charset=utf8mb4
#   业务库：jac_paint_mes（MES）、jac_paint_agent（归档）、jac_poc_mes（legacy）
#
# 用法：
#   ./start_mysql_docker.sh                 # 默认：加载 /root/mysql-8.0.36-el8-arm64.tar 并启动
#   ./start_mysql_docker.sh -t /path/x.tar  # 指定 tar 包
#   ./start_mysql_docker.sh -p 3311         # 指定宿主机端口（3306 被占用时）
#   ./start_mysql_docker.sh -b 0.0.0.0      # 指定宿主机绑定地址（默认仅本机 127.0.0.1）
#   MYSQL_BIND_ADDR=0.0.0.0 ./start_mysql_docker.sh   # 同上，也可用环境变量
#   ./start_mysql_docker.sh --status        # 查看状态
#   ./start_mysql_docker.sh --stop          # 停止（保留数据）
#   ./start_mysql_docker.sh --down          # 停止并删除容器（保留数据目录）
#   ./start_mysql_docker.sh --purge         # 停止、删除容器并删除数据目录（危险）
#   ./start_mysql_docker.sh --force-load    # 即使本地已有镜像也重新 docker load
#   ./start_mysql_docker.sh --force-arch    # 架构不匹配时仍尝试启动（需本机 binfmt/qemu）
# =============================================================================
set -euo pipefail

# ----------------------------- 可调参数（写死） ------------------------------
MYSQL_ROOT_PASSWORD="CHANGE_ME"          # 与 config/db_config.json 的 mysql.password 一致
MYSQL_PORT_DEFAULT="3306"             # 与 config/db_config.json 的 mysql.port 一致
# 宿主机绑定地址：默认只听回环，避免把演示口令 CHANGE_ME 的库暴露到网络上。
# 需要容器外/其他机器连接时用 -b 0.0.0.0 或 MYSQL_BIND_ADDR=0.0.0.0。
MYSQL_BIND_ADDR="${MYSQL_BIND_ADDR:-127.0.0.1}"
MYSQL_CHARSET="utf8mb4"
MYSQL_COLLATION="utf8mb4_general_ci"
MYSQL_TZ="Asia/Shanghai"
MYSQL_TIMEZONE_OFFSET="+08:00"

CONTAINER_NAME="jac-mysql"
IMAGE_TAR_DEFAULT="/root/mysql-8.0.36-el8-arm64.tar"
# tar 对应镜像的原始 tag（docker load 后自动带上；若对应不上则按架构回退匹配）
IMAGE_REF_DEFAULT="docker.1panel.live/library/mysql:8.0.36"
DATA_ROOT_DEFAULT="/data/jac-mysql"   # 数据目录根（data/ 与 initdb/ 子目录在其下）

# 需要自动创建的库（与 config/db_config.json 的 mysql / archive_mysql / legacy_mysql 对应）
DATABASES=("jac_paint_mes" "jac_paint_agent" "jac_poc_mes")

# --------------------------------- 变量 -------------------------------------
IMAGE_TAR="$IMAGE_TAR_DEFAULT"
IMAGE_REF="$IMAGE_REF_DEFAULT"
MYSQL_PORT="$MYSQL_PORT_DEFAULT"
DATA_ROOT="$DATA_ROOT_DEFAULT"
FORCE_LOAD=0
FORCE_ARCH=0
ACTION="up"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${LOG_DIR:-$ROOT_DIR/logs}"
LOG_FILE="${LOG_FILE:-$LOG_DIR/mysql-$(date +%Y%m%d).log}"
mkdir -p "$LOG_DIR" 2>/dev/null || true
_log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$LOG_FILE" 2>/dev/null || true; }

RED=$'\033[31m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; CYAN=$'\033[36m'; RESET=$'\033[0m'
log()  { printf '%s[INFO]%s %s\n'  "$CYAN"   "$RESET" "$*"; _log "[INFO] $*"; }
ok()   { printf '%s[ OK ]%s %s\n'  "$GREEN"  "$RESET" "$*"; _log "[ OK ] $*"; }
warn() { printf '%s[WARN]%s %s\n'  "$YELLOW" "$RESET" "$*"; _log "[WARN] $*"; }
die()  { printf '%s[FAIL]%s %s\n'  "$RED"    "$RESET" "$1" >&2; _log "[FAIL] $1"; exit "${2:-1}"; }

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/,""); print; next} NR>1 {exit}' "$0"; exit 0; }

# -------------------------------- 参数解析 ----------------------------------
while [[ $# -gt 0 ]]; do
  case "$1" in
    -t|--tar)         IMAGE_TAR="${2:?需要 tar 路径}"; shift 2 ;;
    -i|--image)       IMAGE_REF="${2:?需要镜像名}";   shift 2 ;;
    -p|--port)        MYSQL_PORT="${2:?需要端口}";    shift 2 ;;
    -b|--bind)        MYSQL_BIND_ADDR="${2:?需要绑定地址}"; shift 2 ;;
    -n|--name)        CONTAINER_NAME="${2:?需要容器名}"; shift 2 ;;
    -d|--data-dir)    DATA_ROOT="${2:?需要目录}";      shift 2 ;;
    --force-load)     FORCE_LOAD=1; shift ;;
    --force-arch)     FORCE_ARCH=1; shift ;;
    --status)         ACTION="status"; shift ;;
    --stop)           ACTION="stop";   shift ;;
    --down)           ACTION="down";   shift ;;
    --purge)          ACTION="purge";  shift ;;
    -h|--help)        usage ;;
    *) die "未知参数：$1（用 --help 查看用法）" 2 ;;
  esac
done

# ------------------------------ 环境前置检查 --------------------------------
command -v docker >/dev/null 2>&1 || die "未找到 docker 命令"
docker info >/dev/null 2>&1 || die "docker 守护进程未运行（systemctl start docker）"

HOST_ARCH="$(uname -m)"

container_exists() { docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; }
container_running() { docker ps --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; }

print_conn_info() {
  # 绑定 0.0.0.0 / :: 时不能直接拿它当连接地址，回退到首个非回环 IP
  local connect_host="$MYSQL_BIND_ADDR"
  if [[ "$connect_host" == "0.0.0.0" || "$connect_host" == "::" || -z "$connect_host" ]]; then
    connect_host="$(hostname -I 2>/dev/null | awk '{print $1}')"
    connect_host="${connect_host:-127.0.0.1}"
  fi
  cat <<EOF

${GREEN}================ MySQL 已就绪 ================${RESET}
  容器名   : ${CONTAINER_NAME}
  镜像     : ${IMAGE_REF}
  绑定     : ${MYSQL_BIND_ADDR}:${MYSQL_PORT}（仅本机请用 127.0.0.1）
  连接地址 : ${connect_host}:${MYSQL_PORT}
  用户名   : root
  密  码   : ${MYSQL_ROOT_PASSWORD}
  字符集   : ${MYSQL_CHARSET} / ${MYSQL_COLLATION}
  数据目录 : ${DATA_ROOT}/data
  数据库   : ${DATABASES[*]}

  连接测试 :
    docker exec -it ${CONTAINER_NAME} mysql -uroot -p${MYSQL_ROOT_PASSWORD}
    mysql -h${connect_host} -P${MYSQL_PORT} -uroot -p${MYSQL_ROOT_PASSWORD}
${GREEN}=============================================${RESET}
EOF
}

# ------------------------------ status / stop -------------------------------
case "$ACTION" in
  status)
    if container_exists; then
      docker ps -a --filter "name=^${CONTAINER_NAME}$" --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
      echo
      docker exec "$CONTAINER_NAME" mysqladmin ping -h127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null \
        && ok "MySQL 存活" || warn "容器存在但 MySQL 未响应"
    else
      warn "容器 ${CONTAINER_NAME} 不存在"
    fi
    exit 0 ;;
  stop)
    container_running && { docker stop "$CONTAINER_NAME" >/dev/null; ok "已停止 ${CONTAINER_NAME}（数据保留）"; } \
                      || warn "容器未在运行"
    exit 0 ;;
  down|purge)
    if container_exists; then
      # 以容器实际挂载为准，避免用户没传 -d 时报告错的目录
      cur_src="$(docker inspect "$CONTAINER_NAME" --format \
        '{{range .Mounts}}{{if eq .Destination "/var/lib/mysql"}}{{.Source}}{{end}}{{end}}' 2>/dev/null || true)"
      [[ -n "$cur_src" ]] && DATA_ROOT="$(dirname "$cur_src")"
      docker rm -f "$CONTAINER_NAME" >/dev/null; ok "已删除容器 ${CONTAINER_NAME}"
    else
      warn "容器不存在"
    fi
    if [[ "$ACTION" == "purge" ]]; then
      if [[ -d "$DATA_ROOT" ]]; then
        read -r -p "$(printf '%s[确认]%s 将删除数据目录 %s，输入 yes 继续：' "$RED" "$RESET" "$DATA_ROOT")" ans
        [[ "$ans" == "yes" ]] && { rm -rf "$DATA_ROOT"; ok "数据目录已删除"; } || warn "已取消删除"
      fi
    else
      log "数据目录保留：$DATA_ROOT"
    fi
    exit 0 ;;
esac

# =============================== 启动流程 ===================================
log "宿主机架构：${HOST_ARCH} / docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)"

# ---- 1. docker load -------------------------------------------------------
have_image() { docker image inspect "$IMAGE_REF" >/dev/null 2>&1; }

if have_image && [[ $FORCE_LOAD -eq 0 ]]; then
  ok "本地已有镜像 ${IMAGE_REF}，跳过 docker load（--force-load 可强制重载）"
else
  [[ -f "$IMAGE_TAR" ]] || die "找不到镜像 tar：${IMAGE_TAR}（用 -t 指定）"
  log "正在加载镜像：${IMAGE_TAR}（$(du -h "$IMAGE_TAR" | cut -f1)），请稍候…"
  docker load -i "$IMAGE_TAR"
  ok "docker load 完成"

  # tar 里的 tag 可能与期望不同，自动校正
  if ! have_image; then
    auto="$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -Ei 'mysql' | grep -v '<none>' | head -1 || true)"
    [[ -n "$auto" ]] || die "加载后未找到任何 mysql 镜像，请检查 tar"
    warn "未找到 ${IMAGE_REF}，改用加载后的镜像 tag：${auto}"
    IMAGE_REF="$auto"
  fi
fi

# ---- 2. 架构校验 ----------------------------------------------------------
IMG_ARCH="$(docker image inspect "$IMAGE_REF" --format '{{.Architecture}}' 2>/dev/null || echo unknown)"
case "$HOST_ARCH" in
  x86_64|amd64)  NEED_ARCH="amd64" ;;
  aarch64|arm64) NEED_ARCH="arm64" ;;
  *)             NEED_ARCH="unknown" ;;
esac
log "镜像架构：${IMG_ARCH}（宿主机需要：${NEED_ARCH}）"
if [[ "$NEED_ARCH" != "unknown" && "$IMG_ARCH" != "$NEED_ARCH" ]]; then
  msg="镜像架构(${IMG_ARCH})与宿主(${NEED_ARCH})不一致，无法直接运行。
  → 麒麟 ARM 现场请使用 arm64 的 tar；
  → 本机 x86 联调请自行准备 amd64 版镜像；
  → 确要尝试模拟运行（极慢）可加 --force-arch。"
  if [[ $FORCE_ARCH -eq 1 ]]; then
    warn "$msg"
  else
    die "$msg" 3
  fi
fi

# ---- 3. 端口占用检查 -------------------------------------------------------
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${MYSQL_PORT}\$"; then
  if container_running; then
    ok "端口 ${MYSQL_PORT} 已被 ${CONTAINER_NAME} 占用（正常）"
  else
    die "宿主机端口 ${MYSQL_PORT} 已被其他进程占用（本机已有 mysqld 在跑？），请用 -p 换端口，例如 -p 3311" 4
  fi
fi

# ---- 4. 已有容器处理 -------------------------------------------------------
if container_exists; then
  # 端口映射是创建时固化的：只改了 -p/-b 不改容器，会得到「看着设置成功、实际没变」
  cur_bind="$(docker inspect "$CONTAINER_NAME" --format \
    '{{with (index .HostConfig.PortBindings "3306/tcp")}}{{range .}}{{.HostIp}}:{{.HostPort}}{{end}}{{end}}' 2>/dev/null || true)"
  [[ -n "$cur_bind" && "$cur_bind" != "${MYSQL_BIND_ADDR}:${MYSQL_PORT}" ]] \
    && warn "容器现有映射 ${cur_bind} 与请求的 ${MYSQL_BIND_ADDR}:${MYSQL_PORT} 不同；端口映射无法热改，需先 --down 再启动"
  if container_running; then
    ok "容器 ${CONTAINER_NAME} 已在运行，无需重复启动"
    print_conn_info
    exit 0
  fi
  log "容器 ${CONTAINER_NAME} 已存在但未运行，直接启动"
  docker start "$CONTAINER_NAME" >/dev/null
else
  # ---- 5. 首次创建：准备目录 + 初始化 SQL --------------------------------
  mkdir -p "${DATA_ROOT}/data" "${DATA_ROOT}/initdb"

  INIT_SQL="${DATA_ROOT}/initdb/00-databases.sql"
  {
    echo "SET NAMES utf8mb4;"
    for db in "${DATABASES[@]}"; do
      echo "CREATE DATABASE IF NOT EXISTS \`${db}\` DEFAULT CHARACTER SET ${MYSQL_CHARSET} COLLATE ${MYSQL_COLLATION};"
    done
  } > "$INIT_SQL"
  ok "已生成建库脚本：${INIT_SQL}（仅在数据目录为空时执行一次）"

  log "创建并启动容器 ${CONTAINER_NAME}（端口 ${MYSQL_BIND_ADDR}:${MYSQL_PORT}→3306）"
  if [[ "$MYSQL_BIND_ADDR" != "127.0.0.1" && "$MYSQL_BIND_ADDR" != "localhost" && "$MYSQL_BIND_ADDR" != "::1" ]]; then
    warn "绑定地址 ${MYSQL_BIND_ADDR} 会对本机以外的网络开放 MySQL（口令为演示值）——仅限受控内网使用"
  fi
  docker run -d \
    --name "$CONTAINER_NAME" \
    --restart unless-stopped \
    -p "${MYSQL_BIND_ADDR}:${MYSQL_PORT}:3306" \
    -e TZ="$MYSQL_TZ" \
    -e MYSQL_ROOT_PASSWORD="$MYSQL_ROOT_PASSWORD" \
    -v "${DATA_ROOT}/data:/var/lib/mysql" \
    -v "${DATA_ROOT}/initdb:/docker-entrypoint-initdb.d:ro" \
    --health-cmd="mysqladmin ping -h127.0.0.1 -uroot -p${MYSQL_ROOT_PASSWORD}" \
    --health-interval=10s --health-timeout=5s --health-retries=12 --health-start-period=30s \
    "$IMAGE_REF" \
    --character-set-server="${MYSQL_CHARSET}" \
    --collation-server="${MYSQL_COLLATION}" \
    --default-time-zone="${MYSQL_TIMEZONE_OFFSET}" \
    --max-connections=500 \
    >/dev/null
  ok "容器已创建"
fi

# ---- 6. 等待就绪 -----------------------------------------------------------
log "等待 MySQL 初始化完成（首次启动需 20~60 秒）…"
READY=0
for i in $(seq 1 90); do
  if docker exec "$CONTAINER_NAME" mysqladmin ping -h127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" --silent >/dev/null 2>&1; then
    READY=1; break
  fi
  if ! container_running; then
    echo
    docker logs --tail 40 "$CONTAINER_NAME" 2>&1 || true
    die "容器意外退出，请查看上面的日志（docker logs ${CONTAINER_NAME}）" 5
  fi
  sleep 2
done

if [[ $READY -ne 1 ]]; then
  docker logs --tail 40 "$CONTAINER_NAME" 2>&1 || true
  die "MySQL 在 180 秒内未就绪，请查看日志" 6
fi

# ---- 7. 结果自检 -----------------------------------------------------------
VER="$(docker exec "$CONTAINER_NAME" mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e 'SELECT VERSION();' 2>/dev/null || echo '?')"
DBS="$(docker exec "$CONTAINER_NAME" mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N \
        -e "SELECT schema_name FROM information_schema.schemata WHERE schema_name IN ('${DATABASES[0]}','${DATABASES[1]}','${DATABASES[2]}');" 2>/dev/null | tr '\n' ' ')"
ok "MySQL 版本：${VER}"
ok "已存在数据库：${DBS:-（无，数据目录可能非空，未执行初始化）}"

print_conn_info
