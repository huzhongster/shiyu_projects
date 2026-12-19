# 将 conda `shiyu` 环境打包为 Docker 镜像并移植到 Windows

> **目标**：把当前 Linux（Ubuntu 22.04 x86_64）上的 conda `shiyu` 环境（Python 3.11 + 全部已安装依赖）打包成一个 Docker 镜像，导出为 tar 归档文件，交付给 Windows 的 Docker Desktop 通过 `docker load` 加载使用。
>
> **适用环境**：源机器 Ubuntu 22.04（x86_64）、目标机器 Windows Docker Desktop（Linux 容器模式、amd64 架构）。

---

## 1. 方案总览

| 方案 | 原理 | 优点 | 缺点 | 适用场景 |
|------|------|------|------|---------|
| **方案 A：pip freeze + Dockerfile**（推荐） | 用 `pip freeze` 导出全部 Python 依赖清单，在 Docker 内重新安装 | 镜像干净、体积小、可复现、跨平台最稳 | 个别用 `conda install` 装的非 Python 二进制库无法导出 | 绝大多数场景，首选 |
| **方案 B：conda-pack 整包拷贝** | 用 `conda-pack` 把整个 conda 环境压缩成 tar，直接解包进镜像 | 100% 保留环境（含 conda 及所有二进制依赖） | 体积大、依赖源/目标 glibc 一致 | 环境中有大量 conda 原生二进制库、必须完全一致时 |

> 本项目依赖基本都能用 pip 装（`requirements.txt` 覆盖），推荐**方案 A**；如需"原封不动"整包迁移再选方案 B。

---

## 2. 前置确认

### 2.1 确认环境名与 Python 版本

```bash
conda info --envs          # 确认存在名为 shiyu 的环境
conda activate shiyu
python --version           # 应为 Python 3.11.x
python -c "import platform; print(platform.machine())"   # 应为 x86_64
```

### 2.2 确认 Docker 已安装（源机器）

```bash
docker version
docker info | grep -E "Architecture|OSType"   # 确认 amd64 / linux
```

---

## 3. 方案 A：pip freeze + Dockerfile（推荐）

### 3.1 导出完整依赖清单

在 `shiyu` 环境激活状态下执行：

```bash
conda activate shiyu
pip freeze > requirements_full.txt
```

> `pip freeze` 会导出当前环境里所有可见的包（含 conda 安装的、可被 pip 识别的包），版本号完全固定，可复现。

如需同时保留 conda 层的包（供参考/审计）：

```bash
conda env export -n shiyu --from-history > conda_env_history.yml
conda env export -n shiyu > conda_env_full.yml
```

### 3.2 编写 Dockerfile

> 📌 **本项目已自带 `Dockerfile` 与 `docker-compose.yml`**（基座 `python:3.12-slim-bookworm`，容器启动走 `start_monitor.sh` 前台模式），无需按下方示例从零新建。下方示例仅供参考，实际部署直接看第 5 节。

在项目根目录 `/root/projects/shiyu_project/deepagent_plc/` 下新建 `Dockerfile`：

```dockerfile
# 使用与源环境一致的 Python 版本
FROM python:3.11-slim

# 运行环境基础变量
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai

# 安装系统级依赖（与部署文档保持一致；pdf2image 需要 poppler-utils）
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libnss3 \
    libx11-6 \
    libxss1 \
    libasound2 \
    fonts-noto-cjk \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# 工作目录
WORKDIR /app

# 先只复制依赖清单并安装 —— 利用 Docker 构建缓存，代码变更时无需重装依赖
COPY requirements_full.txt .
RUN pip install --no-cache-dir -r requirements_full.txt

# 复制项目代码
COPY . .

# 暴露服务端口
EXPOSE 8000

# 启动主服务
CMD ["python", "server.py"]
```

### 3.3 编写 .dockerignore（减小镜像体积、避免误打包）

项目根目录新建 `.dockerignore`：

```gitignore
.git
.pytest_cache
__pycache__
**/__pycache__
*.pyc
*.pyo
.venv
venv
*.log
nohup.out
err
err.*
out
out.*
temp.*
*.pdf
*.xlsx
node_modules
large_tool_results
log/
```

> ⚠️ 请按实际需要调整：`data/`、`log/` 等目录若运行期需要，请勿排除。

### 3.4 构建镜像

```bash
docker build -t deepagent-plc:1.0 .
```

查看构建结果：

```bash
docker images | grep deepagent-plc
```

### 3.5 导出为 tar 归档

```bash
# 导出为 tar（未压缩，便于直接 docker load）
docker save -o deepagent-plc_1.0.tar deepagent-plc:1.0

# 可选：gzip 压缩，进一步减小传输体积
gzip -k deepagent-plc_1.0.tar        # 生成 deepagent-plc_1.0.tar.gz
```

### 3.6 传输到 Windows

将 `deepagent-plc_1.0.tar`（或 `.tar.gz`）通过 U 盘、网盘、`scp` 等方式拷贝到 Windows 机器。

---

## 4. 方案 B：conda-pack 整包拷贝

适用于必须"原封不动"迁移整个 conda 环境的场景。

### 4.1 源机器打包

```bash
# 在 shiyu 环境内安装 conda-pack
conda activate shiyu
conda install -c conda-forge conda-pack -y

# 打包整个环境
conda pack -n shiyu -o shiyu_env.tar.gz
```

### 4.2 Dockerfile（ubuntu 基座）

```dockerfile
# 必须与源机器 glibc 一致：源为 Ubuntu 22.04 → 用 ubuntu:22.04
FROM ubuntu:22.04

ENV TZ=Asia/Shanghai

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    libnss3 libx11-6 libxss1 libasound2 fonts-noto-cjk poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# 解包 conda 环境
COPY shiyu_env.tar.gz /opt/
RUN mkdir -p /opt/shiyu && \
    tar -xzf /opt/shiyu_env.tar.gz -C /opt/shiyu && \
    rm /opt/shiyu_env.tar.gz && \
    /opt/shiyu/bin/conda-unpack

# 将环境加入 PATH
ENV PATH="/opt/shiyu/bin:$PATH"

WORKDIR /app
COPY . .

EXPOSE 8000
CMD ["python", "server.py"]
```

### 4.3 构建 + 导出

```bash
docker build -t deepagent-plc:1.0 .
docker save -o deepagent-plc_1.0.tar deepagent-plc:1.0
```

---

## 5. Windows 侧：Docker Desktop 加载与运行

### 5.1 加载镜像

在 Windows PowerShell 中：

```powershell
# 确认 Docker Desktop 处于 Linux 容器模式（默认即是）
docker info | Select-String "OSType"    # 应输出 linux

# 加载 tar 镜像
docker load -i deepagent-plc-images.tar

# 若为 gzip 压缩包，用管道加载（PowerShell）
docker load -i deepagent-plc-images.tar.gz
# 或（Git Bash / WSL）
gunzip -c deepagent-plc-images.tar.gz | docker load
```

验证：

```powershell
docker images
```

> 本项目 `docker-compose.yml` 当前编排 **5 个服务**，需同时具备以下镜像（tag 必须完全一致）：
>
> | 服务 | 镜像 | 需要的 tag |
> |------|------|-----------|
> | 应用 | `deepagent-plc` | `deepagent-plc:latest` |
> | 前端反代 | `deepagent-plc-nginx` | `deepagent-plc-nginx:latest` |
> | 关系库 | `mysql` | `mysql:8.0` |
> | 时序库 | `influxdb` | `influxdb:2.7` |
> | 时序库(TDengine) | `tdengine` | `tdengine/tsdb:latest` |
>
> ⚠️ 若 `docker load` 出来的应用镜像 tag 不是 `latest`（例如 `deepagent-plc:20260907`），compose 找不到会去尝试重新构建，需先重打 tag：
> ```powershell
> docker tag <实际镜像名:实际tag> deepagent-plc:latest
> ```

### 5.2 使用 docker compose + .env 启动（推荐）

本项目提供 `docker-compose.yml`（同时编排 MySQL 8.0 + InfluxDB 2.7 + TDengine 3.4 + 应用 + nginx 五个服务）与 `.env.example`，无需 `docker run` 手动逐个启动。

```powershell
# 1) 在 docker-compose.yml 同目录准备 .env
Copy-Item .env.example .env
notepad .env            # 至少把 PUBLIC_BASE_URL 改成服务器实际访问地址

# 2) 启动（已 load 镜像则不要加 --build，避免重新构建）
docker compose up -d
```

> ⚠️ **不要用 `--build`**：已通过 `docker load` 导入镜像时，直接 `docker compose up -d` 即可；`--build` 会重新构建 `deepagent-plc`（需要源码 + 联网装依赖）。同理项目里的 `start.bat`（内置 `--build`）在纯离线导入场景下也不适用。
>
> ⚠️ **在盘符根目录执行会报 `project name must not be empty`**：Docker Compose 默认用「当前目录名」作项目名，而 `D:\` 根目录没有目录名。两种解决方式：
> - **移到子目录**（推荐）：
>   ```powershell
>   md D:\deepagent-plc
>   move D:\docker-compose.yml D:\deepagent-plc\
>   move D:\.env D:\deepagent-plc\
>   cd D:\deepagent-plc
>   docker compose up -d
>   ```
> - **显式指定项目名**：
>   ```powershell
>   docker compose -p deepagent-plc up -d
>   # 之后所有命令都要带同一个 -p 项目名
>   docker compose -p deepagent-plc ps
>   docker compose -p deepagent-plc logs -f
>   docker compose -p deepagent-plc down
>   ```

### 5.3 访问服务

```powershell
docker compose ps                          # 或 docker compose -p deepagent-plc ps
docker compose logs -f deepagent-plc
```

- 健康检查：`http://<服务器IP>:8000/health`
- API 文档：`http://<服务器IP>:8000/docs`

> 从**其它机器**访问时，`.env` 中的 `PUBLIC_BASE_URL` 需改为 `http://<服务器IP>:8000`，否则产物下载/预览链接会指向 `localhost`，在别的机器上打不开。

---

## 6. 关键注意事项

### 6.1 CPU 架构必须匹配

- 源机器是 **x86_64（amd64）**，Windows 的 Docker Desktop 默认也是 **amd64**，可直接使用。
- 若目标 Windows 是 **ARM 芯片**（如少数 ARM Windows 设备），或镜像由 Apple Silicon 机器构建，则需在构建时指定平台：

  ```bash
  docker build --platform linux/amd64 -t deepagent-plc:1.0 .
  ```

### 6.2 容器如何连接 MySQL / InfluxDB / EMQX

容器内访问 Windows 宿主机上运行的服务时，用 `host.docker.internal` 代替 `localhost`/`127.0.0.1`：

```bash
docker run -d --name deepagent-plc -p 8000:8000 \
  -e PLC_DB_HOST="host.docker.internal" \
  -e INFLUXDB_URL="http://host.docker.internal:8086" \
  deepagent-plc:1.0
```

> 若这些中间件也部署在 Docker（如本项目的 InfluxDB/EMQX 容器），建议将它们与业务容器加入同一自定义网络 `docker network create` 后，用服务名互相访问。

### 6.3 镜像体积

本环境含 `onnxruntime`、`opencv-python-headless`、`pandas`、`numpy`、`scipy` 等，镜像可能达 **2~4 GB**。可通过以下方式控制：

- 使用 `python:3.11-slim` 基座（方案 A 默认）
- 维护好 `.dockerignore`，排除 `*.pdf`、`*.xlsx`、`log/`、`large_tool_results/` 等大文件
- 用 `gzip` 压缩 tar 再传输

### 6.4 系统依赖清单

务必保留以下系统包，否则运行期可能报错：

| 系统包 | 用途 |
|--------|------|
| `fonts-noto-cjk` | 中文图表/报告字体（缺失会中文乱码/方块） |
| `poppler-utils` | `pdf2image` 解析 PDF 所需 |
| `libnss3` / `libx11-6` / `libxss1` / `libasound2` | 无头浏览器/运行时动态库 |

### 6.5 安全

镜像内已包含完整依赖及代码，交付前注意：

- 不要在镜像里硬编码密钥/Token（数据库密码、`INFLUXDB_TOKEN` 等应通过 `-e` 环境变量注入）
- 检查 `.env`、含凭据的配置文件是否被 `COPY . .` 打进镜像，必要时加入 `.dockerignore`

---

## 7. 常见问题排查

| 现象 | 原因 | 解决 |
|------|------|------|
| `docker load` 报 `no matching manifest for linux/amd64` | 镜像架构与当前 Docker 不一致 | 确认源机器架构，必要时 `--platform linux/amd64` 重构建 |
| 启动报 `ImportError: libGL.so.1` 或 `libnss3.so` | 缺少系统动态库 | 确认 Dockerfile 已安装 libnss3/libx11-6 等，或改用 `python:3.11`（非 slim）基座 |
| 中文乱码 / 图表缺字 | 缺少中文字体 | 确认已安装 `fonts-noto-cjk` |
| `pdf2image` 报 `Unable to get page count / poppler not in PATH` | 缺少 poppler | 确认已安装 `poppler-utils` |
| 容器访问不到数据库 | 用了 `localhost` | 改为 `host.docker.internal` 或服务名 |
| 方案 B 启动报 `GLIBCXX` 版本错误 | 基座与源机器 glibc 不一致 | 源为 Ubuntu 22.04 时，基座必须用 `ubuntu:22.04` |
| `docker load` 报 `short read: expected ... but got ...: unexpected EOF` | tar 归档损坏（`docker save` 导出或传输时被截断） | 重新 `docker save` 导出；传输后源/目标两侧 SHA256 校验一致（`sha256sum` / `Get-FileHash`）；传输用二进制模式，避免网盘/代理截断 |
| `docker compose up -d` 报 `project name must not be empty` | 在盘符根目录（如 `D:\`）执行，compose 取不到目录名作项目名 | `cd` 到含 `docker-compose.yml` 的子目录，或加 `-p 项目名` |

---

## 8. 快速命令速查

```bash
# ── 源机器（Linux）──
conda activate shiyu
pip freeze > requirements_full.txt
docker build -t deepagent-plc:1.0 .
docker save -o deepagent-plc_1.0.tar deepagent-plc:1.0

# ── 目标机器（Windows PowerShell）──
docker load -i deepagent-plc-images.tar
Copy-Item .env.example .env          # 改 PUBLIC_BASE_URL 为服务器实际地址
docker compose up -d                 # 盘符根目录执行需加 -p deepagent-plc
docker compose ps
docker compose logs -f deepagent-plc
```
