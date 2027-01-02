#!/usr/bin/env bash
# =============================================================================
# 加载 tdengine 镜像归档并启动实例（数据/日志挂到 /data2）
# =============================================================================
# 用法：
#   ./run_tdengine_data2.sh                          # 默认加载 /root/tdengine-tsdb-latest-arm64.tar.gz
#   ./run_tdengine_data2.sh -f /path/to/xxx.tar.gz   # 指定归档
#   ./run_tdengine_data2.sh -n                       # 只打印将执行的命令（dry-run）
#   ./run_tdengine_data2.sh --recreate               # 同名容器已存在时删除重建（不删宿主数据）
#   ./run_tdengine_data2.sh --force                  # 宿主架构与镜像不符时强行继续
#   ./run_tdengine_data2.sh --bind 127.0.0.1         # 只监听本机回环（默认 0.0.0.0）
#   ./run_tdengine_data2.sh --allow-port-shift       # 首选端口被占用时允许顺延到 7xxx 段
#
# 说明：
#   1. 归档是 `docker save` 产物，不是安装包 → 先 docker load 再 docker run。
#   2. 若归档架构与宿主不符且无 qemu binfmt，脚本默认拒绝执行（镜像根本跑不起来）。
#   3. 加载前会先把宿主机上同 tag 的**其它架构**镜像另存为 <tag>-host-<arch>，
#      加载后再还原，避免把能用的镜像 tag 覆盖掉。
#   4. 端口绑定默认 0.0.0.0，应用容器在别的机器上才连得通；只想本机用加 --bind 127.0.0.1。
#   5. 首选端口(6030/6041)被占用时**默认直接报错退出**，必须显式加
#      --allow-port-shift 才顺延 —— 应用侧写死的是 6041，静默换端口会变成“连不上/查出空表”。
#   6. taosExplorer Web(6060) 默认禁用且不发布端口，避免未授权访问；只保留 6030/6041。
# =============================================================================
set -Eeuo pipefail

# ---------------------------------------------------------------- 可覆盖参数 --
ARCHIVE="${ARCHIVE:-/root/tdengine-tsdb-latest-arm64.tar.gz}"
DATA_ROOT="${DATA_ROOT:-/data2}"          # 数据根目录 → <DATA_ROOT>/taos/{data,log}
CONTAINER="${CONTAINER:-tdengine-data2}"
TZ_VAL="${TZ_VAL:-Asia/Shanghai}"         # 不设会时间错乱
IMAGE_REPO="${IMAGE_REPO:-tdengine/tsdb}"
NET_MODE="${NET_MODE:-bridge}"
MEM_LIMIT="${MEM_LIMIT:-}"                # 例如 4g，留空不限制
READY_TIMEOUT="${READY_TIMEOUT:-90}"      # 等待就绪的秒数

PORT_NATIVE="${PORT_NATIVE:-6030}"        # taos 客户端原生 TCP
PORT_REST="${PORT_REST:-6041}"            # taosAdapter REST API
PORT_NATIVE_ALT="${PORT_NATIVE_ALT:-7030}"
PORT_REST_ALT="${PORT_REST_ALT:-7041}"

# 端口绑定地址。**默认 0.0.0.0**：docker 不加 IP 时本来就是 0.0.0.0，
# 这里显式写出来，一是避免手改脚本时误写成 127.0.0.1（那样别的机器一律
# `Connection refused (Errno 111)`，Neo4j / MySQL 脚本已经踩过这个坑），
# 二是多网卡机器上可以指定只绑某个网卡 IP。
BIND_ADDR="${BIND_ADDR:-0.0.0.0}"

ALLOW_PORT_SHIFT=0                        # 1 = 端口被占时允许顺延到 7xxx 段

FORCE=0; RECREATE=0; DRY=0; NO_LOAD=0

log()  { printf '\033[1;34m[tdengine]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[tdengine][warn]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[tdengine][error]\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0; }

# ------------------------------------------------------------------ 参数解析 --
while [[ $# -gt 0 ]]; do
    case "$1" in
        -f|--file)      ARCHIVE="$2"; shift 2 ;;
        -d|--data-dir)  DATA_ROOT="$2"; shift 2 ;;
        -c|--container) CONTAINER="$2"; shift 2 ;;
        -n|--dry-run)   DRY=1; shift ;;
        --no-load)      NO_LOAD=1; shift ;;
        --bind)         BIND_ADDR="$2"; shift 2 ;;
        --allow-port-shift) ALLOW_PORT_SHIFT=1; shift ;;
        --recreate)     RECREATE=1; shift ;;
        --force)        FORCE=1; shift ;;
        -h|--help)      usage ;;
        *)              die "未知参数：$1（用 -h 查看用法）" ;;
    esac
done

# ------------------------------------------------------------ Phase 0 预检 --
command -v docker >/dev/null 2>&1 || die "未安装 docker"
docker info >/dev/null 2>&1         || die "docker 守护进程不可用（当前用户无权限？）"
command -v python3 >/dev/null 2>&1  || die "需要 python3 解析 manifest.json"

if [[ "$NO_LOAD" -eq 0 ]]; then
    [[ -f "$ARCHIVE" ]] || die "归档不存在：$ARCHIVE"
fi

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
    x86_64)          HOST_ARCH_NORM=amd64 ;;
    aarch64|arm64)   HOST_ARCH_NORM=arm64 ;;
    *)               HOST_ARCH_NORM="$HOST_ARCH" ;;
esac

# ------------------------------------------- 读取归档内镜像的 repo/tag/架构 --
IMG_ARCH="unknown"; LOADED_TAG=""; LOADED_ARCH_KNOWN=0
if [[ "$NO_LOAD" -eq 0 ]]; then
    log "解析归档元数据：${ARCHIVE}"
    META="$(python3 - "$ARCHIVE" <<'PY' 2>/dev/null || true
import json, subprocess, sys, tarfile
path = sys.argv[1]
try:
    with tarfile.open(path, "r:*") as tf:
        manifest = json.load(tf.extractfile("manifest.json"))
        entry = manifest[0]
        repo_tag = (entry.get("RepoTags") or [""])[0]
        cfg = json.load(tf.extractfile(entry["Config"]))
        print(entry.get("Config", ""))
        print(repo_tag)
        print(cfg.get("architecture", "unknown"))
        print(cfg.get("os", "unknown"))
except Exception:
    sys.exit(0)
PY
)"
    if [[ -n "$META" ]]; then
        CONF_FILE="$(sed -n 1p <<<"$META")"
        LOADED_TAG="$(sed -n 2p <<<"$META")"
        IMG_ARCH="$(sed -n 3p <<<"$META")"
        IMG_OS="$(sed -n 4p <<<"$META")"
        LOADED_ARCH_KNOWN=1
        log "归档镜像：${LOADED_TAG:-<无 tag>}  架构=${IMG_ARCH}/${IMG_OS}  config=${CONF_FILE}"
    else
        warn "无法解析 manifest.json，改用文件名猜测架构"
        [[ "$ARCHIVE" == *arm64* ]] && IMG_ARCH=arm64
        [[ "$ARCHIVE" == *amd64* ]] && IMG_ARCH=amd64
    fi
    [[ -n "$LOADED_TAG" ]] || LOADED_TAG="${IMAGE_REPO}:latest"
fi

# 统一成 `repo:tag`（去掉 docker.io/ 前缀）
LOADED_TAG="${LOADED_TAG#docker.io/}"

# ----------------------------------------------- Phase 1 架构可行性检查 --
# Docker 架构名 → binfmt handler 名（arm64 对应 qemu-aarch64，amd64 对应 qemu-x86_64）
binfmt_name() {
    case "$1" in
        arm64)        printf 'aarch64' ;;
        amd64)        printf 'x86_64'  ;;
        arm)          printf 'arm'     ;;
        386)          printf 'i386'    ;;
        riscv64)      printf 'riscv64' ;;
        ppc64le)      printf 'ppc64le' ;;
        s390x)        printf 's390x'   ;;
        *)            printf '%s' "$1" ;;
    esac
}

if [[ "$NO_LOAD" -eq 0 && "$LOADED_ARCH_KNOWN" -eq 1 && "$IMG_ARCH" != "$HOST_ARCH_NORM" ]]; then
    QEMU_NAME="$(binfmt_name "$IMG_ARCH")"
    HANDLER="/proc/sys/fs/binfmt_misc/qemu-${QEMU_NAME}"
    warn "镜像架构 ($IMG_ARCH) 与宿主架构 ($HOST_ARCH_NORM) 不一致！"
    if [[ -e "$HANDLER" ]] && grep -q '^enabled' "$HANDLER" 2>/dev/null; then
        log "检测到 ${HANDLER} 已启用，可跨架构运行（会明显变慢）"
    else
        warn "未检测到可用的 qemu-${QEMU_NAME} 模拟器，该镜像在本机**无法运行**（会 exec format error）。"
        warn "若本机不是目标机器，请把归档拷到 ${IMG_ARCH} 主机上执行本脚本。"
        warn "确实要跨架构跑，需先安装模拟器，例如："
        warn "    apt-get update && apt-get install -y qemu-user-static binfmt-support"
        warn "    docker run --privileged --rm tonistiigi/binfmt --install ${IMG_ARCH}"
        if [[ "$FORCE" -ne 1 ]]; then
            die "已中止。确认要继续请加 --force（不推荐）。"
        fi
    fi
fi

# ------------------------------------- Phase 2 备份宿主上同 tag 的其它架构镜像 --
SUFFIX="${IMG_ARCH}"
[[ "$IMG_ARCH" == "unknown" ]] && SUFFIX="loaded"
TARGET_TAG="${TARGET_TAG:-${IMAGE_REPO}:latest-${SUFFIX}}"
BACKUP_TAG=""

if [[ "$NO_LOAD" -eq 0 ]] && docker image inspect "$LOADED_TAG" >/dev/null 2>&1; then
    EXISTING_ARCH="$(docker image inspect "$LOADED_TAG" --format '{{.Architecture}}' 2>/dev/null || echo unknown)"
    if [[ "$EXISTING_ARCH" != "$IMG_ARCH" ]]; then
        BACKUP_TAG="${IMAGE_REPO}:host-${EXISTING_ARCH}"
        log "已存在 ${LOADED_TAG}（架构=${EXISTING_ARCH}），先另存为 ${BACKUP_TAG} 以免被覆盖"
        [[ "$DRY" -eq 1 ]] || docker tag "$LOADED_TAG" "$BACKUP_TAG"
    fi
fi

# ------------------------------------------------- Phase 3 加载镜像 --
if [[ "$NO_LOAD" -eq 0 ]]; then
    if [[ "$DRY" -eq 1 ]]; then
        log "[dry-run] docker load -i ${ARCHIVE}"
    else
        log "加载镜像（约 240MB，需要一点时间）…"
        docker load -i "$ARCHIVE" || die "docker load 失败"

        LOADED_ID="$(docker image inspect "$LOADED_TAG" --format '{{.Id}}' 2>/dev/null || true)"
        [[ -n "$LOADED_ID" ]] || die "加载后找不到镜像 ${LOADED_TAG}"

        if [[ "$TARGET_TAG" != "$LOADED_TAG" ]]; then
            docker tag "$LOADED_ID" "$TARGET_TAG"
            log "已打标签：${TARGET_TAG}"
        fi

        # 还原宿主架构的 latest，保证原有实例/后续 pull 正常
        if [[ -n "$BACKUP_TAG" ]]; then
            docker tag "$BACKUP_TAG" "$LOADED_TAG"
            log "已还原 ${LOADED_TAG} → ${BACKUP_TAG} 的内容（架构=${EXISTING_ARCH}）"
        fi
    fi
fi

RUN_IMAGE="${TARGET_TAG}"
if [[ "$NO_LOAD" -eq 1 ]]; then
    RUN_IMAGE="${RUN_IMAGE_OVERRIDE:-${IMAGE_REPO}:latest}"
fi

# ------------------------------------------------- Phase 4 准备数据目录 --
DATA_PATH="${DATA_ROOT%/}/taos/data"
LOG_PATH="${DATA_ROOT%/}/taos/log"

if [[ "$DRY" -eq 1 ]]; then
    log "[dry-run] mkdir -p ${DATA_PATH} ${LOG_PATH}"
    log "[dry-run] chmod 0777 ${DATA_ROOT%/}/taos"
else
    [[ -d "$DATA_ROOT" ]] || log "创建 ${DATA_ROOT}（注意：若它不是独立磁盘挂载点，数据会落在根分区）"
    mkdir -p "$DATA_PATH" "$LOG_PATH"
    # TDengine 容器内以非 root 运行 taosd，宿主机目录权限不足会「启动即退」
    chmod -R 0777 "${DATA_ROOT%/}/taos" 2>/dev/null || warn "chmod 0777 失败，请自行确认目录可写"
    log "数据目录：${DATA_PATH}"
    log "日志目录：${LOG_PATH}"
    if ! mountpoint -q "$DATA_ROOT" 2>/dev/null; then
        warn "${DATA_ROOT} 不是一个独立挂载点，数据实际存放在根分区。"
        warn "如需独立数据盘：先分区并 mount 到 ${DATA_ROOT}，再重跑本脚本。"
    fi
fi

# ------------------------------------------------------ Phase 5 端口选择 --
port_in_use() { ss -Hltn "sport = :$1" 2>/dev/null | grep -q . ; }

pick_port() {  # $1=首选  $2=备选起点
    local p="$1"
    if ! port_in_use "$p"; then printf '%s' "$p"; return; fi
    p="$2"
    while port_in_use "$p"; do p=$((p + 1)); done
    printf '%s' "$p"
}

H_NATIVE="$(pick_port "$PORT_NATIVE" "$PORT_NATIVE_ALT")"
H_REST="$(pick_port "$PORT_REST"   "$PORT_REST_ALT")"

# 端口顺延是“隐性故障源”：应用侧写死 6041，脚本却悄悄起了 7041，
# 表现就是 TDengine probe 失败 / 查询为空却不报错。所以默认拒绝顺延。
SHIFTED=0
[[ "$H_NATIVE" == "$PORT_NATIVE" ]] || SHIFTED=1
[[ "$H_REST"   == "$PORT_REST"   ]] || SHIFTED=1

if [[ "$SHIFTED" -eq 1 ]]; then
    [[ "$H_NATIVE" == "$PORT_NATIVE" ]] || warn "宿主 ${PORT_NATIVE} 被占用，只能改用 ${H_NATIVE}"
    [[ "$H_REST"   == "$PORT_REST"   ]] || warn "宿主 ${PORT_REST} 被占用，只能改用 ${H_REST}"
    if [[ "$ALLOW_PORT_SHIFT" -ne 1 ]]; then
        die "端口变更会让应用侧连不上（它写死的是 ${PORT_REST}）。请先清理占用端口的进程（ss -ltnp | grep :${PORT_REST}），或确认愿意改端口后加 --allow-port-shift。"
    fi
    warn "已按 --allow-port-shift 换端口，稍后记得同步应用的 JAC_TDENGINE_URL / JAC_TDENGINE_PORT！"
fi

# ------------------------------------------------- Phase 6 处理同名容器 --
# 注意：容器不存在时 `docker inspect -f ...` 仍会往 stdout 打印 `[]`，
# 直接 $(...) 会拿到脏值，必须先判存在性。
if docker inspect "$CONTAINER" >/dev/null 2>&1; then
    CONTAINER_STATE="$(docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null || echo unknown)"
    CONTAINER_STATE="${CONTAINER_STATE//[[:space:]]/}"
    [[ -n "$CONTAINER_STATE" ]] || CONTAINER_STATE="unknown"
else
    CONTAINER_STATE="missing"
fi

# 老容器可能是手工 `-p 127.0.0.1:6041:6041` 起的（或端口顺延到了 7041），
# 端口映射不能在线改，只能重建；这里先查出来，别让“明明起起来了却连不上”再次发生。
if [[ "$CONTAINER_STATE" != "missing" && "$RECREATE" -eq 0 ]]; then
    BAD_BIND=0
    for pair in "6030:${H_NATIVE}:${PORT_NATIVE}" "6041:${H_REST}:${PORT_REST}"; do
        c_port="${pair%%:*}"; rest="${pair#*:}"
        want_h="${rest%%:*}"; want_c="${rest#*:}"
        cur_line="$(docker port "$CONTAINER" "$c_port/tcp" 2>/dev/null | head -1)"
        [[ -n "$cur_line" ]] || continue
        cur_h="${cur_line##*:}"
        cur_ip="${cur_line%:*}"
        if [[ "$cur_ip" != "$BIND_ADDR" || "$cur_h" != "$want_h" ]]; then
            warn "现有容器 ${c_port} 发布为 ${cur_ip}:${cur_h}，期望 ${BIND_ADDR}:${want_h}"
            BAD_BIND=1
        fi
    done
    CUR_WEB="$(docker port "$CONTAINER" 6060/tcp 2>/dev/null | head -1 || true)"
    if [[ -n "$CUR_WEB" ]]; then
        warn "现有容器仍发布 6060（taosExplorer）为 ${CUR_WEB}，存在未授权访问风险"
        warn "请用 --recreate 重建容器以禁用 taosExplorer（宿主数据 ${DATA_PATH} 保留，不丢数据）"
        BAD_BIND=1
    fi
    if [[ "$BAD_BIND" -eq 1 ]]; then
        warn "端口绑定与期望不一致（跨机访问会 Connection refused 或连到错端口）"
        warn "请用 --recreate 重建容器（宿主数据 ${DATA_PATH} 保留，不丢数据）"
    fi
fi

if [[ "$CONTAINER_STATE" != "missing" ]]; then
    if [[ "$RECREATE" -eq 1 ]]; then
        log "删除旧容器 ${CONTAINER}（宿主数据保留在 ${DATA_PATH}）"
        [[ "$DRY" -eq 1 ]] || docker rm -f "$CONTAINER" >/dev/null
        CONTAINER_STATE="missing"
    else
        warn "容器 ${CONTAINER} 已存在（状态=${CONTAINER_STATE}）"
        if [[ "$CONTAINER_STATE" != "running" ]]; then
            log "直接启动已有容器（不会改变挂载配置）"
            if [[ "$DRY" -eq 1 ]]; then
                log "[dry-run] docker start ${CONTAINER}"
            else
                docker start "$CONTAINER" >/dev/null
            fi
        else
            log "容器已在运行，跳过创建"
        fi
    fi
fi

# ------------------------------------------------------ Phase 7 启动容器 --
if [[ "$CONTAINER_STATE" == "missing" ]]; then
    RUN_ARGS=(
        -d
        --name "$CONTAINER"
        --restart unless-stopped
        -e "TZ=${TZ_VAL}"
        -e "TAOS_DISABLE_EXPLORER=1"
        -v "${DATA_PATH}:/var/lib/taos"
        -v "${LOG_PATH}:/var/log/taos"
        -p "${BIND_ADDR}:${H_NATIVE}:6030"
        -p "${BIND_ADDR}:${H_REST}:6041"
        --health-cmd "curl -sf http://127.0.0.1:6041/-/ping || exit 1"
        --health-interval 10s
        --health-timeout 5s
        --health-retries 15
        --health-start-period 30s
    )
    [[ "$NET_MODE" != "bridge" ]] && RUN_ARGS+=(--network "$NET_MODE")
    [[ -n "$MEM_LIMIT" ]] && RUN_ARGS+=(--memory "$MEM_LIMIT")
    RUN_ARGS+=("$RUN_IMAGE")

    log "启动容器 ${CONTAINER}（镜像 ${RUN_IMAGE}）"
    if [[ "$DRY" -eq 1 ]]; then
        printf '\n# ---------- 将执行的命令（可直接复制）----------\n'
        printf 'docker run'
        for a in "${RUN_ARGS[@]}"; do printf ' %q' "$a"; done
        printf '\n# ----------------------------------------------\n\n'
        exit 0
    fi
    docker run "${RUN_ARGS[@]}" >/dev/null || die "docker run 失败，查看：docker logs $CONTAINER"
fi

[[ "$DRY" -eq 1 ]] && exit 0

# ------------------------------------------------------ Phase 8 等待就绪 --
log "等待 TDengine 就绪（最多 ${READY_TIMEOUT}s）…"
READY=0
for ((i = 1; i <= READY_TIMEOUT; i++)); do
    if docker exec "$CONTAINER" taos -s 'select server_version();' >/dev/null 2>&1; then
        READY=1
        log "就绪，用时 ${i}s"
        break
    fi
    if [[ "$(docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null || echo gone)" != "running" ]]; then        docker logs --tail 40 "$CONTAINER" >&2 || true
        die "容器已退出（多半是挂载目录权限或架构不兼容）。见上方日志。"
    fi
    sleep 1
done
[[ "$READY" -eq 1 ]] || { docker logs --tail 40 "$CONTAINER" >&2 || true; die "超时未就绪"; }

# ------------------------------------------------------------ 结果汇总 --
# 用 `taos -V` 取版本（`-s` 的返回里最后一个有效行是 "Query OK"，不能用）
VERSION="$(docker exec "$CONTAINER" taos -V 2>/dev/null | tr -d '\r' \
           | grep -i 'version' | head -n1 | sed 's/^ *//' || true)"
[[ -n "$VERSION" ]] || VERSION="(未知，可执行 docker exec ${CONTAINER} taos -V 查看)"

# 跨机部署时运维只会照抄这里的地址，所以必须打印对外可达的 IP，而不是 127.0.0.1
LAN_IP="$(ip -4 route get 1.1.1.1 2>/dev/null \
          | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
LAN_IP="${LAN_IP:-<本机IP>}"
if [[ "$BIND_ADDR" == "127.0.0.1" ]]; then
    LAN_IP="127.0.0.1"
fi

cat <<EOF

============================================================
 TDengine 已启动
------------------------------------------------------------
 容器名      : ${CONTAINER}
 镜像        : ${RUN_IMAGE}
 版本        : ${VERSION:-?}
 绑定地址    : ${BIND_ADDR}（只在本机用说明外部机器连不上）
 数据目录    : ${DATA_PATH}  →  容器内 /var/lib/taos
 日志目录    : ${LOG_PATH}  →  容器内 /var/log/taos
 原生连接    : ${LAN_IP}:${H_NATIVE}   (SDK / taos 客户端)
 REST API    : http://${LAN_IP}:${H_REST}/rest/sql
 Web 面板    : 已关闭（taosExplorer 禁用，6060 不发布）
 账号密码    : root / taosdata
------------------------------------------------------------
 常用命令：
   查看日志   docker logs -f ${CONTAINER}
   进入 taos  docker exec -it ${CONTAINER} taos
   查库       docker exec -it ${CONTAINER} taos -s 'show databases;'
   接口验证   curl -u root:taosdata -d 'show databases' http://127.0.0.1:${H_REST}/rest/sql
   改密码     docker exec -it ${CONTAINER} taos -s "alter user root pass '新密码';"
   停止       docker stop ${CONTAINER}
   删除容器   docker rm -f ${CONTAINER}   # 数据仍在 ${DATA_PATH}，不丢
============================================================
EOF
