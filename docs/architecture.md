# 架构说明

## 1. 一句话

**FastAPI 组合根 + Deep Agents 编排器 + 确定性工具/技能 + 只读数据库。**
LLM 负责"选什么"，代码负责"怎么算"，数据库负责"不许改"。

```
                ┌───────────────────────── FastAPI (server.py) ─────────────────────────┐
浏览器/脚本 ──▶ │ /chat/stream /api/v1/live  /api/v1/tools  /api/v1/data  /api/v1/queries │
                └───────┬──────────────────────────────┬──────────────────────────────┘
                        │ 对话                          │ 确定性
                        ▼                              ▼
              core/chat_runtime (SSE)        services/tool_service
                        │                              │
                        ▼                              ▼
              core/agent_factory ──▶ deepagents   subagents/tools/* (50)
                        │                              │
        ┌───────────────┼───────────────┐              ├── subagents/core/sql_guard ─▶ SQL Server（mes_ro，只读）
        ▼               ▼               ▼              └── core/skill_bridge ─▶ skills/*/scripts（子进程）
   SkillsMiddleware  ToolBudget   TaskMiddleware
   （skills/ SKILL.md）（预算/去重）   （36 子代理）
```

## 2. 分层职责（谁能改什么）

| 层 | 目录 | 职责 | 禁止 |
|---|---|---|---|
| 组合根 | `server.py` | dotenv → 日志 → CORS/GZip → 异常映射 → 路由 → 装配 agent | 写业务逻辑 |
| 运行时 | `core/` | 路径、配置、错误码、缓存、生命周期、SSE、装配 | 依赖 `routes/` 或 `subagents/` 的具体业务 |
| 服务门面 | `services/tool_service.py` | 工具白名单调用、参数校验、异常收敛 | 直接连库 |
| HTTP | `routes/` | 参数解析、信封、错误码 | 写 SQL、拼业务口径 |
| 领域 | `subagents/` | 36 个子代理 + 50 个工具 + 编排器提示词 | 引入 HTTP 框架 |
| 能力 | `skills/` | SOP 提示词与可执行脚本（自带 CLI） | 依赖项目内部 import 以外的东西 |

依赖方向单向：`routes → services → subagents → core.paths`。反向依赖会被测试发现。

## 3. 关键设计决策

### 3.1 为什么既有"工具"又有"技能"

| | 工具（`subagents/tools`） | 技能（`skills/`） |
|---|---|---|
| 形态 | 进程内 Python 函数 | 目录 + `SKILL.md`，可选 `scripts/*.py` |
| 给谁用 | 模型直接 `tool_call` | 模型**逐步阅读**，或由 `run_mes_skill` 执行 |
| 适合 | 短、确定、可缓存（查字典、构造 SQL） | 长、多步、需要完整 SOP（追溯、根因、Cpk 报告） |
| 暴露方式 | `TOOL_REGISTRY` | `SkillsMiddleware`（渐进披露）+ `run_mes_skill` |

**渐进披露的真实收益**：26 份技能正文约 10 万字符，全塞进系统提示词会爆 token；
`SkillsMiddleware` 只把"一行摘要"放进去，模型需要时才读全文。

### 3.2 子代理不继承父级 middleware / skills

Deep Agents 的已知行为：`SubAgent` 规格是**独立**的图节点，父代理的 `middleware`
和 `skills` 不会传下去。因此 `subagents/registry.load_subagents()` 对每个子代理：

* 显式追加 `ToolBudgetMiddleware(max_calls=10, max_repeats=2, max_output_chars=40_000)`；
* 把 `skills: True` 翻译成 `[str(paths.SKILL_BASE_DIR)]`（而不是布尔值）；
* 工具从 `TOOL_REGISTRY` 解析成真实 `BaseTool` 对象。

`tests/test_registry.py::test_each_subagent_is_runnable` 守住这条契约。

### 3.3 预算中间件的两级预算

* 主代理：20 次工具调用 / 同参最多 2 次；
* 子代理：10 次（子代理任务更窄，预算更小）。

`ToolBudgetMiddleware` 从 `state.messages` 里数当前**回合**的调用，因此多轮对话不会累积。
`tests/test_sop_flow.py::test_agent_tool_budget_blocks_a_loop` 用一个"永远要求调工具"的假模型验证它会中止。

### 3.4 失败降级，而不是启动失败

`server._build_agent()` 外层 `try/except`：装配失败就把 `agent_error` 记进
`core.app_runtime`，`/health` 如实报告 `agent.ready=false`，只有 `/chat*` 返回
`503 / 50302`。这样**没配 key 也能跑全部确定性接口**（这也是默认测试环境的前提）。

### 3.5 SSE 只用一个事件类型通道

`core/chat_runtime.stream_answer` 把 `astream_events(v2)` 规范化成 13 种事件，全部放在
JSON 的 `type` 字段里（不写 `event:` 行），前端只需一个 `onmessage`。

三条容易踩的坑，代码里已经处理：

1. `run_id` 是**节点级**而不是调用级 —— 同一节点的多个工具共用一个 `run_id`，
   因此工具开始/结束按 **名字 + 到达顺序** 配对（`_Pending` 队列）；
2. `on_chat_model_start` 在真实 API 调用**之前**触发 —— 所以先推 `running` 步，
   等下一个事件再结算 `duration_ms`；
3. 子代理以 `task` 工具出现，用 `on_chain_start/end` 里 `name` 的 `mes-` 前缀识别。

## 4. 安全边界（三层）

| 层 | 机制 | 拦住什么 |
|---|---|---|
| 提示词 | 编排器与子代理提示词明确"只读""不执行 DDL" | 模型意图 |
| 应用 | `validate_mes_sql` / `_guard`（`REJECT_PREFIXES` → `403 / 40301`） | 单条非 SELECT、未知表、注入片段 |
| 数据库 | `mes_ro`：`db_datareader` + `DENY INSERT/UPDATE/DELETE/ALTER/EXECUTE...` | 任何漏网的写操作 |

`tests/test_db_live.py::test_readonly_account_cannot_write` 与
`tests/test_routes_contract.py` 的错误码用例分别守住后两层。

## 5. 字典资产单源（`data_dict.json`）

`subagents/assets/data_dict.json` 与 `skills/fmg-mes-dict/assets/data_dict.json`
必须**逐字节相同**（`tools/build_data_dict_from_db.py` 从线上 153 表元数据生成，`--check` 只校验；`tools/build_data_dict.py` 仅用于 92 表历史 HTML 字典的离线重建）。
两份是因为两个消费方各自打包，无法共享相对路径；重复靠测试消灭，而不是靠约定。

## 6. 扩展点

| 想加什么 | 加在哪 | 还要改什么 |
|---|---|---|
| 新工具 | `subagents/tools/*.py` + `TOOL_REGISTRY` | 子代理提示词里列出 `` `tool` `` |
| 新子代理 | `subagents/agents/mes-xxx/{agent.py, prompt.md}` | 目录名 = `name`，描述 ≥30 字，提示词 ≥800 字 |
| 新技能 | `skills/fmg-mes-xxx/SKILL.md`（+ `scripts/`） | 有脚本就要 `entry:` frontmatter |
| 新接口 | `routes/api_v1/xxx.py` | 在 `REQUIRED_ENDPOINTS` 登记（契约测试会检查 OpenAPI） |
| 新错误码 | `core/api_errors.ErrorCode` | `code_to_http` 映射 |
