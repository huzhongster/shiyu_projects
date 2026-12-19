#!/usr/bin/env bash
# =============================================================================
# EMQX —— 加载离线镜像包并启动 MQTT Broker 容器（幂等，可反复执行）
# -----------------------------------------------------------------------------
# 面向：麒麟 V10 (aarch64) 目标机 / 任意已安装 Docker 的 Linux。
# 不依赖 docker compose；镜像不存在时自动从 dist/ 下的 .tar.gz 加载。
#
# 用法:
#   ./02_start_emqx.sh [up|down|restart|status|logs|paths|verify] [选项]
#
#   up        （默认）加载镜像(若缺失) → 启动容器 → 等待端口就绪 → 自检 MQTT 收发
#   down       停止并删除容器（数据卷默认保留，--purge 连数据一起删）
#   restart    重启容器
#   status     查看容器状态 / 端口 / 镜像架构 / 节点信息
#   logs       查看容器日志（默认跟踪，Ctrl+C 退出）
#   paths      打印数据卷在宿主机上的真实路径
#   verify     只做连通性自检（不启动、不修改任何东西）
#
# 选项:
#   --version VER      EMQX 版本，默认 6.3.3（用于找默认离线包名）
#   --arch ARCH        目标架构，默认 auto（跟随本机；可选 arm64 / amd64）
#   --image IMG        直接指定已存在的本地镜像，跳过 tar 加载
#   --tar FILE         离线包路径，默认 <脚本目录>/dist/emqx-<VER>-<ARCH>.tar.gz
#   --name NAME        容器名，默认 emqx
#   --mqtt-port PORT   MQTT 端口，默认 1883
#   --dash-port PORT   Dashboard 端口，默认 18083
#   --bind-dir DIR     用宿主机目录持久化（默认用 docker 命名卷）
#   --volume-prefix P  命名卷前缀，默认 emqx
#   --wait SEC         等待 Broker 就绪的秒数，默认 90（0=不等）
#   --purge            down 时一并删除数据卷
#   --follow           up 完成后继续跟踪日志
#   --tail N           logs 显示最后 N 行，默认 200
#   -h | --help        显示帮助
#
# 端口说明:
#   1883   MQTT TCP       设备/采集程序连接
#   18083  Dashboard      浏览器打开 http://<IP>:18083 ，默认 admin / public
#
# 退出码: 0=成功  1=失败  2=用法/环境错误
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

ACTION="up"
VERSION="6.3.3"
TARGET_ARCH="auto"
IMAGE=""
TAR_PATH=""
NAME="emqx"
MQTT_PORT="1883"
DASH_PORT="18083"
BIND_DIR=""
VOLUME_PREFIX=""          # 空=跟随 --name，避免误删其它容器的数据卷
WAIT_SEC=90
PURGE=0
FOLLOW=0
LOG_TAIL=200

info() { printf '[INFO] %s\n' "$*"; }
ok()   { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '4,/^# =====================/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }

# ---------------------------------------------------------------------------
# 参数解析（第一个非选项参数视为子命令）
# ---------------------------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    up|down|restart|status|logs|paths|verify) ACTION="$1"; shift ;;
    --version)       VERSION="${2:?--version 需要参数}"; shift 2 ;;
    --arch)          TARGET_ARCH="${2:?--arch 需要参数}"; shift 2 ;;
    --image)         IMAGE="${2:?--image 需要参数}"; shift 2 ;;
    --tar)           TAR_PATH="${2:?--tar 需要参数}"; shift 2 ;;
    --name)          NAME="${2:?--name 需要参数}"; shift 2 ;;
    --mqtt-port)     MQTT_PORT="${2:?--mqtt-port 需要参数}"; shift 2 ;;
    --dash-port)     DASH_PORT="${2:?--dash-port 需要参数}"; shift 2 ;;
    --bind-dir)      BIND_DIR="${2:?--bind-dir 需要参数}"; shift 2 ;;
    --volume-prefix) VOLUME_PREFIX="${2:?--volume-prefix 需要参数}"; shift 2 ;;
    --wait)          WAIT_SEC="${2:?--wait 需要参数}"; shift 2 ;;
    --purge)         PURGE=1; shift ;;
    --follow)        FOLLOW=1; shift ;;
    --tail)          LOG_TAIL="${2:?--tail 需要参数}"; shift 2 ;;
    -h|--help)       usage ;;
    *) die "未知参数: $1（用 --help 查看用法）" ;;
  esac
done

command -v docker >/dev/null 2>&1 || die "未找到 docker，请先安装 Docker"
docker info >/dev/null 2>&1 || die "Docker 守护进程不可用（尝试 systemctl start docker）"

# 数据卷前缀默认等于容器名，防止 --purge 误删同名前缀的其它容器数据
[ -n "$VOLUME_PREFIX" ] || VOLUME_PREFIX="$NAME"

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
  aarch64|arm64) HOST_ARCH_NORM="arm64" ;;
  x86_64|amd64)  HOST_ARCH_NORM="amd64" ;;
  *)             HOST_ARCH_NORM="$HOST_ARCH" ;;
esac

# 目标架构：默认跟随本机；麒麟 ARM 上自动为 arm64
case "$TARGET_ARCH" in
  auto) IMG_ARCH="$HOST_ARCH_NORM" ;;
  arm64|aarch64) IMG_ARCH="arm64" ;;
  amd64|x86_64) IMG_ARCH="amd64" ;;
  *) die "不支持的 --arch: $TARGET_ARCH（auto / arm64 / amd64）" ;;
esac
if [ "$IMG_ARCH" != "$HOST_ARCH_NORM" ]; then
  warn "目标镜像架构(${IMG_ARCH}) 与本机(${HOST_ARCH_NORM}) 不同，需要 qemu binfmt 才能运行（仅供试跑验证）"
fi

# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------
container_exists()  { docker container inspect "$NAME" >/dev/null 2>&1; }
container_running() { [ "$(docker container inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = "true" ]; }

port_open() {
  local host="$1" port="$2"
  (exec 3<>"/dev/tcp/${host}/${port}") 2>/dev/null && { exec 3<&- 3>&-; return 0; }
  return 1
}

port_in_use() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -lnt 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}$"
  else
    port_open 127.0.0.1 "$port"
  fi
}

# 从 dist/ 里自动挑一个可用的离线包
find_tar() {
  [ -n "$TAR_PATH" ] && { printf '%s' "$TAR_PATH"; return 0; }
  local candidates=(
    "${SCRIPT_DIR}/dist/emqx-${VERSION}-${IMG_ARCH}.tar.gz"
    "${SCRIPT_DIR}/dist/emqx-${VERSION}-${IMG_ARCH}.tar"
  )
  local c
  for c in "${candidates[@]}"; do
    [ -f "$c" ] && { printf '%s' "$c"; return 0; }
  done
  # 兜底：dist 下任意 emqx 包
  local found
  found="$(find "${SCRIPT_DIR}/dist" -maxdepth 1 -type f \( -name 'emqx-*.tar.gz' -o -name 'emqx-*.tar' \) 2>/dev/null | sort | tail -1)"
  [ -n "$found" ] && { printf '%s' "$found"; return 0; }
  return 1
}

# 解析出可用的本地镜像名
resolve_image() {
  local candidate
  if [ -n "$IMAGE" ]; then
    docker image inspect "$IMAGE" >/dev/null 2>&1 || die "指定的镜像不存在: $IMAGE"
    printf '%s' "$IMAGE"
    return 0
  fi
  local list=(
    "emqx/emqx:${VERSION}-${IMG_ARCH}"
    "emqx/emqx:${VERSION}"
    "emqx/emqx:${IMG_ARCH}"
    "emqx/emqx:latest"
  )
  for candidate in "${list[@]}"; do
    if docker image inspect "$candidate" >/dev/null 2>&1; then
      local arch
      arch="$(docker image inspect --format '{{.Architecture}}' "$candidate" 2>/dev/null)"
      if [ "$arch" = "$IMG_ARCH" ]; then
        printf '%s' "$candidate"
        return 0
      fi
      warn "跳过 $candidate（架构 $arch 与目标 $IMG_ARCH 不符）" >&2
    fi
  done
  return 1
}

# 镜像缺失时从离线包加载
ensure_image() {
  local img
  if img="$(resolve_image)"; then
    printf '%s' "$img"
    return 0
  fi

  local tar
  tar="$(find_tar)" || die "本地没有可用镜像，dist/ 下也找不到离线包。请先执行 ./01_pull_emqx_arm64.sh"

  info "从离线包加载镜像: $tar"
  local rc
  case "$tar" in
    *.gz) gunzip -c "$tar" | docker load; rc=$? ;;
    *)    docker load -i "$tar"; rc=$? ;;
  esac
  [ "$rc" -eq 0 ] || die "docker load 失败: $tar"

  img="$(resolve_image)" || die "加载后仍找不到架构为 ${IMG_ARCH} 的镜像"
  printf '%s' "$img"
}

wait_ready() {
  local sec="${1:-90}" i
  [ "$sec" -eq 0 ] && return 0
  info "等待 Broker 就绪（最多 ${sec}s）..."
  local port_seen_at=0 have_paho=0
  find_paho_python >/dev/null 2>&1 && have_paho=1

  for ((i = 1; i <= sec; i++)); do
    if ! container_running; then
      warn "容器已退出，最近日志："
      docker logs --tail 40 "$NAME" 2>&1 | sed 's/^/    /'
      return 1
    fi
    if port_open 127.0.0.1 "$MQTT_PORT" && port_open 127.0.0.1 "$DASH_PORT"; then
      # 端口开放 ≠ 应用就绪（qemu/慢盘下 ERTS 启动需数十秒），再做一次 MQTT 握手
      [ "$have_paho" -eq 1 ] || { ok "Broker 端口就绪（${i}s，未装 paho 跳过 MQTT 握手）"; return 0; }
      if mqtt_ready_probe; then
        ok "Broker 就绪（${i}s，MQTT 握手成功）"
        return 0
      fi
      [ "$port_seen_at" -eq 0 ] && port_seen_at=$i
    fi
    sleep 1
  done

  if [ "$port_seen_at" -gt 0 ]; then
    warn "端口已开放但 ${sec}s 内 MQTT 握手未成功，容器可能仍在启动；执行 docker logs $NAME 排查"
  else
    warn "等待 ${sec}s 超时，端口仍未就绪；执行 docker logs $NAME 排查"
  fi
  return 1
}

# 轻量就绪探测：能 CONNECT 并收到 SUBACK 即认为应用层就绪
mqtt_ready_probe() {
  local py
  py="$(find_paho_python)" || return 2
  "$py" - "$MQTT_PORT" <<'PY' >/dev/null 2>&1
import sys, time
import paho.mqtt.client as mqtt

port = int(sys.argv[1])
state = {"subscribed": False}
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                     client_id="emqx_probe_%d" % int(time.time() * 1000))
client.on_connect = lambda c, u, f, rc, p=None: c.subscribe("emqx/probe", qos=0)
client.on_subscribe = lambda c, u, mid, rc, p=None: state.__setitem__("subscribed", True)
try:
    client.connect("127.0.0.1", port, 3)
    client.loop_start()
except Exception:
    sys.exit(3)
deadline = time.time() + 2.5
while time.time() < deadline and not state["subscribed"]:
    time.sleep(0.05)
client.loop_stop()
try:
    client.disconnect()
except Exception:
    pass
sys.exit(0 if state["subscribed"] else 4)
PY
}

# 找一个装了 paho-mqtt 的 python
find_paho_python() {
  local cand
  for cand in \
    "/root/anaconda3/envs/shiyu/bin/python" \
    "$(command -v python3 2>/dev/null)" \
    "$(command -v python 2>/dev/null)"; do
    [ -n "$cand" ] && [ -x "$cand" ] || continue
    if "$cand" -c 'import paho.mqtt' >/dev/null 2>&1; then
      printf '%s' "$cand"
      return 0
    fi
  done
  return 1
}

# MQTT 自检：有 paho 就做真实收发回环，否则降级为纯 TCP 端口探测
mqtt_selfcheck() {
  local py
  if py="$(find_paho_python)"; then
    "$py" - "$MQTT_PORT" "" "" <<'PY'
import sys, time
import paho.mqtt.client as mqtt

port = int(sys.argv[1])
username = sys.argv[2] if len(sys.argv) > 2 else ""
password = sys.argv[3] if len(sys.argv) > 3 else ""

state = {"subscribed": False, "connected": False}
got = []


def on_connect(client, userdata, flags, rc, properties=None):
    state["connected"] = True
    client.subscribe("emqx/selfcheck", qos=0)


def on_subscribe(client, userdata, mid, rcs, properties=None):
    state["subscribed"] = True


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                     client_id="emqx_selfcheck_%d" % int(time.time()))
client.on_connect = on_connect
client.on_subscribe = on_subscribe
client.on_message = lambda c, u, m: got.append(m.payload.decode(errors="replace"))
if username:
    client.username_pw_set(username, password or None)

try:
    client.connect("127.0.0.1", port, 10)
    client.loop_start()
except Exception as e:
    print("连接失败: %s" % e)
    sys.exit(1)

deadline = time.time() + 5
while time.time() < deadline and not state["subscribed"]:
    time.sleep(0.05)

if not state["subscribed"]:
    client.loop_stop()
    print("已连接但订阅未确认（可能被 ACL 限制），端口可用")
    sys.exit(2)

payload = "ping-%d" % int(time.time())
client.publish("emqx/selfcheck", payload, qos=0)

deadline = time.time() + 4
while time.time() < deadline and not got:
    time.sleep(0.05)

client.loop_stop()
client.disconnect()

if got:
    print("收发回环 OK: %s" % got[0])
    sys.exit(0)
print("已连接、已订阅，但未收到回环消息（可能被 ACL 限制），端口可用")
sys.exit(2)
PY
    return $?
  fi
  if port_open 127.0.0.1 "$MQTT_PORT"; then
    info "未安装 paho-mqtt，仅做 TCP 端口探测：${MQTT_PORT} 可连接"
    return 0
  fi
  return 1
}

# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
do_up() {
  local img
  img="$(ensure_image)" || exit 1
  ok "使用镜像: $img"

  if container_running; then
    ok "容器 ${NAME} 已在运行，无需重复启动"
    do_status
    [ "$FOLLOW" -eq 1 ] && docker logs -f --tail "$LOG_TAIL" "$NAME"
    return 0
  fi

  if container_exists; then
    warn "容器 ${NAME} 存在但未运行，启动它（如需重建请先 ./02_start_emqx.sh down）"
    docker start "$NAME" >/dev/null || die "docker start 失败"
    wait_ready "$WAIT_SEC"
    do_status
    [ "$FOLLOW" -eq 1 ] && docker logs -f --tail "$LOG_TAIL" "$NAME"
    return 0
  fi

  port_in_use "$MQTT_PORT" && die "端口 ${MQTT_PORT} 已被占用，请先释放或用 --mqtt-port 换端口"
  port_in_use "$DASH_PORT" && die "端口 ${DASH_PORT} 已被占用，请先释放或用 --dash-port 换端口"

  local -a run_args=(
    -d
    --name "$NAME"
    --restart unless-stopped
    -p "${MQTT_PORT}:1883"
    -p "${DASH_PORT}:18083"
    -e EMQX_DASHBOARD__DEFAULT_PASSWORD=public
  )

  if [ -n "$BIND_DIR" ]; then
    mkdir -p "${BIND_DIR}/data" "${BIND_DIR}/log" || die "无法创建目录: $BIND_DIR"
    # EMQX 容器内以 uid 1000 运行，绑定宿主目录需要放权，否则无法写数据
    chown -R 1000:1000 "${BIND_DIR}" 2>/dev/null || warn "chown 1000:1000 失败，若启动报权限错误请手动处理: $BIND_DIR"
    run_args+=(
      -v "${BIND_DIR}/data:/opt/emqx/data"
      -v "${BIND_DIR}/log:/opt/emqx/log"
    )
    info "数据持久化: 宿主机目录 ${BIND_DIR}"
  else
    run_args+=(
      -v "${VOLUME_PREFIX}_data:/opt/emqx/data"
      -v "${VOLUME_PREFIX}_log:/opt/emqx/log"
    )
    info "数据持久化: docker 命名卷 ${VOLUME_PREFIX}_data / ${VOLUME_PREFIX}_log"
  fi

  info "启动容器 ${NAME} ..."
  docker run "${run_args[@]}" "$img" >/dev/null || die "docker run 失败"

  wait_ready "$WAIT_SEC" || true
  do_status
  mqtt_selfcheck && ok "MQTT 自检通过" || warn "MQTT 自检未通过，请查看日志: docker logs $NAME"

  printf '\n'
  printf '══════════════════════════════════════════════════════════════\n'
  ok "EMQX 已启动"
  info "MQTT 地址  : mqtt://<服务器IP>:${MQTT_PORT}"
  info "Dashboard  : http://<服务器IP>:${DASH_PORT}  (admin / public，首次登录强制改密)"
  info "查看日志   : ./02_start_emqx.sh logs"
  info "停止服务   : ./02_start_emqx.sh down"
  printf '══════════════════════════════════════════════════════════════\n'

  [ "$FOLLOW" -eq 1 ] && docker logs -f --tail "$LOG_TAIL" "$NAME"
  return 0
}

do_down() {
  if ! container_exists; then
    ok "容器 ${NAME} 不存在，无需停止"
  else
    info "停止并删除容器 ${NAME} ..."
    docker rm -f "$NAME" >/dev/null || die "删除容器失败"
    ok "容器已删除"
  fi
  if [ "$PURGE" -eq 1 ]; then
    local v
    for v in "${VOLUME_PREFIX}_data" "${VOLUME_PREFIX}_log"; do
      if docker volume inspect "$v" >/dev/null 2>&1; then
        docker volume rm "$v" >/dev/null && ok "已删除数据卷 $v"
      fi
    done
    [ -n "$BIND_DIR" ] && warn "绑定的宿主机目录 ${BIND_DIR} 未删除（需手动清理）"
  else
    info "数据卷已保留: ${VOLUME_PREFIX}_data / ${VOLUME_PREFIX}_log（--purge 可一并删除）"
  fi
  return 0
}

do_restart() {
  container_exists || die "容器 ${NAME} 不存在，请先执行 ./02_start_emqx.sh up"
  info "重启 ${NAME} ..."
  docker restart "$NAME" >/dev/null || die "重启失败"
  wait_ready "$WAIT_SEC" || true
  do_status
}

do_status() {
  printf '\n── 容器状态 ──\n'
  if container_exists; then
    docker ps -a --filter "name=^/${NAME}$" \
      --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
  else
    warn "容器 ${NAME} 不存在"
    return 0
  fi

  printf '\n── 端口探测 ──\n'
  local p
  for p in "$MQTT_PORT" "$DASH_PORT"; do
    if port_open 127.0.0.1 "$p"; then
      printf '  %-6s \033[32m可连接\033[0m\n' "$p"
    else
      printf '  %-6s \033[31m不可连接\033[0m\n' "$p"
    fi
  done

  printf '\n── 镜像/节点信息 ──\n'
  local img arch
  img="$(docker container inspect -f '{{.Config.Image}}' "$NAME" 2>/dev/null)"
  arch="$(docker image inspect --format '{{.Architecture}}' "$img" 2>/dev/null)"
  printf '  镜像: %s (arch=%s, 本机=%s)\n' "$img" "${arch:-?}" "$HOST_ARCH_NORM"
  local node
  node="$(docker exec "$NAME" emqx ctl status 2>/dev/null | grep -iE 'node|running|emqx' | head -3 | tr '\n' ' ')"
  printf '  节点: %s\n' "${node:-（ctl 不可用，忽略）}"
  return 0
}

do_logs() {
  container_exists || die "容器 ${NAME} 不存在"
  docker logs -f --tail "$LOG_TAIL" "$NAME"
}

do_paths() {
  container_exists || die "容器 ${NAME} 不存在"
  printf '\n── 数据卷在宿主机上的真实路径 ──\n'
  docker inspect -f '{{range .Mounts}}  {{.Type}}\t{{.Name}}{{.Source}}\t-> {{.Destination}}
{{end}}' "$NAME"
  printf '\n── 若为命名卷，可直接访问 _data 目录 ──\n'
  docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}  {{.Name}}: {{.Mountpoint}}
{{end}}{{end}}' "$NAME"
}

do_verify() {
  local rc=0
  printf '\n── 连通性自检 ──\n'
  port_open 127.0.0.1 "$MQTT_PORT" && ok "MQTT 端口 ${MQTT_PORT} 可连接" || { warn "MQTT 端口 ${MQTT_PORT} 不可连接"; rc=1; }
  port_open 127.0.0.1 "$DASH_PORT" && ok "Dashboard 端口 ${DASH_PORT} 可连接" || { warn "Dashboard 端口 ${DASH_PORT} 不可连接"; rc=1; }
  if [ "$rc" -eq 0 ]; then
    mqtt_selfcheck && ok "MQTT 收发回环正常" || { warn "MQTT 收发回环失败"; rc=1; }
  fi
  return "$rc"
}

case "$ACTION" in
  up)      do_up ;;
  down)    do_down ;;
  restart) do_restart ;;
  status)  do_status ;;
  logs)    do_logs ;;
  paths)   do_paths ;;
  verify)  do_verify ;;
  *)       die "未知子命令: $ACTION" ;;
esac
