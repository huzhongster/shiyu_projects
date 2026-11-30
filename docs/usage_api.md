# Agent 用量 API（`/api/usage/*`）

服务默认 `http://127.0.0.1:8021`。前缀 `/api/usage`，共 7 个只读接口，
字段名与长城「Agent 用量」页面**逐个对齐** —— 前端代码可以整段搬，不需要适配层。

> 语义与口径看本篇；逐字段签名看自动生成的 [`api-reference.md`](api-reference.md)
> （tag `usage-v2`）。

## 1. 为什么不走 `{code, message, data}`

华翔 `/api/v1/*` 用的是 `{code, message, data}` 信封。这组接口**故意例外**，
照长城原样回：

```json
{ "success": true, "data": [ ], "total": 120, "page": 1, "page_size": 20,
  "pages": 6, "entrypoints": ["chat", "chat_sync"], "currency": "CNY" }
```

原因只有一条：长城的前端页面已经写好了 `res.success` / `res.total` / `res.entrypoints`，
保持同形就不用把 4 个页面逐行改成 `res.code === 0`。少一层适配就少一类字段错位。

错误响应仍由华翔全局处理器产出（`{code, message, data: null, error: {…}}`），
前端 `pickError()` 两套都能读，所以只判 `success` 的地方遇到错误也会走 catch。

## 2. 通用时间参数

| 参数 | 格式 | 默认 |
|---|---|---|
| `start_date` | `YYYY-MM-DD` | 见下表 |
| `end_date` | `YYYY-MM-DD` | 今天 |

- 对外**两端都含**；SQL 里是 `ts >= start AND ts < end + 1 天`（左闭右开，避免边界重复计数）；
- 单次跨度上限 **732 天**（两年），超了返回 `400 BAD_TIME_RANGE`；
- 区间反向（start > end）同样 `400`，不做静默交换 —— 静默换端点会让人以为「查了却没数据」。

| 接口 | 默认窗口 |
|---|---|
| `/summary` | 30 天 |
| `/daily` | 30 天 |
| `/weekly` | 56 天 |
| `/monthly` | 365 天 |
| `/custom` | 30 天 |
| `/requests` | 30 天 |

## 3. 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/usage/summary` | 三张 KPI + 按模型排行 |
| GET | `/api/usage/daily` | 按天 |
| GET | `/api/usage/weekly` | 按 ISO 周（`2026-W07`） |
| GET | `/api/usage/monthly` | 按月（`2026-02`） |
| GET | `/api/usage/custom?granularity=day\|week\|month` | 自定义粒度；未知值回落 `day` |
| GET | `/api/usage/requests` | 请求审计，新→旧，可分页 |
| GET | `/api/usage/pricing` | 计费规则 + 模型单价表 |

### 3.1 `/summary`

`data` 字段：

| 字段 | 含义 |
|---|---|
| `requests` / `ok_count` / `failed_count` | 请求数 / 成功 / 失败 |
| `llm_calls` / `tool_calls` | 模型调用与工具调用次数 |
| `prompt_tokens` / `completion_tokens` / `total_tokens` | token 三段用量 |
| `cache_hit_tokens` | 命中的缓存输入 token（`prompt_tokens` 的子集，不是额外量） |
| `elapsed_ms` | 窗口内耗时总和 |
| `avg_elapsed_ms` | `elapsed_ms / requests`，一位小数 |
| `cost` | 估算费用，6 位小数 |
| `success_rate` | `ok_count / requests`，0–1 四位小数（前端乘 100 显示） |
| `currency` | 币种，取自 `conf/usage_pricing.json` |
| `pricing_configured` | 单价是否已填（见第 5 节） |
| `days` | 窗口天数 |
| `by_model` | `[{model, …同上所有计数}]`，按 `total_tokens` 降序；模型名为空归到 `（未记录）` |

### 3.2 分桶接口（`/daily` `/weekly` `/monthly` `/custom`）

```json
{ "success": true, "granularity": "day", "currency": "CNY",
  "start_date": "2026-02-01", "end_date": "2026-03-02",
  "data": [ { "period": "2026-02-27", "requests": 12, "cost": 0.0412,
              "total_tokens": 18342, "success_rate": 0.9167 } ] }
```

- `period` 格式：日 `YYYY-MM-DD`、周 `YYYY-Www`、月 `YYYY-MM`；
- **缺口日期不补零**：没有请求的日期不出现（与长城一致）。前端折线因此不能假设等距，
  但真实数据每天都该有量，补零反而会把「没上班」画成「费用归零」；
- 周分桶先按日聚合、再用 Python `date.isocalendar()` 贴周标签 —— SQLite 没有
  `YEARWEEK()`，硬拼字符串跨年必错。

### 3.3 `/requests`

参数：`page`（≥1）、`page_size`（20/50/100/200，越界直接 `422` 而不静默改写）、
`kind`（入口）、`status`（`ok`/`failed`）、`keyword`（模型 / 线程 / 请求 id / 错误，模糊匹配）。

`data` 每行（17 列，前端表格直接按顺序铺）：

| 字段 | 说明 |
|---|---|
| `id` | 自增主键，翻页稳定序的最后一道保险 |
| `created_at` | `YYYY-MM-DD HH:MM:SS`（本地时间，来自 `ts`） |
| `thread_id` / `request_id` | 会话与单次请求标识，用于和人效明细对账 |
| `endpoint` / `kind` | 具体路径与入口分类 |
| `model` / `intent` / `username` | 模型、识别的意图、用户（当前恒为空 → 前端显示 `—`） |
| `status` / `ok` / `error` | 状态文本、布尔、错误摘要 |
| `elapsed_ms` / `llm_calls` / `tool_calls` | 耗时与调用次数 |
| `prompt_tokens` / `completion_tokens` / `total_tokens` / `cache_hit_tokens` | token 四段 |
| `cost` / `pricing_key` | 按当前价目表算出的费用，以及命中的价格键（`default` 表示没匹配到具体模型） |

顶层另带 `total` / `page` / `page_size` / `pages` / `entrypoints` / `currency` / 日期区间。
`entrypoints()` 返回库里**出现过的**入口列表，所以下拉框不会给出空选项。

### 3.4 `/pricing`

```json
{ "success": true,
  "data": { "currency": "CNY", "unit": "per_1m_tokens", "configured": false,
            "models": [ { "model": "default", "input": 0, "output": 0,
                          "cache_hit": 0, "is_default": true } ],
            "default": { "input": 0, "output": 0, "cache_hit": 0 },
            "note": "…" } }
```

## 4. 费用怎么算

单价单位是**元 / 百万 token**。先把 token 折算成金额再相加（先除后加不丢精度）：

```text
miss = prompt_tokens - cache_hit_tokens
prompt_cost     = (miss * input + cache_hit_tokens * cache_hit) / 1e6
completion_cost = completion_tokens * output / 1e6
total_cost      = round(prompt_cost + completion_cost, 6)
```

模型名三级匹配（宁可匹配到近似模型，也不要全落到 default）：完全相等 → 配置键是模型名子串
→ 模型名是配置键子串 → token 集合重叠最多者；都不中才用 `default`。
命中结果写进每行的 `pricing_key`，便于事后核对「这笔钱按哪个价算的」。

## 5. 单价没填时：0，而不是猜

`conf/usage_pricing.json` 出厂是 `null` 单价（见 `_comment`）。此时：

- `configured = false`；
- 所有 `cost` 字段为 `0`，`/pricing` 的 `models` 里只剩一行全 0 的 `default`；
- 前端在「用量概览」费用卡片和「计费规则」页显式标注「未配置单价，费用按 0 计」。

这是刻意选择：**列一排 `0.00` 会被当成「免费」，比空白更容易被误读。**
填上真实单价后（按文件 mtime 热加载，无需重启），历史记录的费用会**按新价重算** ——
因为费用是查询时算的，不落库。这一点与「人效」不同（人效的工时在落库时就定死了）。

## 6. 错误

| HTTP | `error.code` | 触发 |
|---|---|---|
| 400 | `40002` `BAD_TIME_RANGE` | 日期格式错、区间反向、跨度 > 732 天 |
| 422 | — | `page`/`page_size` 越界，FastAPI 参数校验 |
| 500 | `50001` | 未捕获异常（日志有堆栈） |

## 7. curl 速查

```bash
# 最近 30 天总览
curl -s 'http://127.0.0.1:8021/api/usage/summary' | jq '.data | {requests, total_tokens, cost}'

# 指定区间按周
curl -s 'http://127.0.0.1:8021/api/usage/weekly?start_date=2026-01-01&end_date=2026-03-01' | jq '.data[0]'

# 失败的请求，第 2 页
curl -s 'http://127.0.0.1:8021/api/usage/requests?status=failed&page=2&page_size=50' | jq '.total'

# 价目表是否已配置
curl -s 'http://127.0.0.1:8021/api/usage/pricing' | jq '.data.configured'
```

## 8. 与 `/api/v1/usage/*` 的关系

旧接口（`/api/v1/usage/summary|requests|cost|purge` 等）**保留不动** ——
`tests/test_usage_contract.py` 和 `routes/api_v1/envelope.py::REQUIRED_ENDPOINTS` 双重锁定。
新页面只读新接口；旧的「按天用量+成本」实现（`usage_store.pricing()`、`cost_summary()`）
仍然是「未知单价返回 `None`」的语义，两者共用同一份 `conf/usage_pricing.json`。

| | 旧 `/api/v1/usage/*` | 新 `/api/usage/*` |
|---|---|---|
| 信封 | `{code, message, data}` | `{success, data}` |
| 时间参数 | `days` | `start_date`/`end_date` |
| 费用未配置 | `None`（前端显示 `—`） | `0` + `pricing_configured=false` |
| 用途 | 健康度/清理/旧页面 | 长城同款用量页 |
