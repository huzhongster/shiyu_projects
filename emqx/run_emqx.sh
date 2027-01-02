#!/usr/bin/env bash
# =============================================================================
# EMQX 6.3.3 —— 从离线镜像包加载并启动 MQTT Broker（幂等，可反复执行）
# -----------------------------------------------------------------------------
# 面向：麒麟 V10 (aarch64) 目标机 / 任意已安装 Docker 的 Linux。
# 不依赖 docker compose；镜像不在本地时自动从 .tar.gz 离线包加载。
#
# 用法:
#   ./run_emqx.sh [up|down|restart|status|logs|verify|passwd] [选项]
#
#   up        （默认）加载镜像(若缺失) → 启动容器 → 等就绪 → 连通自检
#   down       停止并删除容器（数据卷默认保留，--purge 一起删）
#   restart    重启容器
#   status     容器状态 / 端口探测 / 镜像架构 / 节点信息 / 数据卷路径
#   logs       查看容器日志（--follow 持续跟踪）
#   verify     只做连通性自检（不启动、不改配置）
#   passwd     修改 Dashboard admin 密码（已存在数据卷时使用）
#
# 选项:
#   -f, --file FILE    离线包路径（默认为空=自动查找）
#       --image IMG    跳过加载，直接使用本地已有镜像
#       --name NAME    容器名，默认 emqx
#       --mqtt-port P  MQTT 端口，默认 1883
#       --mqtt-bind A  MQTT 绑定地址，默认 0.0.0.0（建议配合防火墙限制采集网段）
#       --dash-port P  Dashboard 端口，默认 18083
#       --dash-bind A  Dashboard 绑定地址，默认 127.0.0.1（仅本机，远程走 SSH 隧道/nginx）
#       --with-dashboard  启用 Dashboard（默认关闭：不监听、不发布 18083）
#       --no-dashboard    关闭 Dashboard（默认）
#       --dash-password-file F  从文件读取 Dashboard 强密码
#                      默认读取 emqx/.secrets/emqx_dashboard_password
#       --emqx-conf F   挂载自定义 emqx.conf（默认 emqx/.secrets/emqx.conf，关闭 MQTT 匿名）
#       --auth-bootstrap F  挂载内置认证用户文件（默认 emqx/.secrets/emqx_auth_bootstrap.csv）
#       --data-dir DIR 用宿主机目录持久化数据，默认用 docker 命名卷。
#                      给 DIR 则数据存到 DIR/data，日志存到 DIR/log
#                      例: --data-dir /data2/emqx  =>  /data2/emqx/data + /data2/emqx/log
#       --log-dir DIR  单独指定日志目录（覆盖 DIR/log，例: --log-dir /data2/emqx/log）
#       --dash-password P  Dashboard 强密码；不提供时必须设置 EMQX_DASH_PASSWORD
#       --wait SEC     等待就绪秒数，默认 120（0=不等）
#   -n, --dry-run      只打印将执行的命令，不做任何修改
#       --recreate     容器已存在但镜像不符时，删除重建（数据卷保留）
#       --purge        down 时一并删除数据卷
#       --no-load      强制跳过镜像加载（镜像缺失则报错）
#       --force        镜像架构与宿主不符时仍强行启动（需 qemu binfmt）
#       --skip-verify  跳过离线包 sha256 校验
#       --follow       操作完成后继续跟踪日志
#       --tail N       logs 显示最后 N 行，默认 200
#   -h, --help         显示帮助
#
# 端口:
#   1883   MQTT TCP      设备 / 采集程序连接（默认 0.0.0.0，需防火墙限制来源）
#   18083  Dashboard     默认关闭（不监听、不发布）；确需使用时加 --with-dashboard，
#                       并只通过 SSH 隧道/nginx HTTPS 访问，密码禁止 public
#
# 退出码: 0=成功  1=执行失败  2=用法/环境错误
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# ---------------------------------------------------------------- 默认参数 --
ARCHIVE="${EMQX_TAR:-}"
IMAGE="${EMQX_IMAGE:-}"
NAME="${EMQX_NAME:-emqx}"
MQTT_PORT="${EMQX_MQTT_PORT:-1883}"
MQTT_BIND="${EMQX_MQTT_BIND:-0.0.0.0}"
DASH_PORT="${EMQX_DASH_PORT:-18083}"
DASH_BIND="${EMQX_DASH_BIND:-127.0.0.1}"
DASH_ENABLED="${EMQX_DASH_ENABLED:-0}"
DATA_DIR="${EMQX_DATA_DIR:-}"
LOG_DIR="${EMQX_LOG_DIR:-}"
DASH_PASSWORD="${EMQX_DASH_PASSWORD:-}"
SECRETS_DIR="${EMQX_SECRETS_DIR:-${SCRIPT_DIR}/.secrets}"
if [ -d "$SECRETS_DIR" ]; then
    SECRETS_DIR="$(cd "$SECRETS_DIR" && pwd)"
fi
DASH_PASSWORD_FILE="${EMQX_DASH_PASSWORD_FILE:-${SECRETS_DIR}/emqx_dashboard_password}"
EMQX_CONF="${EMQX_CONF:-${SECRETS_DIR}/emqx.conf}"
EMQX_AUTH_BOOTSTRAP="${EMQX_AUTH_BOOTSTRAP:-${SECRETS_DIR}/emqx_auth_bootstrap.csv}"
WAIT_SEC="${EMQX_WAIT:-120}"
ACTION="up"
DRY=0; RECREATE=0; PURGE=0; NO_LOAD=0; FORCE=0; SKIP_VERIFY=0; FOLLOW=0
LOG_TAIL=200
VERSION_DEFAULT="6.3.3"

info() { printf '\033[1;34m[emqx]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[emqx][warn]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[emqx][error]\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '4,/^# =\{60,\}/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }

probe_host() {
    case "$1" in
        0.0.0.0|::|'') printf '127.0.0.1' ;;
        *) printf '%s' "$1" ;;
    esac
}

validate_dash_password() {
    [ -n "$DASH_PASSWORD" ] || die "必须设置 EMQX_DASH_PASSWORD 或 --dash-password，禁止使用默认 public"
    [ "${#DASH_PASSWORD}" -ge 8 ] || die "Dashboard 密码至少 8 位"
    [ "$DASH_PASSWORD" != "public" ] || die "禁止使用默认密码 public"

    local classes=0
    [[ "$DASH_PASSWORD" =~ [A-Za-z] ]] && classes=$((classes + 1))
    [[ "$DASH_PASSWORD" =~ [0-9] ]] && classes=$((classes + 1))
    [[ "$DASH_PASSWORD" =~ [^A-Za-z0-9] ]] && classes=$((classes + 1))
    [ "$classes" -ge 3 ] || die "Dashboard 密码需包含字母、数字、特殊字符中的至少 3 类"

    case "$DASH_PASSWORD" in
        *'"'*|*'\'*|*$'\n'*) die "Dashboard 密码不能包含双引号、反斜杠或换行" ;;
    esac
}

# ------------------------------------------------------------------ 参数解析 --
while [ $# -gt 0 ]; do
    case "$1" in
        up|down|restart|status|logs|verify|passwd) ACTION="$1"; shift ;;
        -f|--file)        ARCHIVE="${2:?--file 需要参数}"; shift 2 ;;
        --image)          IMAGE="${2:?--image 需要参数}"; shift 2 ;;
        --name)           NAME="${2:?--name 需要参数}"; shift 2 ;;
        --mqtt-port)      MQTT_PORT="${2:?--mqtt-port 需要参数}"; shift 2 ;;
        --mqtt-bind)      MQTT_BIND="${2:?--mqtt-bind 需要参数}"; shift 2 ;;
        --dash-port)      DASH_PORT="${2:?--dash-port 需要参数}"; shift 2 ;;
        --dash-bind)      DASH_BIND="${2:?--dash-bind 需要参数}"; shift 2 ;;
        --with-dashboard) DASH_ENABLED=1; shift ;;
        --no-dashboard)   DASH_ENABLED=0; shift ;;
        --data-dir)       DATA_DIR="${2:?--data-dir 需要参数}"; shift 2 ;;
        --log-dir)        LOG_DIR="${2:?--log-dir 需要参数}"; shift 2 ;;
        --dash-password)  DASH_PASSWORD="${2:?--dash-password 需要参数}"; shift 2 ;;
        --dash-password-file) DASH_PASSWORD_FILE="${2:?--dash-password-file 需要参数}"; shift 2 ;;
        --emqx-conf)      EMQX_CONF="${2:?--emqx-conf 需要参数}"; shift 2 ;;
        --auth-bootstrap) EMQX_AUTH_BOOTSTRAP="${2:?--auth-bootstrap 需要参数}"; shift 2 ;;
        --wait)           WAIT_SEC="${2:?--wait 需要参数}"; shift 2 ;;
        -n|--dry-run)     DRY=1; shift ;;
        --recreate)       RECREATE=1; shift ;;
        --purge)          PURGE=1; shift ;;
        --no-load)        NO_LOAD=1; shift ;;
        --force)          FORCE=1; shift ;;
        --skip-verify)    SKIP_VERIFY=1; shift ;;
        --follow)         FOLLOW=1; shift ;;
        --tail)           LOG_TAIL="${2:?--tail 需要参数}"; shift 2 ;;
        -h|--help)        usage ;;
        *)                die "未知参数: $1（用 --help 查看用法）" ;;
    esac
done

if [ -z "$DASH_PASSWORD" ] && [ -r "$DASH_PASSWORD_FILE" ]; then
    DASH_PASSWORD="$(tr -d '\r\n' < "$DASH_PASSWORD_FILE")"
fi

MQTT_PROBE_HOST="$(probe_host "$MQTT_BIND")"
DASH_PROBE_HOST="$(probe_host "$DASH_BIND")"

command -v docker >/dev/null 2>&1 || die "未找到 docker，请先安装 Docker"
docker info >/dev/null 2>&1 || die "Docker 守护进程不可用（尝试 systemctl start docker）"

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
    aarch64|arm64) HOST_ARCH_NORM="arm64" ;;
    x86_64|amd64)  HOST_ARCH_NORM="amd64" ;;
    *)             HOST_ARCH_NORM="$HOST_ARCH" ;;
esac

# --------------------------------------------------------- 离线包自动查找 --
find_archive() {
    [ -n "$ARCHIVE" ] && { printf '%s' "$ARCHIVE"; return 0; }
    local c
    for c in \
        "${SCRIPT_DIR}/emqx-${VERSION_DEFAULT}-arm64.tar.gz" \
        "${SCRIPT_DIR}/dist/emqx-${VERSION_DEFAULT}-arm64.tar.gz" \
        "$(pwd)/emqx-${VERSION_DEFAULT}-arm64.tar.gz" \
        "/root/projects/shiyu_project/deepagent_plc/scripts/emqx_arm64/dist/emqx-${VERSION_DEFAULT}-arm64.tar.gz" \
        "/root/projects/shiyu_project/deepagent_plc/emqx-${VERSION_DEFAULT}-arm64.tar.gz" \
        "/root/emqx-${VERSION_DEFAULT}-arm64.tar.gz" ; do
        [ -f "$c" ] && { printf '%s' "$c"; return 0; }
    done
    local found
    found="$(find /root /opt /srv /data* -maxdepth 6 -type f \
                \( -name 'emqx-*-arm64.tar.gz' -o -name 'emqx-*-arm64.tar' \) 2>/dev/null \
             | sort | tail -1)"
    [ -n "$found" ] && { printf '%s' "$found"; return 0; }
    return 1
}

# ---------------------------------------------- 读取归档内的镜像名与架构 --
# 用一个 python 片段同时兼容两种 docker save 布局：
#   classic: manifest.json + <id>.json
#   OCI:     manifest.json + blobs/sha256/<id>
read_archive_meta() {
    python3 - "$1" <<'PY' 2>/dev/null || return 1
import json, sys, tarfile
path = sys.argv[1]
try:
    with tarfile.open(path, "r:*") as tf:
        names = set(tf.getnames())
        if "manifest.json" not in names:
            sys.exit(1)
        manifest = json.load(tf.extractfile("manifest.json"))
        entry = manifest[0]
        repo_tag = (entry.get("RepoTags") or [""])[0]
        cfg_name = entry.get("Config", "")
        arch = os_name = "unknown"
        if cfg_name and cfg_name in names:
            cfg = json.load(tf.extractfile(cfg_name))
            arch = cfg.get("architecture") or "unknown"
            os_name = cfg.get("os") or "unknown"
        print(repo_tag)
        print(arch)
        print(os_name)
except Exception:
    sys.exit(1)
PY
}

# ----------------------------------------------------- sha256 完整性校验 --
verify_archive() {
    local f="$1" sha_file cand
    for cand in "${f}.sha256" "$(dirname "$f")/$(basename "$f").sha256"; do
        [ -f "$cand" ] && { sha_file="$cand"; break; }
    done
    if [ -z "${sha_file:-}" ]; then
        info "未找到 .sha256，跳过完整性校验"
        return 0
    fi
    info "校验 sha256 …"
    local expect actual
    expect="$(awk '{print $1}' "$sha_file" | head -1)"
    actual="$(sha256sum "$f" | awk '{print $1}')"
    if [ "$expect" = "$actual" ]; then
        ok "sha256 校验通过"
    else
        warn "sha256 不匹配！"
        warn "  期望: $expect"
        warn "  实际: $actual"
        [ "$SKIP_VERIFY" -eq 1 ] && warn "已指定 --skip-verify，继续" || die "离线包可能损坏，请重新传输（或加 --skip-verify 强行继续）"
    fi
}

# --------------------------------------------- 判断镜像是否已在本地可用 --
image_ok() {  # $1=镜像名 $2=期望架构
    docker image inspect "$1" >/dev/null 2>&1 || return 1
    local a
    a="$(docker image inspect --format '{{.Architecture}}' "$1" 2>/dev/null)"
    [ "$a" = "$2" ]
}

resolve_local_image() {  # $1=期望架构
    local want="$1" c
    if [ -n "$IMAGE" ]; then
        image_ok "$IMAGE" "$want" || die "指定的镜像不存在或架构不符: $IMAGE（期望 $want）"
        printf '%s' "$IMAGE"; return 0
    fi
    for c in "emqx/emqx:${VERSION_DEFAULT}-${want}" "emqx/emqx:${VERSION_DEFAULT}" \
             "emqx/emqx:${want}" "emqx/emqx:latest"; do
        if image_ok "$c" "$want"; then printf '%s' "$c"; return 0; fi
    done
    # 兜底：任意 emqx 镜像里架构匹配的第一个
    for c in $(docker images --format '{{.Repository}}:{{.Tag}}' | grep '^emqx/' || true); do
        if image_ok "$c" "$want"; then printf '%s' "$c"; return 0; fi
    done
    return 1
}

# ------------------------------------------------------------------ 就绪 --
port_open() {
    local port="$1" host="${2:-127.0.0.1}"
    (exec 3<>"/dev/tcp/${host}/${port}") 2>/dev/null && { exec 3<&- 3>&-; return 0; }
    return 1
}

port_in_use() {
    if command -v ss >/dev/null 2>&1; then
        ss -lnt 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$1$"
    else
        port_open "$1"
    fi
}

container_exists()  { docker container inspect "$NAME" >/dev/null 2>&1; }
container_running() { [ "$(docker container inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = "true" ]; }

# 节点探活：emqx ping 在 4.x / 5.x / 6.x 都存在且输出 pong；
# emqx ctl status 只有 5.x+ 才有，作为补充判断。
node_alive() {
    docker exec "$NAME" emqx ping 2>/dev/null | grep -qi '^pong'
}

node_status_text() {
    local s
    s="$(docker exec "$NAME" emqx ping 2>/dev/null | tr -d '\r' | head -1)"
    if [ -n "$s" ] && [ "${s#Usage}" = "$s" ]; then
        printf '%s' "$s"
        return 0
    fi
    s="$(docker exec "$NAME" emqx ctl status 2>/dev/null | tr -d '\r' | head -2 | tr '\n' ' ')"
    if [ -n "$s" ] && [ "${s#Usage}" = "$s" ]; then printf '%s' "$s"; return 0; fi
    return 1
}

emqx_version_text() {
    docker exec "$NAME" emqx versions 2>/dev/null \
        | tr -d '\r' | awk '/^\*/ {print $2; exit}' | head -1
}

wait_ready() {
    local sec="${1:-120}" i
    [ "$sec" -eq 0 ] && return 0
    info "等待 EMQX 就绪（最多 ${sec}s）…"
    for ((i = 1; i <= sec; i++)); do
        if ! container_running; then
            warn "容器已退出，最近日志："
            docker logs --tail 40 "$NAME" 2>&1 | sed 's/^/    /'
            return 1
        fi
        # 端口开放 != 应用就绪（ERTS 启动需要时间），必须再做一次节点探活
        local dash_ok=1
        if [ "$DASH_ENABLED" -eq 1 ]; then
            port_open "$DASH_PORT" "$DASH_PROBE_HOST" || dash_ok=0
        fi
        if port_open "$MQTT_PORT" "$MQTT_PROBE_HOST" && [ "$dash_ok" -eq 1 ] && node_alive; then
            ok "EMQX 就绪（${i}s）"
            return 0
        fi
        sleep 1
    done
    warn "等待 ${sec}s 超时；执行 ./run_emqx.sh logs 排查"
    return 1
}

selfcheck() {
    local rc=0 code
    printf '\n── 连通性自检 ──\n'
    port_open "$MQTT_PORT" "$MQTT_PROBE_HOST" && ok "MQTT 端口 ${MQTT_PROBE_HOST}:${MQTT_PORT} 可连接" || { warn "MQTT 端口 ${MQTT_PROBE_HOST}:${MQTT_PORT} 不可连接"; rc=1; }
    if [ "$DASH_ENABLED" -eq 1 ]; then
        port_open "$DASH_PORT" "$DASH_PROBE_HOST" && ok "Dashboard 端口 ${DASH_PROBE_HOST}:${DASH_PORT} 可连接" || { warn "Dashboard 端口 ${DASH_PROBE_HOST}:${DASH_PORT} 不可连接"; rc=1; }
    else
        ok "Dashboard 已关闭（不监听 18083）"
    fi

    if node_alive; then
        ok "节点探活: $(node_status_text)"
    else
        warn "节点探活失败（emqx ping 无 pong），服务可能仍在启动"
        rc=1
    fi

    if [ "$DASH_ENABLED" -eq 1 ]; then
        code="$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://${DASH_PROBE_HOST}:${DASH_PORT}/" 2>/dev/null || echo 000)"
        if [ "$code" = "200" ]; then
            ok "Dashboard HTTP 200（http://${DASH_PROBE_HOST}:${DASH_PORT}/）"
        else
            warn "Dashboard 无响应（HTTP ${code}，可能仍在启动）"
            rc=1
        fi
    fi
    return "$rc"
}

warn_if_dashboard_exposed() {
    local bind
    bind="$(docker port "$NAME" 18083 2>/dev/null | head -1)"
    [ -n "$bind" ] || return 0
    if [ "$DASH_ENABLED" -eq 0 ]; then
        warn "现有容器仍发布 18083（${bind}）；请执行 ./run_emqx.sh up --recreate 重建以关闭 Dashboard"
        return 0
    fi
    case "$bind" in
        127.0.0.1:*|\[::1\]:*) ;;
        *) warn "现有容器 18083 绑定为 ${bind}，未收口到本机；请执行 ./run_emqx.sh up --recreate 重建" ;;
    esac
}

# ------------------------------------------------------------------- up --
do_up() {
    local want="$HOST_ARCH_NORM" img="" arch_checked=0

    # 1) 载入 / 解析离线包
    if [ -z "$IMAGE" ] && [ "$NO_LOAD" -eq 0 ]; then
        local tar=""
        if tar="$(find_archive)"; then
            info "离线包: $tar"
            local meta repo_tag img_arch img_os
            if meta="$(read_archive_meta "$tar")"; then
                repo_tag="$(sed -n 1p <<<"$meta")"
                img_arch="$(sed -n 2p <<<"$meta")"
                img_os="$(sed -n 3p <<<"$meta")"
                info "包内镜像: ${repo_tag:-<无 tag>}  架构=${img_arch}/${img_os}"
                [ -n "$img_arch" ] && [ "$img_arch" != "unknown" ] && want="$img_arch"
                arch_checked=1
            else
                warn "无法解析归档 manifest，按文件名猜架构"
                [[ "$tar" == *arm64* ]] && want="arm64"
                [[ "$tar" == *amd64* ]] && want="amd64"
            fi

            # 2) 架构可行性
            if [ "$want" != "$HOST_ARCH_NORM" ]; then
                local qn handler
                case "$want" in
                    arm64) qn="aarch64" ;;
                    amd64) qn="x86_64" ;;
                    *)     qn="$want" ;;
                esac
                handler="/proc/sys/fs/binfmt_misc/qemu-${qn}"
                warn "镜像架构(${want}) 与宿主(${HOST_ARCH_NORM}) 不一致！"
                if [ -e "$handler" ] && grep -q '^enabled' "$handler" 2>/dev/null; then
                    info "已启用 ${handler}，可跨架构运行（明显变慢，仅供验证）"
                else
                    warn "未检测到 qemu-${qn} 模拟器，该镜像在本机**无法运行**（会 exec format error）。"
                    warn "若本机不是目标机，请把离线包拷到 ${want} 主机上执行本脚本。"
                    warn "确需跨架构跑："
                    warn "    docker run --privileged --rm tonistiigi/binfmt --install ${want}"
                    [ "$FORCE" -eq 1 ] || die "已中止。确认要继续请加 --force（不推荐）。"
                fi
            fi
        else
            warn "未找到离线包，尝试使用本地已有镜像"
        fi
    fi

    # 3) 本地是否已有可用镜像
    if img="$(resolve_local_image "$want")"; then
        ok "使用本地镜像: $img"
    else
        [ "$NO_LOAD" -eq 1 ] && die "已指定 --no-load，但本地没有架构为 ${want} 的 emqx 镜像"
        local tar
        tar="$(find_archive)" || die "本地无可用镜像，且找不到离线包（用 -f 指定）"
        [ "$SKIP_VERIFY" -eq 1 ] || verify_archive "$tar"
        [ "$DRY" -eq 1 ] && { info "[dry-run] gunzip -c '$tar' | docker load"; exit 0; }
        info "加载镜像（约 150MB，需要一点时间）…"
        case "$tar" in
            *.gz) gunzip -c "$tar" | docker load || die "docker load 失败: $tar" ;;
            *)    docker load -i "$tar"     || die "docker load 失败: $tar" ;;
        esac
        img="$(resolve_local_image "$want")" || die "加载后仍找不到架构为 ${want} 的镜像"
        ok "已加载: $img"
    fi

    # 4) 容器处理
    if container_running; then
        local cur
        cur="$(docker container inspect -f '{{.Config.Image}}' "$NAME" 2>/dev/null)"
        if [ "$cur" != "$img" ]; then
            warn "容器 ${NAME} 正在运行，但使用镜像 ${cur}（目标 ${img}）"
            [ "$RECREATE" -eq 1 ] || die "如需切换到 ${img}，请加 --recreate（数据卷保留）"
        else
            ok "容器 ${NAME} 已在运行，无需重复启动"
            warn_if_dashboard_exposed
            do_status
            [ "$FOLLOW" -eq 1 ] && docker logs -f --tail "$LOG_TAIL" "$NAME"
            return 0
        fi
    fi

    if container_exists; then
        local cur
        cur="$(docker container inspect -f '{{.Config.Image}}' "$NAME" 2>/dev/null)"
        if [ "$cur" != "$img" ]; then
            warn "已有容器 ${NAME} 使用镜像 ${cur}，与目标 ${img} 不同"
            [ "$RECREATE" -eq 1 ] || die "加 --recreate 删除旧容器后重建（数据卷/绑定目录保留）"
        fi
        if [ "$RECREATE" -eq 1 ]; then
            if [ "$DRY" -eq 1 ]; then
                info "[dry-run] docker rm -f ${NAME}（数据卷保留）"
            else
                info "删除旧容器 ${NAME} …"
                docker rm -f "$NAME" >/dev/null
            fi
        else
            info "启动已有容器 ${NAME}（不改变挂载配置）"
            [ "$DRY" -eq 1 ] && { info "[dry-run] docker start $NAME"; exit 0; }
            docker start "$NAME" >/dev/null || die "docker start 失败"
            wait_ready "$WAIT_SEC" || true
            warn_if_dashboard_exposed
            do_status
            return 0
        fi
    fi

    # 5) 端口检查
    if [ "$DASH_ENABLED" -eq 1 ]; then
        validate_dash_password
        if [ "$DASH_BIND" = "0.0.0.0" ] || [ "$DASH_BIND" = "::" ]; then
            warn "Dashboard 绑定所有网卡会暴露 18083；建议使用 --dash-bind 127.0.0.1"
        fi
    fi
    port_in_use "$MQTT_PORT" && die "端口 ${MQTT_PORT} 已被占用（用 --mqtt-port 换端口）"
    if [ "$DASH_ENABLED" -eq 1 ]; then
        port_in_use "$DASH_PORT" && die "端口 ${DASH_PORT} 已被占用（用 --dash-port 换端口）"
    fi

    # 6) 组装 docker run
    local -a args=(
        -d
        --name "$NAME"
        --restart unless-stopped
        -p "${MQTT_BIND}:${MQTT_PORT}:1883"
    )
    if [ "$DASH_ENABLED" -eq 1 ]; then
        args+=(
            -p "${DASH_BIND}:${DASH_PORT}:18083"
            -e "EMQX_DASHBOARD__DEFAULT_PASSWORD=\"${DASH_PASSWORD}\""
        )
    else
        args+=(
            -e "EMQX_DASHBOARD__LISTENERS__HTTP__BIND=0"
            -e "EMQX_DASHBOARD__LISTENERS__HTTPS__BIND=0"
        )
    fi
    if [ -f "$EMQX_CONF" ] || [ -f "$EMQX_AUTH_BOOTSTRAP" ]; then
        [ -f "$EMQX_CONF" ] || die "缺少 EMQX 配置文件：$EMQX_CONF（关闭 MQTT 匿名必需）"
        [ -f "$EMQX_AUTH_BOOTSTRAP" ] || die "缺少 MQTT 认证用户文件：$EMQX_AUTH_BOOTSTRAP"
        args+=(
            -v "${EMQX_CONF}:/opt/emqx/etc/emqx.conf:ro"
            -v "${EMQX_AUTH_BOOTSTRAP}:/opt/emqx/etc/auth-built-in-db-bootstrap.csv:ro"
        )
        info "MQTT 匿名访问: 已关闭（挂载 $EMQX_CONF）"
    else
        warn "未找到 emqx/.secrets/emqx.conf 与 emqx/.secrets/emqx_auth_bootstrap.csv，MQTT 将保持允许匿名访问"
    fi

    local vol_prefix="$NAME"
    if [ -n "$DATA_DIR" ]; then
        # --data-dir /data2/emqx  =>  /data2/emqx/data 与 /data2/emqx/log
        local d_data="${DATA_DIR}/data" d_log="${DATA_DIR}/log"
        [ -n "$LOG_DIR" ] && d_log="$LOG_DIR"
        args+=(
            -v "${d_data}:/opt/emqx/data"
            -v "${d_log}:/opt/emqx/log"
        )
        if [ "$DRY" -eq 0 ]; then
            mkdir -p "$d_data" "$d_log" || die "无法创建 ${d_data} / ${d_log}"
            # EMQX 容器内以 uid 1000 运行，宿主机目录必须可写
            chown -R 1000:1000 "$d_data" "$d_log" 2>/dev/null \
                || warn "chown 1000:1000 失败，若启动报权限错误请手动执行: chown -R 1000:1000 ${d_data} ${d_log}"
        fi
        info "数据目录: ${d_data}"
        info "日志目录: ${d_log}"
    else
        args+=(
            -v "${vol_prefix}_data:/opt/emqx/data"
            -v "${vol_prefix}_log:/opt/emqx/log"
        )
        info "持久化: 命名卷 ${vol_prefix}_data / ${vol_prefix}_log"
    fi
    args+=("$img")

    info "启动容器 ${NAME}（镜像 $img）"
    if [ "$DRY" -eq 1 ]; then
        printf '\n# ---------- 将执行的命令（可直接复制）----------\ndocker run'
        for a in "${args[@]}"; do
            case "$a" in
                EMQX_DASHBOARD__DEFAULT_PASSWORD=*) printf ' %q' 'EMQX_DASHBOARD__DEFAULT_PASSWORD=<redacted>' ;;
                *) printf ' %q' "$a" ;;
            esac
        done
        printf '\n# ----------------------------------------------\n\n'
        exit 0
    fi
    docker run "${args[@]}" >/dev/null || die "docker run 失败，查看：docker logs $NAME"

    # 7) 等就绪 + 自检
    wait_ready "$WAIT_SEC" || true
    do_status
    selfcheck && ok "自检通过" || warn "自检未全部通过，请查看日志: ./run_emqx.sh logs"

    printf '\n══════════════════════════════════════════════════════════════\n'
    ok "EMQX 已启动"
    info "MQTT 地址   : mqtt://<服务器IP>:${MQTT_PORT}   (绑定 ${MQTT_BIND})"
    if [ "$DASH_ENABLED" -eq 1 ]; then
        info "Dashboard   : http://${DASH_BIND}:${DASH_PORT}   (仅本机；远程请走 SSH 隧道或 nginx HTTPS)"
    else
        info "Dashboard   : 已关闭（不监听、不发布 18083）"
    fi
    info "数据卷路径  : ./run_emqx.sh status 查看"
    info "查看日志    : ./run_emqx.sh logs --follow"
    info "停止服务    : ./run_emqx.sh down"
    printf '══════════════════════════════════════════════════════════════\n'

    [ "$FOLLOW" -eq 1 ] && docker logs -f --tail "$LOG_TAIL" "$NAME"
    return 0
}

# ----------------------------------------------------------------- down --
do_down() {
    if container_exists; then
        info "停止并删除容器 ${NAME} …"
        [ "$DRY" -eq 1 ] && { info "[dry-run] docker rm -f $NAME"; exit 0; }
        docker rm -f "$NAME" >/dev/null || die "删除容器失败"
        ok "容器已删除"
    else
        ok "容器 ${NAME} 不存在，无需停止"
    fi
    if [ "$PURGE" -eq 1 ]; then
        local v
        for v in "${NAME}_data" "${NAME}_log"; do
            if docker volume inspect "$v" >/dev/null 2>&1; then
                [ "$DRY" -eq 1 ] && { info "[dry-run] docker volume rm $v"; continue; }
                docker volume rm "$v" >/dev/null && ok "已删除数据卷 $v"
            fi
        done
        [ -n "$DATA_DIR" ] && warn "绑定的宿主机目录 ${DATA_DIR} 未删除（需手动清理）"
    else
        info "数据卷已保留: ${NAME}_data / ${NAME}_log（--purge 可一并删除）"
    fi
    return 0
}

# -------------------------------------------------------------- restart --
do_restart() {
    container_exists || die "容器 ${NAME} 不存在，请先执行 ./run_emqx.sh up"
    info "重启 ${NAME} …"
    [ "$DRY" -eq 1 ] && { info "[dry-run] docker restart $NAME"; exit 0; }
    docker restart "$NAME" >/dev/null || die "重启失败"
    wait_ready "$WAIT_SEC" || true
    do_status
}

# -------------------------------------------------------------- passwd --
do_passwd() {
    validate_dash_password
    container_running || die "容器 ${NAME} 未运行"
    info "修改 Dashboard admin 密码（不回显）…"
    docker exec "$NAME" emqx ctl admins passwd admin "$DASH_PASSWORD" >/dev/null \
        || die "修改失败（请确认容器为 EMQX 6.x）"
    ok "Dashboard 密码已更新"
}

# --------------------------------------------------------------- status --
do_status() {
    printf '\n── 容器状态 ──\n'
    if ! container_exists; then
        warn "容器 ${NAME} 不存在"
        return 0
    fi
    docker ps -a --filter "name=^/${NAME}$" \
        --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'

    printf '\n── 端口探测 ──\n'
    if port_open "$MQTT_PORT" "$MQTT_PROBE_HOST"; then
        printf '  %-18s \033[32m可连接\033[0m\n' "${MQTT_PROBE_HOST}:${MQTT_PORT}"
    else
        printf '  %-18s \033[31m不可连接\033[0m\n' "${MQTT_PROBE_HOST}:${MQTT_PORT}"
    fi
    if [ "$DASH_ENABLED" -eq 1 ]; then
        if port_open "$DASH_PORT" "$DASH_PROBE_HOST"; then
            printf '  %-18s \033[32m可连接\033[0m\n' "${DASH_PROBE_HOST}:${DASH_PORT}"
        else
            printf '  %-18s \033[31m不可连接\033[0m\n' "${DASH_PROBE_HOST}:${DASH_PORT}"
        fi
    else
        printf '  %-18s \033[33m已关闭\033[0m\n' "Dashboard(18083)"
    fi

    printf '\n── 镜像 / 节点 ──\n'
    local img arch
    img="$(docker container inspect -f '{{.Config.Image}}' "$NAME" 2>/dev/null)"
    arch="$(docker image inspect --format '{{.Architecture}}' "$img" 2>/dev/null)"
    printf '  镜像: %s (arch=%s, 本机=%s)\n' "$img" "${arch:-?}" "$HOST_ARCH_NORM"
    printf '  版本: %s\n' "$(emqx_version_text || echo '?')"
    printf '  节点: %s\n' "$(node_status_text || echo '不可用')"

    printf '\n── 数据卷在宿主机上的路径 ──\n'
    docker inspect -f '{{range .Mounts}}  {{.Type}}  {{.Destination}}  <-  {{if .Name}}{{.Name}}  ({{.Source}}){{else}}{{.Source}}{{end}}{{"\n"}}{{end}}' "$NAME" 2>/dev/null
    return 0
}

# ----------------------------------------------------------------- logs --
do_logs() {
    container_exists || die "容器 ${NAME} 不存在"
    if [ "$FOLLOW" -eq 1 ]; then
        docker logs -f --tail "$LOG_TAIL" "$NAME"
    else
        docker logs --tail "$LOG_TAIL" "$NAME"
    fi
}

# --------------------------------------------------------------- verify --
do_verify() {
    container_exists || die "容器 ${NAME} 不存在，请先 ./run_emqx.sh up"
    container_running || die "容器 ${NAME} 未运行"
    selfcheck
}

case "$ACTION" in
    up)      do_up ;;
    down)    do_down ;;
    restart) do_restart ;;
    status)  do_status ;;
    logs)    do_logs ;;
    verify)  do_verify ;;
    passwd)  do_passwd ;;
    *)       die "未知子命令: $ACTION" ;;
esac
