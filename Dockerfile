# DeepAgent 工业数据底座 — 运行镜像
# 基于 shiyu conda 环境（Python 3.12）导出的 requirements_full.txt 构建，代码随镜像打包。
# 与宿主机 shiyu 环境对齐：Python 3.12
# 固定 bookworm（Debian 12），与下方 sources.list 保持一致，避免基础镜像漂移到 trixie 导致依赖冲突
#FROM python:3.12-slim-bookworm

FROM docker.m.daocloud.io/library/python:3.12-slim-bookworm


ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai \
    RUN_IN_FOREGROUND=1 \
    # pip 清华源全局环境变量
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn \
    PIP_TIMEOUT=120 \
    PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/

# ── 系统级依赖 ──
# 使用传统 sources.list，避开 slim镜像缺少keyring.gpg 的deb822签名校验坑
RUN rm -rf /etc/apt/sources.list.d/* /etc/apt/sources.list && \
cat > /etc/apt/sources.list <<'EOF'
deb https://mirrors.tuna.tsinghua.edu.cn/debian bookworm main contrib non-free non-free-firmware
deb https://mirrors.tuna.tsinghua.edu.cn/debian bookworm-updates main contrib non-free non-free-firmware
deb https://mirrors.tuna.tsinghua.edu.cn/debian-security bookworm-security main contrib non-free non-free-firmware
EOF

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    procps \
    libnss3 \
    libx11-6 \
    libxss1 \
    libasound2 \
    libglib2.0-0 \
    libgomp1 \
    fonts-noto-cjk \
    poppler-utils \
    redis-server \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先复制依赖清单并安装，利用 Docker 构建缓存
COPY requirements_full.txt ./
# 兜底显式指定清华pip源
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn -r requirements_full.txt

# Playwright 浏览器（skills/*/scripts/md2pdf.py 用 Chromium 渲染 Mermaid → PDF）
RUN playwright install --with-deps chromium

# 复制项目代码（.dockerignore 已排除日志/缓存/生成报告/遗留大文件）
COPY . .

EXPOSE 8000

# 启动内置 Redis（短信验证码缓存），再前台启动应用（server.py 成为 PID 1）
CMD ["bash", "-c", "if [ -n \"${REDIS_PASSWORD:-}\" ]; then redis-server --daemonize yes --bind 127.0.0.1 --port \"${REDIS_PORT:-6379}\" --requirepass \"${REDIS_PASSWORD}\"; else redis-server --daemonize yes --bind 127.0.0.1 --port \"${REDIS_PORT:-6379}\"; fi && exec bash -x start_monitor.sh"]

