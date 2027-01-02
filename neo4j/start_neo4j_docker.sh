#!/usr/bin/env bash
# =============================================================================
# start_neo4j_docker.sh —— 离线导入 Neo4j 镜像并启动服务（独立脚本，不依赖本仓库）
#
# 场景：麒麟 ARM 现场，无外网，只有 docker save 出来的 tar 包。
#       脚本自动 docker load，并按本项目 config/db_config.json 的口径启动 Neo4j。
#
# 项目连接配置（与 config/db_config.json 的 neo4j 段一致，写死）：
#   uri=bolt://10.120.35.182:7687   user=neo4j   password=poc123456   database=neo4j
#   HTTP 浏览器：默认关闭（不发布 7474，且 Neo4j HTTP Connector 禁用）
#   监听 0.0.0.0（应用容器在另一台机器，必须对外可达；只允许本机用加 --bind 127.0.0.1）
#
# 用法：
#   ./start_neo4j_docker.sh                 # 默认：加载 /root/neo4j-5.26.34-community-arm64.tar 并启动
#   ./start_neo4j_docker.sh -t /path/x.tar  # 指定 tar 包
#   ./start_neo4j_docker.sh --bind 127.0.0.1# 只监听本机回环（默认 0.0.0.0）
#   ./start_neo4j_docker.sh -p 7688         # 指定宿主机 bolt 端口（7687 被占用时）
#   ./start_neo4j_docker.sh --http          # 启用 Neo4j Browser HTTP（默认关闭）
#   ./start_neo4j_docker.sh --http --http-bind 127.0.0.1 --http-port 7475
#                                           # 仅本机访问 Browser（配合 SSH 隧道）
#   ./start_neo4j_docker.sh --no-http       # 显式关闭 Browser（默认行为）
#   ./start_neo4j_docker.sh --recreate      # 删除旧容器并重建（保留数据目录）
#   ./start_neo4j_docker.sh --status        # 查看状态
#   ./start_neo4j_docker.sh --stop          # 停止（保留数据）
#   ./start_neo4j_docker.sh --down          # 停止并删除容器（保留数据目录）
#   ./start_neo4j_docker.sh --purge         # 停止、删除容器并删除数据目录（危险）
#   ./start_neo4j_docker.sh --force-load    # 即使本地已有镜像也重新 docker load
#   ./start_neo4j_docker.sh --force-arch    # 架构不匹配时仍尝试启动（需本机 binfmt/qemu）
#   ./start_neo4j_docker.sh --apoc          # 启用 APOC 插件（需镜像已内置，或离线插件包）
# =============================================================================
set -euo pipefail

# ----------------------------- 可调参数（写死） ------------------------------
NEO4J_USER="neo4j"
NEO4J_PASSWORD="poc123456"            # 与 config/db_config.json 的 neo4j.password 一致
NEO4J_BOLT_PORT_DEFAULT="7687"        # bolt 端口，与 neo4j.uri 一致
NEO4J_HTTP_PORT_DEFAULT="7474"        # 浏览器/HTTP 端口
NEO4J_HTTP_ENABLED="${NEO4J_HTTP_ENABLED:-0}"  # 默认关闭 Browser/HTTP，避免 7474 未授权访问
NEO4J_HTTP_BIND="${NEO4J_HTTP_BIND:-127.0.0.1}" # 如启用 HTTP，仅绑定本机回环
NEO4J_TZ="Asia/Shanghai"

# 端口绑定地址。**必须 0.0.0.0**：
#   应用容器跑在另一台机器上，要连 bolt://10.120.35.182:7687。
#   绑 127.0.0.1 时只有本机回环可连，外部一律 Connection refused（Errno 111）——
#   2026-12-09 现场启动日志的 [startup][probe] neo4j 失败就是这个原因。
#   只想本机用时改回 127.0.0.1（配合防火墙更安全）。
NEO4J_BIND_ADDR="0.0.0.0"

# 内存（麒麟现场按机器规格调整；社区版建议 heap 不超过物理内存一半）
NEO4J_HEAP_INITIAL="1g"
NEO4J_HEAP_MAX="2g"
NEO4J_PAGECACHE="512m"

CONTAINER_NAME="jac-neo4j"
IMAGE_TAR_DEFAULT="/root/neo4j-5.26.34-community-arm64.tar"
# tar 对应镜像的原始 tag（docker load 后自动带上；若对应不上则自动回退匹配）
IMAGE_REF_DEFAULT="docker.1panel.live/library/neo4j:5.26.34-community"
DATA_ROOT_DEFAULT="/data/jac-neo4j"   # 数据目录根（data/logs/import/plugins 均在其下）

# --------------------------------- 变量 -------------------------------------
IMAGE_TAR="$IMAGE_TAR_DEFAULT"
IMAGE_REF="$IMAGE_REF_DEFAULT"
BOLT_PORT="$NEO4J_BOLT_PORT_DEFAULT"
HTTP_PORT="$NEO4J_HTTP_PORT_DEFAULT"
DATA_ROOT="$DATA_ROOT_DEFAULT"
FORCE_LOAD=0
FORCE_ARCH=0
ENABLE_APOC=0
RECREATE=0
ACTION="up"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${LOG_DIR:-$ROOT_DIR/logs}"
LOG_FILE="${LOG_FILE:-$LOG_DIR/neo4j-$(date +%Y%m%d).log}"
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
    -t|--tar)         IMAGE_TAR="${2:?需要 tar 路径}";          shift 2 ;;
    -i|--image)       IMAGE_REF="${2:?需要镜像名}";             shift 2 ;;
    -p|--port)        BOLT_PORT="${2:?需要 bolt 端口}";         shift 2 ;;
    --http-port)      HTTP_PORT="${2:?需要 http 端口}";         shift 2 ;;
    --http)           NEO4J_HTTP_ENABLED=1;                     shift ;;
    --no-http)        NEO4J_HTTP_ENABLED=0;                     shift ;;
    --http-bind)      NEO4J_HTTP_BIND="${2:?需要 HTTP 监听地址}"; shift 2 ;;
    --bind)           NEO4J_BIND_ADDR="${2:?需要监听地址}";      shift 2 ;;
    -n|--name)        CONTAINER_NAME="${2:?需要容器名}";        shift 2 ;;
    -d|--data-dir)    DATA_ROOT="${2:?需要目录}";               shift 2 ;;
    --apoc)           ENABLE_APOC=1;                            shift ;;
    --recreate)       RECREATE=1;                               shift ;;
    --force-load)     FORCE_LOAD=1;                             shift ;;
    --force-arch)     FORCE_ARCH=1;                             shift ;;
    --status)         ACTION="status";                          shift ;;
    --stop)           ACTION="stop";                            shift ;;
    --down)           ACTION="down";                            shift ;;
    --purge)          ACTION="purge";                           shift ;;
    -h|--help)        usage ;;
    *) die "未知参数：$1（用 --help 查看用法）" 2 ;;
  esac
done

# ------------------------------ 环境前置检查 --------------------------------
command -v docker >/dev/null 2>&1 || die "未找到 docker 命令"
docker info >/dev/null 2>&1 || die "docker 守护进程未运行（systemctl start docker）"

HOST_ARCH="$(uname -m)"

container_exists()  { docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; }
container_running() { docker ps    --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; }

# 容器内 cypher-shell 是否可用（Neo4j 5 官方镜像自带）
cypher_ping() {
  docker exec "$CONTAINER_NAME" \
    cypher-shell -a bolt://127.0.0.1:7687 -u "$NEO4J_USER" -p "$NEO4J_PASSWORD" \
    --format plain 'RETURN 1 AS ok;' >/dev/null 2>&1
}

print_conn_info() {
  local lan_ip
  lan_ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
  lan_ip="${lan_ip:-<本机IP>}"
  cat <<EOF

${GREEN}================ Neo4j 已就绪 ================${RESET}
  容器名    : ${CONTAINER_NAME}
  镜像      : ${IMAGE_REF}
  监听地址  : ${NEO4J_BIND_ADDR}
  Bolt 地址 : bolt://${lan_ip}:${BOLT_PORT}   （本机：bolt://127.0.0.1:${BOLT_PORT}）
  HTTP 地址 : $([[ "$NEO4J_HTTP_ENABLED" -eq 1 ]] && echo "http://${NEO4J_HTTP_BIND}:${HTTP_PORT}（仅 ${NEO4J_HTTP_BIND}，远程请走 SSH 隧道）" || echo "已关闭（Neo4j Browser 不对外提供）")
  用户名    : ${NEO4J_USER}
  密  码    : ${NEO4J_PASSWORD}
  数据库    : neo4j（Community 版，单库）
  数据目录  : ${DATA_ROOT}/data
  日志目录  : ${DATA_ROOT}/logs

  连接测试 :
    docker exec -it ${CONTAINER_NAME} cypher-shell -u ${NEO4J_USER} -p ${NEO4J_PASSWORD}
    cypher-shell -a bolt://127.0.0.1:${BOLT_PORT} -u ${NEO4J_USER} -p ${NEO4J_PASSWORD}
  浏览器     : $([[ "$NEO4J_HTTP_ENABLED" -eq 1 ]] && echo "http://${NEO4J_HTTP_BIND}:${HTTP_PORT}" || echo "未启用")
${GREEN}=============================================${RESET}
EOF
}

# ------------------------------ status / stop -------------------------------
case "$ACTION" in
  status)
    if container_exists; then
      docker ps -a --filter "name=^${CONTAINER_NAME}$" --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
      echo
      if cypher_ping; then ok "Neo4j Bolt 可用"; else warn "容器存在但 Bolt 未响应"; fi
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
        '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' 2>/dev/null || true)"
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
    auto="$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -Ei 'neo4j' | grep -v '<none>' | head -1 || true)"
    [[ -n "$auto" ]] || die "加载后未找到任何 neo4j 镜像，请检查 tar"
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
port_busy() { ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${1}\$"; }

if [[ "$NEO4J_HTTP_ENABLED" -eq 1 ]]; then
  [[ "$BOLT_PORT" != "$HTTP_PORT" ]] || die "bolt 端口与 http 端口不能相同" 2
fi
CHECK_PORTS=("$BOLT_PORT")
[[ "$NEO4J_HTTP_ENABLED" -eq 1 ]] && CHECK_PORTS+=("$HTTP_PORT")
for p in "${CHECK_PORTS[@]}"; do
  if port_busy "$p"; then
    if container_running; then
      ok "端口 ${p} 已被 ${CONTAINER_NAME} 占用（正常）"
    else
      die "宿主机端口 ${p} 已被其他进程占用（本机已有 Neo4j 在跑？），请用 -p / --http-port 换端口" 4
    fi
  fi
done

# ---- 4. 已有容器处理 -------------------------------------------------------
# 关键：老版本脚本用 `-p 127.0.0.1:7687:7687` 创建容器，只有本机回环能连。
# 应用跑在另一台机器上时，probe 会报
#   ConnectionRefusedError: [Errno 111] Connection refused
# 端口映射无法在线修改，必须重建容器（数据目录是挂载的，不丢）。
NEED_CREATE=0
if container_exists; then
  if [[ "$RECREATE" -eq 1 ]]; then
    log "按 --recreate 删除旧容器 ${CONTAINER_NAME}（数据目录 ${DATA_ROOT} 保留）"
    docker rm -f "$CONTAINER_NAME" >/dev/null
    NEED_CREATE=1
  else
    CUR_BIND="$(docker port "$CONTAINER_NAME" 7687 2>/dev/null | head -1 | cut -d: -f1)"
    if [[ -n "$CUR_BIND" && "$CUR_BIND" != "$NEO4J_BIND_ADDR" && "$CUR_BIND" != "::" ]]; then
      warn "现有容器端口只绑在 ${CUR_BIND}:7687，外部机器连不上（Connection refused）"
      log "按 ${NEO4J_BIND_ADDR} 重建容器（数据目录 ${DATA_ROOT} 保留，不丢数据）"
      docker rm -f "$CONTAINER_NAME" >/dev/null
      NEED_CREATE=1
    fi
    CUR_HTTP="$(docker port "$CONTAINER_NAME" 7474/tcp 2>/dev/null | head -1 || true)"
    if [[ "$NEO4J_HTTP_ENABLED" -eq 0 && -n "$CUR_HTTP" ]]; then
      warn "现有容器仍发布 7474（${CUR_HTTP}），存在 Neo4j Browser 未授权访问风险"
      warn "请执行：$0 --recreate --no-http  # 数据目录 ${DATA_ROOT} 保留，不丢数据"
    elif [[ "$NEO4J_HTTP_ENABLED" -eq 1 && -n "$CUR_HTTP" ]]; then
      CUR_HTTP_BIND="${CUR_HTTP%:*}"
      if [[ "$CUR_HTTP_BIND" != "$NEO4J_HTTP_BIND" ]]; then
        warn "现有容器 7474 绑定为 ${CUR_HTTP}，期望 ${NEO4J_HTTP_BIND}:${HTTP_PORT}；请加 --recreate 重新创建"
      fi
    fi
  fi
fi

if [[ $NEED_CREATE -eq 0 ]] && container_exists; then
  if container_running; then
    ok "容器 ${CONTAINER_NAME} 已在运行（绑定 ${NEO4J_BIND_ADDR}），无需重复启动"
    print_conn_info
    exit 0
  fi
  log "容器 ${CONTAINER_NAME} 已存在但未运行，直接启动"
  docker start "$CONTAINER_NAME" >/dev/null
else
  # ---- 5. 首次创建：准备目录 --------------------------------------------
  mkdir -p "${DATA_ROOT}/data" "${DATA_ROOT}/logs" "${DATA_ROOT}/import" "${DATA_ROOT}/plugins"

  EXTRA_ENVS=()
  if [[ $ENABLE_APOC -eq 1 ]]; then
    # 离线环境需先把 apoc-*.jar 放进 ${DATA_ROOT}/plugins，否则容器启动会失败
    if ! ls "${DATA_ROOT}/plugins"/apoc-*.jar >/dev/null 2>&1; then
      die "启用 --apoc 但 ${DATA_ROOT}/plugins 下没有 apoc-*.jar，请先放入离线插件包" 5
    fi
    EXTRA_ENVS+=(-e "NEO4J_dbms_security_procedures_unrestricted=apoc.*"
                 -e "NEO4J_dbms_security_procedures_allowlist=apoc.*")
    ok "已启用 APOC（plugins 目录已发现 jar）"
  fi

  HTTP_RUN_ARGS=()
  if [[ "$NEO4J_HTTP_ENABLED" -eq 1 ]]; then
    HTTP_RUN_ARGS+=(-p "${NEO4J_HTTP_BIND}:${HTTP_PORT}:7474"
                    -e "NEO4J_server_http_enabled=true")
    log "创建并启动容器 ${CONTAINER_NAME}（bolt ${NEO4J_BIND_ADDR}:${BOLT_PORT}→7687，http ${NEO4J_HTTP_BIND}:${HTTP_PORT}→7474）"
  else
    HTTP_RUN_ARGS+=(-e "NEO4J_server_http_enabled=false"
                    -e "NEO4J_server_https_enabled=false")
    log "创建并启动容器 ${CONTAINER_NAME}（bolt ${NEO4J_BIND_ADDR}:${BOLT_PORT}→7687，Neo4j Browser/HTTP 已关闭）"
  fi
  docker run -d \
    --name "$CONTAINER_NAME" \
    --restart unless-stopped \
    -p "${NEO4J_BIND_ADDR}:${BOLT_PORT}:7687" \
    "${HTTP_RUN_ARGS[@]}" \
    -e TZ="$NEO4J_TZ" \
    -e "NEO4J_AUTH=${NEO4J_USER}/${NEO4J_PASSWORD}" \
    -e "NEO4J_server_memory_heap_initial__size=${NEO4J_HEAP_INITIAL}" \
    -e "NEO4J_server_memory_heap_max__size=${NEO4J_HEAP_MAX}" \
    -e "NEO4J_server_memory_pagecache_size=${NEO4J_PAGECACHE}" \
    -e "NEO4J_server_default__listen__address=0.0.0.0" \
    -e "NEO4J_dbms_default__database=neo4j" \
    ${EXTRA_ENVS[@]+"${EXTRA_ENVS[@]}"} \
    -v "${DATA_ROOT}/data:/data" \
    -v "${DATA_ROOT}/logs:/logs" \
    -v "${DATA_ROOT}/import:/var/lib/neo4j/import" \
    -v "${DATA_ROOT}/plugins:/plugins" \
    --health-cmd="cypher-shell -a bolt://127.0.0.1:7687 -u ${NEO4J_USER} -p ${NEO4J_PASSWORD} 'RETURN 1' || exit 1" \
    --health-interval=15s --health-timeout=10s --health-retries=12 --health-start-period=40s \
    "$IMAGE_REF" \
    >/dev/null
  ok "容器已创建"
fi

# ---- 6. 等待就绪 -----------------------------------------------------------
log "等待 Neo4j 初始化完成（首次启动需 30~90 秒）…"
READY=0
for i in $(seq 1 90); do
  if cypher_ping; then READY=1; break; fi
  if ! container_running; then
    echo
    docker logs --tail 40 "$CONTAINER_NAME" 2>&1 || true
    die "容器意外退出，请查看上面的日志（docker logs ${CONTAINER_NAME}）" 6
  fi
  sleep 2
done

if [[ $READY -ne 1 ]]; then
  docker logs --tail 40 "$CONTAINER_NAME" 2>&1 || true
  die "Neo4j 在 180 秒内未就绪，请查看日志" 7
fi

# ---- 7. 结果自检 -----------------------------------------------------------
q() {
  docker exec "$CONTAINER_NAME" \
    cypher-shell -a bolt://127.0.0.1:7687 -u "$NEO4J_USER" -p "$NEO4J_PASSWORD" \
    --format plain "$1" 2>/dev/null | tr -d '\r'
}
VER="$(q 'CALL dbms.components() YIELD versions, edition RETURN versions[0] + " (" + edition + ")" AS v;' | sed -n '2p')"
CNT="$(q 'MATCH (n) RETURN count(n) AS c;' | sed -n '2p')"
ok "Neo4j 版本：${VER:-未知}"
ok "现有节点数：${CNT:-0}"

print_conn_info
