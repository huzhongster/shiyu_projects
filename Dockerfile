# =============================================================================
# 华翔 · 峰梅 MES 数据智能体 —— 单镜像（Nginx 静态站 + FastAPI 应用）
# =============================================================================
# 设计要点：
#   1) 基础镜像固定 bookworm（Debian 12），与 conda `shiyu` 的 Python 3.12 对齐；
#      不要回退到浮动的 python:3.12-slim，否则可能漂移到 trixie 导致 apt 冲突。
#   2) 依赖用 docs/requirements.txt（conda 环境全量 freeze，186 个包逐版本锁定），
#      与本地开发环境 100% 一致。
#   3) 前端不重新构建：直接复用仓库里已构建好的 frontend/dist（Vite base='./'，
#      hash 路由，运行期全部同源请求 /api /chat /health /download）。
#   4) 进程模型：tini(PID 1) → entrypoint → { nginx(80) , python server.py(8021) }。
#      对外只暴露 80，Nginx 反代到 127.0.0.1:8021（SSE 已关闭缓冲）。
#   5) 密钥不入镜像：.env / .secrets/ 由 .dockerignore 排除，运行时注入。
# =============================================================================

ARG BASE_IMAGE=python:3.12-slim-bookworm
FROM ${BASE_IMAGE}

# ---- 构建参数（可在 docker build --build-arg 覆盖）--------------------------
ARG PIP_INDEX_URL=https://mirrors.cloud.aliyuncs.com/pypi/simple/
ARG PIP_TRUSTED_HOST=mirrors.cloud.aliyuncs.com
ARG APT_MIRROR=https://mirrors.aliyun.com/debian
ARG APT_SECURITY_MIRROR=https://mirrors.aliyun.com/debian-security
# 1 = 额外下载 Playwright Chromium（约 400MB）。报告 PDF 渲染需要它，默认开启；
# 不需要 PDF 时可用 --build-arg INSTALL_PLAYWRIGHT_BROWSERS=0 关闭（报告只出 Markdown）。
ARG INSTALL_PLAYWRIGHT_BROWSERS=1
# 数据库环境标记位（config/db_config.json 的 profiles 里选一套 server/port）。
# 镜像里烧入的只是**默认值**：容器启动时 -e MES_DB_PROFILE=production 即可切生产，
# 无需重新构建。默认 local 是安全方向（不会误连生产）。
ARG DB_PROFILE=local

LABEL org.opencontainers.image.title="huaxiang-mes-agent" \
      org.opencontainers.image.description="峰梅 MES 数据智能体（FastAPI + Deep Agents + Vue3 前端）" \
      org.opencontainers.image.vendor="huaxiang" \
      org.opencontainers.image.licenses="Proprietary"

# ---- 运行期环境变量 --------------------------------------------------------
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST} \
    PIP_DEFAULT_TIMEOUT=120 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    MPLBACKEND=Agg \
    MES_HOST=0.0.0.0 \
    MES_PORT=8021 \
    MES_RELOAD=0 \
    MES_LOG_LEVEL=INFO \
    MES_DB_PROFILE=${DB_PROFILE}

# ---- 1. Debian 源切阿里云 + 系统依赖 --------------------------------------
# 先清空 sources.list.d（bookworm 的 slim 镜像两种源格式都存在过），再写传统格式。
RUN set -eux; \
    rm -rf /etc/apt/sources.list.d/* /etc/apt/sources.list; \
    printf 'deb %s bookworm main\ndeb %s bookworm-updates main\ndeb %s bookworm-security main\n' \
        "${APT_MIRROR}" "${APT_MIRROR}" "${APT_SECURITY_MIRROR}" > /etc/apt/sources.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        tini \
        nginx \
        curl \
        ca-certificates \
        tzdata \
        procps \
        fonts-noto-cjk \
        poppler-utils \
        libglib2.0-0 \
        libgomp1 \
        unixodbc; \
    rm -rf /var/lib/apt/lists/*; \
    ln -snf /usr/share/zoneinfo/${TZ} /etc/localtime; \
    echo ${TZ} > /etc/timezone

WORKDIR /app

# ---- 2. Python 依赖（单独一层，代码变更不触发重装）------------------------
# requirements.txt 头部若需改动请走 build_docker_image.sh 的 REFRESH_REQUIREMENTS。
COPY docs/requirements.txt /app/docs/requirements.txt
RUN python -m pip install --no-cache-dir -r /app/docs/requirements.txt

# 装完立刻自检：缺任何一个关键包就让构建失败，而不是等到运行期。
RUN python - <<'PY'
import importlib
mods = [
    "fastapi", "uvicorn", "pydantic", "httpx", "multipart",
    "pymssql", "pyodbc", "pandas", "numpy", "openpyxl",
    "docx", "pptx", "olefile", "PIL", "pdf2image", "pypdf", "xlrd", "pypdfium2",
    "markdown2", "playwright", "matplotlib", "langchain",
    "langgraph", "deepagents",
]
missing = []
for name in mods:
    try:
        importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001
        missing.append(f"{name}: {type(exc).__name__}: {exc}")
if missing:
    raise SystemExit("关键依赖导入失败:\n  " + "\n  ".join(missing))
print("dependency self-check OK")
PY

# ---- 3. 项目代码 -----------------------------------------------------------
# .dockerignore 已排除 .env / .secrets / node_modules / 运行期数据。
COPY . /app

# ---- 4. Nginx 站点配置 + 日志接 stdout/stderr ------------------------------
RUN set -eux; \
    rm -f /etc/nginx/sites-enabled/default; \
    cp /app/docker/nginx.conf /etc/nginx/conf.d/huaxiang-mes.conf; \
    ln -sf /dev/stdout /var/log/nginx/access.log; \
    ln -sf /dev/stderr /var/log/nginx/error.log; \
    chmod +x /app/docker/entrypoint.sh; \
    mkdir -p /app/data/uploads /app/data/exports /app/data/store \
             /app/log/output /app/log/reports /app/tmp \
             /app/conversation_history /app/.secrets; \
    nginx -t

# ---- 5. 可选：Playwright 浏览器（默认不装）--------------------------------
RUN if [ "${INSTALL_PLAYWRIGHT_BROWSERS}" = "1" ]; then \
        PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/ \
        python -m playwright install --with-deps chromium; \
    else \
        echo "skip playwright browsers (INSTALL_PLAYWRIGHT_BROWSERS=0)"; \
    fi

# ---- 6. 运行入口 -----------------------------------------------------------
EXPOSE 80 8021

# 探活走 Nginx（80），这样 Nginx 挂了也会被判定为不健康。
HEALTHCHECK --interval=30s --timeout=6s --start-period=60s --retries=3 \
    CMD python -c "import sys,urllib.request; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1/health', timeout=5).status == 200 else 1)"

STOPSIGNAL SIGTERM

ENTRYPOINT ["/usr/bin/tini", "--", "/app/docker/entrypoint.sh"]
