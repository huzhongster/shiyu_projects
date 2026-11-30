# 长城压铸时序分析 Agent

长城汽车压铸产线时序数据的 **multi-agent 对话分析服务**（DeepAgents 框架）。
后端提供：SSE 流式对话、时序取数、CPK/CMK 能力指数、SPC 控制图与判异、会话历史与产物下载。
**不含前端页面** —— 交付物是 HTTP/SSE 契约 + OpenAPI 文档。

---

## 1. 与 `deepagent_plc` 的关系

本项目是 `deepagent_plc` 的**精简同构移植**：目录结构与模块命名逐一对齐，便于两边同步演进，
但删掉了所有与长城场景无关的子系统。

| 能力 | deepagent_plc | 本项目 |
|---|---|---|
| 对话 Agent / SSE | ✅ | ✅（去掉 `interrupt` 人工审批） |
| 时序取数 | `routes/seat_line_routes.py`（InfluxDB 1.x `metric` 模型） | `routes/ts_routes.py`（InfluxDB 2.x `equipment_ts` 模型） |
| CPK / CMK | `quality_control/*`（自研口径） | `quality_control/*`（**委托 `skills/cc-spc/scripts/_spc.py`**） |
| SPC 判异 | 8 条判异规则 | 8 + 4 条（`spc_rule_engine` + `spc_tier_rules`） |
| 规格限来源 | MySQL `device_parameter_specifications` | **`conf/cc_spec_limits.json`**（`dict/` 只读） |
| 会话归档 | `db_archive.py` + MySQL | ✅ 同构 |
| token 用量 / AI 人效 | ✅ | ✅ 同构（倍率表改为 `cc-*` 技能） |
| 认证 / HITL / 调度器 / 前端 | ✅ | ❌ 已裁剪 |

### 未迁移的源项目模块

`auth/`、`admin/`、`connectors/`、`parsers/`、`device_alarm/`、`device_management/`、
`production_scm/`、`ontology_control/`、`static/`、`frontend/`、`tdengine/`、
`large_tool_results/`、`deepagent-plc-offline/`，
以及 `routes/{foam_line,threshold,ontology*,production,supply,document,trace,user_admin}_routes.py`、
`tools/*_scheduler.py`、`subagents/seat_*`。

---

## 2. 目录结构

```
changcheng_project/
├── server.py                  ★ 服务装配入口（组合根）
├── db_archive.py              ★ 对话历史归档 DAO
├── requirements.txt
├── Dockerfile / docker-compose.yml
├── start_monitor.sh           启停脚本
├── .env.example               环境变量模板（复制为 .env）
│
├── core/                      跨模块公共层
│   ├── paths.py               路径 / 下载白名单 / sys.path 与 PATH 注入
│   ├── config_manager.py      MySQL 连接配置与工厂（CC_DB_*）
│   ├── app_runtime.py         运行期符号容器（替代 sys.modules 反查）
│   ├── app_lifecycle.py       建表初始化与生命周期注册
│   ├── llm_runtime.py         LLM 配置 / ChatOpenAI / 模型侧中间件
│   ├── answer_policy.py       最终答案清理 / 结论状态解析
│   ├── conclusion_guard.py    运行时「无有效结论」证据判定（仅诊断）
│   ├── skill_bridge.py        技能层子进程桥接
│   ├── ts_source.py           时序取数 seam（唯一 Flux 出口）
│   ├── samples.py             样本管线（冻结裁剪 / 去重 / 长读数 cap）
│   ├── artifacts.py           产物收集与工作区指令
│   ├── attachments.py         会话附件索引
│   ├── pdf.py                 PDF 引擎探测与降级
│   ├── usage_runtime.py / usage_tracker.py / usage_store.py
│   └── ai_efficiency.py
│
├── routes/                    HTTP 路由
│   ├── chat_routes.py         /chat /chat/stream
│   ├── conversation_routes.py /conversations
│   ├── chat_portal_routes.py  /api/portal /api/chat/upload
│   ├── ts_routes.py           /api/ts/*
│   ├── quality_routes.py      /api/quality/*
│   ├── usage_routes.py        /api/usage/*
│   ├── ai_efficiency_routes.py /api/ai-efficiency/*
│   └── system_routes.py       /health /download
│
├── subagents/                 子代理（8 个）
├── prompts/                   系统提示词 + 子代理提示词
│   └── conclusion_protocol.py ★ 子 Agent 结论状态协议（仅内部诊断，不面向用户展示）
├── tools/                     工具集 + 意图识别
├── quality_control/           能力指数 / SPC / 判异（委托 skills）
├── ai_efficiency/             人效价值模型与 DAO
├── db_schema/                 建表 DDL 真相源
│   ├── __init__.py            get_table_ddl() / init_all_tables()
│   └── sql/*.sql
├── config/                    ★ Web 服务运行时配置
├── api_docs/                  接口文档
├── tests/
│   ├── test_api_smoke.py      74 个 operation 冒烟
│   ├── test_artifacts.py      产物交付（kind / 主报告选举 / PDF / 工具契约）
│   ├── test_oee_downtime.py   OEE / 停机口径回归
│   ├── test_process_spec.py   ★ 文档证据层（解析 / 体检 / 导入闸门）
│   └── test_docs_sync.py      ★ 文档分发层（副本 == 真源）
│
├── conf/                      ★ 技能层业务配置（与 skills 共用，勿与 config 混淆）
├── dict/                      点位 / 设备字典（只读，由 build_dictionary.py 生成）
├── skills/                    15 个 cc-* 技能 + _shared 公共库
├── mqtt_project/              MQTT → InfluxDB 采集侧
├── data/                      原始 CSV、上传附件
├── log/                       运行期产物 log/output/{thread_id}/
├── bin/                       保持为空
└── docs/ tmp/
```

---

## 3. `config/` 与 `conf/` 的分工（重要）

两个目录名字像，但**职责完全不同**，不要混用：

| | `config/` | `conf/` |
|---|---|---|
| 服务对象 | Web 服务进程（`server.py` 及其 `core/*`） | 技能层脚本（`skills/*/scripts/*`）与 `skills/_shared` |
| 内容 | `llm_config.json`（模型/密钥/单价）<br>`ai_efficiency_config.json`（倍率/工时单价）<br>`db_config.json`（MySQL 连接） | `cc_thresholds.json`（判异阈值/Cpk 门限/冻结参数）<br>`device_line_config.json`（产线与设备清单）<br>`ts_sink.json`（InfluxDB 连接与测量名）<br>`cc_spec_limits.json`（**唯一的可写规格限来源**）<br>`cc_doc_distribution.json`（文档→技能分发表）<br>`cc_doc_map.json`（文档规范→点位规范限的**人工复核台账**）<br>`cc_process_specs.json`（文档结构化快照，`spec_import.py --write` 生成）<br>`cc_spec_limits_candidates.json`（导出候选，非生效） |
| 谁改 | 部署运维 | 工艺 / 质量工程师 |
| 是否入库 | 是（不含真实密钥） | 是 |

> 技能脚本**不读** `config/`；web 服务**可以**通过 `skills/_shared` 间接读 `conf/`。
> 两边看同一份口径，是「API 结论 = 技能 CLI 结论」的前提。

---

## 4. 快速开始

### 4.1 本地运行

```bash
cd /root/projects/changcheng_project

# 1) 配置
cp .env.example .env && chmod 600 .env
vi .env            # 填 CC_INFLUXDB_TOKEN 与 LLM_API_KEY

# 2) MySQL（端口 3309，宿主机 3306/3307/3308 已被其它项目占用）
docker compose up -d mysql

# 3) 启动
bash start_monitor.sh                 # 后台
RUN_IN_FOREGROUND=1 bash start_monitor.sh   # 前台
```

> ⚠️ **解释器必须是 Python 3.12 的 `shiyu` 环境**
> （`/root/anaconda3/envs/shiyu/bin/python`）：`deepagents` / `langchain_openai` /
> `langgraph` 只装在那里，base 环境（3.11）**没有**，用错解释器启动会在
> `core/llm_runtime.py` 导入阶段直接 `ModuleNotFoundError`。
> `start_monitor.sh` / `Dockerfile` 已改为优先用 `PYTHON_BIN` 环境变量，
> 未设时回落 `shiyu` 解释器。

建表在启动钩子里自动完成（`core/app_lifecycle.py`，幂等）。

### 4.2 容器部署

```bash
docker compose up -d          # mysql + app
docker compose logs -f app
```

### 4.3 冒烟

```bash
curl -sS http://127.0.0.1:8000/health
curl -sS 'http://127.0.0.1:8000/health?deep=1'   # 附带 MySQL / InfluxDB 探测
```

---

## 5. 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `CC_DB_HOST` / `CC_DB_PORT` | `127.0.0.1` / `3309` | MySQL |
| `CC_DB_USER` / `CC_DB_PASSWORD` / `CC_DB_NAME` | `root` / `123456` / `changcheng_plc` | |
| `CC_INFLUXDB_URL` / `_ORG` / `_BUCKET` / `_TOKEN` | — / `shiyu` / `changcheng_line_ts` / **必填** | 时序库 |
| `LLM_MODEL` / `LLM_BASE_URL` / `LLM_API_KEY` | `deepseek-v4-flash` / DeepSeek / **必填** | |
| `CC_HOST` / `CC_PORT` | `0.0.0.0` / `8000` | |
| `CC_MYSQL_PORT` / `CC_APP_PORT` | `3309` / `8000` | 仅 docker compose 用 |
| `CC_LOG_LEVEL` | `INFO` | |
| `PUBLIC_BASE_URL` | 空 | 附件/产物 `url` 前缀；空时依次回落 `X-Forwarded-*` → `request.base_url` |
| `PYTHON_BIN` | `/root/anaconda3/envs/shiyu/bin/python` | 服务主进程解释器（**必须 3.12**） |
| `PY_BIN_DIR` | 当前解释器目录 | 技能子进程裸 `python` 解析 |

> `CC_MYSQL_PORT` / `CC_APP_PORT` 必须带 `CC_` 前缀：本机 shell 里已有别的项目
> 导出的 `MYSQL_PORT` / `APP_PORT`，docker compose 会优先读 shell 环境而忽略 `.env`。

---

## 6. 数据与时序底座

- **InfluxDB 2.1.1**，org `shiyu`，bucket `changcheng_line_ts`（365 天保留 / 168h shard），
  预聚合 `changcheng_line_ts_1m`（1095 天）。
- measurement 恒为 `equipment_ts`；`deviceId` / `paramCode` 是 **tag**，
  `_field` 恒为 `paramValue`。
- 当前数据范围：**2026-08-01 一天**（00:00:01 → 23:59:58），因此趋势类接口在
  跨日窗口会返回 `insufficient_history`，这是预期行为。
- `equipment_status` / `equipment_alarm` 两张 measurement 为 0 行 ⇒ 运行状态与
  告警代码的富化暂无数据源，接口返回 `UNKNOWN`，不臆造。

### 分层约束（改代码前请先读）

1. **唯一 Flux 出口** = `skills/_shared/cc_db.py` / `cc_influx_client.py`。
   `core/ts_source.py` 只做取数编排与结果整形，**不拼 Flux**。
2. **唯一统计口径** = `skills/cc-spc/scripts/_spc.py`。
   `quality_control/*` 是薄封装，不得出现第二套实现。
3. **唯一阈值来源** = `conf/cc_thresholds.json`。
4. **唯一可写规格限** = `conf/cc_spec_limits.json`；`dict/` 三件套只读。
5. `bin/` 保持为空；时序相关 Python 只放 `mqtt_project/` 与 `skills/*/scripts/`。

### 建表约束（改 DDL 前请先读）

1. 审计/用量类表的时间戳必须写成
   `TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)`：
   可空且无默认值的时间戳会让 `INSERT` 静默写出 `NULL` 行，后续按时间聚合全部丢数据。
2. MySQL 的 `ONLY_FULL_GROUP_BY` 已开启：`SELECT` 与 `GROUP BY` 里的表达式
   **必须字面一致**（`DATE(created_at)` 和 `DATE_FORMAT(created_at,'%Y-%m-%d')`
   算两个不同表达式，会直接报错），不要依赖「等价但不同」的写法。
3. `core.config_manager.get_connection()` 返回的是**非自动提交**的 pymysql 连接，
   手工 DML 必须自己 `conn.commit()`，否则连接关闭时静默回滚。

---

## 7. 接口文档

| 文档 | 内容 |
|---|---|
| `api_docs/chat_api.md` | `POST /chat`、`POST /chat/stream` 与 13 类固定 SSE 事件（+ 条件事件 `reasoning`）契约；`conclusion_status` 为服务端诊断字段 |
| `api_docs/usage_api.md` | `/api/usage/*` token 用量与成本（7 个端点） |
| `api_docs/ai_efficiency_api.md` | `/api/ai-efficiency/*` 人效价值折算（10 个端点） |
| `api_docs/ts_api.md` | `/api/ts/*` 设备 / 点位 / 时序取数（13 个端点） |
| `api_docs/quality_spc_api.md` | `/api/quality/spc/*` 控制图与判异规则（7 个端点） |
| `api_docs/capability_api.md` | `/api/quality/capability/*` CPK/CMK + `/overview` + `/storage`（8 个端点） |
| `api_docs/spec_limits_api.md` | `/api/quality/specifications/*` 规范限 CRUD 与覆盖率（6 个端点） |
| `api_docs/conversation_api.md` | `/conversations` 归档读写（5 个端点） |
| `api_docs/chat_portal_api.md` | `/api/portal/*`、`/api/chat/{upload,files}` 附件与门户状态（5 个端点） |
| `api_docs/report_download_frontend.md` | 产物交付链路：`artifacts` 契约、`/download`、前端下载/预览实现 |

在线文档：`http://<host>:8000/docs`（共 74 个 operation，与
`tests/test_api_smoke.py` 的覆盖对账一一对应）

> 全部接口的时间参数统一走 `core/ts_source.resolve_range`：
> 纯日期 `end` 自动补当天 `23:59:59`，`start >= end` 返回 `400 bad_time_range`。
> 详见 `api_docs/ts_api.md` §1.1。

---

## 8. 安全约定

- **不硬编码任何密钥**：`config/llm_config.json` 的 `api_key` 留空，由 `LLM_API_KEY` 注入。
- 所有涉及 token 的日志与异常回显统一过 `skills/_shared/cc_env.py::redact()`。
- `/download` 只允许 `core/paths.py::DOWNLOAD_ALLOWED_EXTS` 内的后缀，
  且解析后的真实路径必须落在 `DOWNLOAD_ROOTS` 之内（防路径穿越）。

---

## 9. 技能层自检（改完技能/文档必跑）

| 命令 | 作用 | 期望 |
|---|---|---|
| `python3 skills/_shared/check_skills.py --check-references` | 复刻 `SkillsMiddleware` 解析 frontmatter；顺带核对 `references/sources/` 副本与其 `sources.manifest.json` 的 sha256/字节数 | `技能 15 个 \| ERROR 0 \| WARN 0`、`13 个技能 / 89 份副本` |
| `python3 skills/_shared/cc_docsync.py --check --all` | 核对镜像副本与真源 `md_docs/md`（`STALE` / `LOCAL_EDIT` / `EXTRA_FILE`） | 退出码 0 |
| `python3 tests/test_process_spec.py` | 文档证据层验收：`parse_limit` 语义、`doc_lint` 42 条基线、CLI 退出码、规范限候选闸门、导入器不写 `conf/cc_spec_limits.json` | `断言 52 条 \| 失败 0` |
| `python3 tests/test_docs_sync.py` | 分发层验收：配置合法、89 份副本逐字节等于真源、manifest 自洽、`_index.md` 齐全 | `断言 29 条 \| 失败 0` |
| `python3 tests/test_answer_policy.py` | 最终答案清理：旧版来源声明/免责声明/状态行/标记块清理；结论状态解析 | `断言 33 条 \| 失败 0` |
| `python3 tests/test_conclusion_guard.py` | 运行时结论证据：技能失败、spec_missing、样本不足、空结果、守卫全 skip、capability_all、`bad_argument` 不触发 | `断言 36 条 \| 失败 0` |
| `python3 tests/test_prompt_assembly.py` | Prompt 装配：主 Agent 无旧版免责声明提示、附件优先 skill/指令、执行型子 Agent 极简状态协议 | `断言 103 条 \| 失败 0`（需 shiyu 解释器） |
| `python3 tests/test_api_smoke.py` | 74 个 operation 的接口冒烟（`CC_TEST_BASE` 指向实际端口；对话接口加 `--with-chat`） | 全通过 |

> 两道「副本 == 真源」的检查是刻意的分工：`check_skills.py` 比「副本 vs 自己
> 的 manifest」，`cc_docsync.py` 比「manifest vs 真源」，两边都过才等价。只跑
> 一个都可能漏掉就地改副本的情况。

