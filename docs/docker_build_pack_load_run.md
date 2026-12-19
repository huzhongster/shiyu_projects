# DeepAgent PLC — Docker 镜像构建 / 打包 / 加载 / 启动操作手册

> ⚠️ **本文档为早期「两服务版」（mysql + deepagent-plc）记录**。当前 compose 已扩展为**五服务**（含 influxdb、tdengine 与 nginx 前端反代），并沉淀了跨平台挂载与离线部署的完整流程/踩坑——请以升级版 **`docs/docker_pack_deploy_migration.md`** 为准。本文保留供追溯早期构建细节。

原内容（早期两服务版操作流程）：

1. 环境准备与配置
2. 构建镜像（`docker compose build`）
3. 导出镜像为 tar 文件（`docker save`）
4. 在目标机加载 tar（`docker load`）
5. 启动 / 停止 / 查看服务

适用场景：服务器本地部署、以及「服务器构建 → 拷贝 tar → Windows Docker Desktop 离线部署」。

---

## 一、镜像与容器构成

项目通过 `docker-compose.yml` 编排两个服务：

| 服务 | 镜像 | 说明 |
|---|---|---|
| `mysql` | `mysql:8.0` | 应用依赖的关系型数据库（数据卷 `mysql_data` 持久化） |
| `deepagent-plc` | `deepagent-plc:latest` | 应用服务，由本地 `Dockerfile` 构建，内置 `redis-server` |

应用容器内自带的组件：

- **Redis**：`redis-server` 已安装进镜像，容器启动时（`CMD`）先以守护进程方式启动，再前台启动 `server.py`。
- **Playwright Chromium**：用于 `skills/*/scripts/md2pdf.py` 渲染 Mermaid → PDF。
- **Python 3.12**（Debian 12 bookworm）：与宿主机 `shiyu` conda 环境对齐。

外部依赖（不在镜像内，通过环境变量连接）：

- **InfluxDB 2.x**（token + org 鉴权，无用户名/密码）
- **LLM**（DeepSeek 等，base_url + api_key）
- **SMTP 邮件**、**阿里云短信**（可选）

---

## 二、配置文件说明

### 1. `.env`（部署环境变量）

从模板复制并按需修改：

```bash
cp .env.example .env
```

`docker compose` 会自动读取同目录的 `.env`。关键变量：

| 变量 | 说明 |
|---|---|
| `PUBLIC_BASE_URL` | 产物下载/预览链接的对外地址 |
| `PLC_DB_HOST/PORT/USER/PASSWORD/NAME` | MySQL 连接（内置 mysql 服务时 `PLC_DB_HOST=mysql`） |
| `MYSQL_ROOT_PASSWORD` | mysql 容器 root 密码（需与 `PLC_DB_PASSWORD` 一致） |
| `MYSQL_PORT` | mysql 容器映射到宿主机的端口 |
| `INFLUXDB_URL/TOKEN/ORG/BUCKET/TIMEOUT` | InfluxDB 2.x 连接 |
| `LLM_MODEL/BASE_URL/API_KEY/TEMPERATURE/MAX_TOKENS` | 大模型连接（覆盖 `config/llm_config.json`，为空则回退 json） |
| `SMTP_PASSWORD` | 邮件密码（不落盘） |
| `REDIS_HOST/PORT/DB/PASSWORD` | Redis（内置则 `REDIS_HOST=127.0.0.1`） |
| `ALIBABA_ACCESS_KEY_ID/...` | 阿里云短信凭据 |

> 提示：环境变量 `LLM_*` 的优先级高于 `config/llm_config.json`，方便云部署时注入密钥而无需改动镜像内文件。

### 2. `Dockerfile`

- 基础镜像已固定为 `python:3.12-slim-bookworm`（避免 `python:3.12-slim` 漂移到 trixie 导致 apt 依赖冲突）。
- 系统源使用清华 Debian 镜像，pip 使用清华 PyPI 镜像。

---

## 三、构建镜像

在项目根目录执行：

```bash
cd ~/projects/shiyu_project/deepagent_plc

# 推荐：纯文本进度输出，便于排查构建报错
docker compose build --progress=plain
```

等价写法（若 `--progress` 被提示为全局参数）：

```bash
docker compose --progress plain build
```

构建完成后会生成 `deepagent-plc:latest` 镜像；`mysql:8.0` 会在启动时自动拉取（或使用已导入的本地镜像）。

### 常见构建问题

| 问题 | 解决 |
|---|---|
| `apt-get install ... exit code: 100`，报 `perl-base` / `libc6` 版本冲突 | 基础镜像已固定 `bookworm`，勿改回浮动 tag `python:3.12-slim` |
| pip / apt 下载慢 | 已内置清华源；若仍慢可临时改 `Dockerfile` 中的镜像地址 |
| `playwright install` 慢 | 已设置 `PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/` |

---

## 四、导出镜像为 tar 文件

在**已构建好镜像的服务器**上执行：

```bash
cd ~/projects/shiyu_project/deepagent_plc

# 一次性导出应用镜像 + MySQL 镜像到单个 tar
docker save -o deepagent-plc-images.tar deepagent-plc:latest mysql:8.0
```

查看导出结果：

```bash
ls -lh deepagent-plc-images.tar
```

> 两个镜像共享 Debian bookworm 基础层，`docker save` 只存一份共享层，实际 tar 约 1.7GB（比两个镜像体积之和 6GB 小很多）。

### 可选：压缩导出（体积更小，打包耗时更长）

```bash
docker save deepagent-plc:latest mysql:8.0 | gzip > deepagent-plc-images.tar.gz
```

---

## 五、在目标机加载 tar

将 tar 文件拷贝到目标机（Windows Docker Desktop 或另一台 Linux）后执行：

```bash
# 普通 tar
docker load -i deepagent-plc-images.tar

# 压缩包
gunzip -c deepagent-plc-images.tar.gz | docker load -i -
```

加载完成后验证：

```bash
docker images
# 应能看到 deepagent-plc:latest 和 mysql:8.0
```

> ⚠️ **架构一致性**：`docker save` 导出的镜像为 amd64（x86_64）。目标机 Docker 需为 Linux amd64 容器（绝大多数 x64 Windows / Linux 默认即可）。ARM 平台无法直接运行，需重新构建。

---

## 六、启动服务

### 场景 A：目标机有完整项目文件（推荐，可用 compose 编排）

把以下文件一并拷贝到目标机：

- `docker-compose.yml`
- `.env`（或 `cp .env.example .env` 后修改）

启动：

```bash
# 首次或本地有源码：构建并启动
docker compose up -d --build

# 已通过 docker load 导入镜像（离线部署）：跳过构建直接启动
docker compose up -d --no-build
```

### 场景 B：只有 tar（无项目文件）

`docker-compose.yml` 里含 `build:` 段，若目标机没有源码，需用 `--no-build` 并确保 `image` 已存在：

```bash
docker compose up -d --no-build
```

> 更省心的做法：离线部署建议使用**纯镜像版 compose**（去掉 `build:`，只保留 `image:`），可避免 compose 在无源码环境下尝试构建。

### 启动后验证

```bash
# 查看服务状态
docker compose ps

# 健康检查
curl http://localhost:8000/health

# API 文档
# 浏览器访问 http://localhost:8000/docs

# 查看应用日志
docker compose logs -f deepagent-plc

# 验证容器内置 Redis
docker exec deepagent-plc redis-cli ping   # 期望返回 PONG
```

---

## 七、停止 / 清理

```bash
# 停止（保留数据卷与镜像）
docker compose down

# 停止并删除数据卷（⚠️ 会清空 MySQL 数据）
docker compose down -v

# 删除导出产生的 tar（释放磁盘）
rm deepagent-plc-images.tar
```

---

## 八、首次启动后的数据初始化

内置的 mysql 服务会创建空库 `testdb`，但**表结构和数据需手动灌入**。在宿主机（连 `127.0.0.1:3306`）执行相关脚本：

```bash
python init_usage_database.py       # 初始化用量库
python migrate_add_user_id.py       # 迁移用户字段
python tools/scm_seed_data.py       # 生产/供应链灌数
python import_excel_to_mysql.py     # Excel 全量导入（按需）
python import_line_resources.py     # 产线资源导入（按需）
```

---

## 九、常见问题排查

| 问题 | 原因 / 解决 |
|---|---|
| `bind host port 0.0.0.0:3306: address already in use` | 宿主机已有 MySQL 占用 3306。改 `.env` 的 `MYSQL_PORT=3307`，应用侧 `PLC_DB_HOST=mysql` 不受影响 |
| `pull mysql:8.0 ... connection reset by peer` | Docker Hub 直连不稳。用镜像源手动拉取并打标签：`docker pull docker.m.daocloud.io/library/mysql:8.0 && docker tag docker.m.daocloud.io/library/mysql:8.0 mysql:8.0` |
| InfluxDB 连接失败 | 检查 `.env` 的 `INFLUXDB_URL/TOKEN/ORG/BUCKET`；Linux 容器通过 `host.docker.internal` 访问宿主机，需 `extra_hosts` 已配置 |
| LLM 调用失败 | 确认 `.env` 的 `LLM_API_KEY` / `LLM_BASE_URL` 有效，或 `config/llm_config.json` 回退值正确 |
