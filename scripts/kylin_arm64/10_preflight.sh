#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 10 · 麒麟目标机部署前体检
#
# 在**目标机**（麒麟 V10 aarch64）上、部署目录内执行：
#   ./10_preflight.sh
#
# 默认会先停掉并删除本平台旧容器、删除本平台旧镜像，再做部署前体检；
# 清理仅针对本平台资源（compose 项目 jac-paint / 容器 jac-paint / 镜像
# ${JAC_IMAGE:-jac-paint}:${JAC_VERSION:-1.0.0}），不影响宿主其它容器。
#
# 只做检查、不清理：
#   ./10_preflight.sh --no-clean
# 任何一项 FAIL 都建议先解决再导入镜像。
# ─────────────────────────────────────────────────────────────
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

APP_PORT="${APP_PORT:-}"
# 与 20_load_and_start.sh 同一套优先级：shell 环境 > .env.prod > 5176。
# （compose 的 ${APP_PORT} 插值不读 env_file，只读 shell 与 .env，所以这里先解析好）
if [ -z "$APP_PORT" ] && [ -f .env.prod ]; then
    APP_PORT="$(sed -n 's/^[[:space:]]*APP_PORT[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 \
                | tr -d '"'"'"' \r')"
fi
APP_PORT="${APP_PORT:-5176}"
export APP_PORT
BACKEND_PORT=8012
MIN_DISK_GB="${MIN_DISK_GB:-20}"
MIN_MEM_GB="${MIN_MEM_GB:-8}"

FAILED=0
pass() { printf '\033[1;32m[ PASS ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[ WARN ]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[ FAIL ]\033[0m %s\n' "$*"; FAILED=$((FAILED + 1)); }
title() { printf '\n\033[1m── %s ──\033[0m\n' "$*"; }

# ── 清理本平台旧容器与镜像（仅 ./10_preflight.sh clean 时执行）──
clean_existing() {
    title "清理旧容器与镜像"
    if ! command -v docker >/dev/null 2>&1; then
        warn "未安装 docker，跳过清理"
        return 0
    fi
    if ! docker info >/dev/null 2>&1; then
        warn "docker daemon 不可用，跳过清理"
        return 0
    fi

    local tag="${JAC_IMAGE:-jac-paint}:${JAC_VERSION:-1.0.0}"

    # 1) compose 管理的容器/网络
    if [ -f docker-compose.yml ] && docker compose version >/dev/null 2>&1; then
        if [ -n "$(docker compose ps -aq 2>/dev/null)" ]; then
            printf '停止并删除 compose 容器（jac-paint）…\n'
            if docker compose down --remove-orphans --timeout 30 >/dev/null 2>&1; then
                pass "已清理 compose 容器"
            else
                warn "docker compose down 失败，继续按名称清理"
            fi
        else
            printf '未发现运行中的 compose 容器\n'
        fi
    fi

    # 2) 兜底：按商品容器名 / compose 项目标签 / 镜像祖先查找并强制删除
    local cids
    cids="$(
        {
            docker ps -aq --filter 'name=^/jac-paint$' 2>/dev/null
            docker ps -aq --filter 'label=com.docker.compose.project=jac-paint' 2>/dev/null
            docker ps -aq --filter "ancestor=${tag}" 2>/dev/null
        } | sort -u | grep . || true
    )"
    if [ -n "$cids" ]; then
        printf '删除残留容器：%s\n' "$(printf '%s' "$cids" | tr '\n' ' ')"
        if docker rm -f $cids >/dev/null 2>&1; then
            pass "已删除残留容器"
        else
            warn "部分容器删除失败（请检查是否有进程占用）"
        fi
    else
        printf '未发现残留容器\n'
    fi

    # 3) 删除本平台镜像（指定 tag；以及仓库名为 jac-paint 的其它 tag）
    local imgs
    imgs="$(
        {
            if docker image inspect "$tag" >/dev/null 2>&1; then printf '%s\n' "$tag"; fi
            docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null \
                | grep -E '^jac-paint(:|$)' || true
        } | sort -u | grep . || true
    )"
    if [ -n "$imgs" ]; then
        printf '删除镜像：%s\n' "$(printf '%s' "$imgs" | tr '\n' ' ')"
        local img
        while IFS= read -r img; do
            [ -n "$img" ] || continue
            if docker rmi -f "$img" >/dev/null 2>&1; then
                pass "已删除镜像 ${img}"
            else
                warn "镜像 ${img} 删除失败（可能仍被其它容器引用）"
            fi
        done <<< "$imgs"
    else
        printf '未发现本平台旧镜像\n'
    fi
}

case "${1:-}" in
    --no-clean|no-clean|check|--check)
        printf '跳过旧容器/镜像清理（只读体检）\n'
        ;;
    *)
        clean_existing
        ;;
esac

printf '江淮涂装平台 · 麒麟 ARM64 部署体检\n'
printf '目录: %s\n' "$DIR"

# ── 1. CPU 架构 ──
title "CPU 架构"
arch="$(uname -m)"
if [ "$arch" = "aarch64" ] || [ "$arch" = "arm64" ]; then
    pass "架构 ${arch}"
else
    fail "架构 ${arch}，本离线包是 linux/arm64，无法在 x86 上运行"
fi

# ── 2. 操作系统 ──
title "操作系统"
if [ -f /etc/kylin-release ]; then
    pass "$(head -1 /etc/kylin-release)"
else
    warn "不是麒麟系统（$(head -1 /etc/os-release 2>/dev/null)），仍可能可用"
fi
kern="$(uname -r)"
kern_major="$(printf '%s' "$kern" | cut -d. -f1)"
kern_minor="$(printf '%s' "$kern" | cut -d. -f2)"
if [ "$kern_major" -gt 4 ] || { [ "$kern_major" -eq 4 ] && [ "$kern_minor" -ge 19 ]; }; then
    pass "内核 ${kern}（≥ 4.19）"
else
    fail "内核 ${kern} 过低，容器特性（cgroup v2 / overlay2）可能不完整"
fi

# ── 3. Docker ──
title "Docker"
if command -v docker >/dev/null 2>&1; then
    dv="$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '?')"
    pass "docker 已安装（server ${dv}）"
    if docker info >/dev/null 2>&1; then
        pass "docker daemon 可用"
    else
        fail "docker daemon 不可用：sudo systemctl start docker / 检查当前用户是否在 docker 组"
    fi
    # CRI-O / podman 环境会缺 compose 插件
    if docker compose version >/dev/null 2>&1; then
        pass "docker compose v2 可用（$(docker compose version --short 2>/dev/null || echo v2)）"
    elif command -v docker-compose >/dev/null 2>&1; then
        warn "只有 docker-compose v1，v2 的 pull_policy / init 字段可能不生效"
    else
        fail "缺少 compose 插件。麒麟源常缺此包，可离线安装到
       /usr/libexec/docker/cli-plugins/docker-compose 并 chmod +x"
    fi
    # 存储驱动
    driver="$(docker info --format '{{.Driver}}' 2>/dev/null || echo '?')"
    case "$driver" in
        overlay2|btrfs) pass "存储驱动 ${driver}" ;;
        *) warn "存储驱动 ${driver}（建议 overlay2）" ;;
    esac
else
    fail "未安装 docker"
fi

# ── 4. 资源 ──
title "磁盘与内存"
data_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)"
avail_gb="$(df -BG "$data_root" 2>/dev/null | awk 'NR==2 {gsub("G","",$4); print $4}')"
if [ -n "${avail_gb:-}" ] && [ "$avail_gb" -ge "$MIN_DISK_GB" ] 2>/dev/null; then
    pass "${data_root} 剩余 ${avail_gb}G（需 ≥ ${MIN_DISK_GB}G）"
else
    fail "${data_root} 剩余 ${avail_gb:-?}G，建议 ≥ ${MIN_DISK_GB}G（镜像 + 日志 + 上传附件）"
fi
mem_gb="$(awk '/MemTotal/ {printf "%.0f", $2/1024/1024}' /proc/meminfo)"
if [ "$mem_gb" -ge "$MIN_MEM_GB" ] 2>/dev/null; then
    pass "内存 ${mem_gb}G"
else
    warn "内存仅 ${mem_gb}G（建议 ≥ ${MIN_MEM_GB}G：pandas + 大模型流式）"
fi

# ── 5. 端口 ──
title "端口占用"
port_busy() {
    # 不用 `ss 'sport = :N'`：部分麒麟版本的 ss 对单字符串过滤式支持不一致
    if command -v ss >/dev/null 2>&1; then
        ss -ltn 2>/dev/null | awk 'NR>1 {print $4}' | grep -qE "[:.]$1\$"
    else
        netstat -ltn 2>/dev/null | awk 'NR>2 {print $4}' | grep -qE "[:.]$1\$"
    fi
}
if port_busy "$APP_PORT"; then
    fail "端口 ${APP_PORT} 已被占用（改 APP_PORT 或停掉占用进程：ss -ltnp | grep :$APP_PORT；也可执行 ./10_preflight.sh clean）"
else
    pass "端口 ${APP_PORT} 空闲（对外访问端口）"
fi
if port_busy "$BACKEND_PORT"; then
    warn "端口 ${BACKEND_PORT} 被占用（容器内后端端口，只要容器不映射到宿主就无影响）"
else
    pass "端口 ${BACKEND_PORT} 空闲"
fi

# ── 6. 时间与时区 ──
title "时间与时区"
if [ "$(date +%Z)" = "CST" ] || [ "$(date +%z)" = "+0800" ]; then
    pass "时区 $(date +%Z%z)，当前 $(date '+%F %T')"
else
    warn "时区 $(date +%Z%z)，镜像内固定 Asia/Shanghai；宿主时间不一致会导致日志对不上"
fi
sync_ok=0
if command -v timedatectl >/dev/null 2>&1; then
    sync_state="$(timedatectl show -p NTPSynchronized --value 2>/dev/null || true)"
    [ "$sync_state" = "yes" ] && sync_ok=1
fi
if [ "$sync_ok" = "0" ] && command -v chronyc >/dev/null 2>&1; then
    chronyc tracking 2>/dev/null | grep -q 'Leap status.*Normal' && sync_ok=1
fi
[ "$sync_ok" = "1" ] && pass "系统时间已通过 NTP/chrony 同步" || fail "系统时间未同步；请先配置 chrony/NTP，保证应用、数据库和日志服务器时间一致"

# ── 7. 部署资产 ──
title "部署资产"
[ -f .env.prod ] && pass ".env.prod 存在" || fail "缺少 .env.prod（cp .env.prod.example .env.prod 后填写）"
if [ -f .env.prod ] && grep -q 'PROD_CHANGE_ME' .env.prod; then
    fail ".env.prod 里仍有 PROD_CHANGE_ME，容器会以退出码 2 拒绝启动"
fi
# ETL 有**独立**写库连接串（JAC_ETL_DB_*），不跟随 JAC_DB_*。缺这一段时服务
# 能正常启动，直到巡检调度跑 INS-HEALTH-DAILY 才报「password 仍是占位符」。
if [ -f .env.prod ]; then
    _etl_off="$(sed -n 's/^JAC_HEALTH_ETL_ENABLED[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1)"
    case "$_etl_off" in
        0|false|False|no|off|disabled)
            pass "ETL 已关闭（JAC_HEALTH_ETL_ENABLED=${_etl_off}）"
            ;;
        *)
            _etl_pw="$(sed -n 's/^JAC_ETL_DB_PASSWORD[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 | tr -d '\r')"
            _etl_host="$(sed -n 's/^JAC_ETL_DB_HOST[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 | tr -d '\r')"
            if [ -z "$_etl_host" ] || [ -z "$_etl_pw" ]; then
                fail ".env.prod 缺少 JAC_ETL_DB_HOST/JAC_ETL_DB_PASSWORD：健康日快照 ETL 会以「占位符」失败"
            elif printf '%s' "$_etl_pw" | grep -q 'PROD_CHANGE_ME\|CHANGE_ME'; then
                fail ".env.prod 的 JAC_ETL_DB_PASSWORD 仍是占位符"
            else
                pass "ETL 写库配置已填（host=${_etl_host}）"
            fi
            ;;
    esac
fi
parts="$(ls -1 image/*.part* 2>/dev/null | wc -l | tr -d ' ')"
whole="$(ls -1 image/*.tar.gz 2>/dev/null | wc -l | tr -d ' ')"
if [ "${whole:-0}" -gt 0 ]; then
    pass "镜像整包 $(ls -1 image/*.tar.gz | head -1 | xargs -r basename)（$(du -h "$(ls -1 image/*.tar.gz | head -1)" | awk '{print $1}')）"
elif [ "${parts:-0}" -gt 0 ]; then
    pass "镜像分片 ${parts} 个"
else
    fail "image/ 下没有归档（应为 *.tar.gz 或 *.part*）"
fi
if [ -f SHA256SUMS ]; then
    # 从包根校验（SHA256SUMS 里的路径为 image/xxx）
    if sha256sum -c SHA256SUMS --status 2>/dev/null; then
        pass "归档 SHA256 全部匹配"
    else
        fail "归档 SHA256 不匹配（文件损坏或下载不全）"
    fi
else
    warn "缺少 SHA256SUMS，无法校验归档完整性"
fi
[ -f docker-compose.yml ] && pass "docker-compose.yml 存在" || fail "缺少 docker-compose.yml"

# 资源/会话控制参数合法性（缺失时使用代码默认值，不阻断）
if [ -f .env.prod ]; then
    _max_total="$(sed -n 's/^JAC_AUTH_MAX_TOTAL_SESSIONS[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 | tr -d '\r')"
    _max_acct="$(sed -n 's/^JAC_AUTH_MAX_SESSIONS_PER_ACCOUNT[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 | tr -d '\r')"
    _res_min="$(sed -n 's/^JAC_RESOURCE_MIN_CONCURRENT[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 | tr -d '\r')"
    _res_max="$(sed -n 's/^JAC_RESOURCE_MAX_CONCURRENT[[:space:]]*=[[:space:]]*//p' .env.prod | tail -1 | tr -d '\r')"
    if [ -n "$_max_total" ] && [ -n "$_max_acct" ] && [ "$_max_acct" -gt "$_max_total" ] 2>/dev/null; then
        fail "JAC_AUTH_MAX_SESSIONS_PER_ACCOUNT 不得大于 JAC_AUTH_MAX_TOTAL_SESSIONS"
    fi
    if [ -n "$_res_min" ] && [ -n "$_res_max" ] && [ "$_res_min" -gt "$_res_max" ] 2>/dev/null; then
        fail "JAC_RESOURCE_MIN_CONCURRENT 不得大于 JAC_RESOURCE_MAX_CONCURRENT"
    fi
fi

# ── 8. 执行账户 ──
title "执行账户"
if [ "$(id -u)" -eq 0 ]; then
    pass "root"
else
    warn "非 root（uid=$(id -u)）：需在 docker 组内，且 ./data ./log ./logs 必须可写"
fi

# ── 汇总 ──
printf '\n'
if [ "$FAILED" -eq 0 ]; then
    printf '\033[1;32m体检通过\033[0m，下一步：./20_load_and_start.sh（它会实时打印启动日志）\n'
    exit 0
fi
printf '\033[1;31m体检发现 %d 项 FAIL\033[0m，先解决再启动。\n' "$FAILED"
exit 1
