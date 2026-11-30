# 华翔 · 峰梅 MES 数据智能体 —— Docker 镜像构建 / 打包 / 加载 / 运行全流程

> 适用对象：需要在**离线或半离线**的生产/测试机器上部署本项目的运维与开发人员。
> 本文覆盖四件事：**怎么构建镜像**、**怎么导出成压缩包**、**怎么在目标机加载**、**怎么跑起来并验收**。

---

## 1. 一图看懂交付形态

```mermaid
flowchart LR
    subgraph 开发机["开发机（本仓库所在环境）"]
        A["conda 环境 shiyu<br/>Python 3.12.13"] -->|pip freeze| B["docs/requirements.txt<br/>186 个包逐版本锁定"]
        C["frontend/dist<br/>已构建的 Vue3 产物"] --> D
        B --> D["docker build"]
        D --> E["镜像 huaxiang-mes-agent:latest"]
        E -->|docker save | gzip| F["docker-dist/*.tar.gz + .sha256"]
    end
    F -->|U 盘 / scp / 内网共享| G
    subgraph 目标机["目标机"]
        G["docker load -i *.tar.gz"] --> H["容器 huaxiang-mes-agent"]
        H --> I["Nginx :80 → 静态站 + 反向代理"]
        I --> J["FastAPI :8021<br/>Deep Agents / MES 查询"]
        J -.->|TDS| K[("SQL Server<br/>宿主或内网")]
        J -.->|HTTPS| L["LLM 服务"]
    end
```

**一个镜像，两个进程**：Nginx（80，对外） + Uvicorn（8021，仅容器内可达）。
前端不重新编译（直接复用仓库里已构建的 `frontend/dist`），后端依赖与本地 conda 环境逐版本一致。

---

## 2. 交付物清单

| 路径 | 作用 | 是否入镜像 |
|---|---|---|
| `Dockerfile` | 单镜像构建定义（Debian 12 + Python 3.12 + Nginx + 应用） | — |
| `.dockerignore` | 构建上下文裁剪（排除密钥、`node_modules`、运行期数据） | — |
| `docker/nginx.conf` | 站点配置：静态托管 + API 反代 + SSE 关闭缓冲 | 是 |
| `docker/entrypoint.sh` | 容器入口：建目录 → 起后端 → 等就绪 → 起 Nginx → 收信号 | 是 |
| `docs/requirements.txt` | conda `shiyu` 环境全量依赖快照（186 个包，逐版本锁定） | 是 |
| `build_docker_image.sh` | 构建脚本（含依赖重导、双 tag） | — |
| `export_docker_image.sh` | 导出 `tar.gz` + `sha256` | — |
| `load_docker_image.sh` | 目标机加载（带完整性校验） | — |
| `run_docker_container.sh` | 一键起容器（端口/卷/环境变量都处理好） | — |
| `docker-compose.yml` | 等价的 Compose 部署方式 | — |
| `docker-dist/*.tar.gz` | 交付压缩包（第 7 节实测体积） | — |

> `frontend/`、`server.py`、`core/`、`services/`、`routes/` 等业务代码原样入镜像，未做任何裁剪或改写。

---

## 3. 关键设计决策（以及为什么这么选）

### 3.1 为什么是「单镜像 + Nginx 反代」而不是双容器
前端是纯静态产物，后端只有一个进程。拆成两个容器要额外维护跨容器网络、`upstream` 地址、两份健康检查，
收益为零。合成一个镜像后：**一条 `docker run` 就能交付**，端口只暴露 80，后端 8021 不对外（避免绕过反代直连）。

### 3.2 为什么不在镜像里重新构建前端
- 仓库里 `frontend/dist` 已是可用的构建产物（`index.html` 2107 字节，资源引用为 `./assets/...`，`base: './'` 相对路径）；
- 重新构建需要在镜像里装 Node + `node_modules`（本机 215MB），构建时间与镜像体积都翻倍；
- `frontend/dist/data` 与 `images` 里有运行期需要的静态数据，复制产物比重新构建更可控。

**前提**：前端改动后必须在 `frontend/` 下 `npm run build` 刷新 `dist`，再构建镜像。

### 3.3 为什么依赖用 `pip freeze` 全量导出，而不是手写精简清单
本项目依赖 `langchain` / `langgraph` / `deepagents` 一条快速演进的链路，**间接依赖的版本组合**才是运行期的真实约束。
用 conda 环境里已验证可跑的 186 个精确 `==` 版本，能保证「本地能跑 = 容器能跑」。
手工精简清单在升级 `deepagents` 时极易踩到 `pydantic`/`langchain-core` 的 ABI 冲突。

代价是镜像偏大（`pandas`/`matplotlib`/`playwright`/`pymssql` 都不小），但换来确定性。
需要瘦身时见 §12.3。

### 3.4 为什么数据库驱动双保险（pyodbc + pymssql）
- `pyodbc` 需要 **Microsoft ODBC Driver 18**，它不在 Debian 官方源里，要装微软源 + EULA 交互，很脆；
- `pymssql` 是纯 TDS 协议实现，只要有 `freetds`/libc 就能连 SQL Server。

镜像里装了 `unixodbc`（让 `pyodbc` 这个 wheel 能 import 成功），但**不装** msodbc 驱动。
应用侧若探测到 ODBC 驱动缺失会自动回退到 `pymssql`，所以**开箱即可连库**，无需额外授权操作。

### 3.5 为什么不装编译器（`build-essential`）
对 186 个包做过 wheel 可用性扫描：**140 个是 pure-Python / universal wheel，41 个是 `cp312` 原生 wheel，
只有 5 个只有 sdist**——而这 5 个（`alibabacloud-credentials-api`、`alibabacloud-tea`、
`alibabacloud_gateway_spi`、`jieba`、`logger`）**全是纯 Python，无需编译**。
因此不安装 `gcc/g++`，直接省下约 300MB。

### 3.6 为什么不装 Playwright 浏览器
`playwright` 包在依赖里（间接引入），但本项目运行期不做浏览器自动化。
默认 `INSTALL_PLAYWRIGHT_BROWSERS=0`，省约 400MB；确需时用
`INSTALL_PLAYWRIGHT_BROWSERS=1 ./build_docker_image.sh` 重新构建。

### 3.7 配置与凭据：三份 config 打进镜像，`.env` / `.secrets` 仍排除

`.dockerignore` 排除了 `.env`、`.env.local`、`.secrets/`、`frontend/.env*`；
但 **`config/db_config.json`、`config/llm_config.json`、`config/notify_config.json`
被 `!` 显式放行，会连同真实 api-key / 数据库口令一起打进镜像**（当前取舍：让
`docker run <镜像>` 裸跑即可用，不依赖挂载）。

| 配置项 | 来源（优先级从高到低） |
|---|---|
| 大模型 `api_key` / `base_url` / `model` | `--env-file .env` → 挂载的 `config/llm_config.json` → **镜像内**的 `config/llm_config.json` |
| MES 数据库账号密码 | `MES_DB_PASSWORD` → `config/db_config.json` 的 `password` → `.secrets/db_password` |
| 其余 `MES_DB_*` | 环境变量 → `profiles[profile]` → `config/db_config.json` 顶层默认值 |

**风险提示**：`docker save` 出的 tar.gz 不加密，拿到它的人可以直接
`docker run --rm <镜像> cat /app/config/llm_config.json` 读出真实 key。所以
交付包要当**保密物件**走内网 / 加密介质流转。

**想换成不带凭据的镜像**：把 `.dockerignore` 里那三行开头的 `!` 去掉（恢复成普通排除），
重新构建后镜像里就只剩 `*.example.json`，此时运行必须挂载
`-v ./config:/app/config:ro`（`run_docker_container.sh` 与 `docker-compose.yml` 都已挂）。

构建时若检测到凭据被放行，`build_docker_image.sh` 会打印醒目 warning 提醒。

无论哪种模式，**挂载都会覆盖镜像里的同名文件**，所以现场改配置只需改宿主
`config/` 再 `restart`，不用重新构建镜像。

---

## 4. 依赖包是怎么导出的（`docs/requirements.txt`）

### 4.1 生成过程
```bash
# 在开发机上，用已验证可运行的 conda 环境
/root/anaconda3/envs/shiyu/bin/python -V          # Python 3.12.13
/root/anaconda3/envs/shiyu/bin/python -m pip freeze \
  | grep -v '^-e ' | grep -v '@ file://' | sort -f  \
  > docs/requirements.txt                          # 前 17 行是人工注释头
```
过滤掉了两类不可移植的行：
- `-e ...`（本地可编辑安装，如本仓库自身）；
- `xxx @ file:///...`（带本地绝对路径的 wheel）。

### 4.2 维护方式
```bash
# 方法一：脚本自动刷新（推荐，会保留注释头）
REFRESH_REQUIREMENTS=1 ./build_docker_image.sh

# 方法二：手工
PYTHON_BIN=/root/anaconda3/envs/shiyu/bin/python REFRESH_REQUIREMENTS=1 ./build_docker_image.sh
```
脚本用 `awk` 只保留原文件第一条包依赖行之前的注释头，再拼上新生成的 freeze 结果，
因此**注释头不会因为刷新而丢失**。

### 4.3 与根目录 `requirements.txt` 的区别
| 文件 | 内容 | 用途 |
|---|---|---|
| `requirements.txt`（根） | 人工维护的**直接依赖**，版本区间较宽松 | 本地开发/建环境 |
| `docs/requirements.txt` | `pip freeze` 的**全量闭包**，186 个精确 `==` | **镜像构建专用**，追求确定性 |

### 4.4 版本冲突排查
镜像里 `pip install` 失败时，先看是不是某个包只有 sdist 且需要编译器：
```bash
pip install --dry-run --only-binary=:all: -r docs/requirements.txt   # 列出没有 wheel 的包
```
若出现需要编译器的新包，两种解法：①放宽该包版本到有 wheel 的版本；
②在 Dockerfile 的 apt 层临时加入 `build-essential`，装完再 `apt-get purge`。

---

## 5. Dockerfile 逐段说明

| 段落 | 内容 | 说明 |
|---|---|---|
| `ARG BASE_IMAGE` | `python:3.12-slim-bookworm` | **必须是 bookworm**。`python:3.12-slim` 已漂移到 trixie，apt 源写法与包名会变 |
| Debian 源 | 清空 `sources.list.d` 后写阿里云 bookworm 源 | 国内构建速度从「几十分钟」降到「一分钟内」 |
| apt 包 | `tini nginx curl ca-certificates tzdata procps fonts-noto-cjk poppler-utils libglib2.0-0 libgomp1 unixodbc` | `fonts-noto-cjk` 保证 matplotlib 出图中文不乱码；`poppler-utils` 是 `pdf2image` 的依赖；`libgomp1` 是 `numpy`/`lightgbm` 的 OpenMP 运行时 |
| pip 层 | `COPY docs/requirements.txt` → `pip install --no-cache-dir` | **单独一层**：只改业务代码时不会重装 186 个包（6~12 分钟 → 20~40 秒） |
| 依赖自检 | 导入 `fastapi/pymssql/pyodbc/pandas/docx/pdf2image/...` | 缺包时**构建期**就失败，不会拖到运行期 |
| 代码层 | `COPY . /app` | `.dockerignore` 已排除密钥与运行期数据 |
| Nginx | 删默认站点 → 拷 `docker/nginx.conf` → 日志软链 stdout → `nginx -t` | 构建期就验证配置语法 |
| 时区/编码 | `TZ=Asia/Shanghai`、`LANG=C.UTF-8`、`MPLBACKEND=Agg` | `Agg` 后端避免 matplotlib 在无 X11 环境报错 |
| 健康检查 | stdlib `urllib` 请求 `http://127.0.0.1/health` | 走 Nginx，Nginx 挂了也算不健康；不额外装 `curl` 依赖也行（镜像里装了 `curl` 备用） |
| 入口 | `tini -- /app/docker/entrypoint.sh` | `tini` 负责回收僵尸进程，信号能正确转发 |

> 镜像里 `EXPOSE 80 8021`，但 `docker run` **只映射 80**。

---

## 6. Nginx 配置说明

### 6.1 路由表
| 请求路径 | 处理方式 |
|---|---|
| `/`、`/#/...` | `try_files $uri $uri/ /index.html`（Vue hash 路由，实际不需要 history fallback 也该能跑，这里兜底） |
| `/index.html` | 强 `no-cache`，发版后刷新即生效 |
| `/assets/*` | `expires 30d` + `immutable`（Vite 文件名带 content hash，可永久缓存） |
| `/api/v1/*` | 反代 → `127.0.0.1:8021` |
| `/chat`、`/chat/stream` | 反代，**关闭缓冲**（SSE 流式输出） |
| `/download`、`/health`、`/meta`、`/skills`、`/subagents`、`/docs`、`/redoc`、`/openapi.json` | 反代 |

### 6.2 三个必须注意的点
1. **SSE 缓冲**：`proxy_buffering off; proxy_cache off; gzip off;` + `proxy_read_timeout 3600s`。
   少任何一项都可能出现「前端转半天，最后一次性蹦出全文」。
2. **上传大小**：`client_max_body_size 220m`。项目自身限制是单文件 100MB / 单请求 200MB
   （`conf/attachment_limits.json`），Nginx 留 20MB 余量，保证超限时返回后端结构化错误而不是 413 页面。
3. **健康检查路径必须被反代覆盖**：`/health` 在正则 location 里，`HEALTHCHECK` 走 80 才有意义。

---

## 7. 构建镜像

### 7.1 前置条件
- Docker ≥ 20.10（已验证 29.6.1），能拉取/已缓存 `python:3.12-slim-bookworm`
- 磁盘：构建 + 导出共需约 **6GB**（镜像磁盘占用 2.4GB，导出包 572MB，另需构建缓存约 1.5GB）
- `frontend/dist/index.html` 存在（否则脚本直接报错退出）
- 网络：Debian 源、PyPI 走阿里云镜像（脚本已内置，可用 `APT_MIRROR`/`PIP_INDEX_URL` 覆盖）

> 磁盘紧张时先 `docker builder prune -af`。本机曾因构建缓存累积到 87GB 只剩 7.7GB 可用，
> prune 后回收 86GB（只清缓存，不动镜像与容器）。

### 7.2 命令
```bash
cd /root/projects/huaxiang_project

./build_docker_image.sh                        # 标准构建
NO_CACHE=1 ./build_docker_image.sh             # 依赖大改后全量重建
PULL_BASE=1 ./build_docker_image.sh            # 先拉基础镜像
PLATFORM=linux/arm64 ./build_docker_image.sh   # 交叉构建（目标机是 ARM）
REFRESH_REQUIREMENTS=1 ./build_docker_image.sh # 先重导 conda 依赖再构建
```

产出两个 tag：`huaxiang-mes-agent:<当天日期>` 与 `huaxiang-mes-agent:latest`。

**实测耗时**（本机，warming cache 之前）：

| 阶段 | 耗时 |
|---|---|
| 拉基础镜像 | 已缓存 |
| Debian 源 + apt 系统包 | ~1 分钟 |
| `pip install` 186 个包 | **85.8 秒**（其中 5 个纯 Python sdist 现场构建 wheel 约 2 秒） |
| 依赖自检 | 2.6 秒 |
| 层导出/落地 | 38.7 秒 |
| **合计** | **6 分 57 秒** |

> 只改业务代码时，pip 层命中缓存，重建约 20~40 秒。

### 7.3 参数表
| 变量 | 默认值 | 说明 |
|---|---|---|
| `IMAGE_NAME` | `huaxiang-mes-agent` | 镜像名 |
| `IMAGE_TAG` | 当天日期 `YYYYMMDD` | 版本 tag（同时会打 `latest`） |
| `BASE_IMAGE` | `python:3.12-slim-bookworm` | 基础镜像 |
| `PLATFORM` | `linux/amd64` | 目标架构 |
| `PIP_INDEX_URL` | 阿里云 PyPI 镜像 | 内网私有源可覆盖 |
| `PIP_TRUSTED_HOST` | `mirrors.cloud.aliyuncs.com` | 私有源为 http 时必填 |
| `APT_MIRROR` / `APT_SECURITY_MIRROR` | 阿里云 debian / debian-security | 内网可换自建源 |
| `NO_CACHE` | `0` | `1` = `--no-cache` |
| `PULL_BASE` | `0` | `1` = 先 `docker pull` 基础镜像 |
| `INSTALL_PLAYWRIGHT_BROWSERS` | `0` | `1` 会额外装 Chromium（+400MB） |
| `PYTHON_BIN` | `/root/anaconda3/envs/shiyu/bin/python` | 重导依赖时用的解释器 |

---

## 8. 运行容器

### 8.1 一键脚本（推荐）
```bash
./run_docker_container.sh                     # 宿主 8080 → 容器 80，数据库用镜像默认标记位（local）
HOST_PORT=9000 ./run_docker_container.sh      # 换端口
DB_PROFILE=production ./run_docker_container.sh   # 切生产远程库
DB_PROFILE=local ./run_docker_container.sh        # 切本地库（自动改写 host.docker.internal）
```
脚本会自动：检查端口占用 → 创建 `data/log/tmp/conversation_history` →
`.env` 注入 → `.secrets` 只读挂载 → 数据库标记位换算 → `--add-host host.docker.internal:host-gateway` →
等健康检查通过 → 打印**实际生效的数据库**（`profile / server / database`）和访问地址。

**注意**：宿主机 80 端口已被系统 Nginx 占用，所以默认映射到 **8080**。

### 8.2 Compose 方式（等价）
```bash
docker compose up -d
docker compose logs -f
docker compose down

# 切生产库：compose 里 MES_DB_SERVER 默认注入 host.docker.internal，
# 必须显式清空，否则环境变量会压掉 profile 里的远程 IP。
DB_PROFILE=production MES_DB_SERVER_CONTAINER= docker compose up -d
```

### 8.3 环境变量（全部可运行时覆盖）
| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_API_KEY` | 无 | **必填**，不填则 `/chat` 不可用（其余功能正常） |
| `LLM_MODEL` / `LLM_BASE_URL` / `LLM_TEMPERATURE` | 见 `.env` | 模型配置 |
| `MES_HOST` | `0.0.0.0` | 监听地址（容器内必须是 `0.0.0.0`） |
| `MES_PORT` | `8021` | 后端端口 |
| `MES_RELOAD` | `0` | 容器内必须为 `0`（热重载与多进程冲突） |
| `MES_LOG_LEVEL` | `INFO` | 日志级别 |
| `MES_DB_PROFILE` | 镜像构建时的 `DB_PROFILE`（默认 `local`） | **数据库环境标记位**：取 `config/db_config.json` 的 `profiles[名字]` 里的 `server`/`port`。`prod`/`prd`/`product` 折算为 `production` |
| `MES_DB_SERVER` | 见下方说明 | **最容易踩的坑**：优先级最高，会压掉 profile 地址。`run_docker_container.sh` 只在 `local` 时注入 `host.docker.internal`，`production` 时**不注入** |
| `MES_DB_PORT` / `MES_DB_USER` / `MES_DB_NAME` / `MES_DB_SCHEMA` | 读 `config/db_config.json`（`1433` / `read_user` / `HSMES_FengMei_SH_MP` / `dbo`） | 数据库连接 |
| `MES_DB_PASSWORD` | 空 | 不设则读 `config/db_config.json` 的 `password`，再其次读 `.secrets/db_password` |

#### 8.3.1 切换数据库环境（本地 / 生产远程）

`config/db_config.json` 里放的是**同一套凭据 + 多套地址**：

```json
{
  "profile": "local",
  "profiles": {
    "local":      { "server": "127.0.0.1",      "port": 1433 },
    "production": { "server": "172.19.133.110", "port": 1433 }
  },
  "server": "127.0.0.1", "port": 1433,
  "user": "read_user", "password": "***", "database": "HSMES_FengMei_SH_MP"
}
```

解析顺序：`MES_DB_PROFILE` 环境变量 → 文件 `profile` 字段 → 内置默认 `local`。
名字拼错时忽略该块、退回顶层 `server`/`port`，并在 `/health` 标 `profile_known=false`。

```bash
DB_PROFILE=production ./run_docker_container.sh   # 远程生产库
DB_PROFILE=local      ./run_docker_container.sh   # 宿主本地库
./run_docker_container.sh --db-profile production # 同上，参数形式
DB_PROFILE=production ./build_docker_image.sh     # 改镜像里的默认标记位
```

> ⚠️ `DB_PROFILE=production` 必须与命令**同行**或先 `export`。写成两行只是普通 shell 变量，
> 子进程收不到，容器会静默回退到镜像 ENV 里的 `MES_DB_PROFILE`（默认 `local`），
> 而日志里 `profile_source` 仍显示 `env`——很容易误判。没指定标记位时两个脚本都会打印警告。

启动后脚本打印生效结果，切错环境当场可见：

```
[run] 生效数据库：profile=production(env,known=True) server=172.19.133.110:1433 database=HSMES_FengMei_SH_MP configured=True
```

`/health` 的 `db` 段同样带 `profile` / `profile_source`（`env`｜`config`｜`default`）/ `profile_known`。
三处读取配置的代码（`core/config_manager.py`、`skills/_shared/dbkit.py`、`subagents/core/config.py`）
共用同一套合并规则，`tests/test_db_profile.py` 对拍，防止「页面连生产、工具连本地」。

### 8.4 数据卷
| 宿主目录 | 容器路径 | 内容 |
|---|---|---|
| `./data` | `/app/data` | 上传件（`uploads/`）、导出件（`exports/`）、SQLite 会话库（`store/service.sqlite3`） |
| `./log` | `/app/log` | 应用日志、图表输出、报告 |
| `./tmp` | `/app/tmp` | 临时文件 |
| `./conversation_history` | `/app/conversation_history` | 对话历史 `*.jsonl` |
| `./config` | `/app/config`（**只读**） | `db_config.json` / `llm_config.json` 等运行配置（含凭据，镜像里也有一份，挂载覆盖它） |
| `./.secrets` | `/app/.secrets`（**只读**） | 可选：数据库口令文件（不想写进 json 时用） |

### 8.5 访问地址
| 地址 | 说明 |
|---|---|
| `http://<IP>:8080/` | 前端界面 |
| `http://<IP>:8080/docs` | Swagger UI（浏览器需能访问 CDN 加载 `swagger-ui` 静态资源） |
| `http://<IP>:8080/redoc` | ReDoc |
| `http://<IP>:8080/health` | 健康检查，返回 `{"status":"ok",...}` |
| `http://<IP>:8080/openapi.json` | OpenAPI 描述 |

---

## 9. 导出压缩包

```bash
./export_docker_image.sh                      # 导出 latest
IMAGE_TAG=20261125 ./export_docker_image.sh   # 导出指定 tag
OUT_DIR=/mnt/usb ./export_docker_image.sh     # 直接写到移动盘
```

产物：
```
docker-dist/huaxiang-mes-agent_<日期>.tar.gz
docker-dist/huaxiang-mes-agent_<日期>.tar.gz.sha256
```

**实测体积**：镜像磁盘占用 **2.4GB**，`docker save` 内容体积 **574MB**，gzip 后 **572MB**，导出耗时 **16 秒**。

实现说明：`docker save <img> | gzip -1 > xxx.tar.gz`，**流式管道不落地中间 tar**（否则要多占一份与镜像等大的磁盘）。
用 `gzip -1` 而非 `-9`：镜像里大部分内容（whl、字体、`.so`）本身已压缩，`-9` 多花几倍 CPU 只多省几个百分点（本例 574MB → 572MB）。

> **为什么「磁盘 2.4GB」和「导出包 572MB」差这么多？**
> Docker 29 默认使用 containerd 镜像存储：`docker images` 的 SIZE 是**解压后**的落盘占用，
> 而 `docker save` 导出的 OCI blob 本身已是压缩格式。
> 若目标机/源机是传统镜像存储（非 containerd），`docker save` 会写**未压缩**的层 tar，
> 中间文件会接近 2.4GB —— 这也是本脚本坚持「管道直出、不落地中间 tar」的原因。

> 只导出 `latest` 单个 tag 就够了；目标机加载后也是 `latest`。
> 如需同时带日期 tag，先 `docker tag` 再导出，或分别导两次。

---

## 10. 目标机加载

### 10.1 Linux
```bash
# 传输
scp docker-dist/huaxiang-mes-agent_20261125.tar.gz* user@target:/opt/deploy/

# 目标机
cd /opt/deploy
sha256sum -c huaxiang-mes-agent_20261125.tar.gz.sha256   # 先校验
docker load -i huaxiang-mes-agent_20261125.tar.gz
docker images | grep huaxiang-mes-agent
```

若随包带了脚本，也可以用 `./load_docker_image.sh`（自动挑最新包 + 强制校验 + 打印结果）。

### 10.2 Windows（PowerShell）
```powershell
# 校验
Get-FileHash .\huaxiang-mes-agent_20261125.tar.gz -Algorithm SHA256
# 与 .sha256 文件内容比对后加载
docker load -i .\huaxiang-mes-agent_20261125.tar.gz

docker run -d --name huaxiang-mes-agent -p 8080:80 `
  --env-file .env `
  -e MES_DB_SERVER=host.docker.internal `
  -v ${PWD}\data:/app/data -v ${PWD}\log:/app/log `
  -v ${PWD}\tmp:/app/tmp -v ${PWD}\conversation_history:/app/conversation_history `
  -v ${PWD}\.secrets:/app/.secrets:ro `
  huaxiang-mes-agent:latest
```

### 10.3 传输注意事项
- `docker load` **中途断开会失败**，但不会破坏已有镜像；重传后重新 `docker load` 即可（Docker 支持重复加载同一镜像）。
- 目标机磁盘至少留 **镜像体积 × 2.5**（加载时 tar 解包 + 分层写入）。
- 架构必须匹配：`linux/amd64` 镜像不能在 ARM 上直接跑（除非目标机开了 QEMU 模拟，性能会差很多）。

---

## 11. 验收清单

```bash
HOST=127.0.0.1:8080

# 1) 健康检查
curl -sS $HOST/health
# → {"status":"ok",...}

# 2) 前端首页（应返回 index.html，含 <div id="app">）
curl -sS $HOST/ | head -5

# 3) 静态资源可访问（从 index.html 里取一个 assets 路径）
curl -sSI $HOST/assets/<hash>.js | head -3      # 期望 200 + Cache-Control: public, immutable

# 4) OpenAPI 与文档
curl -sS $HOST/openapi.json | head -c 200
curl -sSI $HOST/docs | head -3

# 5) 业务接口（示例，按实际路由名调整）
curl -sS $HOST/api/v1/catalog/overview | head -c 300
curl -sS $HOST/meta | head -c 300
curl -sS $HOST/skills | head -c 300

# 6) 附件上传（用真实 CSV）
curl -sS -F "file=@./data/exports/xxx.csv" $HOST/api/v1/portal/upload

# 7) SSE 流式（看是否逐帧返回，而不是最后一次性吐出）
curl -N --max-time 20 -H 'Content-Type: application/json' \
     -d '{"message":"你好","session_id":"smoke"}' $HOST/chat/stream
```

容器内自查：
```bash
docker exec -it huaxiang-mes-agent nginx -t          # 配置语法
docker exec -it huaxiang-mes-agent bash -c 'ls -l /app/frontend/dist' 
docker logs -f huaxiang-mes-agent                    # 启动日志：后端就绪 + Nginx 已启动
docker inspect --format '{{.State.Health.Status}}' huaxiang-mes-agent   # → healthy
```

---

## 12. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 容器起不来，日志 `后端进程已退出` | Python 依赖导入失败 / 配置读取异常 | `docker run -it --entrypoint bash <img>` 手工 `python server.py` 看堆栈 |
| 页面能开但接口 502 | 后端没起来（8021 不通） | `docker exec ... curl -sS 127.0.0.1:8021/health`；看容器日志里的 Python 异常 |
| 页面白屏 | `frontend/dist` 是旧产物或缺失 | 宿主 `npm run build` 后重建镜像；确认 `docker exec ... ls /app/frontend/dist/index.html` |
| `/chat` 报 503 | `LLM_API_KEY` 未注入或模型不可达 | 检查 `--env-file .env`、`LLM_BASE_URL` 能否出网 |
| 连不上 SQL Server | 容器里的 `127.0.0.1` 是容器自己 | 用 `DB_PROFILE=local` 启动（脚本会自动设 `MES_DB_SERVER=host.docker.internal`）并加 `--add-host host.docker.internal:host-gateway` |
| 明明设了 `DB_PROFILE=production` 却连本地库 | 环境变量优先级更高（`.env` 或 compose 里的 `MES_DB_SERVER`） | 看 `/health` 的 `db.profile_source`；清掉 `.env`/compose 里的 `MES_DB_SERVER` |
| `/health` 里 `profile_known=false` | 标记位名字拼错（如 `staging`） | 只能是 `config/db_config.json` 的 `profiles` 里已有的键（`local` / `production`），别名 `prod`/`prd`/`product` |
| 图表中文变方块 | 缺 CJK 字体 | 镜像已装 `fonts-noto-cjk`；确认 `MPLBACKEND=Agg`、`LANG=C.UTF-8` |
| 前端「等半天才出字」 | 反代缓冲未关 | 确认 `proxy_buffering off` + `proxy_cache off` + `gzip off` 且 `/chat` 命中反代 location |
| 上传大文件 413 | 超过 `client_max_body_size` | 调整 `docker/nginx.conf` 后重建镜像（或挂载覆盖 `/etc/nginx/conf.d/`） |
| `pip install` 卡住/超时 | 未走镜像源 | 传 `PIP_INDEX_URL`/`PIP_TRUSTED_HOST`；`PIP_DEFAULT_TIMEOUT=120` 已内置 |
| `apt-get update` 404 | 基础镜像换成了 trixie | `BASE_IMAGE=python:3.12-slim-bookworm` 重新构建 |
| 端口被占用 | 宿主 80 已被系统 Nginx 占用 | `HOST_PORT=8080 ./run_docker_container.sh` |
| `docker load` 报 `unexpected EOF` | 传输损坏/中断 | 用 `.sha256` 校验，重新传输 |
| 构建报 `no space left on device` | 磁盘不足 | `docker builder prune -af`（本机曾回收 86GB） |
| `.env` 里的 `MES_DB_SERVER=127.0.0.1` 生效 | Compose 中 `environment` 未覆盖 | 本仓库 `docker-compose.yml` 已用 `MES_DB_SERVER: ${MES_DB_SERVER_CONTAINER-host.docker.internal}`（单横线：显式置空可关掉）强制覆盖 |

---

## 13. 附录

### 13.1 镜像分层与体积构成（实测）

```
$ docker history huaxiang-mes-agent:latest   # 自底向上
```

| 层 | 体积 | 说明 |
|---|---|---|
| 基础镜像 `python:3.12-slim-bookworm` | ~188MB | Debian 12 slim + CPython **3.12.16** |
| apt 系统包 | **136MB** | Nginx + `fonts-noto-cjk`（占大头）+ poppler + unixodbc |
| **Python 依赖（186 包）** | **1.51GB** | 最大头：pandas / matplotlib / scipy / sklearn / onnxruntime / playwright / langchain 全家桶 |
| 应用代码 + 前端 `dist` | **10.1MB** | 业务代码 + 已构建前端（`node_modules` 未入镜像） |
| Nginx 配置 + 入口脚本 + 目录 | **115kB** | |
| 依赖自检 | 16.4kB | |
| **镜像磁盘占用合计** | **2.4GB** | |
| **`docker save` 内容体积** | **574MB** | containerd 存储导出的是压缩 blob |
| **导出 `.tar.gz`** | **572MB** | `gzip -1` |

### 13.2 实测验收结果（本机 2026-11-25）

| 检查项 | 结果 |
|---|---|
| 镜像构建 | ✅ 6m57s，依赖自检 OK，`nginx -t` 构建期通过 |
| 容器启动 | ✅ `Up (healthy)`，后端就绪 4 秒 |
| 后端装配 | ✅ 技能 30 个（可执行 30）、子代理 37 个、`CompiledStateGraph` 7 节点、装配耗时 1.68s |
| `GET /health` | ✅ 200，`{"ok":true,...}` |
| `GET /chat/health` | ✅ 200，`{"ready":true,"model":"deepseek-v4-flash",...}` |
| `GET /openapi.json` | ✅ 200，68449 字节 |
| `GET /docs`、`/redoc` | ✅ 200 |
| `GET /meta`、`/skills`、`/subagents` | ✅ 200（15361 / 12185 字节） |
| `GET /api/v1/catalog/overview` | ✅ 200，153 表 / 2862 列 |
| `GET /api/v1/tools` | ✅ 200，10781 字节 |
| `GET /api/v1/data/health` | ✅ 200，`drivers:["pymssql","pyodbc"]`，`server` 被正确改写为 `host.docker.internal` |
| **真实 SQL Server 查询** | ✅ `POST /api/v1/data/query` 返回 92 张表前 3 行，`driver: pymssql`，27ms（**未装 MS ODBC 驱动也能连库**） |
| 前端首页 | ✅ 200，返回 `index.html`，标题「峰梅 MES 数据智能体 · 华翔」 |
| 静态资源缓存 | ✅ `Cache-Control: max-age=2592000` + `public, immutable` |
| **附件上传** | ✅ `POST /api/v1/portal/upload` 返回 `已保存 1 个附件`，解析出 6 行 3 列，落盘到宿主 `data/uploads/default/` |
| **SSE 流式对话** | ✅ `POST /chat/stream` 逐帧返回（`start` → `step` → `token` 每 ~30ms 一帧，首帧 98ms），**无缓冲** |
| 导出 | ✅ 572MB，16 秒，SHA256 `9de1124e4514d8e2…b060f0a0` |
| `gzip -t` + `tar tzf` | ✅ 通过，23 个条目（OCI blobs + manifest） |
| `load_docker_image.sh` | ✅ SHA256 校验 OK → `Loaded image: huaxiang-mes-agent:latest` |
| 重载后镜像自检 | ✅ `import fastapi,pymssql,pyodbc,pandas,deepagents` OK、`nginx -t` OK、`/app/frontend/dist/index.html` 存在、`/etc/nginx/conf.d/huaxiang-mes.conf` 就位 |

### 13.3 常用运维命令
```bash
docker stats huaxiang-mes-agent                    # 资源占用
docker exec -it huaxiang-mes-agent bash            # 进容器
docker logs --tail 200 -f huaxiang-mes-agent       # 日志（Nginx 也已接入 stdout）
docker restart huaxiang-mes-agent                  # 重启
docker rm -f huaxiang-mes-agent && ./run_docker_container.sh   # 重建
```

### 13.4 瘦身方向（如需进一步压缩）
1. 不含 `playwright` 的浏览器（已默认关闭，约 -400MB）；
2. 移除不用的重依赖（`matplotlib`/`pdfplumber`/`celery`/`neo4j`/`taos-ws-py`），改用 multi-stage 或 `--no-deps` 精确安装——**但会破坏「与本地环境一致」的保证，需回归测试**；
3. `docker build --squash` 或改用 `node`-free 的 distroless 方案（Nginx 与 Python 需分离进程时会复杂化）；
4. 导出包已用 `gzip -1`，若目标机磁盘吃紧可换 `zstd -19`（需目标机 `zstd -d` 支持）。
