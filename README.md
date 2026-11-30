# 峰梅 MES 数据智能体（huaxiang_project）

把 `HSMES_FengMei_SH_MP` 数据库（92 张表 / 1869 个字段）变成可对话、可编程的数据入口：

* **Deep Agents 主代理** —— 一个编排器 + 36 个领域子代理 + 50 个确定性工具；
* **26 份技能（Skill）** —— 22 份 SOP 提示词 + 4 份可直接执行的 CLI（字典 / 看板 / 脚手架 / SQL 审查）；
* **FastAPI 服务层** —— 只读 SQL、字典检索、技能执行、看板查询构造、追溯/FPY/DDL 等 **24 个** `/api/v1` 端点；
* **两层安全** —— SQL 静态守卫 + `mes_ro` 数据库级只读（DENY 写操作）。

> 所有不确定性（自然语言理解、选表、写 SQL）交给 LLM；所有确定性逻辑（表结构、限值、口径、模板）交给工具与技能。**不靠模型记表名。**

---

## 1. 快速开始

```bash
# 1) 依赖（Python 3.12）
python -m pip install -r requirements.txt

# 2) 配置：连接参数（数据库 + 大模型）都在 config/ 下
cp config/db_config.example.json  config/db_config.json
cp config/llm_config.example.json config/llm_config.json
$EDITOR config/db_config.json      # server / port / user / password / database
$EDITOR config/llm_config.json     # api_key / base_url / model
# 这两个文件含真实凭据，已在 .gitignore + .dockerignore 里，禁止提交/打进镜像

# 可选：其他非敏感开关（日志级别、监听地址等）
cp .env.example .env

# 3) 只读账号（只需一次；口令由 sqlcmd 变量传入，也不落仓库）
sqlcmd -S 127.0.0.1 -U sa -P '<sa 口令>' -d HSMES_FengMei_SH_MP \
       -v MES_RO_PASSWORD='<强口令>' -i db_schema/sql/10_create_readonly_login.sql

# 也可以直接用现成的脚本（读 config/db_config.json，幂等且自带权限校验）
python -m tools.bootstrap_readonly_login

# 4) 启动
python server.py             # http://127.0.0.1:8021/docs
```

冒烟顺序：`GET /health` → `GET /skills` → `GET /api/v1/catalog/tables`。

库里的示例数据是「一条包装线、4 工位（`C0200A`/`C0700A`/`C1100A`/`P0170A`）、
62 天、约 140 万行」的业务画像数据集，由排产仿真脚本生成：

```bash
python -m tools.line_mock --plan-only            # 只看计划：92 表行数 + 时间窗
python -m tools.line_mock --reset --execute      # 清空并按当前时刻重灌（约 10 分钟）
python -m tools.line_mock --top-up --hours 6 --execute   # 增量续灌最近 6 小时
python -m tools.verify_line_dataset              # 14 项业务不变量体检
python tools/seed_spec_limits.py                 # 灌 14 条关键特性规格限 + 算过程能力
```

`seed_spec_limits.py` 必须在后端已启动时跑：它走 `PUT /api/v1/quality/specifications`
让服务端自己记账本与变更历史，再逐条 `POST /api/v1/quality/capability` 写能力快照。
不跑也能用，但质量页会是「0 条规格 / 覆盖率 0% / 无能力快照」。

细节（业务画像、表规模、踩坑清单）见 `docs/sqlserver-mock-setup.md` 与
`docs/data-remock-plan.md`。

没有 `LLM_API_KEY` 时服务照样启动：**确定性接口全部可用**，只有 `/chat*` 返回 `503 / 50302`（降级运行，而不是崩）。

---

## 2. 目录结构

```
server.py                 组合根：dotenv → 日志 → FastAPI → 路由 → 装配 agent（失败降级）
core/                     与业务无关的运行时：paths / api_errors / app_runtime / cache /
                          config_manager / tool_guard / skill_bridge / llm_runtime /
                          app_lifecycle / agent_factory / chat_runtime
routes/                   HTTP 层：system_routes / chat_routes / api_v1/*
services/                 工具调用门面（tool_catalog / tool_schema / invoke_tool）
skills/                   26 份技能，每份一个目录 + SKILL.md（可执行者带 scripts/）
  _shared/                技能契约检查器（check_skills.py、selftest.py）
subagents/                36 个领域子代理 + 50 个工具 + 注册表 + 编排器
  tools/                  dictionary / sql / analysis / skill_tools
  core/                   config / sql_guard / skills 桥
  orchestrator_prompt.md  主子代理路由规则
config/                   db_config.json / llm_config.json（模板，无凭据）
db_schema/sql/            建库与只读账号脚本
tools/                    运维与 mock：sqlserver_mirror（镜像建库）/ line_model / line_planner /
                          line_rows / line_mock（排产仿真灌数）/ reset_mssql_data（清库）/
                          verify_line_dataset（14 项业务体检）/ seed_spec_limits（规格限种子）
tests/                    pytest 套件（离线默认全绿）
```

---

## 3. 配置

| 来源 | 变量 | 说明 |
|---|---|---|
| `config/llm_config.json` | `api_key` / `base_url` / `model` / `temperature` | **大模型的主要配置入口**，模板见 `.example.json` |
| `config/db_config.json` | `server` / `port` / `user` / `password` / `database` / `schema` | **数据库的主要配置入口** |
| `config/db_config.json` | `profile` / `profiles.<名字>.server` / `profiles.<名字>.port` | **数据库环境标记位**：一套文件里放多套地址（`local` / `production`），启动时选一个 |
| `.env` | `LLM_API_KEY` / `DEEPSEEK_API_KEY` / `LLM_MODEL` / `LLM_BASE_URL` | 临时覆盖用（优先于 json） |
| `.env` | `MES_DB_PROFILE` | 选哪一套 `profiles`（`local` / `production`，别名 `prod`/`prd`/`product`） |
| `.env` | `MES_DB_SERVER` / `MES_DB_PORT` / `MES_DB_USER` / `MES_DB_PASSWORD` / `MES_DB_NAME` | 临时改连别的库用（优先于 json，**也会压掉 profile 的地址**） |
| `.env` | `MES_HOST` / `MES_PORT` / `MES_LOG_LEVEL` / `MES_CORS_ORIGINS` | 默认 `0.0.0.0:8021` |
| `.secrets/db_password` | 口令文件 | 不想把口令写进 json 时的替代方案（`chmod 600`） |

优先级：**环境变量 > `profiles[profile]` > `config/*.json` 顶层字段 > 内置默认值**。
口令额外多一层：**环境变量 > json 里的 `password` > 口令文件**。
中间那层很重要：账号和口令必须成对，否则会出现「用户名是这个账号、口令是那个账号」的错配，报 18456 却极难看出来。

### 数据库环境标记位（`profile`）

`config/db_config.json` 里只存**地址的几套备选**，凭据仍是同一套：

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

解析顺序：`MES_DB_PROFILE` 环境变量 → 文件里的 `profile` 字段 → 内置默认 `local`。
名字统一小写；`prod` / `prd` / `product` 折算成 `production`；名字拼错则忽略该块、
退回顶层 `server`/`port`，并在 `/health` 里标 `profile_known=false`（不会崩，也不会
悄悄连错库）。

三种读配置的代码路径（`core/config_manager.py` 给 HTTP 用、`skills/_shared/dbkit.py`
给技能脚本用、`subagents/core/config.py` 给子代理工具用）都实现了同一套合并逻辑，
`tests/test_db_profile.py` 对拍三者结果，防止「页面连生产、工具连本地」。

> 容器里 `127.0.0.1` 是容器自己，所以本地 profile 的 `server` 保持"宿主视角"的
> `127.0.0.1`，由 `run_docker_container.sh` 在启动时改写为 `host.docker.internal`
> （配合 `--add-host host.docker.internal:host-gateway`）。这也是为什么 `production`
> 分支**不**注入 `MES_DB_SERVER`——环境变量优先级最高，注入了就会压掉远程 IP。

---

## 4. 技能（Skills）

```bash
python skills/_shared/check_skills.py --strict     # 契约检查：路径/entry/表名真实性
python skills/_shared/selftest.py                  # 4 个可执行技能的真实跑通
python -m subagents.selftest --skills --db         # 全域自检（6 项）
```

技能有两种消费方式，**目的不同**：

1. **渐进披露**：`SkillsMiddleware` 把 `skills/` 挂给主代理，模型按需读取 `SKILL.md`；
2. **确定性调用**：`run_mes_skill(skill, argv)` 工具直接跑脚本，`core.skill_bridge.run_skill`
   把返回包成信封（`ok / kind / duration_ms / stdout / stderr`），超时与异常都被收敛。

SOP-only 技能（无脚本）被请求执行时返回 `422 / 42201`，而不是 500。

---

## 5. HTTP 一览

统一信封：`{"code": 0, "message": "ok", "data": ...}`；失败 `data` 恒为 `null` 并带 `error`。
详见 [`docs/api.md`](docs/api.md)。

| 分组 | 端点 |
|---|---|
| 系统 | `/`、`/health?deep=0|1`、`/meta`、`/skills`、`/subagents`、`/download?path=` |
| 对话 | `POST /chat`、`POST /chat/stream`（SSE，13 种事件）、`/chat/health`、`/chat/sessions[/{id}]` |
| 工具 | `GET /api/v1/tools`、`GET|POST /api/v1/tools/{name}` |
| 表清单 | `GET /api/v1/catalog/tables`（质量中心选表；数据字典 / 关系推断页面已下线） |
| 分析 | `/api/v1/queries/{oee,dashboard,integration}`、`POST /api/v1/trace/{pack,module}`、`/quality/fpy`、`/scaffold/entity`、`/ddl/{impact,migration}` |
| 技能 | `GET /api/v1/skills`、`POST /api/v1/skills/{name}/run` |

---

## 6. 测试

```bash
python -m pytest                 # 离线：不连 LLM（900+ 例；-m llm 被默认 addopts 排除）
python -m pytest -m db           # 真实 SQL Server 只读连通
python -m pytest -m llm          # 真实 LLM 端到端（无 key 自动 skip）
python -m pytest -m e2e          # 端到端进程级用例
```

> `tests/conftest.py` 会像 `server.py` 一样加载 `.env`，所以 `-m llm` / `-m db`
> 在配好 `.env` 后即可直接跑；默认 `addopts` 里带了 `-m "not llm"`，保证裸跑 `pytest` 永不打外部网络。

| 用例文件 | 守的是什么 |
|---|---|
| `tests/test_dict_consistency.py` | 两份 `data_dict.json` 逐字节一致、92/1869 |
| `tests/test_registry.py` | 子代理目录/命名/提示词/工具声明 |
| `tests/test_skill_contract.py` | 技能可移植路径、`entry` 声明、表名真实性 |
| `tests/test_skill_execution.py` | 4 个可执行技能真跑 + 不留垃圾文件 |
| `tests/test_sop_flow.py` | 技能→工具→子代理→编排器整条链路（假模型，真图） |
| `tests/test_routes_contract.py` | 登记表 ↔ OpenAPI ↔ 真实响应三层对齐 + 错误码 |
| `tests/test_sse_streaming.py` | 13 种事件、顺序、时间戳单调、工具配对 |
| `tests/test_chat_timeline.py` | 会话留痕、路径穿越压平 |
| `tests/test_db_live.py` | 只读账号确实写不进去 |
| `tests/test_llm_e2e.py` | 真实模型能答出 `Torque` |
| `tests/test_line_model.py` | 班次日历 / 配置校验 / 时间窗 |
| `tests/test_line_planner.py` | 排产仿真：产能、过站顺序、停机、报废返修 |
| `tests/test_line_rows.py` | 92 张表的列契约、主键分片、`CycleSeconds` 自洽 |
| `tests/test_line_mock_sql.py` | SQL 字面量转义、分批行数、`--top-up` 分区 |

### 日志

服务启动、HTTP 接口调用和异常会实时写入 `log/YYYYMMDD.log`（按本地日期每天一个文件），
同时保留控制台输出。每行带时间戳、级别、pid、日志器、`文件名:行号`、函数名；异常附带
完整 traceback。接口日志包含 method/path/状态码/耗时/响应字节/客户端/`X-Request-Id`，
**不记录请求体和敏感 query**。详见 [`docs/logging.md`](docs/logging.md)。

---

## 7. 约束（务必遵守）

* **数据库只读**：`read_user` 仅 `db_datareader` + 显式 `DENY` 写；路由层再叠一层 SQL 静态守卫。
  `run_readonly_sql` 只接受单条 `SELECT` / `WITH`。
* **凭据管理**：口令 / api-key 只放 `config/db_config.json`、`config/llm_config.json`（已 ignore）
  或环境变量 / `.secrets/db_password`。`config/` 下这三个 json 目前会**打进镜像**
  （`.dockerignore` 里用 `!` 放行，好处是裸 `docker run` 即可用），因此镜像 tar.gz
  属保密物件；`.env` 与 `.secrets/` 仍不入镜像。运行时 `config/` 以只读卷挂入时
  **会覆盖镜像内的同名文件**。
* **DDL 只生成不执行**：`/api/v1/ddl/migration` 返回带警示的脚本，供评审使用。
* **单进程**：`InMemorySaver` 与进程缓存是进程局部的，`uvicorn workers` 必须为 1。

---

## 8. Docker 离线交付与部署

依赖：构建机需 Docker；目标虚机需 x86_64 + Docker 20.10+，且能访问 `config/db_config.json` 里的 SQL Server。

```bash
# ① 构建机：构建 + 导出（产物在 docker-dist/，含 .sha256）
./build_docker_image.sh
./export_docker_image.sh

# ② 一键部署到虚机：上传镜像 + 运行期配置 → 校验 → docker load → 启动
./deploy_to_vm.sh root@192.168.1.50                 # 默认 8080 端口、~/huaxiang-mes-agent
./deploy_to_vm.sh root@192.168.1.50 --host-port 9000 --db-host 10.0.0.9
./deploy_to_vm.sh root@192.168.1.50 --skip-image    # 镜像已在虚机上，只同步配置并重启
./deploy_to_vm.sh root@192.168.1.50 --db-profile production   # 部署后直接连生产库

# ③ 无 ssh 通道时：生成可 U 盘/WinSCP 拷贝的交付目录
./deploy_to_vm.sh --bundle                          # docker-dist/huaxiang-deploy-YYYYMMDD/
```

交付目录拷到虚机后，`./remote_start_service.sh` 即可完成「校验 → 加载 → 启动」
（`--load-only` 只导镜像，`--start-only` 只启动，可重复执行）。

### 切换数据库环境（本地库 / 生产远程库）

镜像里烧入的只是默认标记位（构建时 `DB_PROFILE`，默认 `local`），**真正连哪个库由启动时决定**：

```bash
# 虚机交付目录里
DB_PROFILE=production ./remote_start_service.sh     # 连 profiles.production 的远程 IP
DB_PROFILE=local      ./remote_start_service.sh     # 连本地库（自动改写 host.docker.internal）
./remote_start_service.sh --db-profile production   # 同上，参数形式（写进自己的 start.sh 更稳）

# 开发机上直接跑容器
DB_PROFILE=production ./run_docker_container.sh
./run_docker_container.sh --db-profile production    # 参数形式
DB_PROFILE=production docker compose up -d           # compose 注意下面那条

# 构建时改镜像默认值（之后不传 DB_PROFILE 就按这个走）
DB_PROFILE=production ./build_docker_image.sh
```

启动成功后脚本会打印实际生效的库，切错环境当场可见：

```
[run] 生效数据库：profile=production(env,known=True) server=172.19.133.110:1433 database=HSMES_FengMei_SH_MP configured=True
```

坑位提醒：

* **`DB_PROFILE=production` 必须和使用它的命令在同一行**（或 `export`）。
  写成两行的话它只是个普通 shell 变量，子进程根本收不到，最终会安安静静地用镜像默认 `local`：
  ```bash
  DB_PROFILE=production        # ← 无效！没有 export
  ./remote_start_service.sh
  ```
  推荐用参数形式 `./remote_start_service.sh --db-profile production`，或在目录里放一个只写
  `production` 的 `.db_profile` 文件（脚本会自己读）。
* `/health` 的 `db` 段带 `profile` / `profile_source`（`env`｜`config`｜`default`）/
  `profile_known`，排障先看这三个字段；
* `MES_DB_SERVER` / `MES_DB_PORT` 的优先级最高，会**压掉** profile 里的地址
  （`run_docker_container.sh` 会检测 `.env` 里的这两个键并告警）；
* `docker compose` 里 `MES_DB_SERVER` 用的是 `${MES_DB_SERVER_CONTAINER-host.docker.internal}`
  （单横线），所以切生产要显式清空：`DB_PROFILE=production MES_DB_SERVER_CONTAINER= docker compose up -d`；
* 本地 profile 从容器里访问宿主数据库依赖 `--add-host host.docker.internal:host-gateway`。

镜像内的进程模型：`tini → entrypoint → { nginx:80 , python server.py:8021 }`，对外只暴露 80。
`data/ log/ tmp/ conversation_history/ config/ .secrets/ .env` 均可运行时挂载；
其中 `config/` 的 `db_config.json` / `llm_config.json` / `notify_config.json` 已打进镜像
（挂载优先），`.env` / `.secrets/` **不入镜像**，必须运行时注入。
