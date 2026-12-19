# DeepAgent PLC — 阿里云 x86 → 麒麟 V10 ARM64 私有化迁移操作手册

> 版本：v1.0　编写日期：2026-10-25
> 适用场景：现有系统运行在阿里云 x86_64 + Docker Compose；目标为**银河麒麟 V10 服务器版（aarch64）**，
> **完全离线**（仅放行公网 `api.deepseek.com` 专线出口），**不迁移历史数据**，空库重建。
>
> 读者：具备 Linux 基础运维能力、可在两台机器上执行 root 命令的工程师。
> 本文所有命令均为**步骤说明**，执行前请先通读第三章的检查清单。

---

## 目录

| 章节 | 内容 | 预计耗时 |
|---|---|---|
| 一 | 迁移总体思路与关键结论 | 阅读 10 分钟 |
| 二 | 环境盘点（源机 / 目标机） | 5 分钟 |
| 三 | 阶段 0：迁移前决策与检查清单 | 30 分钟 |
| 四 | 阶段 1：构建机（x86）环境准备 | 20 分钟 |
| 五 | 阶段 2：交叉构建 arm64 镜像 | 40–90 分钟 |
| 六 | 阶段 3：打包离线交付包 | 20 分钟 |
| 七 | 阶段 4：目标机预检 | 20 分钟 |
| 八 | 阶段 5：导入镜像 | 15 分钟 |
| 九 | 阶段 6：部署目录与 `.env` | 30 分钟 |
| 十 | 阶段 7：启动与数据库初始化 | 30 分钟 |
| 十一 | 阶段 8：验收 | 40 分钟 |
| 十二 | 回滚方案 | — |
| 十三 | 踩坑清单（21 项） | 查阅用 |
| 十四 | 附录：命令速查与交付物清单 | 查阅用 |

---

## 一、迁移总体思路与关键结论

### 1.1 总体思路

沿用我们已有的「**构建机交叉构建 → 单 tar 打包 → gzip + split 分片 → 目标机 load**」流程，与之前
Jena Fuseki、DeepAgent PLC Windows 版离线包的做法保持一致，区别只有两点：

1. 自建的两个镜像（后端 `deepagent-plc`、前端 `deepagent-plc-nginx`）不能直接用 x86 构建，
   需要用 **buildx + QEMU 交叉构建** 出 `linux/arm64` 版本；
2. 第三方镜像（MySQL / InfluxDB / TDengine）用 **skopeo** 直接从镜像仓库拉取 arm64 架构并落成本地 tar，
   无需在目标机联网。

### 1.2 关键结论（已逐项核实，可直接采信）

| 结论 | 说明 |
|---|---|
| ✅ **不存在 Python 依赖编译风险** | 4 个最容易卡住的包在 PyPI 上均有现成 aarch64 wheel：`ortools 9.15.6755`、`onnxruntime 1.27.0`、`taos-ws-py 0.7.0`、`fasttext-predict 0.9.2.4`（均为 `cp312` + `manylinux_2_17/2_26/2_27_aarch64`）。其余依赖为纯 Python 或已有 aarch64 轮子。 |
| ✅ **Playwright Chromium 支持 arm64** | 官方系统要求明确列出 `Debian 12 / 13（x86-64 或 arm64）`，本项目基础镜像正是 `python:3.12-slim-bookworm`（Debian 12）。镜像内 `playwright install --with-deps chromium` 可正常安装 arm64 Chromium。 |
| ✅ **5 个镜像的基础镜像全部多架构** | `python:3.12-slim-bookworm`、`nginx:1.27-alpine`、`mysql:8.0`、`influxdb:2.7` 均有 arm64 变体；`tdengine/tsdb:latest` 需在构建前用 `skopeo inspect` 复核（见 §5.3）。 |
| ⚠️ **buildx 默认看不到 arm64，且与 binfmt 是两件事** | 在 x86 上 `docker buildx inspect <builder>` 通常只列出 `linux/amd64, linux/amd64/v2…, linux/386`，**没有 `linux/arm64`** —— 这是宿主内核未注册 binfmt_misc 的结果，与 Dockerfile / 镜像无关。必须 `tonistiigi/binfmt` 注册后再让 builder **重新 bootstrap（必要时删了重建）**，`--platform linux/arm64` 才可用。见 §4.2 / §4.3。 |
| ⚠️ **第三方 arm64 镜像不需要自己写 Dockerfile** | `mysql` / `influxdb` / `tdengine` 都是官方或社区发布的既有镜像，用 `skopeo copy --override-arch arm64` 直接取 arm64 变体即可，**不要**用 buildx 去“编译”它们（QEMU 模拟下毫无收益，且官方镜像本就分架构发布）。 |
| ⚠️ **部分运行期状态不在持久卷里** | `config/parser_skill_index.json`（解析技能双索引）与自动生成的 `skills/log-parser-*` 目录都写在**容器内 `/app` 下**，只有 `/app/data` 与 `/app/log` 是卷；且 `ConnectorRegistry` 是**纯内存**注册表。容器重建 / 镜像升级后这些内容会丢失。见 §10.7。 |
| ✅ **应用代码无架构相关分支** | 代码中无 `platform.machine()` / 无 x86 专用二进制；ONNX 模型（`static/ppocr-v5/*.onnx`）架构中立；仓库内无 `.so` / `.whl` / `.deb` / `.rpm` 等预编译产物。 |
| ✅ **麒麟 V10 的 glibc 2.28 不是问题** | 所有依赖都运行在容器内的 Debian 12（glibc 2.36）里，宿主只需**内核版本够新**（麒麟 V10 为 4.19，满足 overlay2 与 cgroup 要求）。 |
| ✅ **Redis 无需单独迁移** | Redis 由应用容器 CMD 内置启动（`redis-server --daemonize yes --bind 127.0.0.1`），无独立服务、无外部数据。 |
| ❌ **现有 amd64 离线包不可用** | `deepagent-plc-offline/deepagent-plc-all-images.tar`（约 1.9 GB）内是 x86 镜像，在 arm64 上 `docker load` 后启动会报 `exec format error`。**必须全部重建，不得复用。** |
| ❌ **`.dockerignore` 必须先打补丁** | 现有规则 `*.tar` 只匹配根目录，**不会**排除 `deepagent-plc-offline/` 下的 1.9 GB tar；不修则会进入 build context 与最终镜像（buildx 上传 context 时也要多传 1.9 GB）。见 §3.3。 |
| ⚠️ **离线环境下 PDF 报告的图表会缺失** | `skills/*/scripts/md2pdf.py` 渲染 HTML 时引用 `https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js`，离线不可达 → PDF 中 Mermaid 图不渲染（正文与表格正常）。见 §11.3 验收项与 §14.3 可选加固。 |
| ⚠️ **短信登录在离线环境不可用** | `auth/sms_service.py` 走阿里云短信 API，专线只放行 DeepSeek 时不可达。登录方式改为**用户名 + 密码**（`/auth/login/password`）。 |
| ⚠️ **空库 ≠ 只用启动自建表** | 有 6 张表只存在于现网旧库、仓库里没有 DDL、应用启动也不创建，必须从旧库 `SHOW CREATE TABLE` 单独带过去。见 §10.4。 |

### 1.3 服务与镜像总览

| compose 服务 | 镜像 | 端口（宿主:容器） | 来源 |
|---|---|---|---|
| `mysql` | `mysql:8.0` | `${MYSQL_PORT:-3306}:3306` | skopeo 拉取 arm64 |
| `influxdb` | `influxdb:2.7` | `${INFLUXDB_PORT:-8086}:8086` | skopeo 拉取 arm64 |
| `tdengine` | `tdengine/tsdb:latest` | `${TDENGINE_PORT:-6041}:6041` 等 3 个 | skopeo 拉取 arm64（需复核） |
| `deepagent-plc` | `deepagent-plc:latest` | `${APP_BIND_HOST:-127.0.0.1}:${APP_PORT:-8000}:8000` | **buildx 交叉构建** |
| `nginx` | `deepagent-plc-nginx:latest` | `${NGINX_PORT:-8001}:8001` | **buildx 交叉构建** |

> 记忆点：**对外唯一入口是 nginx 的 8001**；后端 8000 默认只绑 `127.0.0.1`。

---

## 二、环境盘点

### 2.1 源机（构建机，阿里云 x86_64）

| 项目 | 现状 |
|---|---|
| 操作系统 | Linux x86_64 |
| 项目路径 | `/root/projects/shiyu_project/deepagent_plc` |
| Docker | 已装，`docker compose` v2 可用 |
| 磁盘余量要求 | **≥ 40 GB**（构建 arm64 镜像 + 导出 tar + gzip 中间文件） |
| 构建所需外网 | Debian 清华 apt 源、PyPI 清华源、`npmmirror.com`（Playwright 浏览器）、镜像仓库 |

> 构建期依赖外网，因此交叉构建必须在**阿里云 x86 机器**上完成，不能在离线麒麟机上做。

### 2.2 目标机（麒麟 V10 aarch64）

| 项目 | 现状 / 要求 |
|---|---|
| 操作系统 | 银河麒麟 V10 服务器版（SP2/SP3 均可），`uname -m` = `aarch64` |
| 内核 | ≥ 4.19（V10 默认），满足 overlay2 |
| Docker | **已安装可用**；需确认 `docker compose`（v2 插件）是否存在，见 §7.2 |
| 网络 | **完全离线**，仅放行 `api.deepseek.com:443` |
| 磁盘 | `/var/lib/docker` 所在分区 **≥ 40 GB** 可用；如有数据持久化目录另需 ≥ 20 GB |
| 内存 | 建议 ≥ 8 GB（应用 + 3 个数据库 + nginx） |
| SELinux | 常见为 `Permissive`；若为 `Enforcing` 见 §7.5 |
| 防火墙 | 需放行 `8001`（前端入口），视需要放行 `8000` |

---

## 三、阶段 0：迁移前决策与检查清单

### 3.1 必须先确认的 4 个决策项

| # | 决策项 | 选项 | 建议 |
|---|---|---|---|
| D1 | 后端 8000 是否对内网开放 | A：开放（`APP_BIND_HOST=0.0.0.0`）<br>B：仅回环（`127.0.0.1`） | **A**。`PUBLIC_BASE_URL` 会被拼成「产物下载/预览链接」，这些链接指向**后端的 `/dev/` 之外的直连路由**，若 8000 仅回环，用户点下载会失败。<br>依据：`routes/chat_portal_routes.py:57-70` 的 `get_public_base_url()`；`docker-compose.yml` 中 `PUBLIC_BASE_URL` 默认 `http://localhost:8000`。 |
| D2 | 数据持久化路径 | A：Docker 命名卷（不设置 `*_PATH`）<br>B：宿主目录 `/data/...` | **B**（服务器场景，便于备份/迁移）。设置 `APP_DATA_PATH=/data/deepagent/data` 等，见 §9.3。 |
| D3 | 短信登录是否需要 | A：关闭（`ALIBABA_*` 置空）<br>B：要求可用（需额外放行短信 API 出口） | **A**。离线环境默认关闭，管理员改密码后下发账号；如需恢复，另行申请专线放行 `dysmsapi.aliyuncs.com`。 |
| D4 | PDF 报告的 Mermaid 图是否必须 | A：必须（需做 §14.3 的本地化加固，属于代码改动）<br>B：可接受无图 | 先按 **B** 验收；若业务方要求，再执行 §14.3。 |

### 3.2 迁移前检查清单（逐项打勾后再往下走）

**源机（构建机）**
- [ ] `git status` 干净或已确认当前代码就是现网版本（镜像是从当前工作区构建的）
- [ ] `docker compose ps` 五服务均 healthy（确认现网基线正常）
- [ ] 磁盘可用 ≥ 40 GB：`df -h /var/lib/docker`
- [ ] 能访问 `pypi.tuna.tsinghua.edu.cn`、`mirrors.tuna.tsinghua.edu.cn`、`npmmirror.com`
- [ ] **binfmt 已注册且能跑 arm64 容器**：`docker run --rm --platform linux/arm64 alpine uname -m` 输出 `aarch64`
- [ ] **buildx builder 的 `Platforms` 含 `linux/arm64`**：`docker buildx inspect --bootstrap`（若缺失见 §4.2/§4.3）
- [ ] 已备份现网 `.env`（含密钥）到安全位置
- [ ] ⚠️ 已确认`.env` 中的真实密钥将在新环境**全部轮换**（见 §9.2）

**目标机（麒麟）**
- [ ] `uname -m` 输出 `aarch64`
- [ ] `docker version` 与 `docker info` 正常，`docker info | grep -i 'Cgroup\|Storage Driver'` 无异常
- [ ] `docker compose version` 可执行（不可执行见 §7.2）
- [ ] `/var/lib/docker` 分区可用 ≥ 40 GB
- [ ] `getenforce` 结果已知（`Enforcing` 需处理，见 §7.5）
- [ ] `firewall-cmd --state` 与需要放行的端口已知
- [ ] `timedatectl` 时区为 `Asia/Shanghai`
- [ ] 3306 / 8086 / 6041 / 6030 / 6060 / 8000 / 8001 **无端口占用**
- [ ] 具备 root 或 docker 组权限
- [ ] 旧阿里云机器在验收通过前**保持运行**（回滚依赖）

### 3.3 必改项：`.dockerignore`

**原因**：`.dockerignore` 现有规则里 `*.zip`、`*.flux`、`temp.*` 等都只作用于**根目录**，而 1.9 GB 的
`deepagent-plc-offline/deepagent-plc-all-images.tar` 位于子目录，现有规则**排除不掉**。它会被
`COPY . .` 打进镜像，也会被 buildx 上传到 builder。

**操作**：编辑项目根目录 `.dockerignore`，在文件末尾追加：

```gitignore
# ── 离线镜像包 / 大体积归档（绝不入镜像，也绝不上传 build context）──
deepagent-plc-offline/
deepagent-plc-offline-arm64/
**/*.tar
**/*.tar.gz
**/*.tgz
```

**校验**（构建机上执行，确认输出中不含大文件）：

```bash
docker build --no-cache -f- . <<'EOF' 2>&1 | tail -20
FROM python:3.12-slim-bookworm
COPY . /ctx
RUN du -sh /ctx && ls -la /ctx | head -40
EOF
```

预期 `/ctx` 大小在 **数百 MB 以内**（源码 + static 资源）；若显示 GB 级说明补丁未生效。

> 该修改**只影响构建上下文**，不改变运行时行为，可安全提交。

---

## 四、阶段 1：构建机（x86）环境准备

> 全程在阿里云 x86 机器上执行，工作目录建议 `cd /root/projects/shiyu_project/deepagent_plc`。

### 4.1 打补丁与基线确认

1. 按 §3.3 修改 `.dockerignore`。
2. 确认当前分支/工作区就是现网代码：

```bash
git -C /root/projects/shiyu_project/deepagent_plc status --short
git -C /root/projects/shiyu_project/deepagent_plc rev-parse --short HEAD
```

3. 记录基线版本号（写入交付包的 `MANIFEST.txt`）：

```bash
BASE_COMMIT=$(git -C /root/projects/shiyu_project/deepagent_plc rev-parse --short HEAD)
echo "$BASE_COMMIT"
```

### 4.2 安装 QEMU 用户态模拟（binfmt）—— 前置必做

**这是整个迁移的第 1 个硬门槛。** 未注册 binfmt 时，`docker buildx inspect` 的 `Platforms:` 只会有
`linux/amd64` 系列，此时执行 `--platform linux/arm64` 会直接报错：

```text
ERROR: multiple platforms feature is currently not supported for docker driver
# 或
failed to solve: no match for platform in manifest: not found
```

**安装命令（推荐 `--install all`，一次覆盖 arm64 / arm/v7 / ppc64le 等）：**

```bash
docker run --privileged --rm tonistiigi/binfmt --install all

# 只装 arm64 也行，二选一：
# docker run --privileged --rm tonistiigi/binfmt --install arm64
```

**三重校验**（按顺序，全部通过再往下走）：

```bash
# 1) 内核里已出现 aarch64 处理条目
ls /proc/sys/fs/binfmt_misc/ | grep -i aarch64
# 期望：qemu-aarch64

# 2) 能跑 arm64 容器（最关键的一条）
docker run --rm --platform linux/arm64 alpine uname -m
# 期望：aarch64

# 3) builder 平台列表里出现 linux/arm64
docker buildx inspect --bootstrap | grep -A1 'Platforms:'
# 期望包含 linux/arm64（和 linux/arm64/v8）
```

**常见失败与处置：**

| 现象 | 原因 | 处置 |
|---|---|---|
| `docker run --platform linux/arm64` 报 `exec format error` | binfmt 未注册 / 注册被清空 | 重跑 `tonistiigi/binfmt --install all` |
| `--install all` 后仍然报 `exec format error` | 内核 `binfmt_misc` 模块未加载，或容器内特权不足 | `modprobe binfmt_misc`；确认 `/proc/sys/fs/binfmt_misc` 是已挂载的文件系统（`mount | grep binfmt`） |
| 报 `rosetta` / `no such file` | 宿主是较老的 Alibaba Cloud Linux / CentOS 内核 | 改用 `docker run --privileged --rm multiarch/qemu-user-static --reset -p yes` |
| `binfmt` 装好了但 `buildx inspect` 仍无 arm64 | **builder 是在装 binfmt 之前创建的**，平台列表已固化 | 见 §4.3 的「重建 builder」 |
| **重启宿主机后 arm64 构建又失败** | `binfmt_misc` 注册表在 `/proc` 下，**重启即失效** | 把 `tonistiigi/binfmt --install all` 写进开机脚本（`/etc/rc.local` 或 systemd unit），或重启后手工再跑一次 |

> **注：** 上述最后一条是本次迁移最容易被忽略的坑 —— 第二天上班接着构建时突然报
> `exec format error`，多半就是机器重启过。

### 4.3 创建 / 修复 buildx builder

**要点：`docker`（默认）driver 不支持多平台与 `--load` 组合，必须用 `docker-container` driver。**

**情形 A —— 还没有 builder：**

```bash
docker buildx create --name arm64builder --driver docker-container --use
docker buildx inspect --bootstrap
```

**情形 B —— 已经有一个名叫 `multiarch` 之类的 builder，但 `Platforms` 里没有 arm64：**

这是「先建 builder、后装 binfmt」的典型结果。两种修复方式（**推荐 B1**）：

```bash
# B1) 直接重建（最干净，builder 只是缓存容器，删掉无损失）
docker buildx rm multiarch
docker run --privileged --rm tonistiigi/binfmt --install all
docker buildx create --name multiarch --driver docker-container --use
docker buildx inspect --bootstrap

# B2) 先尝试刷新（较新版本 buildx 会重新探测平台）
docker buildx inspect --bootstrap
#   刷新后 Platforms 仍无 arm64 → 回到 B1
```

**校验（必须逐项确认）：**

```bash
docker buildx ls
# 名字后面应显示：linux/amd64, linux/amd64/v2, ..., linux/arm64, linux/arm64/v8, ...

docker buildx inspect --bootstrap | head -20
# 关注两行：Driver: docker-container  /  Platforms: ... linux/arm64 ...

docker buildx ls | grep -A2 multiarch   # 星号 * 表示当前默认 builder
```

> 若同时存在多个 builder，用 `docker buildx use <name>` 切换，或在每条命令上显式带
> `--builder <name>`（本手册后续命令统一写 `--builder arm64builder`，请替换为你实际的 builder 名）。

**补充：多平台与 `--load` 不能同时用**

网上常见的 `docker buildx build --platform linux/amd64,linux/arm64 -t xxx --push .` 是**推送到仓库**
的写法。本项目要的是「在 x86 上产出 arm64 镜像并导出成 tar」，因此必须：

- 只指定**单一平台**：`--platform linux/arm64`；
- 用 `--load`（或 `-o type=docker`）导入本机镜像库，**不能** `--push`（我们没有目标仓库）；
- 不要写 `--platform linux/amd64,linux/arm64 --load` —— buildx 会报错
  `docker exporter does not currently support exporting manifest lists`。

> 换言之：**本场景不需要多架构镜像，只需要一份 arm64 镜像**。amd64 那份由现网继续使用。

### 4.4 构建期网络确认（墙外资源都走国内镜像）

Dockerfile 已内置以下源，无需修改，但需确认可达：

| 用途 | 地址 | 位置 |
|---|---|---|
| Debian apt 源 | `mirrors.tuna.tsinghua.edu.cn` | `Dockerfile` 内重写 `sources.list` |
| PyPI | `pypi.tuna.tsinghua.edu.cn` | `Dockerfile` 的 `PIP_INDEX_URL` |
| Playwright 浏览器 | `npmmirror.com/mirrors/playwright/` | `Dockerfile` 的 `PLAYWRIGHT_DOWNLOAD_HOST` |

```bash
for u in https://mirrors.tuna.tsinghua.edu.cn/debian/ \
         https://pypi.tuna.tsinghua.edu.cn/simple/ \
         https://npmmirror.com/mirrors/playwright/ ; do
  echo -n "$u -> "; curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 "$u"
done
```

期望均为 `200` 或 `301/302`。

---

## 五、阶段 2：交叉构建 arm64 镜像

### 5.1 构建后端镜像 `deepagent-plc:latest`

```bash
cd /root/projects/shiyu_project/deepagent_plc

docker buildx build \
  --builder arm64builder \
  --platform linux/arm64 \
  --provenance=false \
  -t deepagent-plc:latest \
  --load \
  .
```

参数说明：

| 参数 | 作用 |
|---|---|
| `--platform linux/arm64` | 目标架构（**只写一个平台**，见 §4.3 末段） |
| `--builder arm64builder` | builder 名，**请替换为你实际的名字**（如 `multiarch`）；省略则用当前默认 builder |
| `--provenance=false` | 不生成 attestation 清单，**避免 `docker load` 后出现 `<none>` 冗余条目** |
| `--load` | 把结果导入本机 docker images（不 `--push`） |

**预计耗时 40–90 分钟**（QEMU 模拟下 `apt-get`、`pip install`、`playwright install chromium` 都变慢）。
最长的一步通常是 `pip install -r requirements_full.txt`。

> 若中途失败，`--load` 模式不支持 `--cache-to`，建议先用 `--progress=plain` 定位失败步骤，
> 修复后整体重跑。常见失败点见 §13。

### 5.2 构建前端/nginx 镜像

```bash
cd /root/projects/shiyu_project/deepagent_plc/frontend

docker buildx build \
  --builder arm64builder \
  --platform linux/arm64 \
  --provenance=false \
  -t deepagent-plc-nginx:latest \
  --load \
  .
```

说明：`frontend/Dockerfile.nginx` 基于 `nginx:1.27-alpine`，只做 `COPY` 静态文件与配置，
构建很快（1–3 分钟）。配置中 `listen 8001`、反代目标 `deepagent-plc:8000`、`resolver 127.0.0.11`
均与架构/宿主 IP 无关，**无需修改**。

### 5.3 拉取第三方 arm64 镜像（skopeo）

思路：用 `skopeo copy --override-arch arm64` 把远端镜像**直接落成带 tag 的 docker-archive tar**，
这样源机上不必先 `docker pull`（避免本地 amd64 镜像被覆盖或误用）。

**第一步：复核 TDengine 是否有 arm64 变体**（其余 3 个多架构是确定的，仅此项需实证）：

```bash
skopeo inspect --raw docker://docker.1ms.run/tdengine/tsdb:latest \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print([m.get('platform') for m in d.get('manifests',[])] or d.get('architecture'))"
```

- 若输出中出现 `{'architecture': 'arm64', ...}` → 可用。
- 若只有 `amd64` → 改用带 arm64 的版本（`tdengine/tsdb:3.4.x.x` 系列多数提供 arm64），
  或**临时移除 `tdengine` 服务**（应用主流程不依赖 TDengine，仅 `tdengine-skill` 使用；
  移除时需同时删掉 `docker-compose.yml` 中 `deepagent-plc` 的 `depends_on: tdengine`）。

**第二步：拉取并落 tar**（`docker.1ms.run` 失败时换 `docker.m.daocloud.io`）：

```bash
MIRROR=docker.1ms.run
cd /root/deepagent-arm64-build && mkdir -p images

skopeo copy --override-arch arm64 --override-os linux \
  docker://${MIRROR}/library/mysql:8.0 \
  docker-archive:images/mysql-8.0.tar:mysql:8.0

skopeo copy --override-arch arm64 --override-os linux \
  docker://${MIRROR}/library/influxdb:2.7 \
  docker-archive:images/influxdb-2.7.tar:influxdb:2.7

skopeo copy --override-arch arm64 --override-os linux \
  docker://${MIRROR}/tdengine/tsdb:latest \
  docker-archive:images/tdengine-tsdb-latest.tar:tdengine/tsdb:latest
```

> **镜像 tag 必须与 `docker-compose.yml` 中的 `image:` 完全一致**，否则目标机上 compose 找不到镜像
> 会尝试联网拉取（`pull_policy: never` 下直接报错）。
>
> **建议把 `tdengine/tsdb:latest` 固定为具体版本号**（如 `3.4.0.0`），并同步修改 `docker-compose.yml`，
> 避免以后重新构建时镜像内容漂移。
> **InfluxDB 同理**：网上示例常写 `influxdb:2`（浮动 tag），而本项目 compose 里是 `influxdb:2.7`，
> 两者是不同的 manifest 条目，**必须按 `2.7` 取**。

#### 目标格式：`docker-archive:` 还是 `dir:`（**关键选择**）

| 目标格式 | 源机产物 | 目标机如何使用 | 是否需要目标机装 skopeo |
|---|---|---|---|
| **`docker-archive:`（本方案采用）** | 单个 `.tar`（docker save 同格式） | `docker load -i x.tar` 或 `gzip -dc \| docker load` | **不需要** |
| `dir:` | 一个**目录**（含 blobs/blobs 分片） | 必须再用 `skopeo copy dir:x docker-archive:y.tar` 转换后才能 load | **需要** |
| `oci:` | OCI layout 目录 | 同上，需 `skopeo` 或 `skopeo copy oci:… docker-archive:…` | 需要 |

**结论：麒麟机是离线环境，装不了 skopeo，所以源机必须直接落成 `docker-archive:`**。
`dir:` 只适合「源机自己再转一层」，运输时还要多一步，属于多余环节。

```bash
# ✅ 本方案：直接落成可 docker load 的 tar
skopeo copy --override-arch arm64 --override-os linux \
  docker://docker.1ms.run/library/influxdb:2.7 \
  docker-archive:images/influxdb-2.7.tar:influxdb:2.7

# ❌ 不要这样（目标机还得装 skopeo 才能用）
# skopeo copy --override-arch arm64 docker://docker.io/library/influxdb:2 dir:./influxdb2-arm64
```

#### `--override-arch` 为什么必须配 `--override-os linux`

只写 `--override-arch arm64` 时，某些版本的 skopeo 在 manifest list 里可能匹配到
`arm64/windows` 这类条目（镜像仓库里确实存在），落盘后在 Linux 上 `docker load` 报
`no matching manifest for linux/arm64`。**两个参数一起写才稳**：

```text
--override-arch arm64 --override-os linux
```

#### 落盘后的本地校验（在源机做，不要等到目标机才发现错）

`skopeo copy` 完成后立刻验证 tar 内的架构：

```bash
cd /root/deepagent-arm64-build

docker load -i images/influxdb-2.7.tar
docker inspect --format '{{.Architecture}}/{{.Os}}' influxdb:2.7
# 期望：arm64/linux

# 校验完可以留着不动（§6.2 的 docker save 需要它们在本机镜像库里）
```

或者不 load、直接用 `skopeo inspect` 看远端 manifest（更轻量）：

```bash
skopeo inspect --raw docker://docker.1ms.run/library/influxdb:2.7 | python3 -m json.tool | head -40
skopeo inspect --override-arch arm64 --override-os linux \
  docker://docker.1ms.run/library/influxdb:2.7 | grep -i architecture
```

#### 备选方案：用 `docker pull --platform` 代替 skopeo（skopeo 装不上时）

若源机 `skopeo` 无法安装（yum 源不可用等），可用 Docker 原生能力达到同样效果：

```bash
# 1) 按平台拉取（自动只取 arm64 那份，不覆盖本地 amd64 同名镜像的使用方式见下）
docker pull --platform linux/arm64 influxdb:2.7

# 2) 立刻打一个区分度高的临时 tag，再 save
docker tag influxdb:2.7 influxdb:2.7-arm64
docker save -o images/influxdb-2.7.tar influxdb:2.7-arm64

# 3) 目标机 load 后仍需让 tag 变回 compose 期望的名字（load 会带 -arm64 后缀）
```

> ⚠️ 该方案的缺点是 **tag 被改过**：目标机 `docker load` 得到的是 `influxdb:2.7-arm64`，
> 与 compose 里的 `influxdb:2.7` 不匹配。两种补救：目标机 `docker tag influxdb:2.7-arm64 influxdb:2.7`，
> 或者在源机 save 前先 `docker tag influxdb:2.7-arm64 influxdb:2.7`（会覆盖本地 amd64 同名镜像，
> 现网容器已在运行不受影响，但会影响你后续的 amd64 操作，**不推荐在现网构建机上这么做**）。
> **因此仍有 skopeo 时优先用 skopeo。**

### 5.4 构建结果校验（在导出前必做）

1. **架构断言**：

```bash
for img in deepagent-plc:latest deepagent-plc-nginx:latest mysql:8.0 influxdb:2.7 tdengine/tsdb:latest; do
  printf '%-38s %s\n' "$img" "$(docker inspect --format '{{.Architecture}}' "$img" 2>/dev/null || echo MISSING)"
done
```

期望 5 行全部为 `arm64`。

2. **后端镜像内依赖自检**（关键，能在源机就暴露缺轮子问题）：

```bash
docker run --rm --platform linux/arm64 deepagent-plc:latest python -c "
import platform, sys
print('arch:', platform.machine())
mods = ['numpy','pandas','pymysql','fastapi','uvicorn','onnxruntime','ortools','taos','cv2','influxdb_client','playwright','fasttext_predict','openpyxl','pdfplumber','redis']
bad=[]
for m in mods:
    try:
        __import__(m)
    except Exception as e:
        bad.append((m, repr(e)))
print('FAILED:', bad if bad else 'none')
sys.exit(1 if bad else 0)
"
```

期望 `arch: aarch64`、`FAILED: none`。

3. **Playwright Chromium 可用性自检**：

```bash
docker run --rm --platform linux/arm64 deepagent-plc:latest \
  python -c "
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=['--no-sandbox','--disable-setuid-sandbox'])
    pg = b.new_page(); pg.set_content('<h1>arm64 ok</h1>')
    print('title-ok:', pg.inner_text('h1')); b.close()
"
```

期望输出 `title-ok: arm64 ok`。若报缺 `.so`，说明 `playwright install --with-deps` 的 apt 步骤未完成，
回到 §5.1 重跑并看 `--progress=plain` 日志。

4. **应用启动冒烟（可选但强烈建议）**：源机上直接跑一次后端容器（不连数据库，只看能否 import 主模块）：

```bash
docker run --rm --platform linux/arm64 deepagent-plc:latest \
  python -c "import server; print('server import ok')" 2>&1 | tail -20
```

---

## 六、阶段 3：打包离线交付包

### 6.1 目录结构

```text
/root/deepagent-arm64-build/
├── images/
│   ├── deepagent-plc-images.tar        # 2 个自建镜像
│   ├── mysql-8.0.tar
│   ├── influxdb-2.7.tar
│   └── tdengine-tsdb-latest.tar
├── bundle/
│   ├── deepagent-plc-arm64-all-images.tar
│   ├── deepagent-plc-arm64-all-images.tar.gz
│   ├── parts/deepagent-plc-arm64-all-images.tar.gz.aa, .ab, ...
│   ├── docker-compose.yml
│   ├── .env.example.kylin
│   ├── deploy.sh
│   ├── preflight.sh
│   ├── verify.sh
│   ├── sql/                            # 见 §10.4 的旧库表结构导出
│   ├── MANIFEST.txt
│   └── SHA256SUMS
└── images/                             # 源镜像 tar 保留，便于复现
```

### 6.2 导出 5 个镜像为单个 tar

```bash
cd /root/deepagent-arm64-build

docker save -o images/deepagent-plc-images.tar \
  deepagent-plc:latest deepagent-plc-nginx:latest

docker save -o bundle/deepagent-plc-arm64-all-images.tar \
  deepagent-plc:latest \
  deepagent-plc-nginx:latest

# 第三方镜像的 tar 已在 §5.3 生成（docker-archive 格式，可直接 load）
# 合并成单一大 tar（注意：不要用 tar -c 去嵌套 docker save 的 tar，直接拼接镜像列表）
docker save -o bundle/deepagent-plc-arm64-all-images.tar \
  deepagent-plc:latest deepagent-plc-nginx:latest mysql:8.0 influxdb:2.7 tdengine/tsdb:latest
```

> 简化做法：**只用一次 `docker save` 导出全部 5 个镜像**，不做合并（上面第 3 条）。
> 前提是 `mysql:8.0` / `influxdb:2.7` / `tdengine/tsdb:latest` 已经在本机 `docker images` 中
> ——若按 §5.3 只落了 tar 没 load，先 `docker load -i images/mysql-8.0.tar` 等 3 条再 save。
> **不要**用 `tar cf a.tar b.tar c.tar` 这种嵌套方式，否则目标机 `docker load` 会失败。

### 6.3 归档完整性校验

```bash
cd /root/deepagent-arm64-build/bundle

# 1) tar 结构完整（能列出内容即未截断）
tar -tf deepagent-plc-arm64-all-images.tar > /dev/null && echo "tar ok"

# 2) 包内镜像 tag 列表
tar -xOf deepagent-plc-arm64-all-images.tar manifest.json \
  | python3 -c "import json,sys; [print(t) for m in json.load(sys.stdin) for t in m.get('RepoTags') or []]"
```

期望恰好列出 5 个 `repo:tag`，与 compose 完全一致：

```
deepagent-plc:latest
deepagent-plc-nginx:latest
mysql:8.0
influxdb:2.7
tdengine/tsdb:latest
```

### 6.4 压缩与分片

```bash
cd /root/deepagent-arm64-build/bundle

# -1 压缩级别：比 -9 快 3~5 倍，体积仅大 3~5%，适合大镜像
gzip -1 -c deepagent-plc-arm64-all-images.tar > deepagent-plc-arm64-all-images.tar.gz

# 190MB 分片（U 盘/内网传输友好；数字后缀 .aa .ab ...）
mkdir -p parts
split -d -b 190M -a 2 deepagent-plc-arm64-all-images.tar.gz parts/deepagent-plc-arm64-all-images.tar.gz.

# 分片数量与总体积
ls -lh parts/ | tail -n +2 | wc -l
du -sh parts/
```

**体积预估**：5 个镜像未压缩合计约 4.5–5.5 GB，gzip 后约 **1.8–2.2 GB**，分片约 **10–12 个**。

### 6.5 生成清单与校验和

```bash
cd /root/deepagent-arm64-build/bundle

cat > MANIFEST.txt <<EOF
DeepAgent PLC — 麒麟 V10 / ARM64 离线交付包
=========================================
打包日期        : $(date '+%Y-%m-%d %H:%M:%S')
源码版本(commit): ${BASE_COMMIT:-unknown}
目标架构        : linux/arm64
分片大小        : 190 MB
分片数量        : $(ls parts/ | wc -l)
解压后 tar 大小 : $(du -h deepagent-plc-arm64-all-images.tar | cut -f1)

包含镜像:
$(for i in deepagent-plc:latest deepagent-plc-nginx:latest mysql:8.0 influxdb:2.7 tdengine/tsdb:latest; do
    printf '  - %-30s %s\n' "$i" "$(docker inspect --format '{{.Architecture}}' "$i")"
  done)

目标机加载步骤:
  cat parts/deepagent-plc-arm64-all-images.tar.gz.* > /tmp/all.tar.gz
  gzip -dc /tmp/all.tar.gz | docker load
  docker images | grep -E 'deepagent|mysql|influxdb|tdengine'
EOF

sha256sum parts/* MANIFEST.txt > SHA256SUMS
cat MANIFEST.txt
```

### 6.6 附带文件

把以下文件一起拷进 `bundle/`：

| 文件 | 说明 |
|---|---|
| `docker-compose.yml` | 项目根目录原文件（不改端口，仅由 `.env` 覆盖） |
| `.env.example.kylin` | 麒麟专用模板，见 §9.2 |
| `deploy.sh` / `preflight.sh` / `verify.sh` | 目标机脚本（另附） |
| `sql/*.sql` | 旧库中「仓库无 DDL」的 6 张表结构导出，见 §10.4 |
| `MANIFEST.txt` / `SHA256SUMS` | 本步骤生成 |

**传输**：`bundle/` 整体打包拷贝到目标机（U 盘 / 内网 scp / 堡垒机），建议放在
`/opt/deepagent-plc-bundle`。

---

## 七、阶段 4：目标机（麒麟 V10）预检

> 本章全部在麒麟机上执行。建议把这些检查也做成脚本 `preflight.sh`，一次性输出。

### 7.1 基础环境

```bash
uname -a
uname -m                 # 期望 aarch64
cat /etc/os-release      # 期望 Kylin V10
getconf LONG_BIT         # 期望 64
free -h
df -h /var/lib/docker /opt
```

判定标准：

| 项 | 要求 |
|---|---|
| `uname -m` | `aarch64`（若为 `x86_64` 则拿错机器了） |
| `/var/lib/docker` 可用空间 | ≥ 40 GB（5 个镜像展开约 5.5 GB，另需日志与数据增长空间） |
| 内存 | ≥ 8 GB |
| 内核 | `uname -r` ≥ 4.19 |

### 7.2 Docker 与 compose 可用性

```bash
docker version
docker info | grep -Ei 'Architecture|Cgroup|Storage Driver|Docker Root Dir'
docker compose version
```

**若 `docker compose version` 报 `docker: 'compose' is not a docker command`**（即缺 v2 插件），
两种处理方式：

- **方式 A（推荐，离线）**：把 compose 插件二进制放到 CLI 插件目录。

```bash
# 在构建机（有网）下载 aarch64 版
curl -L -o docker-compose-linux-aarch64 \
  https://github.com/docker/compose/releases/latest/download/docker-compose-linux-aarch64
# 一并拷到目标机，然后：
mkdir -p /usr/libexec/docker/cli-plugins
install -m 0755 docker-compose-linux-aarch64 /usr/libexec/docker/cli-plugins/docker-compose
docker compose version
```

- **方式 B**：使用独立 `docker-compose` v2 二进制，放到 `/usr/local/bin/docker-compose`，
  后续命令把 `docker compose` 换成 `docker-compose`（本手册其余命令需对应替换）。

**同时确认 `docker buildx` 无需可用**——目标机只做 `docker load` + `compose up --no-build`，
不需要 buildx。

### 7.3 端口占用检查

```bash
for p in 3306 8086 6041 6030 6060 8000 8001; do
  printf '%s: ' "$p"
  (ss -ltnp 2>/dev/null | grep -q ":$p " && echo OCCUPIED) || echo free
done
```

被占用时：改 `.env` 里的 `MYSQL_PORT` / `INFLUXDB_PORT` / `TDENGINE_PORT` / `APP_PORT` / `NGINX_PORT`，
或停掉占用进程。

> 注意：`3306` 常被麒麟机自带的 MariaDB/MySQL 服务占用 —— 若镜像内 MySQL 已够用，
> 建议 `systemctl disable --now mysqld` 而不是改端口，避免运维困惑。

### 7.4 防火墙

```bash
firewall-cmd --state
firewall-cmd --permanent --add-port=8001/tcp     # 前端入口（必须）
firewall-cmd --permanent --add-port=8000/tcp     # 后端直连（D1 选 A 时需要）
firewall-cmd --reload
firewall-cmd --list-ports
```

若 `firewalld` 未启用，改用 `iptables`/`nftables` 或确认网络策略已放通。

### 7.5 SELinux

```bash
getenforce
```

- `Disabled` / `Permissive` → 无需处理。
- `Enforcing` → bind mount 会被拒绝。两种处理：
  - 临时：`setenforce 0`（重启失效）；
  - 持久：`/etc/selinux/config` 设 `SELINUX=permissive`；
  - 或保留 `Enforcing`，在 `docker-compose.yml` 的 volume 挂载行上加 `:Z` 后缀
    （如 `/data/deepagent/data:/app/data:Z`）。**推荐直接改 permissive**，避免每次排查挂载权限。

### 7.6 时区与时间同步

```bash
timedatectl
timedatectl set-timezone Asia/Shanghai
```

容器内已设 `TZ=Asia/Shanghai`（Dockerfile 与 TDengine 服务均设置），宿主机时区正确才能保证
`reports/` 目录文件名与日志时间一致。

### 7.7 Docker 数据目录（可选）

如果 `/var/lib/docker` 空间不足，可迁移到 `/data/docker`：

```bash
systemctl stop docker
mkdir -p /data/docker
# 把原目录内容搬过去（或确认无重要镜像后直接新建）
rsync -aHAX /var/lib/docker/ /data/docker/
cat > /etc/docker/daemon.json <<'EOF'
{
  "data-root": "/data/docker",
  "log-driver": "json-file",
  "log-opts": { "max-size": "50m", "max-file": "3" }
}
EOF
systemctl start docker
docker info | grep 'Docker Root Dir'
```

> `daemon.json` 若已存在，**合并**而非覆盖。

### 7.8 交付包完整性校验

```bash
cd /opt/deepagent-plc-bundle
sha256sum -c SHA256SUMS
```

必须**全部 OK**。任一 `FAILED` 说明传输损坏，重新拷贝对应分片（`rsync -c` 或分片单独重传）。

---

## 八、阶段 5：导入镜像

### 8.1 合并分片并校验

```bash
cd /opt/deepagent-plc-bundle

cat parts/deepagent-plc-arm64-all-images.tar.gz.* > /tmp/dplc-arm64.tar.gz

# 与源机 tar.gz 的 sha256 对比（源机 MANIFEST 中如已记录则直接比对）
sha256sum /tmp/dplc-arm64.tar.gz
gzip -t /tmp/dplc-arm64.tar.gz && echo "gzip ok"
```

`gzip -t` 未通过 → 分片缺失或顺序错误（`cat` 的通配符需按 `.aa .ab .ac` 字典序，
用 `-a 2` 生成的两字符后缀天然有序；若分片超过 26 个（`.az` 之后），`split -a 2` 会回绕，
本场景不会发生，但重新生成时建议用 `-a 3`）。

### 8.2 加载镜像

```bash
gzip -dc /tmp/dplc-arm64.tar.gz | docker load
```

预期逐层输出 `Loaded image: xxx`，共 5 条。

**常见报错与处置**：

| 报错 | 原因 | 处置 |
|---|---|---|
| `unexpected EOF` / `short read` | 分片不全 / 磁盘满 | 校验 `gzip -t`；`df -h`；重传 |
| `invalid tar header` | 用了 `tar cf` 嵌套打包而非 `docker save` | 回构建机重新 `docker save` |
| 无报错但 `docker images` 里没有 | `docker load` 被管道切断（如接了 `head`） | 不要管道给 `head`/`tail`，重跑 |

### 8.3 架构与 tag 双重校验（**必做，防止误装 amd64**）

```bash
for img in deepagent-plc:latest deepagent-plc-nginx:latest mysql:8.0 influxdb:2.7 tdengine/tsdb:latest; do
  printf '%-38s arch=%-8s id=%s\n' \
    "$img" \
    "$(docker inspect --format '{{.Architecture}}' "$img" 2>/dev/null || echo MISSING)" \
    "$(docker inspect --format '{{.Id}}' "$img" 2>/dev/null | cut -c1-19)"
done
```

**5 行全部必须是 `arch=arm64`**。若出现 `arch=amd64`，说明拿到的是旧包，立即停止，
不要继续部署（否则启动时会报 `exec format error`，且日志现象具有迷惑性）。

### 8.4 清理临时文件

```bash
rm -f /tmp/dplc-arm64.tar.gz
df -h /var/lib/docker
```

---

## 九、阶段 6：部署目录与 `.env`

### 9.1 目录规划

```bash
mkdir -p /opt/deepagent-plc
cd /opt/deepagent-plc
cp /opt/deepagent-plc-bundle/docker-compose.yml .
cp /opt/deepagent-plc-bundle/.env.example.kylin .env
chmod 600 .env

# 数据与日志目录（D2 选 B 时）
mkdir -p /data/deepagent/{data,log,mysql,influxdb/data,influxdb/config,tdengine/data,tdengine/log}
```

> **部署目录名很重要**：compose 的默认 project name 取自目录名。目录名含大写字母或特殊字符时
> 会导致卷名前缀异常，甚至报 `project name must not be empty`。建议固定为 `deepagent-plc`，
> 并在 `.env` 里显式写 `COMPOSE_PROJECT_NAME=deepagent-plc`。

### 9.2 麒麟版 `.env` 模板（`.env.example.kylin`）

相对现网 `.env` 的**改动点已在注释中标出**，其余键值与原 `.env.example` 一致。

```bash
# =============================================================================
# DeepAgent PLC — 麒麟 V10 / ARM64 部署环境变量
# 生成后请 chmod 600，且不要提交到 git
# =============================================================================

# ── compose 项目名（决定卷名前缀，显式固定）──
COMPOSE_PROJECT_NAME=deepagent-plc

# ── 对外访问基础 URL ★必须改★ ──
# 说明：该值用于拼接「产物下载 / 上传预览」链接，这些链接由后端路由提供，
#       因此必须指向【后端 8000】而不是 nginx 8001（8001 需要 /dev/ 前缀）。
#       依赖 D1 选择 A：APP_BIND_HOST=0.0.0.0
PUBLIC_BASE_URL=http://<麒麟机内网IP>:8000

# 后端监听地址 ★D1 必改★
APP_BIND_HOST=0.0.0.0
APP_PORT=8000
NGINX_PORT=8001

# ── 安全密钥 ★必须全部重新生成★ ──
# 生成：python3 -c "import secrets; print(secrets.token_urlsafe(48))"
# 空库重建场景下 PASSWORD_SALT 可放心更换（不会导致任何已有密码失效）
JWT_SECRET=REPLACE_ME_JWT
JWT_EXPIRE_HOURS=24
PASSWORD_SALT=REPLACE_ME_SALT

# ── MySQL ★密码必须改★ ──
PLC_DB_HOST=mysql
PLC_DB_PORT=3306
PLC_DB_USER=root
PLC_DB_PASSWORD=REPLACE_ME_DB_PASSWORD
PLC_DB_NAME=testdb
MYSQL_ROOT_PASSWORD=REPLACE_ME_DB_PASSWORD    # 必须与 PLC_DB_PASSWORD 一致
MYSQL_PORT=3306

# ── InfluxDB ★密码/token 必须改★ ──
INFLUXDB_URL=http://influxdb:8086
INFLUXDB_TOKEN=REPLACE_ME_INFLUX_TOKEN        # 生成：openssl rand -hex 32 → 需 base64 形式则见 §9.4
INFLUXDB_ORG=shiyu
INFLUXDB_BUCKET=shiyu
INFLUXDB_TIMEOUT=20000
INFLUXDB_PORT=8086
INFLUXDB_ADMIN_USER=admin
INFLUXDB_ADMIN_PASSWORD=REPLACE_ME_INFLUX_PASSWORD

# ── TDengine ★密码必须改★ ──
TD_HOST=tdengine
TD_PORT=6041
TD_USER=root
TD_PASSWORD=REPLACE_ME_TD_PASSWORD
TD_TIMEZONE=Asia/Shanghai
TDENGINE_PORT=6041
TDENGINE_NATIVE_PORT=6030
TDENGINE_EXPLORER_PORT=6060

# ── 数据持久化路径（Linux 宿主目录，D2 选 B）──
APP_DATA_PATH=/data/deepagent/data
APP_LOG_PATH=/data/deepagent/log
# MySQL 用命名卷（改宿主目录需额外处理目录属主，不推荐）
INFLUXDB_DATA_PATH=/data/deepagent/influxdb/data
INFLUXDB_CONFIG_PATH=/data/deepagent/influxdb/config
TDENGINE_DATA_PATH=/data/deepagent/tdengine/data
TDENGINE_LOG_PATH=/data/deepagent/tdengine/log

# ── LLM ★保持可用★ ──
# 专线已放行 api.deepseek.com，此处沿用现网 key（或换成公司正式 key）
LLM_MODEL=deepseek-v4-flash
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=<保持现网 key>
LLM_TEMPERATURE=0.1
LLM_MAX_TOKENS=4096

# ── SMTP（离线环境外发不可达，可留空；留空不影响站内功能）──
SMTP_HOST=
SMTP_PORT=465
SMTP_USE_SSL=true
SMTP_SENDER=
SMTP_SENDER_NAME=产线停线风险监控
SMTP_USERNAME=
SMTP_PASSWORD=

# ── Redis（容器内置，保持默认）──
REDIS_HOST=127.0.0.1
REDIS_PORT=6379
REDIS_DB=0
REDIS_PASSWORD=
SMS_CODE_TTL=300

# ── 阿里云短信 ★离线环境一律置空（D3 选 A）★ ──
# 置空后短信登录接口会返回失败，登录改用 /auth/login/password
ALIBABA_ACCESS_KEY_ID=
ALIBABA_ACCESS_KEY_SECRET=
ALIBABA_SIGN_NAME=
ALIBABA_TEMPLATE_CODE=
ALIBABA_TEMPLATE_PARAM_KEY=code
ALIBABA_USE_CREDENTIAL_CLIENT=false
```

### 9.3 卷挂载与权限注意事项

- MySQL 用**命名卷** `deepagent-plc_mysql_data`（不要改宿主目录，否则需手工 `chown 999:999`）。
- InfluxDB / TDengine / 应用的宿主目录需可写：
  - InfluxDB 容器内以 `influxdb`(uid 1500) 运行 → `chown -R 1500:1500 /data/deepagent/influxdb`
  - TDengine 容器内以 `root` 运行 → 无需改
  - 应用容器内以 `root` 运行 → 无需改
- 若 SELinux 为 `Enforcing`，见 §7.5。

### 9.4 生成密钥的推荐命令

```bash
python3 - <<'PY'
import secrets, base64, os
print("JWT_SECRET=" + secrets.token_urlsafe(48))
print("PASSWORD_SALT=" + secrets.token_urlsafe(36))
print("PLC_DB_PASSWORD=" + secrets.token_urlsafe(18))
print("INFLUXDB_ADMIN_PASSWORD=" + secrets.token_urlsafe(18))
# InfluxDB token 需为 base64 形式
print("INFLUXDB_TOKEN=" + base64.b64encode(os.urandom(64)).decode())
print("TD_PASSWORD=" + secrets.token_urlsafe(18))
PY
```

把输出逐行写入 `.env`（或用 `sed -i` 替换 `REPLACE_ME_*` 占位符）。

> **InfluxDB token 一致性**：`INFLUXDB_TOKEN` 同时被 compose 的 `DOCKER_INFLUXDB_INIT_ADMIN_TOKEN`
> 与应用连接使用，两处必须是同一个值（compose 已自动复用同一变量，无需额外处理）。

### 9.5 校验 compose 变量展开

```bash
cd /opt/deepagent-plc
docker compose config >/tmp/expanded.yml && echo "config ok"

grep -E 'PUBLIC_BASE_URL|published|source:|APP_BIND_HOST' /tmp/expanded.yml | head -40
```

重点核对：

| 检查点 | 期望 |
|---|---|
| `PUBLIC_BASE_URL` | `http://<内网IP>:8000`（**不是** localhost、不是旧公网 IP） |
| `deepagent-plc` 的 `published` | `8000`，且 `host_ip` 为 `0.0.0.0`（D1 选 A） |
| volume `source` | 指向 `/data/deepagent/...`（D2 选 B）或卷名 |
| 无 `env_file not found` / 变量为空告警 | — |

---

## 十、阶段 7：启动与数据库初始化

### 10.1 启动

```bash
cd /opt/deepagent-plc
docker compose up -d --no-build
```

**注意两个参数**：

- `--no-build`：**必须带**。compose 文件里有 `build:` 段，不带该参数会在目标机上尝试构建镜像
  （离线环境必然失败，且 arm64 宿主本地构建出来的镜像也不会与源机一致）。
- 所有服务都有 `pull_policy: never`：镜像不存在时不会去网络拉取，而是直接报错
  （`pull access denied` / `manifest unknown`），此时应回顾 §8.3 的架构与 tag 校验。

启动顺序由 `depends_on` + healthcheck 保证：mysql / influxdb / tdengine 全部 healthy 后
才拉起 `deepagent-plc`，最后 `nginx`。

观察启动过程：

```bash
docker compose ps
watch -n 3 docker compose ps
```

### 10.2 期望状态与等待时间

| 服务 | 期望状态 | 首次启动耗时 |
|---|---|---|
| mysql | `Up (healthy)` | 30–90 s（初始化数据目录） |
| influxdb | `Up (healthy)` | 20–40 s |
| tdengine | `Up (healthy)` | 20–40 s |
| deepagent-plc | `Up (healthy)` | 90–180 s（`start_period: 90s`，内含加载 skills/模型） |
| nginx | `Up` | 立即 |

若 `deepagent-plc` 一直 `starting` 或 `unhealthy`：

```bash
docker logs --tail 200 deepagent-plc
docker logs --tail 200 deepagent-plc | grep -Ei 'error|traceback|exception' | tail -40
```

### 10.3 数据库初始化顺序

**空库重建必须按以下顺序**，否则应用启动时连库失败（`Unknown database 'testdb'`）：

**Step 1 — 确认 MySQL 已建库**：compose 的 `MYSQL_DATABASE=${PLC_DB_NAME:-testdb}` 会自动
创建 `testdb`，因此这一步通常已满足。校验：

```bash
docker exec deepagent-plc-mysql \
  mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "SHOW DATABASES LIKE 'testdb';"
```

（密码从 `.env` 读取；在 compose 目录下可先 `set -a; . ./.env; set +a`）

**Step 2 — 创建「只有脚本才会建」的库与表**：

```bash
cd /opt/deepagent-plc

# LLM 用量库（建库 + 用量表）
docker exec -it deepagent-plc python init_usage_database.py

# AI 效能库（建库 + 效能表）
docker exec -it deepagent-plc python init_ai_efficiency_database.py
```

> 这两个脚本**负责 `CREATE DATABASE`**；`server.py` 启动时只 `CREATE TABLE`（`init_usage_tables()`），
> 所以在全新的 MySQL 实例上，**必须先跑这两个脚本**，否则对应的统计页面会报连接失败。
> 两个脚本都是幂等的，可重复执行。

**Step 3 — 其余业务表由应用启动自动创建**：`core/app_lifecycle.py::init_databases()` 会依次调用
`init_threshold_tables()`（设备报警阈值）、`init_quality_tables()`（质量）、`init_ontology_tables()`（本体）、
`init_production_scm_tables()`（生产/供应链）、`init_usage_tables()`、`init_ai_efficiency_tables()`；
`auth/models.py` 与 `auth/permission_models.py`、`auth/menu_models.py` 在**模块导入时自动建表并灌种子数据**
（角色 `admin`/`operator`/`viewer`、全部资产与权限、菜单与语言词条）。因此只需确认应用 healthy，
这些表就已就绪。

校验表数量与关键表：

```bash
docker exec deepagent-plc-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb -e "
SELECT COUNT(*) AS total_tables FROM information_schema.tables WHERE table_schema='testdb';
SELECT COUNT(*) AS roles FROM roles;      -- 期望 >= 3（admin/operator/viewer）
SELECT COUNT(*) AS menus FROM menus;      -- 期望 > 0
"
```

**Step 4 — 座椅产线主数据（可选，但生产环境通常需要）**：

```bash
docker exec -it deepagent-plc python skills/_shared/import_seat_devices.py
# 先预览：加 --dry-run
```

> 该脚本读取 `skills/_shared/seat_line_topology.json`，创建 `seat_device_master` 表并灌入
> 工位/设备/辅助区/产品/物料/异常类型节点。**不含**产线资源与 Excel 业务数据。

### 10.4 补齐「仓库无 DDL」的 6 张表（**必做，否则部分页面 500**）

以下表只存在于现网旧库，仓库中没有 DDL，应用启动也不创建：

| 表 | 影响功能 |
|---|---|
| `oee_daily_summary` | OEE 日报 |
| `oee_quality_inspections` | OEE 质量检验 |
| `oee_downtime_events` | OEE 停机事件 |
| `oee_machine_config` | OEE 设备配置 |
| `production_cycles` | 生产节拍分析 |
| `system_events` | 系统事件列表 |

**做法（只导结构，不导数据）**，在**旧阿里云机器**上执行：

```bash
for t in oee_daily_summary oee_quality_inspections oee_downtime_events \
         oee_machine_config production_cycles system_events ; do
  docker exec deepagent-plc-mysql \
    mysqldump -uroot -p"$OLD_MYSQL_ROOT_PASSWORD" --no-data --skip-add-drop-table \
    --skip-comments testdb "$t" > "/tmp/ddl_${t}.sql"
done

tar czf /tmp/ddl_missing_tables.tar.gz /tmp/ddl_*.sql
```

把 `ddl_missing_tables.tar.gz` 拷到麒麟机后导入：

```bash
cd /tmp && tar xzf ddl_missing_tables.tar.gz
for f in /tmp/ddl_*.sql ; do
  echo "== $f"
  docker exec -i deepagent-plc-mysql \
    mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb < "$f"
done
```

校验 6 张表均已存在：

```bash
docker exec deepagent-plc-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb -e "
SELECT table_name FROM information_schema.tables
WHERE table_schema='testdb'
  AND table_name IN ('oee_daily_summary','oee_quality_inspections','oee_downtime_events',
                     'oee_machine_config','production_cycles','system_events');
"
```

> 若旧库本身不存在某张表（历史功能未启用），跳过该表即可，但要在验收记录里注明。

### 10.5 创建首个管理员账号

项目**没有** `admin_grant` 之类的引导工具，角色种子数据由应用启动时灌入，因此使用
`auth/models.py` 的 `create_user()`（它会同时写 `users` 与 `user_roles` 两处）：

```bash
# 在容器内执行（容器已注入 PLC_DB_* 环境变量）
docker exec -it deepagent-plc python -c "
from auth.models import create_user
import json
print(json.dumps(create_user('admin', '<请替换为强口令>', role='admin'), ensure_ascii=False, indent=2))
"
```

期望输出含 `"success": true`（或返回用户 dict），且：

```bash
docker exec deepagent-plc-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb -e "
SELECT u.id, u.username, u.role, r.name AS rbac_role
FROM users u LEFT JOIN user_roles ur ON ur.user_id=u.id
LEFT JOIN roles r ON r.id=ur.role_id
WHERE u.username='admin';
"
```

**必须看到 `role=admin` 且 `rbac_role=admin` 两处都有值**，否则登录后管理菜单不显示
（`_require_admin` 会同时校验 `users.role` 与 `user_roles`）。

**口令要求**：≥ 12 位，含大小写字母 + 数字 + 符号；创建后**立即登录改一次密码**
（`PUT /auth/users/{id}/password`）。

**旧库有用户时不要沿用旧 `PASSWORD_SALT`**：本方案换了 `PASSWORD_SALT`，旧密码哈希全部失效，
即便导入了 users 表也无法登录 —— 这正是「空库重建 + 只建管理员」的选择依据。

### 10.6 重启一次让全部初始化生效（建议）

```bash
docker compose restart deepagent-plc
sleep 30
curl -s http://127.0.0.1:8000/health
```

### 10.7 多源数据源 / 解析技能类状态的处置（**重要，易被忽略**）

本项目有一套「动态注册数据源 + LLM 自动生成日志解析器」能力（详见
`docs/multi_source_datasource_registration.md`）。它与本次迁移有两处直接交集：

**1）运行期产物不在持久卷里 —— 容器重建即丢**

| 内容 | 实际路径 | 是否持久化 | 影响 |
|---|---|---|---|
| 解析技能双索引 | `/app/config/parser_skill_index.json` | ❌ 容器内，**非卷** | 重建后索引清空，同一目录会被判定为「未命中」而重新调 LLM 生成 |
| 自动生成的解析技能 | `/app/skills/log-parser-<租户>-<域>/` | ❌ 容器内，**非卷** | 重建后技能丢失，需重新生成（**会消耗 LLM 额度**） |
| 数据源注册表 | 进程内存（`ConnectorRegistry._source_configs`） | ❌ **纯内存** | 重启即全部丢失，需按原 `POST /admin/datasources` 重新注册 |
| 会话上传文件 | `/app/data/uploads/` | ✅ `app_data` 卷 | 重建不丢 |

处置建议（三选一，**推荐 A**）：

- **A. 迁移后立即把这两个路径挂成卷**：在 `docker-compose.yml` 的 `deepagent-plc.volumes`
  里追加两条 bind mount（需同步建宿主目录）：

  ```yaml
  - ${PARSER_INDEX_PATH:-app_data}/config/parser_skill_index.json:/app/config/parser_skill_index.json
  - ${GENERATED_SKILLS_PATH:-app_data}/generated_skills:/app/skills
  ```

  ⚠️ **注意**：把整个 `skills/` 挂成宿主目录会**遮蔽镜像内置技能**（镜像里的
  `skills/capacity-analysis` 等全部不可见），因此不能整目录挂。可行做法是把生成型技能改写到
  `/app/data/generated_skills` 再让 `_SKILLS_ROOT` 指向它 —— **这属于代码改动**，不在本方案默认范围。
  若不想改代码，退而求其次：只把**索引文件**单独挂成卷（单文件 mount 对目录结构无影响）。
- **B. 接受丢失**：迁移后由运维按 §11 验收流程重新注册数据源、重新生成解析技能，并在运维手册中写明
  「重建容器后需重新注册数据源」。**这是当前系统的既有行为，不是迁移引入的问题。**
- **C. 迁移前导出、迁移后回灌**：从旧机容器里 `docker cp` 出 `parser_skill_index.json` 与
  `skills/log-parser-*` 目录，拷进新容器同名路径。**但注意**：这些是「本地产物」，与架构无关
  （纯 Python + JSON），可以跨架构搬运；若用户选择了「空库重建、不迁数据」，则本项跳过。

**2）数据源注册里的宿主路径必须重写**

`POST /admin/datasources` 的 `file` 类型参数（`file_path` / `dir_path`）指向的是**容器内可见路径**。
旧环境里如果是 `/mnt/cloud/...` 这类宿主挂载目录，新环境必须：

1. 宿主目录存在且已挂进容器（本例只有 `/app/data`、`/app/log` 两个卷，
   **业务日志目录需要额外加 volume**，例如 `- /data/logs:/app/data/logs:ro`）；
2. 注册时把 `dir_path` 改成**容器内路径**（`/app/data/logs/...`），而不是宿主路径。

**3）LLM 依赖**：raw 资产注册会调用 DeepSeek 生成解析代码，属于第 3 个必须放行的外呼点
（除对话之外）。若专线只放通了对话场景但限流很严，首次注册可能因超时失败 ——
失败后 `ParserSkillRegistry` 不会留下半成品索引，可重试。

### 10.8 单镜像快速启动与接口冒烟（`deepagent-plc-arm64.tar`）

正式上线走 §10.1 的 `docker compose up -d --no-build`。但在**导入镜像之后、配好 `.env` 之前**，
通常需要先回答一个问题：**这个 arm64 包到底能不能跑起来、接口是否正常**。
为此提供两个脚本（不依赖 compose，只读测试，可反复执行）：

| 脚本 | 作用 | 是否改动环境 |
|---|---|---|
| `scripts/kylin_arm64/start_app_image.sh` | 加载 tar → 断言架构 → 启容器 → 等 `/health` → 调冒烟测试 | 会创建/重建一个容器 |
| `scripts/kylin_arm64/smoke_test_api.sh` | 纯 HTTP + 容器巡检，输出 PASS/FAIL/WARN/SKIP 与结论 | **只读** |

#### 10.8.1 第三步走通（最常用）

```bash
cd /opt/deepagent-plc
cp scripts/kylin_arm64/*.sh /opt/deepagent-plc/ 2>/dev/null || true   # 若脚本随包交付
chmod +x start_app_image.sh smoke_test_api.sh

# 加载并启动（tar 默认在 ./deepagent-plc-arm64.tar，可用 --tar 指定）
./start_app_image.sh --tar ./deepagent-plc-arm64.tar

# 只看状态 / 跟日志 / 停掉
./start_app_image.sh status
./start_app_image.sh logs
./start_app_image.sh down
```

脚本执行的检查顺序：

| 步骤 | 动作 | 失败时 |
|---|---|---|
| 1 | `uname -m` = aarch64、docker 可用 | 直接退出（`--force-arch` 可跳过，仅调试） |
| 2 | tar 存在 → 本地无该镜像则 `docker load` | 提示分片包需先合并 + `gzip -t` |
| 3 | `docker inspect --format '{{.Architecture}}/{{.Os}}'` 必须 `arm64/linux` | **中止**，防止误装 x86 包（对应 §8.3） |
| 4 | 端口未被占用、建 `./runtime/{data,log}` 目录 | 换 `--port` |
| 5 | `docker run -d`（`--env-file ./.env`，显式 `-e` 覆盖） | 打印日志尾部 |
| 6 | 轮询 `/health`（默认 240 s），容器提前退出即打印日志 | 继续跑冒烟测试定位 |
| 7 | 调用 `smoke_test_api.sh` | 退出码透传 |

> **单镜像试跑的边界**：只起 `deepagent-plc` 一个容器时，MySQL / InfluxDB / TDengine 都不在，
> 因此「登录、对话、报表」这类依赖库的接口必然失败 —— 这**不代表镜像有问题**。
> 此时只有 `/health`、`/docs`、`/openapi.json`、鉴权 401 这几项是硬指标。

#### 10.8.2 冒烟测试单独使用（可打任意地址）

```bash
# 只看基础存活（单镜像试跑）
./smoke_test_api.sh --base-url http://127.0.0.1:8000 --container deepagent-plc

# 全栈环境：要求数据库类检查必须通过
./smoke_test_api.sh --base-url http://127.0.0.1:8000 \
  --container deepagent-plc --stack --expect-db \
  --user admin --password '<口令>'

# 也可直接指向 nginx 入口（验证反代链路）
./smoke_test_api.sh --base-url http://<内网IP>:8001/dev
```

检查项一览：

| 编号 | 检查项 | 判定标准 | 依赖 |
|---|---|---|---|
| 0.1 | 服务可达性 | `/health` 有响应 | — |
| 1.1 | `/health` | 200 且 `status=ok` | — |
| 1.2 | 服务标识 | 返回 `service=DeepAgent PLC`（含 model） | — |
| 1.3 | `/docs` | 200 | — |
| 1.4 | `/openapi.json` | 200 且 `paths ≥ 80`（实测当前为 190，用于发现路由注册不完整） | — |
| 1.5 | 路由兜底 | 未知路径 404 | — |
| 2.1 | 鉴权生效 | `/api/portal/status` 无 token → 401 | — |
| 3.1 | 数据库可用 | 真实登录 200+`access_token`；探测登录应为 401（500 即库不通） | MySQL |
| 3.2 | 带 token 会话状态 | 200 且 `status=ok` | MySQL |
| 4.1–4.4 | 容器状态 / 镜像架构 / 重启次数 / 日志堆栈 | `running`、`arm64/linux`、`RestartCount≤2`、`Traceback=0` | Docker |
| 5.1–5.5 | MySQL / InfluxDB / TDengine / 前端 8001 / nginx 反代 | 各为 healthy / 200 | 全栈 |

退出码：`0` = 无 FAIL（允许 WARN/SKIP），`1` = 存在 FAIL，`2` = 用法或环境错误。
可直接用于自动化：

```bash
./start_app_image.sh --no-verify >/dev/null 2>&1 && ./smoke_test_api.sh --expect-db --stack || {
    echo "迁移验证失败" | mail -s "麒麟部署告警" ops@example.com; }
```

#### 10.8.3 试跑完成后切回正式部署

单镜像试跑创建的容器会占用 8000 端口和容器名 `deepagent-plc`，**必须先清理**再走 §10.1：

```bash
./start_app_image.sh down          # 删掉试跑容器
# 若试跑时用的是 compose 同名卷，可保留；试跑产生的 ./runtime/data 可直接删
docker compose up -d --no-build
```

> 试跑容器用的是**命名独立的数据目录**（`./runtime/data`），不会污染 compose 的 `app_data` 卷。

---

## 十一、阶段 8：验收

### 11.1 自动化巡检项

逐条执行，全部通过才算验收完成：

| # | 检查项 | 命令 | 期望 |
|---|---|---|---|
| 1 | 容器状态 | `docker compose ps` | 5 个服务 Up，4 个 healthy |
| 2 | 后端健康 | `curl -s http://127.0.0.1:8000/health` | `{"status":"ok"...}` 或 200 |
| 3 | API 文档 | `curl -s -o /dev/null -w '%{http_code}' http://<内网IP>:8000/docs` | `200` |
| 4 | 前端入口 | `curl -s -o /dev/null -w '%{http_code}' http://<内网IP>:8001/` | `200` |
| 5 | nginx 反代后端 | `curl -s -o /dev/null -w '%{http_code}' http://<内网IP>:8001/dev/health` | `200` |
| 6 | MySQL 表数 | 见 §10.3 的 `information_schema` 查询 | ≥ 60 |
| 7 | MySQL 6 张补建表 | 见 §10.4 校验语句 | 全部存在 |
| 8 | InfluxDB | `docker exec deepagent-plc-influxdb influx ping` | `OK` |
| 9 | TDengine | `curl -s http://127.0.0.1:6041/-/ping` | 返回 204 或 OK |
| 10 | 登录 | `POST /auth/login/password`（见 §11.2） | 返回 access_token |
| 11 | 对话 + LLM 专线 | 见 §11.3 | 有模型回复 |
| 12 | 上传与下载链接 | 见 §11.4 | 链接 Host 为 `PUBLIC_BASE_URL` |
| 13 | PDF 报告 | 见 §11.5 | 生成成功（图表可能缺失，见 D4） |
| 14 | 日志无异常 | `docker logs --since 10m deepagent-plc 2>&1 \| grep -Ei 'error\|traceback'` | 无非预期堆栈 |
| 15 | 重启自愈 | `docker compose restart` 后 §11.1 第 1/2 项复测 | 仍 healthy |

### 11.2 登录验证

```bash
curl -s -X POST http://<内网IP>:8001/dev/auth/login/password \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<口令>"}' | head -c 400
```

期望返回含 `access_token`。同时确认 `/auth/login/sms/send` 返回业务错误（离线预期，不算故障）。

### 11.3 对话与 LLM 专线验证

在浏览器 `http://<内网IP>:8001/` 登录后发起一次普通对话，例如：

> 「用一句话说明什么是 OEE」

判定：30 秒内有模型回复，且：

```bash
docker logs --tail 100 deepagent-plc | grep -Ei 'deepseek|llm|api.deepseek'
```

- 有正常请求日志 → 专线通。
- 出现 `ConnectionError` / `Timeout` / `getaddrinfo failed` → 专线未放行或 DNS 不可解析；
  在麒麟机上验证出口：

```bash
curl -s -o /dev/null -w '%{http_code}\n' --max-time 15 \
  -X POST https://api.deepseek.com/v1/chat/completions \
  -H "Authorization: Bearer $LLM_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"deepseek-v4-flash","messages":[{"role":"user","content":"ping"}],"max_tokens":5}'
```

期望 `200`（401 表示 key 有误，403/超时表示出口未放通）。

### 11.4 上传与产物下载链接验证

1. 在对话框中上传一个小文件（如 `test.md`）。
2. 待助手生成产物后，点击「下载」链接，观察链接形如：

```
http://<内网IP>:8000/chat/.../download?...   ← 期望
http://127.0.0.1:8000/...                    ← 说明 PUBLIC_BASE_URL 未生效
http://<旧公网IP>:8000/...                   ← 说明 .env 未覆盖 start_monitor.sh 的默认值
```

判定依据：`routes/chat_portal_routes.py:57-70`，`get_public_base_url()` 优先取环境变量
`PUBLIC_BASE_URL`；`start_monitor.sh:29` 的默认值是**旧公网 IP** `http://121.196.159.135:8000`，
因此 `.env` 里必须显式设置，否则会回落到旧地址。

### 11.5 PDF 报告验证（同时验证 arm64 Chromium）

在具备报告下载功能的能力分析/效能模块中生成一份 PDF，或直接调用对应技能脚本。

判定：

| 现象 | 结论 |
|---|---|
| PDF 生成成功、表格与文字正常、Mermaid 图缺失 | **预期行为**（CDN 不可达，见 §1.2 与 D4）。若不可接受，执行 §14.3。 |
| PDF 生成失败、日志含 `Executable doesn't exist` / `BrowserType.launch` | Chromium 未装好 → 回 §5.4 第 3 项定位 |
| 日志含 `net::ERR_NAME_NOT_RESOLVED jsdelivr` | 同上，属 CDN 预期，不影响 PDF 主体 |

### 11.6 与旧环境的功能对比抽查

建议按业务方关注点抽查 5 个页面：设备报警阈值、质量 SPC、生产/供应链、AI 效能、对话历史。
发现某页面 500 时，优先查：

```bash
docker logs --tail 300 deepagent-plc 2>&1 | grep -A20 -Ei 'traceback'
docker exec deepagent-plc-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb \
  -e "SHOW TABLES LIKE '<报错提到的表名>';"
```

大概率原因是 §10.4 的表未补建，或旧库独有列/索引缺失。

---

## 十二、回滚方案

### 12.1 原则

**在麒麟环境验收通过前，阿里云旧环境不得下线、不得改配置。** 客户端切换入口（DNS / 防火墙
端口映射 / 统一网关）应在验收通过后单独进行，且保留随时切回的能力。

### 12.2 麒麟侧回滚（只停新环境）

```bash
cd /opt/deepagent-plc
docker compose down          # 保留卷与数据
# 需要彻底清空：
# docker compose down -v
```

### 12.3 客户端回滚（切回旧环境）

把访问入口指回旧阿里云地址即可，数据无损失（旧库仍在运行，未被修改）。

### 12.4 必须归档的内容

| 内容 | 位置 |
|---|---|
| 麒麟版 `.env`（含新密钥） | `/opt/deepagent-plc/.env`（700/600 权限）+ 离线加密备份 |
| 交付包与 `MANIFEST.txt` / `SHA256SUMS` | `/opt/deepagent-plc-bundle/` |
| 源机 commit 号 | `MANIFEST.txt` |
| 旧库 6 张表的 DDL | `bundle/sql/` |
| 迁移验收记录 | 建议追加到本文档末尾 |

---

## 十三、踩坑清单

### 13.1 本次迁移新增（ARM64 / 离线相关）

| # | 现象 | 根因 | 处置 |
|---|---|---|---|
| A1 | `docker load` 后启动报 `exec format error` | 装的是 amd64 镜像（拿了旧包） | 严格执行 §8.3，5 个镜像 `arch=arm64` |
| A2 | 构建镜像体积异常大（多出 1.9 GB） | `.dockerignore` 未排除 `deepagent-plc-offline/` | 按 §3.3 补丁 |
| A3 | buildx 上传 context 极慢 | 同上 | 同上 |
| A4 | `docker load` 后镜像清单里多出 `<none>:<none>` | buildx 默认生成 provenance attestation | 构建时加 `--provenance=false` |
| A5 | 构建时 `apt-get` / `pip` 卡住或 404 | QEMU 下超时 / 源不可达 | `PIP_TIMEOUT=120` 已内置；先跑 §4.4 的连通性检查 |
| A6 | `playwright install` 报下载 404 | npmmirror 缺该版本 arm64 包 | 换 `PLAYWRIGHT_DOWNLOAD_HOST` 为官方源（需构建机可访问），或降级 `playwright` 版本 |
| A7 | `tdengine/tsdb:latest` 拉下来是 amd64 | 该 tag 未发布 arm64 | §5.3 的 `skopeo inspect` 复核；改用具体版本或移除该服务 |
| A8 | `skopeo` 报 `no such image` | 镜像在 `library/` 命名空间（官方镜像） | 官方镜像需写成 `docker://<mirror>/library/mysql:8.0` |
| A9 | 分片 `cat` 后 `gzip -t` 失败 | 分片缺失/乱序 | 用 `-a 2`（≤676 片安全）；重传后重新 `sha256sum -c` |
| A10 | `docker compose up` 报 `pull access denied` | 镜像 tag 与 compose 不一致，`pull_policy: never` 下直接失败 | 核对 §8.3 的 tag 列表 |
| A11 | `buildx inspect` 的 `Platforms` 里没有 `linux/arm64` | 宿主未注册 binfmt；或 builder 在装 binfmt **之前**创建，平台列表已固化 | §4.2 装 binfmt → §4.3 情形 B 重建 builder |
| A12 | 昨天还能交叉构建，今天报 `exec format error` | 宿主机重启过，`binfmt_misc` 注册（在 `/proc` 下）已失效 | 重跑 `tonistiigi/binfmt --install all`；建议写进开机脚本 |
| A13 | `--platform linux/amd64,linux/arm64 --load` 报 `docker exporter does not currently support exporting manifest lists` | `--load` 只支持单一平台 | 本场景只需 `--platform linux/arm64 --load`（§4.3 末段） |
| A14 | `skopeo copy` 成功但目标机 load 报 `no matching manifest for linux/arm64` | 只写了 `--override-arch` 未写 `--override-os linux`，取到了 `arm64/windows` 条目 | 两个参数一起写（§5.3） |
| A15 | 目标机没有 `docker load` 可用的 tar，只有一个目录 | 用了 `skopeo ... dir:` 目标格式 | 在源机转成 `docker-archive:`；麒麟离线机装不了 skopeo（§5.3 格式对照表） |
| A16 | 按网上示例拉了 `influxdb:2`，但 compose 要 `influxdb:2.7` | `2` 与 `2.7` 是不同 manifest 条目 | 严格按 compose 里的 tag 取镜像 |
| A17 | 重启应用容器后，已注册的数据源全没了、解析技能索引空了 | `ConnectorRegistry` 是纯内存；`config/parser_skill_index.json` 与生成的 `skills/log-parser-*` 在容器内、非卷 | 见 §10.7（当前系统的既有行为） |

### 13.2 沿用上一版手册（跨平台 / compose 相关）

| # | 现象 | 根因 | 处置 |
|---|---|---|---|
| B1 | 前端 502 / 白页，后端正常 | nginx 配置里 `set $backend "deepagent-plc:8000"` 必须放在 `rewrite ... break` **之前** | `frontend/conf.d/web.com.conf` 已按正确顺序写好，改配置时勿调换 |
| B2 | nginx 启动报 `host not found in upstream` | 用 `proxy_pass http://deepagent-plc:8000` 直接写服务名，nginx 启动时解析不到 | 已用 `resolver 127.0.0.11` + `set $backend` 的变量式写法；不要改回直写 |
| B3 | `docker compose up` 报 `project name must not be empty` | 在非 compose 目录执行 / 用 `-f -` 从标准输入读配置 | `cd` 到含 `docker-compose.yml` 的目录；显式 `COMPOSE_PROJECT_NAME` |
| B4 | bind mount 后容器内无权限 | 宿主目录属主不对（InfluxDB 需 uid 1500） | 见 §9.3 |
| B5 | SELinux `Enforcing` 下挂载失败/权限被拒 | SELinux 上下文 | §7.5（`setenforce 0` / permissive / `:Z`） |
| B6 | 非 root 用户跑 docker 报 `permission denied` | 用户不在 docker 组 | `usermod -aG docker <user>` 后**重新登录** |
| B7 | 端口冲突（3306 被系统 MariaDB 占用） | 麒麟自带数据库服务 | `systemctl disable --now mysqld` 或改 `.env` 端口 |
| B8 | InfluxDB 首次启动后 `INFLUXDB_TOKEN` 不生效 | setup 模式只在**首次**初始化时写入 token，卷已存在时不覆盖 | 新环境首次启动即用最终 token；改 token 需清卷重建或走 `influx auth` |
| B9 | 改了 `.env` 但容器内环境变量没变 | `docker compose up -d` 不会重建已有容器 | `docker compose up -d --force-recreate` |
| B10 | 日志把磁盘写满 | 未限制日志大小 | compose 已配 `max-size: 50m, max-file: 3`；宿主 `daemon.json` 也建议同样配置（§7.7） |
| B11 | 时间不对 / 报告文件名日期错 | 宿主时区非 `Asia/Shanghai` | §7.6 |
| B12 | `deepagent-plc` 反复 unhealthy 但服务其实能用 | healthcheck 用 python urllib 探 `/health`，`start_period=90s` 内不算失败 | 90 s 内不判故障；超时后看 `docker logs` |
| B13 | 短信登录一直失败 | 离线环境阿里云短信不可达 | 预期行为；用密码登录，`ALIBABA_*` 置空 |
| B14 | PDF 里 Mermaid 图空白 | 引用 `cdn.jsdelivr.net` 的 `mermaid.min.js` 不可达 | 见 D4 / §14.3 |
| B15 | 产物下载链接指向 `127.0.0.1` 或旧公网 IP | `PUBLIC_BASE_URL` 未设置/未覆盖 | §9.5 校验 `.env`；`start_monitor.sh:29` 的默认值是旧 IP |

---

## 十四、附录

### 14.1 目标机一键脚本说明（`deploy.sh` 的设计）

脚本必须**幂等**，按以下 8 步执行，任一步失败即 `exit 1` 并打印上下文：

| 步骤 | 动作 | 失败提示 |
|---|---|---|
| 1 | 检查 `uname -m` = aarch64、root 权限、磁盘空间 | 打印实测值与要求 |
| 2 | `sha256sum -c SHA256SUMS` 校验分片 | 指出失败的分片名 |
| 3 | 合并分片 + `gzip -t` | 提示重传 |
| 4 | `gzip -dc \| docker load` | 提示 §8.2 表格 |
| 5 | 5 镜像 `docker inspect --format '{{.Architecture}}'` 断言 arm64 | 未过则中止，不继续 |
| 6 | 生成 `.env`（若无）或校验关键项（若已存在） | 列出缺失/占位未替换的键 |
| 7 | `docker compose up -d --no-build` + 等待 healthy（超时 300 s） | 打印 `docker compose ps` 与日志尾部 |
| 8 | 跑 `verify.sh` 的 15 项巡检 | 输出 PASS/FAIL 表 |

`preflight.sh` 是步骤 1 的独立版本（不改任何东西，只报告），建议先单独跑。
`verify.sh` 只读，可反复执行。

**已交付的两个「单镜像快速验证」脚本**（不依赖 compose，见 §10.8）：

| 脚本 | 用法 | 说明 |
|---|---|---|
| `scripts/kylin_arm64/start_app_image.sh` | `up`(默认) / `down` / `status` / `logs` | load tar → 架构断言 → `docker run` → 等 `/health` → 调冒烟测试；幂等，重复执行会重建容器 |
| `scripts/kylin_arm64/smoke_test_api.sh` | `--base-url` `--container` `--stack` `--expect-db` `--user/--password` | 纯只读巡检，输出 PASS/FAIL/WARN/SKIP + 结论，退出码 0/1/2 |

```bash
./start_app_image.sh --tar ./deepagent-plc-arm64.tar          # 一键起 + 测
./start_app_image.sh down                                       # 试跑完清理
./smoke_test_api.sh --base-url http://<内网IP>:8001/dev         # 打 nginx 入口
```

### 14.2 常用命令速查

**构建机（x86）**

```bash
# ── 交叉构建能力自检（构建前先跑这一组）──
docker buildx ls                                        # 各 builder 支持的平台
ls /proc/sys/fs/binfmt_misc/ | grep -i aarch64          # 期望 qemu-aarch64
docker run --rm --platform linux/arm64 alpine uname -m  # 期望 aarch64
docker buildx inspect --bootstrap | head -20            # Driver + Platforms

# 平台列表缺 arm64 → 重装 binfmt 并重建 builder
docker run --privileged --rm tonistiigi/binfmt --install all
docker buildx rm <builder> && docker buildx create --name <builder> --driver docker-container --use
docker buildx inspect --bootstrap

# ── 镜像清单与架构 ──
docker buildx imagetools inspect mysql:8.0                                   # 远端有哪些架构
skopeo inspect --raw docker://<mirror>/library/mysql:8.0 | python3 -m json.tool | head -40

docker images --format 'table {{.Repository}}:{{.Tag}}\t{{.Size}}' | grep -E 'deepagent|mysql|influxdb|tdengine'
docker inspect --format '{{.Architecture}}/{{.Os}}' deepagent-plc:latest

# ── 重新打包（不重新构建）──
cd /root/deepagent-arm64-build && docker save -o bundle/x.tar deepagent-plc:latest deepagent-plc-nginx:latest

# 分片
split -d -b 190M -a 2 x.tar.gz parts/x.tar.gz.
```

**目标机（麒麟）**

```bash
cd /opt/deepagent-plc

docker compose ps
docker compose logs --tail 100 deepagent-plc
docker compose restart deepagent-plc
docker compose down                 # 停服务，保留数据
docker compose down -v              # 停服务并删卷（危险）

docker exec -it deepagent-plc-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb -e "SHOW TABLES;"
docker exec -it deepagent-plc-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" testdb -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='testdb';"
docker exec deepagent-plc-influxdb influx ping
curl -sf http://127.0.0.1:6041/-/ping && echo TD-OK
curl -s http://127.0.0.1:8000/health
docker stats --no-stream
```

### 14.3 可选加固：离线环境的 Mermaid 本地化（需改代码）

**目标**：让 PDF 报告在无外网时也能渲染 Mermaid 图。

**涉及文件**：`skills/*/scripts/md2pdf.py`（生成 HTML 时引用 CDN）；实际引用位置：

```html
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
```

**方案（任选其一）**：

1. **本地化（推荐）**：构建机有网时下载 `mermaid.min.js`，放到 `static/vendor/mermaid.min.js`，
   改 `md2pdf.py` 优先引用本地文件（`Path(__file__).parents[2]/"static/vendor/mermaid.min.js"` →
   `file://` URL），仅当本地不存在时回退 CDN。
2. **内网镜像**：在麒麟内网搭一个静态站托管该 JS，改 HTML 引用地址。
3. **不改代码**：接受 PDF 无图（当前默认）。

> 本项**不在默认实施范围**内（用户未选择）。如需实施，改完后必须重新走 §5.1 构建 + §6 打包，
> 即它必须在迁移的「构建」阶段之前决定。

### 14.4 交付物清单

| 文件 | 位置 | 说明 |
|---|---|---|
| 本手册 | `docs/kylin_v10_arm64_migration.md` | 迁移操作步骤 |
| 构建机打包脚本（建议） | `scripts/build/build_arm64_bundle.sh` | 封装 §4–§6 全部命令，输出 `bundle/` |
| 目标机预检脚本 | `scripts/kylin_arm64/preflight.sh` | §7 全部检查，只读 |
| 目标机部署脚本 | `scripts/kylin_arm64/deploy.sh` | §8–§10 一键执行，幂等 |
| 目标机巡检脚本 | `scripts/kylin_arm64/verify.sh` | §11 的 15 项巡检，只读 |
| **单镜像启动脚本（已交付）** | `scripts/kylin_arm64/start_app_image.sh` | load tar + `docker run` + 等 healthy + 自动冒烟，§10.8 |
| **接口冒烟脚本（已交付）** | `scripts/kylin_arm64/smoke_test_api.sh` | 只读 HTTP/容器巡检，输出结论与退出码，§10.8 |
| 麒麟 `.env` 模板 | `.env.example.kylin` | §9.2 |
| 旧库缺失表 DDL | `bundle/sql/*.sql` | §10.4 |

### 14.5 相关文档

- `docs/docker_pack_deploy_migration.md` —— 上一版跨平台（Windows/Linux）打包部署手册，踩坑表格式与本文一致
- `docs/docker_build_pack_load_run.md` —— 镜像构建/打包/加载/运行基础流程
- `docs/multi_source_datasource_registration.md` —— 多源异构数据源动态注册（§10.7 的依据：解析技能固化的落盘位置、数据源注册表为内存态）
- `.env.example` —— 环境变量全集（本文 §9.2 基于它派生）
- `DOCKER_DEPLOY.md` —— 早期 Docker 部署说明
- `auth/接口技术方案.md` —— 认证与角色模型（§10.5 的依据）

---

## 迁移验收记录（执行时填写）

| 项 | 结果 | 执行人 | 时间 |
|---|---|---|---|
| 源机镜像架构全部 arm64 | | | |
| 交付包 sha256 校验 | | | |
| 目标机 5 镜像 arm64 | | | |
| 5 服务 healthy | | | |
| MySQL 表数 / 6 张补建表 | | | |
| 管理员可登录且具备 admin 角色 | | | |
| LLM 对话（专线） | | | |
| 上传/下载链接 Host 正确 | | | |
| PDF 报告 | | | |
| 功能抽查 5 个页面 | | | |
| 入口切换（DNS/网关） | | | |
| 旧环境下线 | | | |
