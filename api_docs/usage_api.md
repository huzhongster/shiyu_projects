# token 用量接口 `/api/usage/*`

> 数据源：MySQL `changcheng_plc` 的 `llm_usage_log`（逐请求明细）与
> `llm_usage_daily`（按天聚合）。实现：`routes/usage_routes.py` + `core/usage_store.py`。
> 单价来源：`config/llm_config.json` → `pricing`。

7 个只读接口，全部 `GET`。金额为**估算值**（按单价表计算），不是账单。

---

## 0. 通用约定

### 0.1 响应信封

```json
{ "success": true, "data": …, "start_date": "2026-10-06", "end_date": "2026-11-04" }
```

`/requests` 额外带分页字段：`total` / `page` / `page_size` / `total_pages`。
`/pricing` 无日期字段。

### 0.2 日期与时间

| 参数 | 格式 | 默认 |
|---|---|---|
| `start_date` / `end_date` | `YYYY-MM-DD` | 见各接口 |
| `start` / `end` | `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM:SS`（也接受 `T` 分隔） | — |

- **URL 里空格必须编码**：`end=2026-11-04%2023:59:59`，否则 400。
- 跨度上限 `_MAX_SPAN_DAYS = 366 × 2 = 732` 天，超限 400。
- `start_date > end_date` → 400 `start_date 不能晚于 end_date`。

### 0.3 用户过滤

`user_id` 对所有接口可用。本项目**无用户体系**，库里所有行 `user_id` 为 `NULL`，
报表里显示为「匿名用户」，`is_anonymous = true`。

### 0.4 金额结构（`cost`）

每条聚合行与每个明细节都带同一个 `cost` 结构：

```json
{
  "currency": "CNY",
  "prompt_cost": 0.082133,
  "completion_cost": 0.016576,
  "cache_discount": 0.288461,
  "total_cost": 0.098709,
  "pricing_key": "deepseek-v4-flash",
  "rates": { "prompt_per_million": 2.0, "completion_per_million": 8.0, "cache_hit_per_million": 0.2 }
}
```

| 字段 | 说明 |
|---|---|
| `prompt_cost` | 全部输入 token × 输入单价 |
| `completion_cost` | 全部输出 token × 输出单价 |
| `cache_discount` | 缓存命中节省的金额（**已作为优惠项**，不是额外费用） |
| `total_cost` | `prompt_cost − cache_discount + completion_cost` |
| `pricing_key` | 命中的单价条目名；`default` 表示未匹配到具体模型（多模型混算时常见） |
| `rates` | 该条目使用的三个单价（元/百万 token） |

> `pricing_key = "default"` 出现在**跨模型聚合**行上：聚合时无法为混合模型选一个单价，
> 因此统一用 `default` 重算。单请求明细行通常是具体模型名。

### 0.5 计价规则

`prompt_cost = prompt_tokens / 1e6 × prompt_per_million`，
`completion_cost = completion_tokens / 1e6 × completion_per_million`，
`cache_discount = cache_hit_tokens / 1e6 × (prompt_per_million − cache_hit_per_million)`。

默认单价（`config/llm_config.json`）：输入 **2.0**、输出 **8.0**、缓存命中 **0.2** 元/百万 token，
币种 `CNY`。

---

## 1. `GET /api/usage/daily` — 日用量

| 参数 | 默认 | 说明 |
|---|---|---|
| `start_date` | 今天 − 29 | |
| `end_date` | 今天 | |
| `user_id` | — | |

`data[]` 每行：

```json
{
  "stat_date": "2026-11-04",
  "request_count": 5, "success_count": 5, "error_count": 0,
  "llm_call_count": 9,
  "prompt_tokens": 185297, "completion_tokens": 2072, "total_tokens": 187369,
  "cache_hit_tokens": 160256, "cache_miss_tokens": 25041,
  "is_anonymous": false,
  "cost": { … }
}
```

> 注意 `llm_usage_daily` 表**没有** `cost_*` 列，费用是查询时按单价表实时算出来的。

## 2. `GET /api/usage/weekly` — 周用量（ISO 周）

参数同 `/daily`，默认窗口**近 8 周**。`stat_date` 为该周的周一。

## 3. `GET /api/usage/monthly` — 月用量

参数同 `/daily`，默认窗口**近 12 个月**。`stat_date` 为该月 1 日。

## 4. `GET /api/usage/custom` — 自定义窗口

| 参数 | 必填 | 说明 |
|---|---|---|
| `start` | ✅ | 窗口起点 |
| `end` | ✅ | 窗口终点，**必须严格晚于** `start`（同值 400 `start 必须早于 end`） |
| `granularity` | — | `hour` \| `day` \| `week` \| `month`，默认 `day`；其它值 422 |
| `user_id` | — | |

`data[]` 每行：`period` + 与 `/daily` 相同的计数字段 + `cost`。

> 本接口走**明细表**实时分组，不像 `/daily` 那样读预聚合表；
> 刚发生的请求立刻可见。

```bash
# 今天的用量，按小时
curl -sS 'http://127.0.0.1:8000/api/usage/custom?start=2026-11-04&end=2026-11-04%2023:59:59&granularity=hour'
```

## 5. `GET /api/usage/summary` — 汇总 + Top 用户

| 参数 | 默认 | 说明 |
|---|---|---|
| `start_date` / `end_date` | 近 30 天 | |
| `top` | 10 | 1～100 |
| `user_id` | — | |

```json
{ "success": true,
  "data": {
    "totals": { "request_count": 5, …, "cost": { … } },
    "top_users": [ { "user_id": null, "username": "匿名用户", "request_count": 5, …, "cost": {…} } ]
  } }
```

`totals` 的计数字段与 `/daily` 行一致（不含 `stat_date`）。

## 6. `GET /api/usage/requests` — 逐请求明细（分页）

| 参数 | 默认 | 说明 |
|---|---|---|
| `user_id` | — | |
| `endpoint` | — | `/chat` 或 `/chat/stream` |
| `status` | — | `ok` \| `error`（其它值 422） |
| `start` / `end` | — | 时间窗，可都不传 |
| `page` | 1 | ≥ 1 |
| `page_size` | 20 | 1～200 |

`data[]` 每行（对应 `llm_usage_log` 一条）：

```json
{
  "id": 11,
  "request_id": "c40e8458-…",
  "user_id": null, "username": null,
  "endpoint": "/chat/stream",
  "model": "deepseek-v4-flash",
  "thread_id": "4d908b96-…",
  "intent": "capability_analysis",
  "llm_call_count": 1,
  "prompt_tokens": 19950, "completion_tokens": 100, "total_tokens": 20050,
  "cache_hit_tokens": 19584, "cache_miss_tokens": 366,
  "status": "ok", "error_msg": null,
  "elapsed_ms": 2037,
  "created_at": "2026-11-04 12:43:37",
  "is_anonymous": false,
  "cost": { … }
}
```

`request_id` / `thread_id` 可与 `/chat`、`/chat/stream` 响应中的同名字段对账。

## 7. `GET /api/usage/pricing` — 单价表

```json
{ "success": true,
  "data": {
    "currency": "CNY",
    "models": { "deepseek-v4-flash": { "prompt_per_million": 2.0,
                                      "completion_per_million": 8.0,
                                      "cache_hit_per_million": 0.2 } },
    "default": { … }
  } }
```

> 单价表是**文件配置**，改 `config/llm_config.json` 后立刻对后续查询生效
> （历史行不重算）。

---

## 8. 写入侧说明（不在本接口范围内）

明细由 `TokenUsageMiddleware` 在**模型侧**采集（不是模型自报），
由 `routes/chat_routes.py` 在请求结束时落库：

1. 写 `llm_usage_log`（一条请求一行，`status` 为 `ok`/`error`）；
2. UPSERT `llm_usage_daily`（按 `stat_date` 累加）；
3. 异常请求也会落库，`status='error'` + `error_msg`。

因此「用量为 0」只可能是两种原因：请求没走到模型，或模型中间件未挂载
（`core/llm_runtime.py::build_model_middlewares`）。

---

## 9. 错误码

| HTTP | 场景 |
|---|---|
| `400` | 日期格式错 / `start_date > end_date` / 跨度超 732 天 / `start` 不早于 `end` |
| `422` | `granularity`、`status`、`page_size` 等枚举/范围校验失败 |
| `500` | 查询失败（`detail` 含原因） |
