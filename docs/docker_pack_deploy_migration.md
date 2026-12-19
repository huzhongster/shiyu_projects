# DeepAgent PLC — Docker 打包 / 部署 / 跨平台迁移完整手册

> **定位**：本文档沉淀本项目「服务器构建镜像 → 打包 tar → 拷贝到 Windows 离线部署」的**全部流程、产物结构与踩坑记录**，是 `docs/docker_build_pack_load_run.md`（早期两服务版）的**升级权威版**，两版冲突时以本文档为准。
>
> **适用环境**：
> - 源机器（构建/打包）：Linux（Ubuntu，amd64）
> - 目标机器（部署）：Windows **Docker Desktop** 或 **Windows Server + WSL2 独立 Docker Engine**（Linux 容器模式，amd64）
>
> **关联文档**：`docs/conda_env_to_docker_image.md`（conda 环境打包镜像）、`docs/docker_build_pack_load_run.md`（早期版）、`docs/前端部署.txt`（原服务器 nginx 手工部署笔记）、`DOCKER_DEPLOY.md`。

---

## 一、服务与镜像构成（当前 docker-compose.yml 五服务）

| 服务 | 镜像 | 端口 | 说明 |
|---|---|---|---|
| `mysql` | `mysql:8.0` | 3306 | 关系型数据库，命名卷 `mysql_data` 持久化 |
| `influxdb` | `influxdb:2.7` | 8086 | 时序数据库，数据/配置目录支持跨平台挂载 |
| `tdengine` | `tdengine/tsdb:latest` | 6041 (+6030/6060) | 高性能时序库（tdengine-skill 使用），数据/日志目录支持跨平台挂载 |
| `deepagent-plc` | `deepagent-plc:latest` | 8000 | 后端应用，本地 `Dockerfile` 构建（python:3.12-slim-bookworm，内置 redis-server + playwright） |
| `nginx` | `deepagent-plc-nginx:latest` | 8001 | 前端静态页 + 反向代理，本地 `frontend/Dockerfile.nginx` 构建 |

**入口约定**：

| 入口 | 地址 |
|---|---|
| 前端页面（经 nginx，`/dev/` 前缀转发后端） | `http://<host>:8001/` |
| 后端健康检查（直连） | `http://<host>:8000/health` |
| 后端 API 文档（直连） | `http://<host>:8000/docs` |

所有本地自建镜像（`deepagent-plc`、`deepagent-plc-nginx`）在公共 registry **不存在**，只能本地构建后 `docker save` 迁移，绝不能让 compose 去拉取（见踩坑 6）。

---

## 二、源机器：构建全部镜像

在项目根目录执行：

```bash
cd ~/projects/shiyu_project/deepagent_plc

# 后端 + nginx 两镜像由 compose 构建；mysql / influxdb / tdengine 从 registry 拉取（或用已导入的本地镜像）
docker compose build --progress=plain

# 确认 5 个镜像齐全
docker images | grep -E "deepagent-plc|mysql|influxdb|tdengine"
```

> 若仅需重建 nginx 镜像（如改过 `frontend/conf.d/*`）：
> ```bash
> docker build -t deepagent-plc-nginx:latest -f frontend/Dockerfile.nginx frontend/
> # 校验 nginx 配置语法（只读挂载跑一次即退出）
> docker run --rm deepagent-plc-nginx:latest nginx -t
> ```

### 构建坑速查

| 现象 | 解决 |
|---|---|
| apt 报 `perl-base`/`libc6` 冲突 exit 100 | 基础镜像固定 `python:3.12-slim-bookworm`，勿改浮动 tag |
| pip/apt 下载慢 | Dockerfile 已内置清华源；playwright 走 `PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/` |
| Docker Hub 拉 `mysql:8.0` 被断 | 镜像源手动拉取打标签：`docker pull docker.m.daocloud.io/library/mysql:8.0 && docker tag docker.m.daocloud.io/library/mysql:8.0 mysql:8.0` |

---

## 三、配置文件：跨平台挂载写法（本次升级重点）

### 3.1 `.env` 模板

```bash
cp .env.example .env   # docker compose 自动读取同目录 .env
```

### 3.2 InfluxDB 数据/配置目录：`.env` 驱动跨平台路径

`docker-compose.yml` 中 InfluxDB 的 volumes 用变量 + 默认命名卷：

```yaml
volumes:
  - ${INFLUXDB_DATA_PATH:-influxdb_data}:/var/lib/influxdb2
  - ${INFLUXDB_CONFIG_PATH:-influxdb_config}:/etc/influxdb2
```

`.env` 中的写法**取决于部署平台**：

| 部署平台 | `.env` 路径写法 | 是否需要额外共享设置 |
|---|---|---|
| **Windows Docker Desktop** | `D:/influxdb/influxdb_data`（正斜杠） | 需要：Docker Desktop → Settings → Resources → File Sharing 共享 D 盘 |
| **Windows Server + 独立 WSL2 Docker** | `/mnt/d/influxdb/influxdb_data` | 不需要：D 盘自动挂载为 `/mnt/d` |
| **Linux / macOS** | `/data/influxdb` | 不需要 |

对应 `.env` 示例：

```ini
# Windows Docker Desktop：
INFLUXDB_DATA_PATH=D:/influxdb/influxdb_data
INFLUXDB_CONFIG_PATH=D:/influxdb/influxdb_config

# Windows Server + 独立 WSL2（D 盘 = /mnt/d）：
# INFLUXDB_DATA_PATH=/mnt/d/influxdb/influxdb_data
# INFLUXDB_CONFIG_PATH=/mnt/d/influxdb/influxdb_config
```

> ⚠️ **两种方案路径不可混用**：
> - `D:/...` 只能用于 Docker Desktop（引擎 VM 会做盘符映射）；
> - `/mnt/d/...` 只存在于**独立 WSL2 发行版**里（Docker Desktop 内部也有 `/mnt/host/d`，但那不是给 compose 用的路径）。
> 不设置这两个变量时回退 Docker 命名卷，数据由 Docker 管理，跨平台最省心。

### 3.3 命名卷 vs bind mount 目录创建差异

| 方式 | 目录是否自动创建 | 初始数据 |
|---|---|---|
| 命名卷（默认） | 自动创建 | **首次挂载自动拷贝镜像内的初始内容** |
| bind mount（宿主机目录） | Linux/WSL2 自动创建；Docker Desktop 需先共享盘符 | 宿主目录为空则**不拷贝**初始内容，InfluxDB 凭 `DOCKER_INFLUXDB_INIT_MODE=setup` 自行初始化 |

### 3.4 校验 compose 展开结果（在任何改动后跑）

```bash
docker compose config --quiet && echo OK
# 看某个变量实际展开成什么
docker compose config | grep -A3 -B1 "/var/lib/influxdb2"
```

### 3.5 TDengine 数据/日志目录（同 3.2 模式）

`docker-compose.yml` 中 TDengine 的 volumes 同样用变量 + 默认命名卷：
`TDENGINE_DATA_PATH` / `TDENGINE_LOG_PATH`，不设置时回退命名卷
`tdengine_data` / `tdengine_log`；Windows 路径写法规则与 3.2 完全一致
（Docker Desktop 用 `D:/tdengine/data`，WSL2 用 `/mnt/d/tdengine/data`）。
应用侧连接变量为 `TD_HOST/TD_PORT/TD_USER/TD_PASSWORD/TD_TIMEZONE`，
默认指向内置 `tdengine` 服务，无需修改。

---

## 四、源机器：打包离线交付包

### 4.1 导出 5 个镜像到单个 tar

```bash
cd ~/projects/shiyu_project/deepagent_plc

docker save -o deepagent-plc-all-images.tar \
  deepagent-plc:latest deepagent-plc-nginx:latest mysql:8.0 influxdb:2.7 tdengine/tsdb:latest
```

**必须验证 tar 完整性**（docker load 报 short-read 十有八九是 tar 传输出问题，见踩坑 7）：

```bash
# 归档结构完整
tar -tf deepagent-plc-all-images.tar > /dev/null && echo "tar OK"

# 列出包内镜像 tag（manifest.json）
tar -xOf deepagent-plc-all-images.tar manifest.json | python3 -m json.tool | grep RepoTags
```

### 4.2 标准交付目录结构（连同配置文件与一键脚本）

```bash
mkdir -p deepagent-plc-offline
docker save -o deepagent-plc-offline/deepagent-plc-all-images.tar \
  deepagent-plc:latest deepagent-plc-nginx:latest mysql:8.0 influxdb:2.7 tdengine/tsdb:latest
cp docker-compose.yml .env.example deploy.ps1 deploy.bat deepagent-plc-offline/
tar -cf deepagent-plc-offline.tar deepagent-plc-offline   # 最终交付单文件
```

最终交付包结构：

```
deepagent-plc-offline/
├── deploy.bat                     # Windows 双击入口（绕过 PowerShell 执行策略）
├── deploy.ps1                     # PowerShell 一键部署脚本（UTF-8 BOM，勿用无 BOM 保存）
├── docker-compose.yml             # 含 pull_policy: never 与跨平台挂载变量
├── .env.example                   # 环境变量模板（含 INFLUXDB_*_PATH 跨平台说明）
└── deepagent-plc-all-images.tar   # 5 个镜像（含 TDengine，体积相应增大）
```

> 可选压缩（更小更慢）：`docker save <5 个镜像> | gzip > x.tar.gz`，加载用 `gunzip -c x.tar.gz | docker load`。
> 提示：本文档当前打包产物名为 `deepagent-plc-offline.tar`（仓库根目录），随会话演进会覆盖更新。

---

## 五、目标机：一键部署脚本（deploy.bat / deploy.ps1）

### 5.1 脚本自动完成的 4 步

| 步骤 | 动作 | 幂等 |
|---|---|---|
| 1 | 检测 `docker`；无则自动改用 `wsl docker`；校验 daemon | ✅ |
| 2 | `.env` 不存在则从 `.env.example` 复制（不覆盖已有） | ✅ |
| 3 | **逐个检查 5 个镜像**，任一缺失即 `docker load` | ✅ |
| 4 | `docker compose up -d --no-build` | ✅ |

### 5.2 用法

```powershell
# 方式一（推荐）：双击 deploy.bat
# 方式二：PowerShell
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy.ps1
```

### 5.3 部署脚本的坑（已修复的历史 bug）

- `deploy.bat` 内用 `chcp 65001` + `-ExecutionPolicy Bypass` 解决执行策略与中文乱码。
- `deploy.ps1` 必须带 **UTF-8 BOM**（PowerShell 5.1 无 BOM 时中文乱码）。
- 早期脚本只检查 `deepagent-plc:latest` 一个镜像就跳过 `load`，导致 nginx 缺失仍跳过 → 已改为**遍历全部 5 个镜像**，缺哪个都会触发 load。
- WSL2 独立引擎场景：脚本会检测无 `docker` 命令时退化为 `wsl docker`。

---

## 六、目标机部署：两种 Windows 方案

> 判断依据：`wsl -l -v` 只列 `docker-desktop` → Docker Desktop 方案；还列了 Ubuntu 等发行版且在发行版内有 docker → 独立 WSL2 方案。

### 方案 A：Windows Docker Desktop

全程 **PowerShell 直接敲 docker**，不要进 wsl（进了也只是引擎 VM）。

```powershell
# 1. 共享 D 盘（bind mount 必需）：Docker Desktop → Settings → Resources → File Sharing → 添加 D:\ → Apply & Restart

# 2. .env 用 D:/ 路径
notepad .env

# 3. 加载镜像 + 启动
docker load -i deepagent-plc-all-images.tar
docker compose up -d --no-build
```

### 方案 B：Windows Server + 独立 WSL2 Docker Engine（推荐 Server 场景）

> 比 Desktop 省资源、无授权/File Sharing 负担，D 盘天然为 `/mnt/d`。Docker Desktop 与独立 Engine 二选一，不必共存。

```powershell
# —— 安装 Ubuntu 发行版（如遇 0x80072f78 见踩坑 10）——
wsl --install -d Ubuntu-22.04
wsl --set-default Ubuntu-22.04          # 裸敲 wsl 进 Ubuntu 而非 docker-desktop

# —— 进入 Ubuntu 装 Docker Engine（阿里云镜像源，见踩坑 11）——
wsl -d Ubuntu-22.04
# ...apt 装 docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin...
sudo usermod -aG docker $USER           # 免 sudo（改后需 newgrp docker 或重进）
exit; wsl -d Ubuntu-22.04

# —— 开启 systemd（docker 开机自启）——
sudo tee /etc/wsl.conf > /dev/null <<'EOF'
[boot]
systemd=true
[automount]
enabled = true
root = /mnt/
EOF
wsl --shutdown && wsl -d Ubuntu-22.04
sudo systemctl enable docker && sudo systemctl start docker

# —— .env 用 /mnt/d 路径并部署（都在 WSL 内执行）——
cd /mnt/d/deepagent-plc-offline
docker load -i deepagent-plc-all-images.tar
docker compose up -d --no-build
```

> 可选：彻底停用 Docker Desktop——托盘 Quit Docker Desktop 后 `wsl --shutdown && wsl --terminate docker-desktop`。

### 部署后验证（两种方案通用）

```bash
# 5 个容器都应为 Up / Healthy
docker compose ps
docker ps

# TDengine 健康检查（taosAdapter 探活，无需鉴权）
curl -s http://localhost:6041/-/ping && echo " tdengine OK"

# 关键：确认 InfluxDB 落盘路径的 Source 是期望的宿主目录
docker inspect deepagent-plc-influxdb --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'
# 期望：Windows Desktop → D:\influxdb\influxdb_data ; WSL2 → /mnt/d/influxdb/influxdb_data

# 落盘实测：容器内写测试文件，宿主机对应目录可见即挂载成功
docker exec deepagent-plc-influxdb sh -c "touch /var/lib/influxdb2/_test_mount_ok"

# 健康检查与前端
curl http://localhost:8000/health
# 浏览器 http://localhost:8001/

# 看后端/nginx 日志
docker compose logs -f deepagent-plc
docker compose logs -f deepagent-plc-nginx
```

---

## 七、数据初始化（新库首次启动后）

```bash
python init_usage_database.py       # 初始化用量库
python migrate_add_user_id.py       # 迁移用户字段
python tools/scm_seed_data.py       # 生产/供应链灌数（按需）
python import_excel_to_mysql.py     # Excel 全量导入（按需）
python import_line_resources.py     # 产线资源导入（按需）
```

---

## 八、踩坑清单（本次会话全记录）

| # | 现象 | 根因 | 解决 |
|---|---|---|---|
| 1 | nginx 日志 `invalid URL prefix in "http://"`，`/dev/` 全部 500（如验证码发送） | nginx 同 location 内 `set $backend` 写在 `rewrite ... break` **之后**；break 终止 rewrite 阶段，`set` 被跳过 → `$backend` 为空 | 把 `set $backend` 移到 `rewrite` 之前（当前 `frontend/conf.d/web.com.conf` 已修复并加注释） |
| 2 | nginx 启动后代理后端失败 / 后端容器重启后 502 | `proxy_pass http://deepagent-plc:8000` 字面量在启动时固定解析 | 改用 `resolver 127.0.0.11 valid=30s ipv6=off;` + `set $backend "deepagent-plc:8000"; proxy_pass http://$backend;`（变量式请求时动态解析，注意与 #1 的顺序） |
| 3 | `docker compose up` 报 `Image xxx error from registry: denied` | 本地自建镜像 registry 没有；compose 找不到本地镜像就去 Hub 拉取被拒 | compose 5 个服务全加 `pull_policy: never`；启动必须 `--no-build`；先确认 `docker images` 5 个镜像齐全 |
| 4 | `docker load` 报 `short read` / 卡住 | tar 文件损坏（传输中断/磁盘满/不完整） | 删掉重新 `docker save`；用 `tar -tf` 校验完整性再分发；对比文件大小 |
| 5 | `project name must not be empty` | 在盘符根目录（如 `D:\`）跑 compose | 进入项目子目录运行，或 `docker compose -p deepagent-plc up -d` |
| 6 | `permission denied while trying to connect to the docker API at unix:///var/run/docker.sock` | 用户不在 docker 组 | `sudo usermod -aG docker $USER` 后 `newgrp docker` 或重进会话 |
| 7 | MySQL 启动报 `Database is uninitialized and password option is not specified` | 单独 `docker run mysql:8.0` 未传 `-e MYSQL_ROOT_PASSWORD`（compose 里有 `${MYSQL_ROOT_PASSWORD:-123456}` 默认不会触发） | 手动 run 必须加 `-e MYSQL_ROOT_PASSWORD=123456 -e MYSQL_DATABASE=testdb` |
| 8 | 验证码接口 500 但 `/chat` 正常 | 早期 nginx bug（#1）仅影响走 `rewrite+set` 的 `/dev/` 接口 | 同 #1 |
| 9 | 端口占用 `address already in use`（3306/8086/8001） | 宿主机已有进程占用 | 改 `.env` 的 `MYSQL_PORT`/`INFLUXDB_PORT`/`NGINX_PORT` |
| 10 | `wsl --install -d Ubuntu-22.04` 报 `Wsl/InstallDistro/0x80072f78`（服务器返回无效响应） | 本机代理（Clash/v2rayN 等）干扰 WinHTTP 下载 | 关代理后重试；或浏览器（可走代理）下载官方 rootfs 后 `wsl --import Ubuntu-22.04 <安装目录> <rootfs.tar.gz>`（rootfs: `https://cloud-images.ubuntu.com/wsl/jammy/current/ubuntu-jammy-wsl-amd64-root.tar.gz`） |
| 11 | apt 报 `Package docker-ce has no installation candidate` | 未添加 Docker 官方/镜像源就装 docker-ce（Ubuntu 默认源只有 docker.io） | 用阿里云/清华 docker-ce 镜像源：`curl -fsSL https://mirrors.aliyun.com/docker-ce/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg`，添加 `deb [arch=$(dpkg --print-architecture) signed-by=...] https://mirrors.aliyun.com/docker-ce/linux/ubuntu $(lsb_release -cs) stable` 后 `apt update && apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin` |
| 12 | WSL 创建用户循环 `Invalid username` | 输入了纯数字/大写开头的用户名（如 `4755`） | 用户名必须**小写字母开头**，仅含小写字母/数字/下划线/连字符，如 `shiyu`、`deepagent` |
| 13 | WSL 提示 `检测到 localhost 代理配置，但未镜像到 WSL` | 系统代理未镜像进 WSL（NAT 模式） | 非致命；如需 WSL 内走代理，在 `.wslconfig` 设 `networkingMode=mirrored` 或 WSL 内配置代理；纯粹部署项目可忽略 |
| 14 | Docker Desktop 写 `D:/` bind mount 报挂载错误 | 未在 File Sharing 共享该盘符 | Settings → Resources → File Sharing 添加 `D:\` → Apply & Restart |
| 15 | 误以为 Docker Desktop 也是"WSL2 + `/mnt/d`"，进到 `docker-desktop` VM 里操作 | `wsl` 默认进入 docker-desktop 发行版 | 先 `wsl -l -v` 认清发行版；Desktop 场景全程 PowerShell 用 `docker`，路径写 `D:/...`；独立 WSL2 场景才进 Ubuntu、用 `/mnt/d` |
| 16 | bind mount 目录"没有自动创建"/看不到镜像内初始文件 | 命名卷才自动拷贝初始内容；bind mount 空目录不会 | 见 §3.3；InfluxDB 靠 `DOCKER_INFLUXDB_INIT_MODE=setup` 空目录自初始化，属预期 |
| 17 | 部署脚本跳过 load 导致镜像缺失（nginx denied） | 早期脚本只检查单个镜像 | 已改为遍历 5 个镜像（见 §5.3） |
| 18 | 部署/测试时误删生产容器 | 生产环境容器名与测试用名相同，`docker rm -f <name>` 误伤 | 清理前先 `docker ps -a` 确认；生产容器名加 `-prod` 后缀区分；不要在跑生产的机器上直接复用生产名做实验 |
| 19 | 生产环境"docker ps 只有 Created/Exited"误判 | 生产 app 是宿主机原生进程（nohup + start_monitor.sh），并非容器 | 排查前先确认该机器到底用哪种运行方式（容器 or 原生进程） |
| 20 | compose up 报 tdengine 镜像 `error from registry: denied` | 离线包 tar 里没有 `tdengine/tsdb:latest`（早期 4 镜像包） | 重新 `docker save` 5 个镜像导出 tar；或临时从镜像源拉取打标签 `docker pull docker.m.daocloud.io/tdengine/tsdb:latest && docker tag ... tdengine/tsdb:latest` |
| 21 | tdengine 启动报端口占用 `6041: address already in use` | 目标机已跑独立 TDengine 容器（如 `tdengine/docker-compose.yml` 起的），与整栈服务互斥 | `docker ps` 确认后停掉其一；或改 `.env` 的 `TDENGINE_PORT/TDENGINE_NATIVE_PORT/TDENGINE_EXPLORER_PORT` 错开端口 |

---

## 九、常用命令速查

```bash
# —— 源机器 / Linux ——
docker compose build --progress=plain         # 构建
docker save -o x.tar <镜像...>                 # 导出
tar -tf x.tar > /dev/null && echo tar OK      # 校验
docker compose config --quiet && echo OK      # 校验配置

# —— 目标机通用 ——
docker load -i x.tar                          # 加载
docker compose up -d --no-build               # 启动（离线必须 --no-build）
docker compose down                           # 停止（保留数据卷）
docker compose down -v                        # 停止并删数据卷（⚠️ 清空库）
docker compose logs -f <服务名>                # 日志（服务名: mysql/influxdb/tdengine/deepagent-plc/nginx）
docker compose ps                             # 状态
docker exec -it <容器名> sh                    # 进容器
docker inspect <容器名> --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'
docker system df                              # 磁盘占用
```

**端口速查**：8001 前端 / 8000 后端直连 / 3306 MySQL / 8086 InfluxDB / 6041 TDengine。

---

## 十、相关文档

- `docs/conda_env_to_docker_image.md` — conda 环境 → Docker 镜像（方案 A/B 对比与步骤）
- `docs/docker_build_pack_load_run.md` — 早期两服务版操作手册（本文档为其升级版）
- `DOCKER_DEPLOY.md` — Docker 部署总览
- `docs/前端部署.txt` — 原服务器 nginx 手工部署（前端静态页来源 `frontend/html/web.com/index`）
