# AI 人效 API（`/api/ai-efficiency/*`）

服务默认 `http://127.0.0.1:8021`。前缀 `/api/ai-efficiency`，共 10 个只读接口。
字段名与长城「AI 人效」页面**逐个对齐**，前端页面可以整段搬。

> 语义与口径看本篇；逐字段签名看自动生成的 [`api-reference.md`](api-reference.md)
> （tag `ai-efficiency`）。用量侧见 [`usage_api.md`](usage_api.md)。

## 1. 信封

```json
{ "success": true, "data": { }, "start_date": "2026-02-01",
  "end_date": "2026-03-02", "days": 30, "currency": "CNY",
  "disclaimer": "…口径说明原文…" }
```

`start_date` / `end_date` / `days` / `currency` / `disclaimer` 是**顶层**固定字段，
每个接口都带（`/config`、`/conversation` 除外）—— 页面直接把 `disclaimer` 贴在
「口径说明」区块，不用前端硬编码一段会过期的话术。

## 2. 口径：三个公式，必须能拿计算器复算

```text
saved_hours = min(ai_elapsed_ms / 3_600_000 * multiplier, max_saved_hours)
saved_value = saved_hours * hourly_rate
avg_multiplier = Σ saved_hours / (Σ ai_elapsed_ms / 3_600_000)
```

- `avg_multiplier` 是**比值**（总体放大倍数），不是 `multiplier` 的算术平均。
  两者在有长短会话混排时会差很多，界面上写「平均折算系数」如果取算术平均，
  会算出「一个 2 秒的问答抵消一百个长分析」这种假数字；
- `saved_hours` 落库时就定死（4 位小数），改配置**不回溯历史**；
- `saved_value` 同理（2 位小数）。这是刻意选择：人效是「当时的核算」，
  不是「按今天的价格重算」。用量侧的费用相反（查询时算、会随价目表变），
  两边的语义差异在 `usage_api.md` 第 5 节也有说明。

### 系数优先级

`by_skill` → `by_intent` → `by_endpoint` → `default`。命中的键写进
`metadata.multiplier_key`（如 `skill:fmg-mes-oee` / `intent:data_query` / `default`），
审计时能直接看出「这条为什么是 45 倍」。

### 工时单价优先级

`labor_rate.rates[intent]` → `labor_rate.default_hourly_rate`，命中键写进
`metadata.hourly_rate_key`。

### 什么不落库（而不是记 0）

| 条件 | 结果 |
|---|---|
| `enabled == false` | 不落库 |
| 技能在 `skill_blacklist` | 不落库 |
| `ai_elapsed_ms <= 0` | 不落库 |
| `ai_elapsed_ms < min_elapsed_ms`（默认 3000） | 不落库 |

记 0 会把总量和「有效事件数」一起灌水，所以直接不写行。落库失败也**不影响对话**：
`save_record()` 捕获所有异常返回 `0`，宁可少一行审计也不能让用户等不到回答。

### 去重口径

同一轮对话既产生一条 `conversation` 主记录，又产生若干 `tool` 技能记录。
`aggregation.dedupe_tool_under_conversation = true`（默认）时：

- 总量、趋势、分析类型、来源构成**只算主记录**（`conversation` / `report`）；
- **技能分布例外** —— 技能名只存在于 `tool` 记录上，跟着去重会让「技能分布」
  永远只剩一行 `unknown`，所以 `/by-skill` 单独绕过去重；
- 明细 `/records` 不过滤，`source_type` 参数由调用方决定看哪一层。

## 3. 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/ai-efficiency/summary` | KPI 五件套 |
| GET | `/api/ai-efficiency/overview` | KPI + 启停状态 + 来源构成 + 库内总条数 |
| GET | `/api/ai-efficiency/timeline?granularity=day\|week\|month` | 趋势 |
| GET | `/api/ai-efficiency/by-intent` | 分析类型分布 |
| GET | `/api/ai-efficiency/by-skill` | 技能分布（唯一绕过去重的维度） |
| GET | `/api/ai-efficiency/by-source` | 来源构成 |
| GET | `/api/ai-efficiency/by-user` | 用户排行（当前恒为一行匿名） |
| GET | `/api/ai-efficiency/records` | 人效明细，可分页可排序 |
| GET | `/api/ai-efficiency/conversation/{thread_id}` | 会话溯源 |
| GET | `/api/ai-efficiency/config` | 当前生效的核算参数 |

### 3.1 `data` 里的 KPI 五件套

| 字段 | 含义 |
|---|---|
| `event_count` | 计入总量的有效事件数 |
| `total_elapsed_ms` | AI 实际耗时合计 |
| `total_saved_hours` | 等效节省工时合计（4 位小数） |
| `total_saved_value` | 节省价值合计（2 位小数） |
| `avg_multiplier` | 平均折算系数 = 工时 / 耗时（4 位小数） |

### 3.2 分布类接口（`/by-intent` `/by-skill` `/by-source` `/by-user`）

`data` 为按 `total_saved_hours` 倒序的数组，每行：

```json
{ "key": "data_query", "label": "数据查询", "event_count": 12,
  "total_elapsed_ms": 1840000, "total_saved_hours": 6.1333,
  "total_saved_value": 613.33, "avg_multiplier": 12.0 }
```

- `label` 已经由后端翻译好（意图 → 中文名、来源 → 渠道名），前端**不要再查表**；
- 空维度统一归到 `key = "unknown"`，`label` 给「未知」而不是留空字符串；
- `/by-user` 额外回 `anonymous: true`，说明这一行不是真实用户。

### 3.3 `/records`

参数：`page`（≥1）、`page_size`（≤200）、`order_by`（白名单：`created_at` /
`ai_elapsed_ms` / `saved_hours` / `saved_value` / `multiplier`）、`order`（asc/desc）、
`intent`、`skill`、`source_type`、`status`、`thread_id`。

`ORDER BY {列} {方向}, id {方向}` —— 补 `id` 兜底，同一秒多行翻页不会重复或漏行。

**同时回 `items` 和 `data` 两份**（内容相同）。长城的老页面读 `items`、新页面读 `data`，
两边都得留着；这是唯一一处刻意冗余的字段。

`data` 每行 21 列，其中前端用到的：

| 字段 | 说明 |
|---|---|
| `created_at` | `YYYY-MM-DD HH:MM:SS`（库里是 ISO `T`，出口已换成空格） |
| `source_type` / `thread_id` / `request_id` / `event_id` | 溯源四件套 |
| `intent` / `intent_label` | 意图码 + 中文标签 |
| `skill_name` / `endpoint` / `status` | 技能、入口、状态 |
| `ai_elapsed_ms` | AI 实际耗时 |
| `multiplier` / `multiplier_key` | 生效系数与来源键 |
| `hourly_rate` | 生效单价 |
| `saved_hours` / `saved_value` | 折算结果 |
| `capped` | 是否被 `max_saved_hours` 截断（前端打「封顶」标记） |
| `username` / `user_id` / `is_anonymous` | 华翔无用户体系 → 恒为匿名行 |
| `metadata` | 原 `metadata_json` 解析后的对象（含 `hourly_rate_key` 等） |

### 3.4 `/conversation/{thread_id}`

```json
{ "success": true,
  "data": { "thread_id": "…", "event_count": 3, "total_elapsed_ms": 0,
            "total_saved_hours": 0, "total_saved_value": 0, "avg_multiplier": 0,
            "records": [ … ] },
  "disclaimer": "…" }
```

未知 `thread_id` 回 `event_count = 0` + `records: []`（**200 而不是 404**）——
前端「会话溯源」弹窗照常打开并显示「暂无数据」，用户不会看到红框报错。

### 3.5 `/config`

顶层 `success` + `enabled`，`data` 为：

| 字段 | 说明 |
|---|---|
| `enabled` | 人效统计总开关 |
| `currency` | 币种 |
| `default_multiplier` | 默认系数 |
| `min_elapsed_ms` / `max_saved_hours` | 最低耗时门槛 / 单次封顶工时 |
| `default_hourly_rate` | 默认工时单价 |
| `by_intent` / `by_skill` / `by_endpoint` | 三张系数表 |
| `intent_hourly_rates` | 按意图的单价表 |
| `skill_whitelist` / `skill_blacklist` | 技能名单（空 = 全部放行） |
| `aggregation` | 去重开关 |
| `intents` | 意图码 → 中文标签映射（前端下拉框/表头直接取） |
| `disclaimer` | 口径说明原文 |

## 4. 与长城的两个差异（有意为之）

1. **没有用户体系 → 匿名行。** 长城 `/by-user` 是真实的用户排行；华翔的身份信息
   目前为空，所以后端把所有记录归到 `user_id = 0`、`username = "匿名用户"`，
   并回 `anonymous: true`。页面保留「用户人效排行」这块位置但只显示一行，
   并在旁边注明原因 —— 比删掉这一栏更诚实，等接上账号就能直接生效。
2. **`/records` 双 key。** 见 3.3，为兼容长城两个版本的前端。

## 5. 历史回填

上线前已有的 `usage_events` 没有系数，用默认系数补一遍：

```bash
# 先看会转多少条（不写库）
python tools/backfill_ai_efficiency.py --days 90
# 确认后写入
python tools/backfill_ai_efficiency.py --days 90 --apply
# 清空重算（只在改过口径后使用）
python tools/backfill_ai_efficiency.py --days 90 --apply --rebuild
```

回填的记录 `event_id = backfill:{usage_id}`，`UNIQUE(event_id)` 保证重复执行不会翻倍。

## 6. 错误

| HTTP | `error.code` | 触发 |
|---|---|---|
| 400 | `40002` `BAD_TIME_RANGE` | 日期格式错、区间反向、跨度 > 1098 天 |
| 422 | — | `page` / `page_size` / 未知 `granularity` 之外的参数越界 |
| 500 | `50001` | 未捕获异常 |

未知 `granularity` **不报错**，回落 `day` 并在响应里回 `granularity: "day"`，
让前端能发现自己的请求被纠正。

## 7. curl 速查

```bash
# 五件套
curl -s 'http://127.0.0.1:8021/api/ai-efficiency/summary' | jq '.data'

# 趋势按周
curl -s 'http://127.0.0.1:8021/api/ai-efficiency/timeline?granularity=week' | jq '.data[-1]'

# 节省工时最多的 5 条
curl -s 'http://127.0.0.1:8021/api/ai-efficiency/records?page_size=5&order_by=saved_hours' | jq '.data[].saved_hours'

# 某会话的溯源
curl -s 'http://127.0.0.1:8021/api/ai-efficiency/conversation/<thread_id>' | jq '.data.event_count'

# 当前生效参数
curl -s 'http://127.0.0.1:8021/api/ai-efficiency/config' | jq '.data.default_multiplier'
```

## 8. 与 `/api/v1/efficiency/*` 的关系

旧的 `/api/v1/efficiency/*`（`/summary`、`/by-skill` 等）**保留不动**，仍由
`tests/test_usage_contract.py` + `REQUIRED_ENDPOINTS` 锁定。新页面只读新接口。
两套实现共用 `ai_efficiency_record` 表与 `conf/ai_efficiency_config.json`，
口径一致，只是信封与参数命名不同（旧接口用 `days`，新接口用 `start_date`/`end_date`）。
