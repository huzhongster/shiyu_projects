# ─────────────────────────────────────────────────────────────
# 长城压铸时序分析 Agent — 应用镜像
# 构建：docker build -t changcheng-agent:latest .
#
# ⚠️ 必须是 3.12：deepagents / langchain 1.x 在 3.11 上装不全，
#    而 core/llm_runtime.py 在导入阶段就依赖它们。
# ─────────────────────────────────────────────────────────────
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    # 子进程技能的裸 `python` 解析（core/paths.py 会把它前置到 PATH）
    PY_BIN_DIR=/usr/local/bin

WORKDIR /app

# ── 系统依赖 ──
#   curl        : 健康探针
#   fonts-noto-cjk : matplotlib / 报告中文渲染
#   libpq-free 镜像，不装 postgres 依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
        tzdata \
        fonts-noto-cjk \
        fontconfig \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# ── Python 依赖（先装依赖，最大化层缓存）──
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

# ── 应用代码 ──
COPY . /app

# 运行期目录（挂载卷时以宿主为准）
RUN mkdir -p /app/log/output /app/log/reports /app/data/uploads

EXPOSE 8000

ENV PYTHON_BIN=/usr/local/bin/python

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["python", "server.py"]
