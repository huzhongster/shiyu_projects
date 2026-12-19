#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 40 · 一键收集日志（宿主机挂载目录 + 控制台日志），打成诊断包
#
# 依赖 compose 里的三个挂载（docker-compose.yml 已内置）：
#   ./logs → /app/logs   滚动业务日志 api-YYYYMMDD.log / access-YYYYMMDD.log
#   ./log  → /app/log    产物 output/ 与报告 reports/
#   ./data → /app/data   上传附件（默认不收，见 --with-data）
#
# 用法（在部署目录内执行，即 docker-compose.yml 所在目录）：
#   ./40_collect_logs.sh                    # 收集全部日志 + 控制台快照
#   ./40_collect_logs.sh --days 3           # 只要最近 3 天的日志文件
#   ./40_collect_logs.sh --since 2h         # 控制台日志只取最近 2 小时
#   ./40_collect_logs.sh --with-data        # 连上传附件一起收（体积大）
#   ./40_collect_logs.sh --no-compose       # 不收 docker 控制台日志
#   ./40_collect_logs.sh -o /tmp/diag       # 指定输出目录
#
# 产物：<输出目录>/jac-logs-<主机名>-<时间戳>.tar.gz
#   meta.txt        环境/版本/容器状态/数据源（口令已打码）
#   console.log     docker compose logs --timestamps 快照
#   logs/           滚动业务日志（按 --days 过滤）
#   log/reports/    生成的报告
#   log/output/     技能产物
#
# 注意：**绝不会**把 .env.prod / config/env/**/db_config.json 原样放进包里，
# 只写打码后的数据源摘要，可直接发给厂商分析。
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

OUT_DIR="$DIR/diagnostics"
DAYS=""
SINCE="6h"
TAIL="5000"
WITH_DATA=0
WITH_COMPOSE=1

log()  { printf '\n\033[1;34m[collect]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[fail]\033[0m %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --days)       DAYS="${2:?--days 需要天数}"; shift 2 ;;
        --since)      SINCE="${2:?--since 需要时间窗，如 2h / 30m}"; shift 2 ;;
        --tail)       TAIL="${2:?--tail 需要行数}"; shift 2 ;;
        --with-data)  WITH_DATA=1; shift ;;
        --no-compose) WITH_COMPOSE=0; shift ;;
        -o|--out)     OUT_DIR="${2:?--out 需要目录}"; shift 2 ;;
        -h|--help)    sed -n '2,40p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)            die "未知参数：$1（-h 看用法）" ;;
    esac
done

STAMP="$(date '+%Y%m%d-%H%M%S')"
HOST="$(hostname 2>/dev/null | tr -c 'A-Za-z0-9._-' '_' || echo host)"
BUNDLE="jac-logs-${HOST}-${STAMP}"
STAGE="$OUT_DIR/$BUNDLE"

mkdir -p "$OUT_DIR"
rm -rf "$STAGE"
mkdir -p "$STAGE/logs"

log "输出目录：$OUT_DIR/$BUNDLE.tar.gz"

# ── 1. 滚动业务日志（宿主机挂载目录 ./logs）──
if [ ! -d "$DIR/logs" ]; then
    warn "$DIR/logs 不存在：容器可能还没启动，或 compose 未挂载 ./logs:/app/logs"
else
    shopt -s nullglob
    files=("$DIR"/logs/*.log)
    shopt -u nullglob
    if [ ${#files[@]} -eq 0 ]; then
        warn "$DIR/logs 下没有 *.log（服务刚启动？容器内 /app/logs 是否有内容：docker exec jac-paint ls /app/logs）"
    else
        copied=0
        for f in "${files[@]}"; do
            if [ -n "$DAYS" ]; then
                # 按 mtime 过滤：find -mtime 的粒度是天，这里用 -newermt 更直观
                [ -n "$(find "$f" -maxdepth 0 -newermt "-${DAYS} days" 2>/dev/null)" ] || continue
            fi
            cp -p "$f" "$STAGE/logs/"
            copied=$((copied + 1))
        done
        ok "滚动日志 ${copied} 个（$(du -sh "$STAGE/logs" | awk '{print $1}')）"
        # 最新的业务日志顺带抽最后一屏 ERROR/WARNING，方便一眼定位
        latest="$(ls -1t "$STAGE"/logs/*.log 2>/dev/null | head -1 || true)"
        if [ -n "$latest" ]; then
            { echo "=== 来自 $(basename "$latest") 的 ERROR/WARNING（末 200 行内）==="
              grep -E '\| (ERROR|CRITICAL|WARNING) ' "$latest" | tail -200 || true
            } > "$STAGE/errors-digest.txt"
        fi
    fi
fi

# ── 2. 报告与产物（宿主机挂载目录 ./log）──
for sub in reports output; do
    if [ -d "$DIR/log/$sub" ]; then
        size_kb="$(du -sk "$DIR/log/$sub" | awk '{print $1}')"
        if [ "$size_kb" -gt 204800 ]; then
            warn "log/$sub 有 $((size_kb / 1024))MB，只收最近修改的 500 个文件"
            mkdir -p "$STAGE/log/$sub"
            ( cd "$DIR/log/$sub" && find . -type f -printf '%T@ %p\n' 2>/dev/null \
                | sort -rn | head -500 | cut -d' ' -f2- \
                | while IFS= read -r rel; do
                      mkdir -p "$STAGE/log/$sub/$(dirname "$rel")"
                      cp -p "$rel" "$STAGE/log/$sub/$rel" 2>/dev/null || true
                  done )
        else
            mkdir -p "$STAGE/log"
            cp -a "$DIR/log/$sub" "$STAGE/log/"
        fi
        ok "log/$sub 已收集"
    fi
done

# ── 3. 上传附件（可选）──
if [ "$WITH_DATA" = "1" ]; then
    if [ -d "$DIR/data/uploads" ]; then
        mkdir -p "$STAGE/data"
        cp -a "$DIR/data/uploads" "$STAGE/data/"
        ok "data/uploads 已收集（$(du -sh "$STAGE/data" | awk '{print $1}')）"
    else
        warn "data/uploads 不存在，跳过"
    fi
fi

# ── 4. 控制台日志快照 ──
if [ "$WITH_COMPOSE" = "1" ]; then
    if docker compose ps >/dev/null 2>&1; then
        log "抓取控制台日志（--since $SINCE --tail $TAIL）"
        docker compose logs --since "$SINCE" --tail "$TAIL" --timestamps \
            > "$STAGE/console.log" 2>&1 || warn "docker compose logs 抓取失败（见 console.log）"
        ok "console.log $(wc -l < "$STAGE/console.log" | tr -d ' ') 行"
    else
        warn "docker compose 不可用，跳过控制台日志"
    fi
fi

# ── 5. meta.txt（环境摘要，口令打码）──
log "生成 meta.txt"
{
    echo "江淮涂装平台 · 日志诊断包"
    echo "============================================================"
    echo "生成时间      : $(date '+%Y-%m-%d %H:%M:%S %z')"
    echo "主机名        : $(hostname)"
    echo "系统          : $(uname -srm)"
    command -v lsb_release >/dev/null 2>&1 && echo "发行版        : $(lsb_release -ds 2>/dev/null || true)"
    echo "部署目录      : $DIR"
    echo
    echo "----- 磁盘 -----"
    df -h "$DIR" 2>/dev/null || true
    echo
    echo "----- 目录占用 -----"
    for d in logs log data; do
        [ -d "$DIR/$d" ] && du -sh "$DIR/$d" 2>/dev/null || true
    done
    echo
    echo "----- docker -----"
    docker version --format '客户端 {{.Client.Version}} / 服务端 {{.Server.Version}}' 2>/dev/null || echo "docker 不可用"
    echo
    echo "----- 容器状态 -----"
    docker compose ps 2>/dev/null || true
    echo
    echo "----- 镜像 -----"
    docker image inspect "${JAC_IMAGE:-jac-paint:1.0.0}" \
        --format 'tag={{.RepoTags}} arch={{.Architecture}} size={{.Size}} created={{.Created}}' 2>/dev/null || true
    echo
    echo "----- 健康检查 -----"
    docker inspect --format '{{if .State.Health}}{{.State.Health.Status}} (失败次数 {{.State.Health.FailingStreak}}){{else}}无 HEALTHCHECK{{end}}' jac-paint 2>/dev/null || true
    echo
    echo "----- 日志文件清单 -----"
    ls -lh "$DIR"/logs 2>/dev/null || echo "（无 logs/ 目录）"
    echo
    echo "----- 数据源（口令已打码）-----"
    # 只读挂载进容器的有效配置：用容器自身解析后的结果最准确
    docker exec jac-paint python -c "
import os, json
try:
    from core.config_env import load_config_json, current_env
    cfg = load_config_json('db_config')
    print('env =', current_env())
except Exception as exc:
    print('无法读取配置:', exc); raise SystemExit(0)
def mask(d):
    if not isinstance(d, dict): return d
    out = {}
    for k, v in d.items():
        if k in ('password','passwd','token','secret','api_key'):
            out[k] = '***' if v else ''
        else:
            out[k] = mask(v)
    return out
print(json.dumps(mask(cfg), ensure_ascii=False, indent=2))
" 2>/dev/null || echo "（容器未运行或 core.config_env 不可用）"
    echo
    echo "----- 最近 ERROR/WARNING（容器控制台末 100 行）-----"
    docker logs --tail 100 jac-paint 2>&1 | grep -E 'ERROR|CRITICAL|WARNING' | tail -50 || true
} > "$STAGE/meta.txt"
ok "meta.txt 已生成"

# ── 6. 打包 ──
tar -czf "$OUT_DIR/${BUNDLE}.tar.gz" -C "$OUT_DIR" "$BUNDLE"
rm -rf "$STAGE"

SIZE="$(du -h "$OUT_DIR/${BUNDLE}.tar.gz" | awk '{print $1}')"
printf '\n'
ok "诊断包已生成：$OUT_DIR/${BUNDLE}.tar.gz（${SIZE}）"
( cd "$OUT_DIR" && sha256sum "${BUNDLE}.tar.gz" | tee -a SHA256SUMS.collected )
printf '\n内容预览：\n'
tar -tzf "$OUT_DIR/${BUNDLE}.tar.gz" | head -20
printf '\n发给厂商 / 归档：scp %s user@host:/tmp/\n' "$OUT_DIR/${BUNDLE}.tar.gz"
