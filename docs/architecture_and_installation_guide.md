# 草莓AI工业智能体 — 系统架构与安装部署指南

> **版本**: v1.1  
> **最后更新**: 2026-09-28  
> **适用环境**: Ubuntu 22.04 LTS (x86_64), Python 3.11 (conda), Docker 24+

---

## 目录

1. [整体架构概览](#1-整体架构概览)
2. [架构分层说明](#2-架构分层说明)
3. [硬件与操作系统要求](#3-硬件与操作系统要求)
4. [MySQL 安装与配置](#4-mysql-安装与配置)
5. [InfluxDB 安装与配置 (Docker)](#5-influxdb-安装与配置-docker)
6. [TDengine 安装与配置 (Docker)](#6-tdengine-安装与配置-docker)
7. [EMQX 安装与配置 (Docker)](#7-emqx-安装与配置-docker)
8. [应用环境部署](#8-应用环境部署)
9. [环境变量汇总](#9-环境变量汇总)
10. [启动与验证](#10-启动与验证)
11. [常见问题排查](#11-常见问题排查)

---

## 1. 整体架构概览

```mermaid
graph TB
    subgraph "数据采集层 Data Ingestion"
        PLC[PLC 工业控制器]
        SENSOR[产线传感器]
        VISION[视觉检测站]
    end

    subgraph "消息中间件 Message Broker"
        EMQX[EMQX MQTT Broker<br/>Port: 1883 / 18083]
    end

    subgraph "数据存储层 Data Storage"
        MYSQL[MySQL 8.0.46<br/>关系型数据库<br/>Port: 3306<br/>DB: testdb]
        INFLUX[InfluxDB 2.x<br/>时序数据库<br/>Port: 8086<br/>Org/Bucket: shiyu]
        TDENGINED[TDengine 3.4<br/>高性能时序库<br/>Port: 6041 WS/REST<br/>tdengine-skill]
    end

    subgraph "AI 智能体平台 AI Agent Platform"
        SERVER[Strawberry AI Server<br/>deepagents 框架]
        SKILLS[技能系统 Skills<br/>~12 个专业分析技能]
        LLM[DeepSeek V4 Pro<br/>LLM 推理]
    end

    subgraph "输出层 Output"
        PDF[分析报告 PDF]
        CHART[可视化图表 PNG]
        JSON[结构化 JSON 产物]
    end

    PLC -->|MQTT| EMQX
    SENSOR -->|MQTT| EMQX
    VISION -->|MQTT| EMQX
    EMQX -->|时序数据写入| INFLUX
    EMQX -->|结构化数据写入| MYSQL

    SERVER -->|SQL 查询| MYSQL
    SERVER -->|Flux 查询| INFLUX
    SERVER -->|API 调用| LLM
    SKILLS -->|脚本执行| MYSQL
    SKILLS -->|脚本执行| INFLUX
    SERVER -->|taosws 查询/订阅| TDENGINED
    SKILLS -->|脚本执行| TDENGINED
    SERVER --> SKILLS

    SERVER --> PDF
    SERVER --> CHART
    SERVER --> JSON
```

### 核心数据流

| 环节 | 说明 |
|------|------|
| **PLC → MQTT → InfluxDB** | 设备实时状态、温度、压力等高频时序数据 |
| **PLC → MQTT → MySQL** | 报警事件、OEE 汇总、产品质量等结构化记录 |
| **AI Agent → MySQL** | 产能分析、六大损失、停机帕累托、OEE 趋势 |
| **AI Agent → InfluxDB** | 时序异常检测、趋势预测、实时监控面板 |
| **AI Agent → TDengine** | 高压缩时序存储、TMQ 数据订阅、库表运维（tdengine-skill） |
| **LLM** | 意图识别 → 技能路由 → SQL/Flux 生成 → 结果解读 |

---

## 2. 架构分层说明

### 2.1 数据采集层

- **PLC 控制器**: 产线核心控制器，通过 OPC-UA / Modbus 协议采集设备状态
- **传感器**: 温度、压力、振动、能耗等工业传感器
- **视觉检测站**: 产品外观质量检测（NG 率、偏移量等）

数据统一通过 **MQTT 协议** 发送到 EMQX 消息中间件。

### 2.2 消息中间件 — EMQX

| 项目 | 详情 |
|------|------|
| 镜像 | `emqx/emqx:latest` |
| MQTT 端口 | `1883` |
| Dashboard 端口 | `18083` |
| 部署方式 | Docker 容器 |

EMQX 负责：
- 接收所有设备/传感器的 MQTT 消息
- 消息路由与规则引擎（写入 InfluxDB / MySQL）
- 设备连接管理与在线状态监控

### 2.3 数据存储层

#### MySQL 8.0.46（关系型数据库）

| 项目 | 详情 |
|------|------|
| 版本 | 8.0.46 (Ubuntu apt 原生安装) |
| 绑定地址 | `127.0.0.1`（仅本地访问） |
| 端口 | `3306` |
| 默认数据库 | `testdb` |
| 字符集 | `utf8mb4` |
| 部署方式 | 原生 apt 安装 (`mysql-server-8.0`) |

**存储内容**：
- OEE 每日汇总 (`oee_daily_summary`)
- 停机事件记录 (`oee_downtime_events`)
- 质量缺陷数据
- 设备配置信息 (`oee_machine_config`)
- 班次产量记录
- 报警日志
- APS 排产结果

#### InfluxDB 2.x（时序数据库）

| 项目 | 详情 |
|------|------|
| 版本 | 2.x (latest) |
| 端口 | `8086` |
| 组织 | `shiyu` |
| 默认 Bucket | `shiyu` |
| 部署方式 | Docker 容器 |

**存储内容**：
- 设备实时传感器数据（温度、压力、振动等）
- 高频采集的 PLC 点位数据
- Agent 数据分析中间产物
- 实时监控指标

#### TDengine 3.4（高性能时序数据库）

| 项目 | 详情 |
|------|------|
| 版本 | 3.4.x（社区版镜像 `tdengine/tsdb`） |
| 连接端口 | `6041`（taosAdapter，WebSocket/REST，**无需本地客户端**） |
| 其他端口 | `6030` 原生连接、`6060` taosExplorer Web 面板 |
| 默认账号 | `root / taosdata` |
| Python 连接 | `taos-ws-py`（导入名 `taosws`） |
| 部署方式 | Docker 容器（见第 6 节） |

**定位与分工**：
- InfluxDB：既有产线数据接入链路（MQTT → EMQX → InfluxDB）
- TDengine：`tdengine-skill` 面向的高压缩、可订阅（TMQ）时序场景；
  超级表/子表建模、STMT2 批量写入、降采样与数据订阅推送
- 运维手册：`skills/tdengine-skill/`（SKILL.md + references/ + 32 用例自测）

### 2.4 AI 智能体平台 — Strawberry AI

| 项目 | 详情 |
|------|------|
| 框架 | `deepagents` (langchain-ai) |
| LLM | DeepSeek V4 Pro |
| Python | 3.11.7 (conda) |
| 技能系统 | 13 个专业分析技能 (SkillsMiddleware) |

**13 个技能模块**：

| 技能 | 功能 |
|------|------|
| `root-cause-analysis` | PLC 报警根因分析 |
| `analysis` | 节拍/质量/异常检测 |
| `capacity-analysis` | 产能效益分析（OEE/六大损失） |
| `company-fault-analysis` | 客户公司故障分析（安道拓/海力） |
| `influxdb-skill` | InfluxDB 数据库运维 |
| `mysql-skill` | MySQL 数据库运维 |
| `tdengine-skill` | TDengine 时序库运维（连接/写入/查询/TMQ 订阅） |
| `capacity-simulation` | 产能负荷仿真 |
| `demand-forecast` | 中长期需求预测 |
| `plan-optimization` | 多约束计划优化 |
| `plan-risk-check` | 计划冲突风险检测 |
| `dynamic-reschedule` | 动态滚动重排 |
| `prediction` | 产量预测 |

---

## 3. 硬件与操作系统要求

| 项目 | 最低要求 | 推荐配置 |
|------|---------|---------|
| CPU | 4 核 x86_64 | 8 核以上 |
| 内存 | 8 GB | 16 GB+ |
| 磁盘 | 50 GB | 200 GB+ (SSD) |
| 操作系统 | Ubuntu 20.04+ | Ubuntu 22.04 LTS |
| Docker | 24.0+ | 最新稳定版 |
| Python | 3.10+ | 3.11 (conda) |

---

## 4. MySQL 安装与配置

### 4.1 安装 MySQL 8.0

```bash
# 更新包列表
sudo apt update

# 安装 MySQL Server 8.0
sudo apt install -y mysql-server-8.0

# 启动 MySQL 服务
sudo systemctl start mysql
sudo systemctl enable mysql

# 检查运行状态
sudo systemctl status mysql
```

### 4.2 安全配置

```bash
# 运行安全脚本（设置 root 密码、移除匿名用户等）
sudo mysql_secure_installation
```

推荐配置：
- Root 密码: `123456`（开发环境）
- 移除匿名用户: Yes
- 禁止 root 远程登录: Yes（仅本地 127.0.0.1）
- 移除 test 数据库: Yes

### 4.3 创建应用数据库和用户

```sql
-- 登录 MySQL
sudo mysql -u root -p

-- 创建应用数据库
CREATE DATABASE IF NOT EXISTS testdb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

-- 创建只读用户（用于查询分析）
CREATE USER IF NOT EXISTS 'readonly_user'@'127.0.0.1'
  IDENTIFIED BY 'readonly_password';
GRANT SELECT ON testdb.* TO 'readonly_user'@'127.0.0.1';

-- 创建读写用户（用于数据写入）
CREATE USER IF NOT EXISTS 'app_user'@'127.0.0.1'
  IDENTIFIED BY 'app_password';
GRANT SELECT, INSERT, UPDATE, DELETE ON testdb.* TO 'app_user'@'127.0.0.1';

-- 刷新权限
FLUSH PRIVILEGES;
```

### 4.4 MySQL 配置文件

MySQL 配置文件位置：
```
/etc/mysql/my.cnf                    # 主配置（include conf.d/）
/etc/mysql/mysql.conf.d/mysqld.cnf   # 服务端配置
/etc/mysql/conf.d/                   # 自定义配置目录
```

关键配置项（`/etc/mysql/mysql.conf.d/mysqld.cnf`）：

```ini
[mysqld]
bind-address            = 127.0.0.1      # 仅本地访问
mysqlx-bind-address     = 127.0.0.1
key_buffer_size         = 16M
max_allowed_packet      = 64M            # 大数据查询
# 建议为 AI 分析场景增加以下配置
max_connections         = 200
wait_timeout            = 600
interactive_timeout     = 600
innodb_buffer_pool_size = 2G             # 根据内存调整
```

### 4.5 验证连接

```bash
# 命令行连接测试
mysql -u root -p123456 -e "SELECT VERSION(); SHOW DATABASES;"

# 查看 testdb 的表
mysql -u root -p123456 testdb -e "SHOW TABLES;"
```

---

## 5. InfluxDB 安装与配置 (Docker)

### 5.1 拉取镜像并启动

```bash
# 拉取 InfluxDB 2.x 官方镜像
docker pull influxdb:2.7
# 或使用 latest
docker pull influxdb:latest

# 创建数据持久化目录
sudo mkdir -p /data/influxdb/data
sudo mkdir -p /data/influxdb/config

# 启动 InfluxDB 容器
docker run -d \
  --name influxdb \
  --restart unless-stopped \
  -p 8086:8086 \
  -v /data/influxdb/data:/var/lib/influxdb2 \
  -v /data/influxdb/config:/etc/influxdb2 \
  -e DOCKER_INFLUXDB_INIT_MODE=setup \
  -e DOCKER_INFLUXDB_INIT_USERNAME=admin \
  -e DOCKER_INFLUXDB_INIT_PASSWORD=Admin123! \
  -e DOCKER_INFLUXDB_INIT_ORG=shiyu \
  -e DOCKER_INFLUXDB_INIT_BUCKET=shiyu \
  -e DOCKER_INFLUXDB_INIT_ADMIN_TOKEN=change_me_influxdb_token \
  influxdb:latest
```

### 5.2 配置参数说明

| 参数 | 值 | 说明 |
|------|-----|------|
| `--name` | `influxdb` | 容器名称 |
| `-p 8086:8086` | — | HTTP API 端口映射 |
| `-v /data/influxdb/data:/var/lib/influxdb2` | — | 数据持久化 |
| `-v /data/influxdb/config:/etc/influxdb2` | — | 配置持久化 |
| `INIT_USERNAME` | `admin` | 管理员用户名 |
| `INIT_PASSWORD` | `Admin123!` | 管理员密码（生产环境请更换） |
| `INIT_ORG` | `shiyu` | 组织名称 |
| `INIT_BUCKET` | `shiyu` | 默认 Bucket |
| `INIT_ADMIN_TOKEN` | (见上方) | 管理员 API Token |

### 5.3 首次访问

1. 浏览器打开 `http://<服务器IP>:8086`
2. 使用设置的用户名/密码登录
3. 在 **Load Data → API Tokens** 中管理访问 Token

### 5.4 验证连接

```bash
# 检查容器运行状态
docker ps | grep influxdb

# 健康检查
curl -s http://localhost:8086/health | python3 -m json.tool

# 使用 Token 访问
curl -s http://localhost:8086/api/v2/buckets \
  -H "Authorization: Token change_me_influxdb_token" \
  | python3 -m json.tool
```

---

## 6. TDengine 安装与配置 (Docker)

> 面向 `tdengine-skill` 的高性能时序库。项目提供两种等效部署：
> **独立部署**（`tdengine/docker-compose.yml`，开发/演示）或**整栈编排**
> （根目录 `docker-compose.yml` 内置 `tdengine` 服务）。两者端口互斥
> （6030/6041/6060），同一台机器只能起一个。

### 6.1 拉取镜像并启动（独立部署）

```bash
# 3.4+ 新版社区镜像（3.3.x 及更早旧版为 tdengine/tdengine）
docker pull tdengine/tsdb:latest

# 独立部署（项目已内置编排文件，数据落在 tdengine/data、tdengine/log）
cd tdengine/
docker compose up -d
docker compose logs -f        # 观察首次初始化完成
```

### 6.2 端口与账号

| 端口 | 用途 |
|------|------|
| `6041` | taosAdapter：**WebSocket / REST**（Python `taosws`、curl 均走这里） |
| `6030` | 原生连接（需本地客户端，一般不用） |
| `6060` | taosExplorer Web 可视化面板 |

- 默认账号：`root / taosdata`
- 容器固定 `TZ=Asia/Shanghai`；连接时补 `timezone="Asia/Shanghai"` 防时间偏差

### 6.3 Python 连接（无需本地客户端）

```bash
pip install taos-ws-py        # 注意导入名是 taosws
```

```python
import taosws

conn = taosws.connect("ws://root:taosdata@127.0.0.1:6041")
print(conn.query("SELECT SERVER_VERSION()").fetchall())
conn.close()
```

### 6.4 验证连接

```bash
# 容器状态
docker ps | grep tdengine

# 健康检查（taosAdapter 探活端点，无需鉴权）
curl -s http://localhost:6041/-/ping && echo " tdengine OK"

# 技能封装自检 + 全量示例回归（32 用例，幂等，数据写 demo_* 库）
python3 skills/tdengine-skill/scripts/td_client.py
python3 skills/tdengine-skill/scripts/run_all.py
```

### 6.5 注意事项

- **vnode 配额**：单机 dnode 的 vgroup 总数有上限（随内存），建库报
  `0x03BA Vnodes exhausted` 时先 `SHOW VGROUPS` 检查并清理闲置库；
  测试/演示库建库加 `VGROUPS 1`（默认 2 浪费配额）。
- **数据订阅（TMQ）**：库需 `WAL_RETENTION_PERIOD 3600`；Python 侧
  `taosws.Consumer` 必须配 `td.connect.websocket.*` 走 WS
  （技能封装 `TdClient.consumer()` 已自动注入）。
- 完整运维手册：`skills/tdengine-skill/SKILL.md` 及其 `references/`
  （连接/建模/写入/查询/采样/订阅六大专题）。

---

## 7. EMQX 安装与配置 (Docker)

### 7.1 拉取镜像并启动

```bash
# 拉取 EMQX 官方镜像
docker pull emqx/emqx:latest

# 启动 EMQX 容器
docker run -d \
  --name emqx \
  --restart unless-stopped \
  -p 1883:1883 \
  -p 18083:18083 \
  emqx/emqx:latest
```

### 7.2 端口说明

| 端口 | 协议 | 说明 |
|------|------|------|
| `1883` | MQTT TCP | MQTT 标准端口（设备连接） |
| `18083` | HTTP | EMQX Dashboard 管理界面 |

### 7.3 首次访问

1. 浏览器打开 `http://<服务器IP>:18083`
2. 默认用户名: `admin`
3. 默认密码: `public`（首次登录后会强制修改）

### 7.4 验证连接

```bash
# 检查容器运行状态
docker ps | grep emqx

# 检查 Dashboard 可访问
curl -s -o /dev/null -w "%{http_code}" http://localhost:18083

# 安装 MQTT 客户端测试
sudo apt install -y mosquitto-clients

# 测试发布
mosquitto_pub -h localhost -p 1883 -t "test/topic" -m "hello emqx"

# 测试订阅
mosquitto_sub -h localhost -p 1883 -t "test/topic" -C 1
```

---

## 8. 应用环境部署

### 8.1 安装 conda / Python 环境

```bash
# 安装 Miniconda（如尚未安装）
wget https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh
bash Miniconda3-latest-Linux-x86_64.sh -b -p $HOME/anaconda3

# 初始化 conda
eval "$($HOME/anaconda3/bin/conda shell.bash hook)"

# 创建 Python 3.11 环境
conda create -n deepagent python=3.11 -y
conda activate deepagent
```

### 8.2 克隆项目并安装依赖

```bash
# 进入项目目录
cd /root/projects/shiyu_project/deepagent_plc

# 安装 Python 依赖
pip install -r requirements.txt

# 安装各技能脚本依赖
pip install -r skills/influxdb-skill/scripts/requirements.txt
pip install -r skills/mysql-skill/scripts/requirements.txt
pip install -r skills/tdengine-skill/scripts/requirements.txt

# 安装额外系统依赖
sudo apt install -y \
  libnss3 \
  libx11-6 \
  libxss1 \
  libasound2 \
  fonts-noto-cjk
```

### 8.3 安装 Docker（如尚未安装）

```bash
# 安装 Docker Engine
curl -fsSL https://get.docker.com | sudo bash

# 将当前用户加入 docker 组（免 sudo）
sudo usermod -aG docker $USER
newgrp docker  # 或重新登录

# 验证
docker info
```

### 8.4 项目目录结构

```
/root/projects/shiyu_project/deepagent_plc/
├── server.py                  # 主服务入口
├── core/
│   └── config_manager.py      # 统一配置管理器
├── skills/                    # 13 个技能模块
│   ├── root-cause-analysis/
│   ├── analysis/
│   ├── capacity-analysis/
│   ├── capacity-simulation/
│   ├── company-fault-analysis/
│   ├── demand-forecast/
│   ├── dynamic-reschedule/
│   ├── influxdb-skill/
│   ├── mysql-skill/
│   ├── tdengine-skill/
│   ├── plan-optimization/
│   ├── plan-risk-check/
│   └── prediction/
├── tools/                     # Agent 工具函数
├── config/                    # LLM 等配置文件
├── log/output/                # 分析产物输出
└── data/                      # 报告与数据文件
```

---

## 9. 环境变量汇总

### 9.1 MySQL 环境变量

```bash
# 在 ~/.bashrc 或启动脚本中添加
export PLC_DB_HOST="127.0.0.1"
export PLC_DB_PORT="3306"
export PLC_DB_USER="root"
export PLC_DB_PASSWORD="123456"
export PLC_DB_NAME="testdb"
export PLC_DB_CONNECT_TIMEOUT="10"
export PLC_DB_READ_TIMEOUT="30"
```

### 9.2 InfluxDB 环境变量

```bash
export INFLUXDB_URL="http://localhost:8086"
export INFLUXDB_TOKEN="change_me_influxdb_token"
export INFLUXDB_ORG="shiyu"
export INFLUXDB_BUCKET="shiyu"
export INFLUXDB_TIMEOUT="20000"
```

### 9.3 TDengine 环境变量

```bash
export TD_HOST="127.0.0.1"
export TD_PORT="6041"
export TD_USER="root"
export TD_PASSWORD="taosdata"
export TD_TIMEZONE="Asia/Shanghai"
```

### 9.4 一键设置脚本

创建 `~/.env_deepagent` 文件：

```bash
#!/bin/bash
# 草莓AI 环境变量配置

# ── MySQL ──
export PLC_DB_HOST="127.0.0.1"
export PLC_DB_PORT="3306"
export PLC_DB_USER="root"
export PLC_DB_PASSWORD="123456"
export PLC_DB_NAME="testdb"

# ── InfluxDB ──
export INFLUXDB_URL="http://localhost:8086"
export INFLUXDB_TOKEN="change_me_influxdb_token"
export INFLUXDB_ORG="shiyu"
export INFLUXDB_BUCKET="shiyu"

# ── TDengine ──
export TD_HOST="127.0.0.1"
export TD_PORT="6041"
export TD_USER="root"
export TD_PASSWORD="taosdata"
export TD_TIMEZONE="Asia/Shanghai"
```

使用前执行：
```bash
source ~/.env_deepagent
```

> ⚠️ **安全警告**: 生产环境请使用密钥管理服务（如 HashiCorp Vault）或 Docker Secrets，切勿将 Token/密码硬编码在文件中。

---

## 10. 启动与验证

### 10.1 启动顺序

```bash
# 1. 确保 MySQL 运行
sudo systemctl start mysql
sudo systemctl status mysql   # 确认 active (running)

# 2. 启动 InfluxDB 容器
docker start influxdb
docker ps | grep influxdb     # 确认 Up

# 3. 启动 TDengine 容器（独立部署；整栈部署改用根目录 docker compose up -d）
cd tdengine && docker compose up -d && cd ..
docker ps | grep tdengine    # 确认 Up (healthy)

# 4. 启动 EMQX 容器
docker start emqx
docker ps | grep emqx          # 确认 Up

# 5. 加载环境变量
source ~/.env_deepagent

# 6. 启动 AI 智能体服务
cd /root/projects/shiyu_project/deepagent_plc
python3 server.py
```

### 10.2 健康检查清单

```bash
# ── MySQL 连接测试 ──
mysql -u root -p123456 -e "SELECT 1 AS mysql_ok;"

# ── InfluxDB 健康检查 ──
curl -s http://localhost:8086/health | python3 -m json.tool

# ── TDengine 健康检查 ──
curl -s http://localhost:6041/-/ping && echo " tdengine OK"

# ── EMQX 状态 ──
curl -s http://localhost:18083/api/v5/status \
  -u admin:public | python3 -m json.tool 2>/dev/null || echo "检查 Dashboard"

# ── Python 环境 ──
python3 -c "import pymysql; print('pymysql OK')"
python3 -c "from influxdb_client import InfluxDBClient; print('influxdb-client OK')"
python3 -c "import taosws; print('taos-ws-py OK')"

# ── 技能系统验证 ──
python3 skills/influxdb-skill/scripts/influx_client.py
python3 skills/mysql-skill/scripts/mysql_client.py
python3 skills/tdengine-skill/scripts/td_client.py

# ── 端口监听检查 ──
ss -tlnp | grep -E "3306|8086|6041|1883|18083"
```

预期输出：
```
LISTEN  127.0.0.1:3306    → MySQL
LISTEN  *:8086            → InfluxDB
LISTEN  *:6041            → TDengine (taosAdapter WS/REST)
LISTEN  *:1883            → EMQX MQTT
LISTEN  *:18083           → EMQX Dashboard
```

### 10.3 端到端测试

```bash
# 测试 InfluxDB 读写
python3 skills/influxdb-skill/scripts/manage_bucket.py list

# 测试 MySQL 查询
python3 skills/mysql-skill/scripts/manage_db.py list-dbs

# 测试 TDengine 查询（技能自检）
python3 skills/tdengine-skill/scripts/td_client.py

# 测试 AI 分析（通过 API 或直接在 server.py 的对话中）
# 典型查询: "帮我分析最近一周各设备的 OEE 趋势"
```

---

## 11. 常见问题排查

### 11.1 MySQL 连接被拒绝

```bash
# 症状: Can't connect to MySQL server on '127.0.0.1' (111)
sudo systemctl status mysql

# 检查是否只绑定 127.0.0.1
sudo grep bind /etc/mysql/mysql.conf.d/mysqld.cnf

# 重置 root 密码（如果忘记）
sudo mysql -u root
ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '123456';
FLUSH PRIVILEGES;
```

### 11.2 InfluxDB 容器无法启动

```bash
# 查看容器日志
docker logs influxdb

# 常见原因: 端口 8086 被占用
sudo lsof -i :8086

# 重置容器
docker stop influxdb && docker rm influxdb
# 重新执行 docker run ...
```

### 11.3 EMQX Dashboard 无法访问

```bash
# 检查容器状态
docker ps | grep emqx
docker logs emqx

# 如果 Dashboard 加载缓慢，检查防火墙
sudo ufw status
# 放行端口（如需要）
sudo ufw allow 18083/tcp
sudo ufw allow 1883/tcp
```

### 11.4 Python 技能脚本执行失败

```bash
# 症状: No module named 'pymysql' / 'influxdb_client'
pip install pymysql influxdb-client

# 症状: python: not found（使用 python3）
python3 --version
which python3
# 确认是 /usr/bin/python3 或 conda 的 python

# 症状: No such file or directory — 相对路径找不到
# 确认当前目录是项目根目录
pwd  # 应该是 /root/projects/shiyu_project/deepagent_plc/
# 确认 skills/ 目录存在
ls skills/
```

### 11.5 环境变量未生效

```bash
# 检查当前环境变量
echo $PLC_DB_HOST
echo $INFLUXDB_URL

# 手动加载
source ~/.env_deepagent

# 在 ~/.bashrc 末尾添加自动加载
echo 'source ~/.env_deepagent' >> ~/.bashrc
```

### 11.6 Docker 权限问题

```bash
# 症状: permission denied while trying to connect to the Docker daemon socket
sudo usermod -aG docker $USER
# 重新登录或执行
newgrp docker
```

### 11.7 TDengine 常见问题

```bash
# 端口 6041 被占用：独立容器与根目录整栈编排同时启动（互斥）
docker ps | grep -E "tdengine|deepagent-plc-tdengine"
sudo lsof -i :6041
# 二选一：docker stop tdengine 或不启动根栈的 tdengine 服务

# 建库报 0x03BA Vnodes exhausted：vgroup 配额用尽
docker exec -it tdengine taos -s "SHOW VGROUPS;"
# 清理不用的库；测试/演示库建库用 VGROUPS 1

# Python 报 Could not open library: libtaos.so
# → 连接退回了原生库；WebSocket 连接用 ws:// DSN 或 host/port 关键字，
#   taosws.Consumer 需配 td.connect.websocket.*（技能封装 TdClient 已处理）
```

---

## 附录 A: Docker 常用管理命令

```bash
# 查看所有容器
docker ps -a

# 查看镜像
docker images | grep -E "influxdb|emqx|tdengine"

# 容器自启动设置
docker update --restart unless-stopped influxdb
docker update --restart unless-stopped emqx
docker update --restart unless-stopped tdengine

# 进入容器调试
docker exec -it influxdb /bin/bash
docker exec -it emqx /bin/sh

# 查看容器资源使用
docker stats influxdb emqx tdengine
```

## 附录 B: 完整网络端口映射

```
┌─────────────────────────────────────────────────────────┐
│                    服务器端口一览                         │
├───────┬──────────────┬──────────────────────────────────┤
│ 端口   │ 服务          │ 说明                             │
├───────┼──────────────┼──────────────────────────────────┤
│ 3306  │ MySQL 8.0    │ 关系型数据库 (仅 127.0.0.1)      │
│ 8086  │ InfluxDB 2.x │ 时序数据库 HTTP API              │
│ 6030  │ TDengine     │ 原生连接（可选）                  │
│ 6041  │ TDengine     │ WebSocket/REST（taosAdapter）    │
│ 6060  │ TDengine     │ taosExplorer Web 面板            │
│ 1883  │ EMQX MQTT    │ MQTT 协议端口                    │
│ 18083 │ EMQX Dashboard│ Web 管理界面                    │
│ 8080  │ AI Server    │ 草莓AI 服务 (如配置 HTTP 接口)   │
└───────┴──────────────┴──────────────────────────────────┘
```

## 附录 C: 备份与恢复

### MySQL 备份

```bash
# 全量备份
mysqldump -u root -p123456 --all-databases > mysql_backup_$(date +%Y%m%d).sql

# 单库备份
mysqldump -u root -p123456 testdb > testdb_backup_$(date +%Y%m%d).sql

# 恢复
mysql -u root -p123456 testdb < testdb_backup_20260712.sql
```

### InfluxDB 备份

```bash
# 备份所有数据
docker exec influxdb influx backup /var/lib/influxdb2/backup

# 从容器复制到宿主机
docker cp influxdb:/var/lib/influxdb2/backup ./influxdb_backup_$(date +%Y%m%d)
```

### TDengine 备份

```bash
# 冷备（停库后打包数据目录，最简单可靠）
cd tdengine && docker compose down
tar -czf ../tdengine_backup_$(date +%Y%m%d).tar.gz data
docker compose up -d && cd ..

---

> **文档维护**: 本文件随系统版本同步更新。如有配置变更，请及时更新对应章节。
