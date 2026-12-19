#!/usr/bin/env bash
# =============================================================================
# DeepAgent PLC —— 用离线镜像包启动应用容器，并自动做接口冒烟测试
# -----------------------------------------------------------------------------
# 面向：麒麟 V10 (aarch64) 目标机 / 任意已安装 Docker 的 Linux
# 特点：幂等（重复执行会重建容器）、不依赖 docker compose、不改动任何镜像内容
#
# 用法:
#   ./start_app_image.sh [up|down|status|logs|paths] [选项]
#
#   up        （默认）加载 tar（若镜像不在本地）→ 启动容器 → 实时打印启动日志 → 等 /health → 冒烟测试
#   down      停止并删除容器（保留数据目录）
#   status    查看容器状态 + /health 探测
#   logs      查看容器日志（默认跟踪输出，Ctrl+C 退出；支持过滤）
#   paths     只打印日志/数据在宿主机上的真实路径，便于直接 tail/grep 文件
#
# 日志相关选项（up 与 logs 通用）:
#   --follow            启动完成后继续跟踪日志（等价于 logs -f），Ctrl+C 退出
#   --logs MODE         启动期间的日志模式: progress(默认，边等边打印) | quiet(不打印) | follow(打印并持续跟踪)
#   --tail N            只显示最后 N 行，默认 200
#   --since TIME        只显示该时间之后的日志（10m / 2h / 2026-10-25T10:00:00 / unix 秒）
#   --grep PATTERN      只显示匹配的行（不区分大小写）
#   --errors            只显示 ERROR/CRITICAL/Traceback/WARNING 等异常行
#   --files             列出宿主机上的日志目录与文件（不读取内容）
#   --log-raw           打印不做任何修饰的原始日志（不加前缀、不截断）
#
# 选项:
#   --tar PATH            镜像 tar 路径，默认自动查找 ./deepagent-plc-arm64.tar
#   --image REPO:TAG      镜像名，默认从 tar 的 manifest.json 自动识别
#   --name NAME           容器名，默认 deepagent-plc
#   --port PORT           宿主机端口，默认 8000（映射到容器内 8000）
#   --bind ADDR           监听地址，默认 0.0.0.0（仅本机可用可设 127.0.0.1）
#   --env-file PATH       环境变量文件，默认 ./.env（存在才使用）
#   --data-dir PATH       /app/data 挂载点，默认 ./runtime/data
#   --log-dir PATH        /app/log  挂载点，默认 ./runtime/log
#   --public-base-url URL 产物下载链接的对外地址，默认 http://<本机IP>:<port>
#   --wait SEC            等待 /health 就绪的秒数，默认 240
#   --user/--password     透传给冒烟测试的真实登录账号（可选）
#   --stack/--expect-db   透传给冒烟测试（全栈环境使用，见 smoke_test_api.sh）
#   --force-load          即使本地已有同名镜像也重新 load
#   --keep                容器已存在时报错退出，而不是删除重建
#   --force-arch          非 aarch64 主机也允许继续（仅用于调试）
#   --no-verify           启动后不跑冒烟测试
#   -h | --help           显示帮助
#
# 示例:
#   ./start_app_image.sh --tar /opt/deepagent-plc/bundle/deepagent-plc-arm64.tar
#   ./start_app_image.sh --tar ./deepagent-plc-arm64.tar --port 8000 --user admin --password 'Admin@123'
#   ./start_app_image.sh --logs follow                  # 启动并持续盯着日志
#   ./start_app_image.sh logs --errors --since 10m      # 只看最近 10 分钟的报错
#   ./start_app_image.sh logs --tail 50 --grep uvicorn  # 过滤关键字
#   ./start_app_image.sh paths                          # 日志文件在哪
#   ./start_app_image.sh status
#   ./start_app_image.sh down
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ACTION="up"
TAR_PATH=""
IMAGE=""
NAME="deepagent-plc"
PORT="8000"
BIND="0.0.0.0"
ENV_FILE="./.env"
DATA_DIR="./runtime/data"
LOG_DIR="./runtime/log"
PUBLIC_BASE_URL_OPT=""
WAIT_SEC=240
LOGIN_USER=""
LOGIN_PASS=""
STACK_FLAG=0
EXPECT_DB_FLAG=0
FORCE_LOAD=0
KEEP=0
FORCE_ARCH=0
NO_VERIFY=0

# ── 日志相关 ──
LOG_MODE="progress"      # progress | quiet | follow
LOG_TAIL=200
LOG_SINCE=""
LOG_GREP=""
LOG_ERRORS=0
LOG_FILES=0
LOG_RAW=0
LOG_MAX_FLUSH=40         # 启动等待期间单次最多打印的日志行数
LOGS_FOLLOW=1            # logs 子命令默认跟踪
log_is_quiet() { [ "$LOG_MODE" = "quiet" ]; }

say()  { printf '%s\n' "$*"; }
info() { printf '[INFO] %s\n' "$*"; }
ok()   { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }
hr()   { printf '%s\n' "------------------------------------------------------------------------"; }

usage() { sed -n '4,/^# =====================/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }

# ── 参数解析 ─────────────────────────────────────────────────────────────────
while [ $# -gt 0 ]; do
    case "$1" in
        up|down|status|logs|paths) ACTION="$1"; shift ;;
        --tar)              TAR_PATH="${2:?--tar 需要参数}"; shift 2 ;;
        --image)            IMAGE="${2:?--image 需要参数}"; shift 2 ;;
        --name)             NAME="${2:?--name 需要参数}"; shift 2 ;;
        --port)             PORT="${2:?--port 需要参数}"; shift 2 ;;
        --bind)             BIND="${2:?--bind 需要参数}"; shift 2 ;;
        --env-file)         ENV_FILE="${2:?--env-file 需要参数}"; shift 2 ;;
        --data-dir)         DATA_DIR="${2:?--data-dir 需要参数}"; shift 2 ;;
        --log-dir)          LOG_DIR="${2:?--log-dir 需要参数}"; shift 2 ;;
        --public-base-url)  PUBLIC_BASE_URL_OPT="${2:?--public-base-url 需要参数}"; shift 2 ;;
        --wait)             WAIT_SEC="${2:?--wait 需要参数}"; shift 2 ;;
        --user)             LOGIN_USER="${2:?--user 需要参数}"; shift 2 ;;
        --password)         LOGIN_PASS="${2:?--password 需要参数}"; shift 2 ;;
        --stack)            STACK_FLAG=1; shift ;;
        --expect-db)        EXPECT_DB_FLAG=1; shift ;;
        --force-load)       FORCE_LOAD=1; shift ;;
        --keep)             KEEP=1; shift ;;
        --force-arch)       FORCE_ARCH=1; shift ;;
        --no-verify)        NO_VERIFY=1; shift ;;
        --logs)             LOG_MODE="${2:?--logs 需要参数: progress|quiet|follow}"; shift 2 ;;
        --follow|-f)        LOG_MODE="follow"; LOGS_FOLLOW=1; shift ;;
        --once)             LOGS_FOLLOW=0; shift ;;
        --no-log)           LOG_MODE="quiet"; shift ;;
        --tail)             LOG_TAIL="${2:?--tail 需要参数}"; shift 2 ;;
        --since)            LOG_SINCE="${2:?--since 需要参数}"; shift 2 ;;
        --grep)             LOG_GREP="${2:?--grep 需要参数}"; shift 2 ;;
        --errors)           LOG_ERRORS=1; shift ;;
        --files)            LOG_FILES=1; shift ;;
        --log-raw)          LOG_RAW=1; shift ;;
        -h|--help)          usage ;;
        *) die "未知参数: $1（-h 查看用法）" ;;
    esac
done

case "$LOG_MODE" in
    progress|quiet|follow) ;;
    *) die "--logs 只支持 progress | quiet | follow" ;;
esac

# ── 通用前置检查 ─────────────────────────────────────────────────────────────
preflight_common() {
    local check_arch="${1:-1}"
    command -v docker >/dev/null 2>&1 || die "未找到 docker 命令，请先安装 Docker（见手册 §7.2）"
    docker info >/dev/null 2>&1 || die "Docker 守护进程未运行（systemctl start docker）"

    if [ "$check_arch" -eq 1 ]; then
        local arch
        arch="$(uname -m)"
        if [ "$arch" != "aarch64" ] && [ "$arch" != "arm64" ]; then
            if [ "$FORCE_ARCH" -eq 1 ]; then
                warn "当前主机架构为 $arch（非 aarch64），已按 --force-arch 继续；arm64 镜像可能无法在此运行"
            else
                die "当前主机架构为 $arch，arm64 镜像需要 aarch64 主机。仅调试用途可加 --force-arch"
            fi
        fi
    fi

    if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce 2>/dev/null)" = "Enforcing" ]; then
        SELINUX_LABEL=":z"
        warn "SELinux 为 Enforcing，挂载目录将自动附加 :z 标签"
    else
        SELINUX_LABEL=""
    fi
}
SELINUX_LABEL=""

# 从 tar 的 manifest.json 识别镜像名
detect_image_from_tar() {
    local t="$1"
    tar -xOf "$t" manifest.json 2>/dev/null \
        | tr -d '\n\r' \
        | sed -n 's/.*"RepoTags"[[:space:]]*:[[:space:]]*\[[[:space:]]*"\([^"]*\)".*/\1/p' \
        | head -1
}

find_tar() {
    if [ -n "$TAR_PATH" ]; then
        [ -f "$TAR_PATH" ] || die "指定的 tar 不存在: $TAR_PATH"
        return
    fi
    local cand
    for cand in "./deepagent-plc-arm64.tar" "./images/deepagent-plc-arm64.tar" \
                "./bundle/deepagent-plc-arm64.tar" "./deepagent-plc.tar" \
                "$SCRIPT_DIR/deepagent-plc-arm64.tar"; do
        if [ -f "$cand" ]; then TAR_PATH="$cand"; return; fi
    done
    die "未找到镜像 tar，请用 --tar 指定（例如 --tar /opt/deepagent-plc/bundle/deepagent-plc-arm64.tar）"
}

image_exists() { docker image inspect "$1" >/dev/null 2>&1; }

# =============================================================================
# 日志：路径报告 + 过滤读取
# =============================================================================
# 应用日志全部走 logging.basicConfig（StreamHandler → stdout/stderr），
# 因此「容器日志」= docker logs，这是唯一权威来源；
# 另外 /app/log 与 /app/data 挂在宿主机目录上，业务产物/报告可在宿主机直接看。
log_paths_block() {
    local cid jsonlog
    if ! docker container inspect "$NAME" >/dev/null 2>&1; then
        warn "容器 $NAME 不存在，仅列出目录约定"
    fi
    say "容器名            : $NAME"
    say "看实时日志        : docker logs -f --tail 200 $NAME"
    say "或                : $(basename "$0") logs --follow"
    say ""
    if docker container inspect "$NAME" >/dev/null 2>&1; then
        cid=$(docker container inspect --format '{{.Id}}' "$NAME")
        jsonlog=$(docker container inspect --format '{{.LogPath}}' "$NAME" 2>/dev/null)
        say "容器 ID           : ${cid:0:12}"
        say "docker 日志驱动   : $(docker container inspect --format '{{.HostConfig.LogConfig.Type}}' "$NAME")"
        say "日志文件(driver)  : ${jsonlog:-（driver 不支持文件路径）}"
        [ -n "$jsonlog" ] && say "直接 grep 文件    : grep -Ei 'error|traceback' '$jsonlog' | tail -50"
        say ""
        say "注意: 该 json.log 由 Docker 管理（compose 里配了 max-size/max-file 会轮转），"
        say "      不要手工编辑；容器被删除后该文件也随之消失。"
        say ""
    fi
    say "宿主机挂载目录（本脚本创建时）："
    say "  $DATA_DIR  ←→ 容器 /app/data   （业务日志根目录 /app/data/Log/Log 也在这里）"
    say "  $LOG_DIR  ←→ 容器 /app/log"
    say ""
    local d
    for d in "$DATA_DIR" "$LOG_DIR" "$DATA_DIR/Log/Log"; do
        if [ -d "$d" ]; then
            say "  $d :"
            ls -lhtr "$d" 2>/dev/null | tail -8 | sed 's/^/      /'
        else
            say "  $d : （不存在）"
        fi
    done
    say ""
    say "容器内查看（不依赖宿主机路径）:"
    say "  docker exec $NAME ls -lhtr /app/log /app/data/Log/Log"
    say "  docker exec $NAME tail -n 100 /app/log/*.log 2>/dev/null"
}

# 组装过滤表达式（--errors 与 --grep 可叠加）
log_pattern() {
    local p=""
    [ "$LOG_ERRORS" -eq 1 ] && p='ERROR|CRITICAL|Traceback|Exception|FAILED|WARNING|panic'
    if [ -n "$LOG_GREP" ]; then
        p="${p:+$p|}$LOG_GREP"
    fi
    printf '%s' "$p"
}

# run_logs <跟随?1:0>
run_logs() {
    local follow="$1" args=(--tail "$LOG_TAIL") pattern rc0
    [ -n "$LOG_SINCE" ] && args+=(--since "$LOG_SINCE")
    [ "$follow" -eq 1 ] && args+=(-f)

    pattern="$(log_pattern)"
    if [ -n "$pattern" ]; then
        docker logs "${args[@]}" "$NAME" 2>&1 | grep -Ei --line-buffered -- "$pattern"
        rc0=${PIPESTATUS[0]}
    else
        docker logs "${args[@]}" "$NAME" 2>&1
        rc0=$?
    fi
    [ "${rc0:-0}" -ne 0 ] && warn "docker logs 返回码 $rc0（容器可能不存在或日志已被清理）"
    return 0
}

# =============================================================================
# 子命令：down / status / logs
# =============================================================================
case "$ACTION" in
    down)
        preflight_common 0
        if docker container inspect "$NAME" >/dev/null 2>&1; then
            docker rm -f "$NAME" >/dev/null && ok "容器 $NAME 已停止并删除（数据目录 $DATA_DIR 保留）"
        else
            info "容器 $NAME 不存在，无需操作"
        fi
        exit 0
        ;;
    status)
        preflight_common 0
        if ! docker container inspect "$NAME" >/dev/null 2>&1; then
            die "容器 $NAME 不存在（先执行 ./start_app_image.sh up）"
        fi
        docker ps -a --filter "name=^${NAME}$" \
            --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}'
        say ""
        local_img="$(docker container inspect --format '{{.Config.Image}}' "$NAME")"
        say "镜像架构: $(docker image inspect --format '{{.Architecture}}/{{.Os}}' "$local_img" 2>/dev/null)"
        printf '健康探测: '
        if command -v curl >/dev/null 2>&1; then
            curl -s -m 5 "http://127.0.0.1:${PORT}/health" || printf '（无响应）'
        else
            printf '（本机无 curl，跳过）'
        fi
        say ""
        exit 0
        ;;
    logs)
        preflight_common 0
        if [ "$LOG_FILES" -eq 1 ]; then
            log_paths_block
            exit 0
        fi
        if ! docker container inspect "$NAME" >/dev/null 2>&1; then
            die "容器 $NAME 不存在（先执行 ./start_app_image.sh up）"
        fi
        info "容器 $NAME ｜ 来源: docker logs ｜ tail=$LOG_TAIL ｜ since=${LOG_SINCE:-全部} ｜ 过滤=${LOG_GREP:-无}$([ "$LOG_ERRORS" -eq 1 ] && echo ' + 仅异常行')"
        [ -n "$LOG_SINCE" ] || true
        run_logs "$LOGS_FOLLOW"
        exit 0
        ;;
    paths)
        preflight_common 0
        log_paths_block
        exit 0
        ;;
esac

# =============================================================================
# 主流程：up
# =============================================================================
preflight_common
find_tar
info "镜像包: $TAR_PATH"

if [ -z "$IMAGE" ]; then
    IMAGE="$(detect_image_from_tar "$TAR_PATH")"
    [ -n "$IMAGE" ] && info "从 manifest.json 识别到镜像名: $IMAGE" \
                    || { IMAGE="deepagent-plc:latest"; warn "tar 内未识别到 RepoTags，使用默认镜像名 $IMAGE"; }
fi

# ── 1. 加载镜像 ──────────────────────────────────────────────────────────────
if image_exists "$IMAGE" && [ "$FORCE_LOAD" -eq 0 ]; then
    info "本地已存在镜像 $IMAGE，跳过 load（如需强制重载加 --force-load）"
else
    info "docker load（体积较大，请耐心等待 1–5 分钟）…"
    if ! docker load -i "$TAR_PATH"; then
        die "docker load 失败：tar 可能损坏或不完整（若来自分片包，请先 cat parts/* > x.tar.gz 并 gzip -t 校验）"
    fi
    ok "镜像已加载"
fi

image_exists "$IMAGE" || die "加载后仍找不到镜像 $IMAGE，请核对 --image 参数"

# ── 2. 架构断言（防止误装 amd64）─────────────────────────────────────────────
IMG_ARCH="$(docker image inspect --format '{{.Architecture}}/{{.Os}}' "$IMAGE" 2>/dev/null)"
if [ "$IMG_ARCH" != "arm64/linux" ]; then
    if [ "$FORCE_ARCH" -eq 1 ]; then
        warn "镜像架构为 ${IMG_ARCH:-未知}，非 arm64/linux，已按 --force-arch 继续"
    else
        die "镜像架构为 ${IMG_ARCH:-未知}，不是 arm64/linux —— 极可能 load 了 x86 镜像包，运行会报 exec format error"
    fi
else
    ok "镜像架构校验通过: $IMAGE → $IMG_ARCH"
fi

# ── 3. 端口占用检查 ─────────────────────────────────────────────────────────
if docker container inspect "$NAME" >/dev/null 2>&1; then
    if [ "$KEEP" -eq 1 ]; then
        die "容器 $NAME 已存在（--keep 指定保留）。如需重建请先执行 ./start_app_image.sh down"
    fi
    warn "容器 $NAME 已存在，将删除后重建（数据目录不受影响）"
    docker rm -f "$NAME" >/dev/null
fi

port_busy() {
    local p="$1"
    if command -v ss >/dev/null 2>&1; then
        ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${p}$"
    elif command -v netstat >/dev/null 2>&1; then
        netstat -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${p}$"
    else
        return 1
    fi
}
if port_busy "$PORT"; then
    die "宿主机端口 $PORT 已被占用（ss -ltnp | grep :$PORT 查看，或改用 --port 8001）"
fi

# ── 4. 准备挂载目录 ─────────────────────────────────────────────────────────
mkdir -p "$DATA_DIR" "$LOG_DIR" || die "无法创建目录 $DATA_DIR / $LOG_DIR"
DATA_DIR="$(cd "$DATA_DIR" && pwd)"
LOG_DIR="$(cd "$LOG_DIR" && pwd)"

# ── 5. 组装运行参数 ─────────────────────────────────────────────────────────
HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -z "$HOST_IP" ] && HOST_IP="127.0.0.1"
PUBLIC_BASE_URL="${PUBLIC_BASE_URL_OPT:-http://${HOST_IP}:${PORT}}"

RUN_ARGS=(
    -d
    --name "$NAME"
    --restart unless-stopped
    -p "${BIND}:${PORT}:8000"
    --add-host "host.docker.internal:host-gateway"
    -v "${DATA_DIR}:/app/data${SELINUX_LABEL}"
    -v "${LOG_DIR}:/app/log${SELINUX_LABEL}"
)

if [ -f "$ENV_FILE" ]; then
    info "使用环境变量文件: $ENV_FILE"
    RUN_ARGS+=(--env-file "$ENV_FILE")
    warn "注意：docker run --env-file 不会去掉值两侧的引号（compose 会），若 .env 中有 \"带引号的值\"，"
    warn "      该值会连同引号一起传入。如出现异常，请去掉对应行的引号或改用 -e 显式传入。"
else
    info "未找到 $ENV_FILE，将只使用内置默认值启动（数据库等依赖会不可用，仅适合纯冒烟验证）"
fi

# 显式 -e 追加在 --env-file 之后，可覆盖文件中的同名变量
RUN_ARGS+=(
    -e "RUN_IN_FOREGROUND=1"
    -e "PUBLIC_BASE_URL=${PUBLIC_BASE_URL}"
    -e "TZ=${TZ:-Asia/Shanghai}"
)

say ""
info "启动命令预览："
say "docker run ${RUN_ARGS[*]} $IMAGE"
say ""

# ── 6. 启动 ─────────────────────────────────────────────────────────────────
START_TS=$(date +%s)
CID="$(docker run "${RUN_ARGS[@]}" "$IMAGE")" || die "docker run 失败，请执行 docker logs $NAME 查看原因"
ok "容器已创建: $NAME (${CID:0:12})"

# 后台日志流：docker logs -f --since <启动时刻> → 临时文件，等待期间边等边打印
LOG_PIPE="$(mktemp -t dplc_startup.XXXXXX)"
: > "$LOG_PIPE"
LOG_STREAM_PID=""
cleanup_bg() {
    if [ -n "$LOG_STREAM_PID" ]; then kill "$LOG_STREAM_PID" 2>/dev/null || true; fi
    rm -f "$LOG_PIPE" 2>/dev/null || true
}
trap cleanup_bg EXIT INT TERM

LOGGED=0
flush_logs() {
    [ -n "$LOG_STREAM_PID" ] || return 0
    local total new
    total=$(wc -l < "$LOG_PIPE" 2>/dev/null || echo 0)
    total=${total:-0}
    [ "$total" -le "$LOGGED" ] && return 0
    new=$((total - LOGGED))
    if [ "$new" -gt "$LOG_MAX_FLUSH" ]; then
        tail -n +$((LOGGED + 1)) "$LOG_PIPE" | head -n "$LOG_MAX_FLUSH" | sed 's/^/  │ /'
        say "  │ …（本轮省略 $((new - LOG_MAX_FLUSH)) 行；完整内容: ./start_app_image.sh logs）"
    else
        tail -n +$((LOGGED + 1)) "$LOG_PIPE" | sed 's/^/  │ /'
    fi
    LOGGED="$total"
}

if ! log_is_quiet; then
    docker logs -f --since "$START_TS" "$NAME" >>"$LOG_PIPE" 2>&1 &
    LOG_STREAM_PID=$!
    say ""
    say "──── 启动日志（实时，Ctrl+C 可中断查看，不会停止容器）────────"
fi

# ── 7. 等待 /health 就绪 ────────────────────────────────────────────────────
http_code() {
    local url="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -s -o /dev/null -m 3 -w '%{http_code}' "$url" 2>/dev/null || true
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import sys,urllib.request
try:
    print(urllib.request.urlopen(sys.argv[1],timeout=3).status)
except Exception:
    print("000")' "$url" 2>/dev/null || true
    else
        echo "000"
    fi
}

info "等待服务就绪（最多 ${WAIT_SEC}s）…"
READY=0
DEADLINE=$(( $(date +%s) + WAIT_SEC ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
    if ! docker container inspect "$NAME" >/dev/null 2>&1; then
        say ""
        die "容器 $NAME 已消失（是否被手工删除？）"
    fi
    if [ "$(docker container inspect --format '{{.State.Status}}' "$NAME" 2>/dev/null)" != "running" ]; then
        flush_logs
        say ""
        say "容器已退出（exit code $(docker container inspect --format '{{.State.ExitCode}}' "$NAME" 2>/dev/null)），上述为最后日志："
        docker logs --tail 60 "$NAME" 2>&1 | sed 's/^/  │ /'
        die "容器启动即退出，常见原因：架构不符（exec format error）/ 端口冲突 / 依赖缺失 / 镜像损坏"
    fi
    if ! log_is_quiet; then
        flush_logs
    else
        printf '.'
    fi
    code="$(http_code "http://127.0.0.1:${PORT}/health")"
    if [ "$code" = "200" ]; then READY=1; break; fi
    sleep 3
done

if ! log_is_quiet; then
    flush_logs
    say "──── 启动日志阶段结束 ────────────────────────────────────────"
fi
say ""
[ -n "$LOG_STREAM_PID" ] && { kill "$LOG_STREAM_PID" 2>/dev/null || true; LOG_STREAM_PID=""; }

if [ "$READY" -eq 1 ]; then
    ok "服务已就绪（耗时约 $(( $(date +%s) - START_TS ))s）"
else
    warn "等待 ${WAIT_SEC}s 后 /health 仍未返回 200，继续做冒烟测试以定位具体失败项"
    say "最近 60 行日志："
    docker logs --tail 60 "$NAME" 2>&1 | sed 's/^/  │ /'
fi

say ""
hr
say "访问入口："
say "  后端健康检查 : http://127.0.0.1:${PORT}/health"
say "  API 文档     : http://127.0.0.1:${PORT}/docs"
say "  前端 / 反代  : http://${HOST_IP}:8001/   （需 nginx 容器，本脚本不启动）"
say "  PUBLIC_BASE_URL = ${PUBLIC_BASE_URL}"
say ""
say "查看日志（任选一种）："
say "  ./start_app_image.sh logs                 # 实时跟踪（Ctrl+C 退出，不影响容器）"
say "  ./start_app_image.sh logs --once --tail 300   # 只看最后 300 行"
say "  ./start_app_image.sh logs --errors --since 10m # 只看最近 10 分钟的异常"
say "  ./start_app_image.sh logs --grep uvicorn  # 按关键字过滤"
say "  ./start_app_image.sh paths                # 打印宿主机上的日志文件路径"
say "  docker logs -f --tail 200 $NAME           # 等价的原生命令"
say "  宿主机业务日志目录: $DATA_DIR/Log/Log  （容器内 /app/data/Log/Log）"
say ""
say "容器管理："
say "  ./start_app_image.sh status    # 查看状态"
say "  ./start_app_image.sh down      # 停止并删除容器（保留数据目录）"
hr

# ── 8. 冒烟测试 ─────────────────────────────────────────────────────────────
if [ "$NO_VERIFY" -eq 1 ]; then
    info "已指定 --no-verify，跳过接口冒烟测试"
    exit 0
fi

SMOKE="${SCRIPT_DIR}/smoke_test_api.sh"
if [ ! -x "$SMOKE" ]; then
    if [ -f "$SMOKE" ]; then
        chmod +x "$SMOKE" 2>/dev/null || true
    else
        die "未找到冒烟测试脚本: $SMOKE"
    fi
fi

SMOKE_ARGS=(--base-url "http://127.0.0.1:${PORT}" --container "$NAME")
[ -n "$LOGIN_USER" ] && SMOKE_ARGS+=(--user "$LOGIN_USER" --password "$LOGIN_PASS")
[ "$STACK_FLAG" -eq 1 ] && SMOKE_ARGS+=(--stack)
[ "$EXPECT_DB_FLAG" -eq 1 ] && SMOKE_ARGS+=(--expect-db)

say ""
bash "$SMOKE" "${SMOKE_ARGS[@]}"
SMOKE_RC=$?

if [ "$LOG_MODE" = "follow" ]; then
    say ""
    say "──── 持续跟踪日志（仅显示新产生的行，Ctrl+C 退出，不影响容器）──"
    say "    等价命令: docker logs -f --tail 0 $NAME"
    say ""
    docker logs -f --tail 0 "$NAME" 2>&1
fi

exit "$SMOKE_RC"
