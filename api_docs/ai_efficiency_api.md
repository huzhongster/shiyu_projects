# AI 人效价值接口 `/api/ai-efficiency/*`

> 数据源：MySQL `changcheng_plc` 的 `ai_efficiency_record`（逐事件明细）与
> `ai_efficiency_daily`（多维预聚合）。实现：`routes/ai_efficiency_routes.py`
> + `ai_efficiency/{models,repo}.py`。系数与单价：`config/ai_efficiency_config.json`。

回答一个问题：**「这些 AI 会话替代了多少人工工时，折合多少钱」**。10 个只读接口，全部 `GET`。

---

## 0. 核算口径（先看这一节）

```
saved_hours = ai_elapsed_ms / 3_600_000 × multiplier
saved_value = saved_hours × hourly_rate
```

| 概念 | 含义 |
|---|---|
| `ai_elapsed_ms` | AI 实际耗时（不是人工耗时） |
| `multiplier` | 效率倍率：这类问题人工做要花的工时 ÷ AI 耗时 |
| `hourly_rate` | 该分析类型的工时单价（元/小时） |
| `capped` | `saved_hours` 是否被 `max_saved_hours`（默认 40 h）截断 |

**倍率键的优先级**（`multiplier_key` 会标出实际用了哪一级）：

1. `skill:<技能名>` —— 事件带技能时（如 `skill:cc-spc` = 40）
2. `intent:<意图名>` —— 事件带意图时（如 `intent:rca_analysis` = 60）
3. `endpoint:<路径>` —— 如 `endpoint:/chat` = 10
4. `default` —— 兜底 10

**工时单价键的优先级**同构：`intent:<意图>` → `default_hourly_rate`。
`rate_key` 字段标出实际使用的键。

### 什么事件会被记录

| `source_type` | 产生位置 |
|---|---|
| `conversation` | `POST /chat`、`POST /chat/stream`（每次请求一条） |
| `tool` | 工具侧显式记分（当前链路未启用） |
| `skill` | 技能脚本侧显式记分 |
| `report` | 报告生成侧显式记分 |

触发门槛：`ai_elapsed_ms >= min_elapsed_ms`（默认 3000 ms）。
低于门槛的「一句话闲聊」不计入，避免虚增。

### 去重（重要，报表对不上时先看这里）

`aggregation.dedupe_tool_under_conversation = true` 时，
**同一会话下由该会话派生出来的工具/技能事件不计入总量**（避免重复计功）。
响应里恒带 `dedupe_tool_under_conversation` 字段说明当前口径。

因此：**`/by-skill` 的结果不能与 `/summary` 相加**（`/by-skill` 刻意保留全部明细，
并在响应里用 `note` 提示这一点）。

### 默认倍率与工时单价（`config/ai_efficiency_config.json`）

| intent | 倍率 | 工时单价（元/h） |
|---|---|---|
| `general_chat` | 10 | 80 |
| `ts_query` | 15 | 70 |
| `capability_analysis` | 40 | 120 |
| `rca_analysis` | 60 | 120 |
| `report_generation` | 50 | 120 |
| `spc_control` | 40 | 120 |
| `shift_analysis` | 40 | 110 |
| `data_quality` | 45 | 110 |
| `influxdb_operation` | 25 | 90 |

技能倍率：`cc-rca` 60、`cc-anomaly-detection` 45、`cc-data-quality` 45、
`cc-cycle-time` 40、`cc-spc` 40、`cc-shift-analysis` 40、`cc-diecast-domain` 35、
`cc-influxdb-skill` 25、`cc-point-catalog` 20。

入口倍率：`/chat` 10、`/chat/stream` 10、`/recommended_questions` 3。

`skill_blacklist`（`cc-influxdb-skill` / `cc-point-catalog` / `query_rewriter` /
`query_complexity_classifier`）内的技能**不产生**人效记录 —— 它们是内部编排手段，
不是交付价值。

---

## 1. 通用约定

- 响应信封：`{"success": true, "data": …, "start_date": ..., "end_date": ..., "currency": "CNY", "dedupe_tool_under_conversation": true}`
- 日期为 `YYYY-MM-DD`，默认窗口**近 30 天**（含今日）。
- 跨度上限 `_MAX_SPAN_DAYS = 366 × 3 = 1098` 天。
- `start_date > end_date` → 400 `start_date 不能晚于 end_date`。
- `user_id` 全部接口可用；本项目无用户体系 ⇒ 恒为匿名。

---

## 2. `GET /summary` — 总量汇总

| 参数 | 默认 |
|---|---|
| `start_date` / `end_date` | 近 30 天 |
| `user_id` | — |

```json
{ "success": true,
  "data": {
    "total_events": 4,
    "total_ai_elapsed_ms": 18056.0,
    "total_ai_hours": 0.005,
    "total_saved_hours": 0.136,
    "total_saved_value": 14.38,
    "avg_multiplier": 27.1156,
    "currency": "CNY",
    "start_date": "2026-10-06", "end_date": "2026-11-04"
  } }
```

- `total_ai_hours` = `total_ai_elapsed_ms / 3600000`（AI 侧耗时，小时）
- `avg_multiplier` = `total_saved_hours / total_ai_hours`（加权平均倍率）

## 3. `GET /overview` — 一次取全

| 参数 | 默认 |
|---|---|
| `start_date` / `end_date` | 近 30 天 |
| `user_id` | — |
| `top` | 10（各维度条数，1～100） |

`data` = `{ summary: {…}, by_intent: […], by_skill: […] }`，字段同 `/summary`、
`/by-intent`、`/by-skill`。前端首页建议只用这一个接口。

## 4. `GET /timeline` — 趋势

| 参数 | 默认 | 说明 |
|---|---|---|
| `start_date` / `end_date` | 近 30 天 | |
| `granularity` | `day` | `day` \| `week` \| `month`（**没有 hour**，其它值 422） |
| `user_id` | — | |

`data[]`：`{ "period": "2026-11-04", "event_count": 4, "ai_elapsed_ms": 18056.0, "saved_hours": 0.136, "saved_value": 14.38 }`

## 5. `GET /by-intent` — 按分析类型下钻

| 参数 | 默认 |
|---|---|
| `start_date` / `end_date` | 近 30 天 |
| `limit` | 50（1～500） |
| `user_id` | — |

`data[]`：`{ "dimension_value": "capability_analysis", "event_count": 2, "ai_elapsed_ms": 8750.0, "saved_hours": 0.0972, "saved_value": 11.67 }`

`dimension_value` 取值 = `tools/intent.py` 的 9 类意图，与配置 `multipliers.by_intent`
的键**必须一致**（启动时校验）。

## 6. `GET /by-skill` — 按技能下钻

参数同 `/by-intent`。`dimension_value` 为技能名（`cc-spc` 等）。

> ⚠️ 该维度是**全部技能调用明细**，独立于总量口径；去重开启时不可与 `/summary`
> 相加（响应带 `note` 说明）。

## 7. `GET /by-source` — 按来源下钻

参数同 `/by-intent`。`dimension_value ∈ {conversation, tool, skill, report}`。

```json
{ "dimension_value": "conversation", "event_count": 4, "ai_elapsed_ms": 18056.0,
  "saved_hours": 0.136, "saved_value": 14.38 }
```

## 8. `GET /by-user` — Top 用户排行

| 参数 | 默认 |
|---|---|
| `start_date` / `end_date` | 近 30 天 |
| `limit` | 50（1～500） |
| （无 `user_id`） | 排行本身即是跨用户 |

```json
{ "user_id": 0, "username": "匿名用户", "event_count": 4,
  "ai_elapsed_ms": 18056.0, "saved_hours": 0.136, "saved_value": 14.38, "is_anonymous": true }
```

## 9. `GET /records` — 明细分页审计

| 参数 | 默认 | 说明 |
|---|---|---|
| `start_date` / `end_date` | 不限 | 含当天 |
| `user_id` | — | |
| `source_type` | — | `conversation` \| `tool` \| `skill` \| `report` |
| `skill_name` | — | 技能名精确匹配 |
| `intent` | — | 意图名精确匹配 |
| `thread_id` | — | 会话线程 |
| `page` / `page_size` | 1 / 20 | `page_size` 1～200 |
| `order_by` | `created_at` | |
| `order_desc` | `true` | |

响应：`{ "success": true, "items": [...], "data": [...], "total": 4, "page": 1, "page_size": 2, "pages": 2 }`
（`items` 与 `data` 内容相同，`data` 为兼容别名）

单条记录：

```json
{
  "id": 9,
  "event_id": "a45985b8-…",
  "source_type": "conversation",
  "user_id": null, "username": null,
  "endpoint": "/chat",
  "intent": "capability_analysis",
  "skill_name": null,
  "thread_id": "ecc4a4fe-…",
  "request_id": "9cb75395-…",
  "ai_elapsed_ms": 5038.58,
  "multiplier": 40.0, "multiplier_key": "intent:capability_analysis",
  "hourly_rate": 120.0,
  "saved_hours": 0.056, "saved_value": 6.72, "currency": "CNY",
  "capped": false, "status": "ok",
  "metadata_json": { "model": "deepseek-v4-flash", "skills": [], "llm_call_count": 2 },
  "created_at": "2026-11-04 12:43:35.232000"
}
```

## 10. `GET /conversation/{thread_id}` — 按会话汇总

无查询参数。返回该 `thread_id` 下所有人效事件的合计，用于「历史会话列表」里
直接显示「本会话为你节省了 X 小时 / Y 元」。`thread_id` 为空 → 400。

## 11. `GET /config` — 核算配置

```json
{ "success": true, "enabled": true,
  "data": {
    "enabled": true, "currency": "CNY",
    "default_multiplier": 10.0, "min_elapsed_ms": 3000.0, "max_saved_hours": 40.0,
    "multipliers": { "default": 10.0, "by_intent": {...}, "by_endpoint": {...}, "by_skill": {...} },
    "labor_rate": { "currency": "CNY", "default_hourly_rate": 80.0, "rates": {...} },
    "skill_whitelist": ["cc-rca", …], "skill_blacklist": ["cc-influxdb-skill", …],
    "dedupe_tool_under_conversation": true,
    "formula": "saved_hours = ai_elapsed_ms / 3600000 * multiplier; saved_value = saved_hours * hourly_rate"
  } }
```

前端做「口径说明」弹窗时直接展示 `data.formula`，避免文案与配置漂移。

---

## 12. 写入侧说明

`ai_efficiency_record` 在每次对话请求收尾时由 `core/usage_runtime.py::_finalize_usage_tracking`
写入（**与 token 用量同一个事务点**），随后 UPSERT `ai_efficiency_daily` 的四个维度：

| `dimension` | `dimension_value` |
|---|---|
| `all` | `__total__` |
| `intent` | 意图名 |
| `skill` | 技能名 |
| `source` | `source_type` |

日聚合表字段：`stat_date, user_id, dimension, dimension_value, event_count,
total_elapsed_ms, total_saved_hours, total_saved_value, currency, updated_at`。

> DDL 约束（踩过坑）：`ai_efficiency_record.created_at` 必须
> `DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)`，
> `updated_at` 必须 `NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP`。
> 可空且无默认值会静默写进 `NULL`，导致所有按日期过滤的查询返回空。

---

## 13. 错误码

| HTTP | 场景 |
|---|---|
| `400` | 日期格式错 / `start_date > end_date` / 跨度超 1098 天 / `thread_id` 为空 |
| `422` | `granularity`、`source_type`、`page_size` 等枚举或范围校验失败 |
| `500` | 查询失败（`detail` 含原因） |
