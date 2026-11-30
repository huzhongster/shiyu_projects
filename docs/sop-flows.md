# SOP 流程

本文记录**跑得通**的流程，每条命令都已在 `shiyu` 环境验证。

## 0. 三种触发方式

| 触发 | 入口 | 适用 |
|---|---|---|
| 对话 | `POST /chat/stream` → 编排器选子代理 | 开放问题（"这包为什么 NG"） |
| HTTP | `/api/v1/*` 确定性端点 | 前端固定交互、批量、离线 |
| CLI | `python skills/<name>/scripts/<entry>` | 运维排查、CI 校验 |

三条路径最终都落到同一批**工具函数**，因此口径不会分叉。

---

## 1. 技能执行 SOP（`run_mes_skill`）

```
模型决定 → run_mes_skill(skill, argv)
        → core.skill_bridge.run_skill
            ├─ 解析 skills/<name>/SKILL.md 的 entry
            ├─ 子进程执行（env: FMGMES_DICT / PYTHONIOENCODING / PYTHONPATH）
            └─ 返回信封 {ok, kind, duration_ms, stdout, stderr, message}
```

`kind` 的取值收敛了所有失败形态，不会把异常抛进 agent：

| kind | 含义 | HTTP 层 |
|---|---|---|
| `ok` | 正常返回 | 200 |
| `unknown_skill` | 技能名不存在 | `400 / 40005` |
| `no_script` / `guidance_only` | SOP-only 技能，无脚本可跑 | `422 / 42201` |
| `bad_input` | argv 不合法 | `422 / 42201` |
| `timeout` | 超时被杀 | 200（信封 `ok=false`，agent 可重试） |
| `exec_error` / `skill_failed` | 崩溃或非零退出 | 200（同上） |

### 四个可执行技能（实测）

```bash
# 1) 字典母技能：统计 + 检索 + 结构导出
python skills/fmg-mes-dict/scripts/mes.py stats
python skills/fmg-mes-dict/scripts/mes.py search 扭矩
python skills/fmg-mes-dict/scripts/mes.py table Pack_BatteryScrew

# 2) 看板需求包：产出可直接打开的 HTML 骨架
python skills/fmg-mes-dashboard/scripts/dashboard.py --domain quality -o reports/dashboard_quality.html

# 3) 代码骨架：按字典生成实体类 / 仓储 / 控制器 / Vue 表单
python skills/fmg-mes-scaffold/scripts/scaffold.py Pack_TestEOL --part entity

# 4) SQL 审查：从 stdin 读 SQL，输出按严重度排序的问题清单
echo "SELECT * FROM Pack_TestEOL WHERE IsDeleted = 0" | python skills/fmg-mes-sql-review/scripts/sql_review.py
```

> `sql_review.py` 从 **stdin** 读 SQL，所以先 `echo`/管道；HTTP 层用 `stdin_text` 字段传。

自动校验：

```bash
python skills/_shared/check_skills.py --strict   # 契约：路径、entry、表名真实性
python skills/_shared/selftest.py                # 4 个技能的真实执行 + 无残留文件
```

---

## 2. 对话 SOP（编排器 → 子代理）

```mermaid
sequenceDiagram
    participant U as 用户
    participant O as 编排器
    participant S as 子代理(36)
    participant T as 工具(50)
    participant D as SQL Server(mes_ro)
    U->>O: 这批电池包 EOL 为什么掉了
    O->>O: 读 subagents 目录（一行一代理）
    O->>S: task（mes-test-quality-analyst）
    S->>T: build_fpy_query + run_readonly_sql
    T->>D: 单条 SELECT
    D-->>T: 行
    T-->>S: Markdown 表 + 口径说明
    S-->>O: 结论 + 分层明细
    O-->>U: SSE 流：step → tool_start/end → token → done
```

路由规则写在 `subagents/orchestrator_prompt.md`（含 `{{SUBAGENT_CATALOG}}` 占位符），
`build_system_prompt()` 在装配时注入目录。`tests/test_sop_flow.py` 断言：

* 目录里每个子代理名都出现在提示词中；
* 每个子代理提示词都列出了自己工具的 `` `tool` ``；
* 真图能跑完 `LLM → tools → LLM` 循环。

### SSE 事件时序（前端契约）

```mermaid
sequenceDiagram
    participant C as 前端
    participant R as /chat/stream
    C->>R: POST {message, thread_id}
    R-->>C: start
    R-->>C: step(running, llm-1)
    R-->>C: tool_start(step 与名字), step(running)
    R-->>C: tool_end(同一 step_id, ok), step(done)
    R-->>C: step(done, llm-1)
    R-->>C: token × N
    R-->>C: usage?
    R-->>C: message(全文) → done(chars)
```

心跳：15 s 无事件推 `heartbeat`（`X-Accel-Buffering: no`，不被反代缓冲）。

---

## 3. 确定性取数 SOP（工具层四步）

> `/api/v1/sql/*` 与 `/api/v1/dict/*` 已随页面下线，四步改走**工具层**
> （`GET|POST /api/v1/tools/{name}`）。同一套函数也是 agent 的取数通道。

```bash
# ① 构造 SELECT
curl -s localhost:8021/api/v1/tools/build_mes_select -H 'content-type: application/json' \
     -d '{"table":"Pack_BatteryScrew","columns":"BatteryPackCode,Torque","top":5}'
# ② 静态校验（只读策略 + 真实表/列）
curl -s localhost:8021/api/v1/tools/validate_mes_sql -H 'content-type: application/json' \
     -d '{"sql":"SELECT TOP 5 * FROM Pack_BatteryScrew"}'
# ③ 规则审查（软删除、口径、索引列套函数…）
curl -s localhost:8021/api/v1/tools/review_mes_sql -H 'content-type: application/json' \
     -d '{"sql":"SELECT * FROM Pack_BatteryScrew WHERE Torque > 1"}'
# ④ 只读执行
curl -s localhost:8021/api/v1/tools/run_readonly_sql -H 'content-type: application/json' \
     -d '{"sql":"SELECT TOP 3 BatteryPackCode FROM Pack_BatteryPackInfo","max_rows":3}'
```

**拒答语义**：工具函数返回中文拒答文本（agent 要读得懂）；页面侧的
`/api/v1/data/query` / `/api/v1/data/export` 走同一套只读守卫，遇到非 SELECT
直接 `403 / 40301`，不是 `200 + 报错文本`（后者会让前端误判成功）。

---

## 4. 领域 SOP 样例

### 4.1 追溯（条码 → 履历）

```bash
curl -s localhost:8021/api/v1/trace/pack -H 'content-type: application/json' \
     -d '{"code":"MOCK-CODE-000001"}'
```

产出的是**一组编号 SQL**（正向：电芯/物料/工艺参数/测试；反向：物料批次流向了哪些包），
而不是执行结果 —— 追溯往往跨十几张表，交给使用者按步执行更可控。

### 4.2 质量 FPY

```bash
curl -s localhost:8021/api/v1/quality/fpy -H 'content-type: application/json' \
     -d '{"test_table":"Pack_TestEOL"}'
```

口径要点：按**电池包首次**测试事件算直通率，区分正常/返修/返修后数据。

### 4.3 改表影响面（只生成，不执行）

```bash
curl -s localhost:8021/api/v1/ddl/impact -H 'content-type: application/json' \
     -d '{"table":"Pack_BatteryScrew","column":"Torque"}'
curl -s localhost:8021/api/v1/ddl/migration -H 'content-type: application/json' \
     -d '{"table":"Pack_BatteryScrew","change":"add column Remark2"}'
```

响应带 `warning`：脚本仅用于评审，禁止在生产库直接执行。

---

## 5. 自检与回归

```bash
python -m subagents.selftest --skills --db   # 6 项：字典/注册表/工具/技能/DB/装配
python -m pytest                             # 146 passed, 1 skipped（离线，`-m llm` 默认排除）
python -m pytest -m db                       # 4 passed（真实只读库）
python -m pytest -m llm                      # 3 passed（真实 LLM，需 .env 里的 key）
python tools/sqlserver_mirror.py --check     # 建库脚本与真实库的一致性（只查不改）
```

`subagents.selftest` 就是**SOP 的守门人**：它按顺序验证"字典一致 → 子代理可用 →
工具齐全 → 技能能跑 → 库能读 → 图能装配"，任何一环断了都会直接报出来。
