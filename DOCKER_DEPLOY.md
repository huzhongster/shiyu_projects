# Docker 部署指南（Windows / Linux / macOS）

本方案把「项目代码 + Python 3.12 + 全部依赖 + Playwright 浏览器 + 字体/系统库」打包成一个
Docker 镜像，环境与宿主机 `shiyu` conda 环境完全一致，跨平台可复现。

## 为什么不用 conda tar 打包

conda 环境（`shiyu`，Python 3.12）里的解释器、`.so` 库都是 Linux ELF 格式，且路径硬编码了
`/root/anaconda3/envs/shiyu`，因此无法直接 tar 到 Windows 运行。Docker 镜像则是标准做法。

## 前置条件

- 安装 Docker Desktop（Windows 需启用 WSL2）：
  https://www.docker.com/products/docker-desktop/

## 一键启动（Windows 双击）

双击项目根目录的 `start.bat`，或手动执行：

```bat
docker compose up -d --build
```

启动后访问：

- 健康检查：http://localhost:8000/health
- API 文档：http://localhost:8000/docs

## 常用命令

```bash
# 查看运行日志
docker compose logs -f

# 停止
docker compose down

# 重新构建（代码或依赖变更后）
docker compose up -d --build
```

## 关键文件说明

| 文件 | 作用 |
|------|------|
| `Dockerfile` | 基于 `python:3.12-slim`，安装系统库、`requirements_full.txt` 依赖、Playwright Chromium、字体 |
| `requirements_full.txt` | 由 `shiyu` 环境导出的精确锁定依赖（`pip freeze`） |
| `docker-compose.yml` | 端口映射、环境变量、镜像构建配置 |
| `start.bat` | Windows 双击启动脚本 |
| `start_monitor.sh` | 容器内启动脚本（前台运行，`RUN_IN_FOREGROUND=1`） |

## 数据库 Schema 真相源（随镜像打包）

产线时序库（InfluxDB）与业务库（MySQL）的表结构定义已模块化为 JSON 真相源，
随代码一起 `COPY` 进镜像，跨平台（Linux ↔ Windows）迁移时**无需任何改动**：

| 真相源目录 | 内容 | 运行时加载 |
|------------|------|-----------|
| `skills/influxdb-skill/schema/*.json` | 4 条产线（seat_line / seat_rail / foam_line / scm_events）的 bucket、measurement、字段语义 | `db_schema` 包 |
| `skills/mysql-skill/schema/*.json` | 9 个业务域共 57 张表的列/索引/DDL | 同上 |
| `skills/mysql-skill/schema/generated/*.sql` | 由 JSON 生成的建库 SQL（可直接执行） | 同上 |

**改表 / 改 bucket 的标准流程**：

```bash
# ① 改 models 里的 DDL 常量或 schema JSON 后，重新提取
python db_schema/extract_mysql_ddl.py

# ② 重新生成文档引用（reference/*.md + generated/*.sql）
python db_schema/gen_references.py

# ③ 一致性校验（必须 0 错误）
python db_schema/validate_schema.py

# ④ 跑测试
python -m pytest tests/test_db_schema.py
```

> 代码中的 bucket / 设备清单 / 建表 DDL 均通过 `db_schema` 加载器从 JSON 取用
> （如 `get_line_bucket()`、`list_measurements()`、`get_table_ddl()`），
> 换产线、换数据库只改 JSON，不改代码。如需把 skills 目录外置（如挂载卷），
> 设置环境变量 `DB_SCHEMA_SKILLS_DIR` 指向新的 skills 根目录即可。

> **迁移到全新业务线**（新 bucket / 新 topic / 新 MySQL 库表）：
> 用一键接入工具 `onboard_line.py` 直连在线库自省生成 schema JSON 与参考文档，
> 产线注册表 `LINE_CONFIG` 会自动扩展。完整流程见
> `db_schema/ONBOARDING.md`。
> ```bash
> python db_schema/onboard_line.py influx --line NAME --bucket BUCKET --aliases 别名
> python db_schema/onboard_line.py mysql  --domain NAME --db DATABASE
> ```

## 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `PUBLIC_BASE_URL` | `http://localhost:8000`（compose 内） | 产物下载/预览链接的 host，对外部署改成公网地址 |
| `SMTP_PASSWORD` | `your_smtp_auth_code`（脚本内置） | 告警邮件密码，建议部署时覆盖 |
| `SCM_MONITOR_ENABLED` 等 | `1` | 各监控开关 |

> 注意：MySQL / Redis / InfluxDB / TDengine / Elasticsearch 等数据源不在本镜像内——
> MySQL、InfluxDB、TDengine 已由 `docker-compose.yml` 内置服务提供（TDengine 供
> tdengine-skill 使用，应用经 `TD_*` 环境变量连接），Redis 随容器内置启动；
> 其余外部源如需打包，请在 `docker-compose.yml` 中补充对应服务与连接配置。

## 数据持久化（可选）

默认数据与日志存在容器内，重建镜像会丢失。需要持久化时，取消 `docker-compose.yml` 中
`volumes` 段的注释：

```yaml
    volumes:
      - ./data:/app/data
      - ./log:/app/log
```
