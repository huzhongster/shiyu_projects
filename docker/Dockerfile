# 注意：这里**故意不写** `# syntax=docker/dockerfile:1.7`。
# 该指令会让 buildkit 去 registry-1.docker.io 拉 dockerfile 前端镜像，
# 在内网/受限网络下会直接 `dial tcp …:443: i/o timeout` 导致构建失败。
# 本文件只用到 ARG / 多阶段 / FROM --platform=$BUILDPLATFORM 等内置特性，
# buildkit 自带的前端完全支持，无需额外前端镜像。
# ─────────────────────────────────────────────────────────────
# 江淮涂装车间工艺质量分析平台 —— 生产镜像（arm64 / 麒麟 V10 可运行）
#
# 单镜像双进程：nginx(8080) 对外 + uvicorn(127.0.0.1:8012) 对内，由
# docker/entrypoint.sh 拉起并互相看护。数据库/时序库/图库/大模型全部是
# **远程第三方服务**，镜像里不含任何数据库，靠 .env.prod 注入连接串。
#
# 构建（x86 机器上交叉产出 arm64，见 scripts/kylin_arm64/01_build_image.sh）：
#   docker buildx build --platform linux/arm64 --provenance=false --load \
#       -f docker/Dockerfile -t jac-paint:1.0.0 .
#
# 关键点：
#   * 前端阶段固定跑在构建机的**原生架构**（--platform=$BUILDPLATFORM），
#     产物是静态文件、与架构无关；否则 QEMU 下 npm ci 要慢 5–10 倍。
#   * 运行阶段用 Debian 12 的 python:3.11-slim（glibc 2.36，自带在容器内），
#     与麒麟宿主机的 glibc 2.28 无关，因此不需要麒麟官方 base 镜像。
#   * GaussDB 驱动**离线内置**（docker/gaussdb_driver/），全流程不连外网：
#     镜像里 /opt/gaussdb/{psycopg2,lib} + PYTHONPATH/LD_LIBRARY_PATH 接入。
# ─────────────────────────────────────────────────────────────

ARG PY_BASE_IMAGE=docker.m.daocloud.io/library/python:3.11-slim-bookworm
ARG NODE_BASE_IMAGE=docker.m.daocloud.io/library/node:20-slim


# ══════════════════════════════════════════════════════════════
# stage 1 · 前端构建（原生架构，产物与目标架构无关）
# ══════════════════════════════════════════════════════════════
FROM --platform=$BUILDPLATFORM ${NODE_BASE_IMAGE} AS web

ARG NPM_REGISTRY=https://registry.npmmirror.com

WORKDIR /build
# 先只拷清单：依赖层可缓存，改前端源码不会重装依赖
COPY fronted/jac_poc_web/package.json fronted/jac_poc_web/package-lock.json ./
RUN npm config set registry "${NPM_REGISTRY}" \
    && npm ci --no-audit --no-fund

COPY fronted/jac_poc_web/ ./
# vite.config.js 里 base:'./'，产物可放在任意子路径下提供
RUN npm run build && test -f dist/index.html && du -sh dist


# ══════════════════════════════════════════════════════════════
# stage 1.5 · GaussDB 官方 Python 驱动（离线内置，只装目标架构那一份）
#
# 为什么不用 pip：生产是**纯内网**，pip 源不可达；即便可达，psycopg2-binary
# 带的是上游 libpq，连不上 GaussDB（服务端强制 SHA256 口令 + 自有协议扩展）。
# 驱动来源与升级方法见 docker/gaussdb_driver/README.md。
#
# 单独开一个 stage 的好处：两个架构各 9MB，这里只把 TARGETARCH 对应的那份
# 落到 /gaussdb，运行镜像 `COPY --from` 只带走它，镜像里不留另一份废料。
# ══════════════════════════════════════════════════════════════
FROM ${PY_BASE_IMAGE} AS gaussdb_driver

ARG TARGETARCH=arm64

COPY docker/gaussdb_driver/ /src/

RUN set -eux; \
    case "${TARGETARCH}" in \
        arm64|aarch64) DRV=aarch64 ;; \
        amd64|x86_64)  DRV=x86_64  ;; \
        *) echo "不支持的目标架构：${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    mkdir -p /gaussdb; \
    cp -a "/src/${DRV}/psycopg2" /gaussdb/psycopg2; \
    cp -a "/src/${DRV}/lib"      /gaussdb/lib; \
    chmod -R 755 /gaussdb; \
    test -f /gaussdb/psycopg2/_psycopg.so; \
    test -f /gaussdb/lib/libpq.so.5.5; \
    echo "GaussDB 驱动已就位：${DRV}"


# ══════════════════════════════════════════════════════════════
# stage 2 · 运行镜像（arm64 / amd64 同源）
# ══════════════════════════════════════════════════════════════
FROM ${PY_BASE_IMAGE} AS runtime

ARG APT_MIRROR=mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
# msodbcsql18（ToolsNet / 拧紧质量分析用的 SQL Server ODBC 驱动）版本。
# 走 packages.microsoft.com 直接下 deb，不配微软 apt 源：只依赖两个 URL，
# 内网代理场景改 MSODBC_BASE 指向内网镜像即可。
ARG MSODBC_VERSION=18.6.2.1-1
ARG MSODBC_BASE=https://packages.microsoft.com/debian/12/prod/pool/main/m/msodbcsql18
# JAC_ENV/JAC_HOST/JAC_PORT 给默认值，compose 或 -e 均可覆盖
ENV TZ=Asia/Shanghai \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    JAC_ENV=prod \
    JAC_HOST=127.0.0.1 \
    JAC_PORT=8012 \
    JAC_DATA_DIR=/var/lib/jac/data \
    JAC_WORK_DIR=/var/lib/jac/work \
    JAC_LOG_DIR=/var/lib/jac/logs \
    JAC_AUDIT_LOG_DIR=/var/log/jac-audit

# apt 换清华源（deb822 与旧式 sources.list 都处理）+ 装运行期系统依赖
#   nginx  静态页与 /api 反向代理
#   tzdata 让 Asia/Shanghai 生效（slim 镜像默认不带时区库）
#   curl   HEALTHCHECK 与 entrypoint 的健康轮询
#   procps 排障时 ps/top 可用
#   libgomp1 scipy / openblas 的运行期依赖
#   libkeyutils1 / libstdc++6  GaussDB 驱动 libpq.so.5.5 的依赖（见下）
#   unixodbc / odbcinst / libkrb5-3 / openssl  msodbcsql18 的依赖（拧紧通道）
RUN set -eux; \
    for f in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
        [ -f "$f" ] && sed -i "s|deb.debian.org|${APT_MIRROR}|g; s|security.debian.org|${APT_MIRROR}|g" "$f" || true; \
    done; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        nginx libnginx-mod-http-headers-more-filter \
        tzdata curl procps ca-certificates libgomp1 libkeyutils1 libstdc++6 \
        unixodbc odbcinst libkrb5-3 openssl fonts-dejavu-core util-linux; \
    mkdir -p /etc/nginx/modules-enabled; \
    ln -sf /usr/share/nginx/modules-available/mod-http-headers-more-filter.conf \
        /etc/nginx/modules-enabled/50-mod-http-headers-more-filter.conf; \
    ln -snf /usr/share/zoneinfo/$TZ /etc/localtime; echo "$TZ" > /etc/timezone; \
    rm -rf /var/lib/apt/lists/*

# ── ToolsNet（Atlas Copco 拧紧机 SQL Server）ODBC 驱动 ──
# 缺这一层时容器内 `import pyodbc` 直接 ModuleNotFoundError，拧紧质量分析的
# 所有接口都会返回 50301「数据源不可用」——容器里看着像数据库连不上，
# 实际是镜像缺驱动。这里直连下 deb 安装，并在构建期断言驱动真的可被 ODBC 发现。
RUN set -eux; \
    deb="/tmp/msodbcsql18_${MSODBC_VERSION}_$(dpkg --print-architecture).deb"; \
    curl -fsSL -o "$deb" "${MSODBC_BASE}/msodbcsql18_${MSODBC_VERSION}_$(dpkg --print-architecture).deb"; \
    ACCEPT_EULA=Y dpkg -i "$deb"; \
    rm -f "$deb"; \
    odbcinst -q -d | tee /tmp/drivers.txt; \
    grep -q 'ODBC Driver 18 for SQL Server' /tmp/drivers.txt; \
    echo "msodbcsql18 ${MSODBC_VERSION} 已就位"

WORKDIR /app

# 依赖单独一层：只改业务代码时不会重装 Python 包
# requirements.docker.txt 是 requirements.txt 的**钉版本**副本，另补了
# APScheduler / PyYAML 两个 requirements.txt 漏掉的运行期依赖；psycopg2 则由
# 下方内置的 GaussDB 官方驱动提供（**不再 pip 装 psycopg2-binary**）。
COPY docker/requirements.docker.txt ./requirements.docker.txt
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" -r requirements.docker.txt \
    && python -c "import fastapi, uvicorn, pymysql, neo4j, apscheduler, yaml, numpy, pandas, scipy" \
    && python -c "import pyodbc; assert any('ODBC Driver 18 for SQL Server' in d for d in pyodbc.drivers()), pyodbc.drivers(); print('pyodbc', pyodbc.version, 'driver OK')"

# ── GaussDB 官方驱动：/opt/gaussdb 平铺两个目录，用环境变量接入 ──
#   PYTHONPATH=/opt/gaussdb   → import psycopg2 命中内置驱动
#   LD_LIBRARY_PATH=/opt/gaussdb/lib → _psycopg.so 的 NEEDED libpq.so.5.5 能解析
# 注意：厂商自带的 libstdc++.so.6 已在入仓时删除，避免遮蔽 Debian 12 自带的新版。
COPY --from=gaussdb_driver /gaussdb /opt/gaussdb
ENV PYTHONPATH=/opt/gaussdb \
    LD_LIBRARY_PATH=/opt/gaussdb/lib
# 构建期就断言：能 import、且 libpq 真的从内置目录解析（不是系统里的残留）
RUN set -eux; \
    python -c "import psycopg2, psycopg2.extras, psycopg2.extensions; print('psycopg2', psycopg2.__version__)"; \
    so="$(python -c 'import psycopg2._psycopg as m; print(m.__file__)')"; \
    echo "_psycopg.so = $so"; \
    ldd "$so" | grep 'libpq' ; \
    ldd "$so" | grep -q '/opt/gaussdb/lib/libpq' || { \
        echo 'libpq 未从 /opt/gaussdb/lib 解析，GaussDB 驱动接入失败' >&2; exit 1; }

# 业务代码：只拷运行期需要的目录（tests/docs/poc_demo_data 在 .dockerignore 里排掉）
COPY server.py ./
COPY core/ ./core/
COPY dao/ ./dao/
COPY routes/ ./routes/
COPY services/ ./services/
COPY skills/ ./skills/
COPY subagents/ ./subagents/
COPY prompts/ ./prompts/
COPY tools/ ./tools/
COPY conf/ ./conf/
COPY dict/ ./dict/
COPY db_schema/ ./db_schema/
COPY config/ ./config/
# 上游 8 接口采集 + 供应商画像定时刷新：镜像内常驻 start.sh 由 entrypoint 拉起
COPY upstream_etl/ ./upstream_etl/

# 前端产物（来自 stage 1）
COPY --from=web /build/dist/ /usr/share/nginx/html/

# nginx 站点配置模板与一键启动脚本（运行时渲染到 tmpfs 的 conf.d）
# allowed_hosts.inc 默认放行（兼容旧部署），配置 JAC_ALLOWED_HOSTS 后由
# entrypoint 覆盖为精确白名单。
RUN : > /etc/nginx/conf.d/trusted_upstreams.inc \
    && printf 'default 1;\n' > /etc/nginx/conf.d/allowed_hosts.inc \
    && mkdir -p /etc/nginx/templates /etc/nginx/snippets
COPY docker/nginx.conf /etc/nginx/templates/default.conf
COPY docker/nginx-tls.conf /etc/nginx/templates/nginx-tls.conf
COPY docker/nginx-security-headers.conf /etc/nginx/snippets/jac-security-headers.conf
COPY docker/nginx-security-headers-tls.conf /etc/nginx/snippets/jac-security-headers-tls.conf
COPY docker/entrypoint.sh /usr/local/bin/jac-entrypoint
RUN chmod +x /usr/local/bin/jac-entrypoint \
    && chmod +x /app/upstream_etl/start.sh /app/upstream_etl/upstream_etl.sh /app/upstream_etl/upstream_etl.py /app/upstream_etl/profile_compute.py \
    && rm -rf /app/upstream_etl/logs /app/upstream_etl/out \
    && rm -f /etc/nginx/sites-enabled/default \
    && groupadd -g 10001 jac \
    && useradd -u 10001 -g jac -M -s /usr/sbin/nologin jac \
    && mkdir -p /var/lib/jac/data /var/lib/jac/work /var/lib/jac/logs /var/lib/jac/upstream_etl/logs /var/lib/jac/upstream_etl/out /var/log/jac-audit /var/log/nginx /var/cache/nginx \
    && ln -s /var/lib/jac/upstream_etl/logs /app/upstream_etl/logs \
    && ln -s /var/lib/jac/upstream_etl/out /app/upstream_etl/out \
    && chown -R jac:jac /var/lib/jac /var/log/jac-audit \
    && chmod 750 /var/lib/jac /var/lib/jac/data /var/lib/jac/work /var/lib/jac/logs /var/lib/jac/upstream_etl /var/lib/jac/upstream_etl/logs /var/lib/jac/upstream_etl/out /var/log/jac-audit \
    && chown -R root:root /app /usr/share/nginx/html \
    && chmod -R u=rwX,go=rX /app /usr/share/nginx/html \
    && chmod -R a-w /app /usr/share/nginx/html

# 只对外暴露 nginx；后端只监听容器内回环
EXPOSE 8080

# 轻量健康检查（不连数据库，<5ms）；深度检查用 /health?deep=1 由运维脚本触发
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health || exit 1

# 带参数时直接执行（便于 `docker run … python -c …` 排障），
# 不带参数才走「配置校验 → 后端 → 健康等待 → nginx」的一键启动流程
ENTRYPOINT ["/usr/local/bin/jac-entrypoint"]
