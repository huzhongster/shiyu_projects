# LLM 用量统计与计费 API 接口文档

> **版本**: v1.0  
> **更新日期**: 2026-08-18  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/usage`  
> **面向对象**: 前端开发 / 运营计费 / 第三方系统集成  
> **鉴权**: 除 `/pricing` 外均需 `Authorization: Bearer <JWT>`；admin 角色可查全部用户，普通用户只能查自己

---

## 目录

1. [系统概述](#1-系统概述)
2. [通用说明](#2-通用说明)
3. [核心概念](#3-核心概念)
   - [3.1 数据模型](#31-数据模型)
   - [3.2 计费公式](#32-计费公式)
   - [3.3 统计口径与匿名请求](#33-统计口径与匿名请求)
   - [3.4 配额（429）](#34-配额429)
4. [接口总览](#4-接口总览)
5. [统计查询接口](#5-统计查询接口)
   - [5.1 GET /api/usage/daily](#51-get-apiusagedaily) — 日统计
   - [5.2 GET /api/usage/weekly](#52-get-apiusageweekly) — 周统计
   - [5.3 GET /api/usage/monthly](#53-get-apiusagemonthly) — 月统计
   - [5.4 GET /api/usage/custom](#54-get-apiusagecustom) — 自定义时间窗
   - [5.5 GET /api/usage/summary](#55-get-apiusagesummary) — 汇总 + Top 用户
   - [5.6 GET /api/usage/requests](#56-get-apiusagerequests) — 请求明细审计
6. [元信息接口](#6-元信息接口)
   - [6.1 GET /api/usage/pricing](#61-get-apiusagepricing) — 计费单价表
   - [6.2 GET /api/usage/quota](#62-get-apiusagequota) — 租户配额水位
7. [错误码说明](#7-错误码说明)
8. [前端集成示例](#8-前端集成示例)
9. [附录：运维（调度器 / CLI）](#9-附录运维调度器--cli)

---

## 1. 系统概述

系统对四个 LLM 入口（`/chat`、`/chat/stream`、`/api/approve`、`/recommended_questions`）的**每次 HTTP 请求**自动采集真实 token 用量（含主 Agent + 全部子 Agent 的多次模型调用累计），落库为请求明细，并按「日 + 用户」实时聚合；周/月/自定义窗口在查询时实时聚合。费用按 `config/llm_config.json → pricing` 单价在**查询时点估算**（改价热生效，历史账单不回溯）。

```mermaid
flowchart LR
    A[四个 LLM 入口<br/>/chat /chat/stream /api/approve /recommended_questions] --> B[TokenUsageMiddleware<br/>每次模型调用采集 usage]
    B --> C[ContextVar 请求级聚合<br/>主Agent+子Agent 累计]
    C --> D[(llm_usage_log<br/>请求明细)]
    C --> E[(llm_usage_daily<br/>日聚合)]
    F[GET /api/usage/*] --> E
    F --> D
    G[config/llm_config.json<br/>pricing 单价] --> F
    E --> H[费用估算<br/>查询时点计算]
    D --> H
```

| 能力 | 说明 |
|------|------|
| 请求次数统计 | 按用户维度的日 / 周 / 月 / 任意时间窗（小时/日/周/月粒度）请求次数 |
| Token 细分 | prompt（含缓存命中/未命中细分）/ completion / total，及 LLM 调用次数 |
| 费用估算 | 按 `pricing` 单价实时计算输入/输出/缓存折扣/总费用（元） |
| 明细审计 | 每次请求一行：入口、模型、会话、意图、状态、耗时、错误信息 |
| 配额水位 | 租户当日 API 次数 / Token 消耗配额使用率、剩余量；超限 429 |
| 匿名请求 | 未登录请求照常统计，user_id 置 NULL（聚合表 0 哨兵组「匿名用户」） |

---

## 2. 通用说明

| 项目 | 说明 |
|------|------|
| 鉴权 | `Authorization: Bearer <JWT>`（`/pricing` 除外） |
| 权限收敛 | 普通用户传 `user_id` 参数会被**强制改为自己**；admin 可查任意用户或不传（全量） |
| 日期格式 | 日期 `YYYY-MM-DD`；时间 `YYYY-MM-DD HH:MM:SS`（custom 接口可省略时分秒） |
| 聚合行通用字段 | `request_count / success_count / error_count / llm_call_count / prompt_tokens / completion_tokens / total_tokens / cache_hit_tokens / cache_miss_tokens / cost` |
| 费用字段 | `cost` 对象：`{currency, prompt_cost, completion_cost, cache_discount, total_cost, pricing_key, rates}`，单位元，保留 6 位小数 |
| 周标签 | ISO 周（周一起始），形如 `2026-W35`；月标签形如 `2026-08` |
| 时间跨度限制 | 日期窗口 ≤ 2 年；`requests` 分页 `page_size` ≤ 200 |

---

## 3. 核心概念

### 3.1 数据模型

**明细表 `llm_usage_log`**（每次 HTTP 请求一行，保留期可配）：

| 字段 | 说明 |
|------|------|
| `request_id` | 请求唯一 ID（uuid），幂等键 |
| `user_id` / `username` | 用户（匿名为 NULL） |
| `endpoint` | `/chat`、`/chat/stream`、`/api/approve`、`/recommended_questions` |
| `model` | 产生用量的模型名（多次调用取首个有 usage 的模型） |
| `thread_id` / `intent` | 会话线程 / 意图预判 |
| `llm_call_count` | 本次请求 LLM 调用次数（**含全部子 Agent**） |
| `prompt_tokens` | 输入 token（= cache_hit + cache_miss） |
| `completion_tokens` | 输出 token |
| `total_tokens` | 总 token |
| `cache_hit_tokens` / `cache_miss_tokens` | DeepSeek 上下文缓存命中 / 未命中输入 token |
| `status` | `ok` / `error`（异常请求已消耗的部分也落账） |
| `elapsed_ms` / `created_at` | 耗时 / 请求时间（毫秒精度） |

**聚合表 `llm_usage_daily`**（ UNIQUE(stat_date, user_id)，实时 UPSERT 增量 + 每日 00:30 对账重建）：同上按日+用户求和。

### 3.2 计费公式

单价来自 `config/llm_config.json → pricing`（元 / 百万 token），模型名**最长前缀匹配**，未命中用 `default`：

```
输入费用 = (prompt_tokens - cache_hit) × prompt单价/1M + cache_hit × 缓存单价/1M
输出费用 = completion_tokens × 输出单价/1M
缓存折扣 = cache_hit × (prompt单价 - 缓存单价) / 1M     # 相比全量未命中的节省额
总费用   = 输入费用 + 输出费用
```

> 当前配置的占位单价（deepseek-v4-flash）：输入 2.0 / 输出 8.0 / 缓存命中 0.2（元/百万 token）。**请按 DeepSeek 官方最新价格校准 `config/llm_config.json`。** 改价后无需重启（查询时自动热加载），历史账单不回溯。
>
> 注意：日/周/月聚合行跨模型合并，费用按 `default` 单价估算；`/requests` 明细行带 `model`，按实际模型单价估算。

### 3.3 统计口径与匿名请求

- **一次请求** = 一次 HTTP 调用（非一次 LLM 调用）。`llm_call_count` 反映内部真实模型调用次数。
- **匿名请求**（未带 JWT）：明细 `user_id=NULL`；聚合表归入 `user_id=0` 的「匿名用户」组。
- `/chat/stream` 中途断连 / `/api/approve` 恢复异常：已消耗部分记 `status=error` 落账。
- HITL 审批恢复（`/api/approve`）作为**独立计费行**，`thread_id` 关联原对话。

### 3.4 配额（429）

四个入口在处理前检查租户当日配额（API 次数），结束后按实际 token 入账（Token 配额）。超限时：

- `/chat`、`/api/approve`、`/recommended_questions` → HTTP `429`，`detail = {"error": "quota_exceeded", "message": "..."}`
- `/chat/stream` → HTTP 200 + SSE `error` 事件：`{"type": "error", "error": "quota_exceeded", "message": "..."}`

配额可通过 `GET /api/usage/quota` 实时查询水位。

---

## 4. 接口总览

| 方法 | 路径 | 说明 | 鉴权 |
|------|------|------|------|
| GET | `/api/usage/daily` | 日统计（默认近 30 天） | ✅ |
| GET | `/api/usage/weekly` | 周统计（默认近 8 周） | ✅ |
| GET | `/api/usage/monthly` | 月统计（默认近 12 个月） | ✅ |
| GET | `/api/usage/custom` | 自定义时间窗（hour/day/week/month 粒度） | ✅ |
| GET | `/api/usage/summary` | 汇总 + Top 用户排行 | ✅ |
| GET | `/api/usage/requests` | 请求明细分页审计 | ✅ |
| GET | `/api/usage/pricing` | 当前计费单价表 | ❌ |
| GET | `/api/usage/quota` | 当前租户配额水位 | ✅ |

---

## 5. 统计查询接口

### 5.1 GET /api/usage/daily

按日返回聚合行（admin 不传 `user_id` 时为全用户汇总）。

**Query 参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `start_date` | string | 否 | `YYYY-MM-DD`，默认近 30 天 |
| `end_date` | string | 否 | `YYYY-MM-DD`，默认今天 |
| `user_id` | int | 否 | 按用户过滤（admin 可用；普通用户强制为自己） |

**请求示例**

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/usage/daily?start_date=2026-08-01&end_date=2026-08-18&user_id=7"
```

**响应示例**

```json
{
  "success": true,
  "data": [
    {
      "stat_date": "2026-08-15",
      "request_count": 42,
      "success_count": 40,
      "error_count": 2,
      "llm_call_count": 318,
      "prompt_tokens": 1284600,
      "completion_tokens": 96400,
      "total_tokens": 1381000,
      "cache_hit_tokens": 980000,
      "cache_miss_tokens": 304600,
      "cost": {
        "currency": "CNY",
        "prompt_cost": 2.5892,
        "completion_cost": 0.7712,
        "cache_discount": 1.764,
        "total_cost": 3.3604,
        "pricing_key": "default",
        "rates": {"prompt_per_million": 2.0, "completion_per_million": 8.0, "cache_hit_per_million": 0.2}
      }
    }
  ],
  "total": 1,
  "start_date": "2026-08-01",
  "end_date": "2026-08-18"
}
```

### 5.2 GET /api/usage/weekly

参数同 5.1（默认近 8 周）。每行 `period` 为 ISO 周标签（如 `2026-W33`），其余字段同日统计。

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/usage/weekly?start_date=2026-08-01&end_date=2026-08-18"
```

### 5.3 GET /api/usage/monthly

参数同 5.1（默认近 12 个月）。每行 `period` 形如 `2026-08`。

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/usage/monthly?start_date=2026-01-01&end_date=2026-08-18"
```

### 5.4 GET /api/usage/custom

自定义时间窗口，走明细表，支持日内任意窗口与小时粒度。

**Query 参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `start` | string | 是 | 窗口起点 `YYYY-MM-DD[ HH:MM:SS]` |
| `end` | string | 是 | 窗口终点（开区间，不含 end） |
| `granularity` | string | 否 | `hour` / `day` / `week` / `month`，默认 `day` |
| `user_id` | int | 否 | 按用户过滤（权限同上） |

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/usage/custom?start=2026-08-18%2009:00:00&end=2026-08-18%2018:00:00&granularity=hour"
```

```json
{
  "success": true,
  "data": [
    {"period": "2026-08-18 09:00", "request_count": 12, "success_count": 12, "error_count": 0,
     "llm_call_count": 87, "prompt_tokens": 340000, "completion_tokens": 21000,
     "total_tokens": 361000, "cache_hit_tokens": 250000, "cache_miss_tokens": 90000,
     "cost": {"currency": "CNY", "prompt_cost": 0.68, "completion_cost": 0.168,
              "cache_discount": 0.45, "total_cost": 0.848, "pricing_key": "default",
              "rates": {"prompt_per_million": 2.0, "completion_per_million": 8.0, "cache_hit_per_million": 0.2}}}
  ],
  "total": 1,
  "start": "2026-08-18 09:00:00",
  "end": "2026-08-18 18:00:00",
  "granularity": "hour"
}
```

### 5.5 GET /api/usage/summary

窗口内总量 + 按 token 消耗排序的 Top 用户榜（含「匿名用户」组）。

**Query 参数**：`start_date` / `end_date`（默认近 30 天）、`top`（1-100，默认 10）。

```bash
curl -H "Authorization: Bearer $TOKEN" "http://localhost:8000/api/usage/summary?top=5"
```

```json
{
  "success": true,
  "data": {
    "totals": {"request_count": 320, "prompt_tokens": 8200000, "completion_tokens": 640000,
               "total_tokens": 8840000, "cache_hit_tokens": 6000000, "cache_miss_tokens": 2200000,
               "cost": {"total_cost": 21.2, "...": "..."}},
    "top_users": [
      {"user_id": 7, "username": "wang.san", "total_tokens": 4100000,
       "cost": {"total_cost": 9.82, "...": "..."}},
      {"user_id": null, "username": "匿名用户", "total_tokens": 1200000,
       "cost": {"total_cost": 2.64, "...": "..."}}
    ]
  },
  "start_date": "2026-07-20",
  "end_date": "2026-08-18"
}
```

> 普通用户调用时自动限定为自己（TOP 榜退化为本人单行）；admin 为全量视角。

### 5.6 GET /api/usage/requests

请求明细分页审计（实时表，按时间倒序）。

**Query 参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `user_id` | int | 否 | 按用户过滤（权限同上） |
| `endpoint` | string | 否 | `/chat`、`/chat/stream`、`/api/approve`、`/recommended_questions` |
| `status` | string | 否 | `ok` / `error` |
| `start` / `end` | string | 否 | 时间过滤 `YYYY-MM-DD[ HH:MM:SS]` |
| `page` / `page_size` | int | 否 | 默认 1 / 20，`page_size` ≤ 200 |

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/usage/requests?endpoint=/chat&status=error&page=1&page_size=20"
```

```json
{
  "success": true,
  "data": [
    {"id": 1024, "request_id": "6f0c...e1", "user_id": 7, "username": "wang.san",
     "endpoint": "/chat", "model": "deepseek-v4-flash", "thread_id": "conv-abc",
     "intent": "root_cause_analysis", "llm_call_count": 3,
     "prompt_tokens": 45000, "completion_tokens": 3800, "total_tokens": 48800,
     "cache_hit_tokens": 30000, "cache_miss_tokens": 15000,
     "status": "error", "error_msg": "tool timeout", "elapsed_ms": 31245,
     "created_at": "2026-08-18 14:22:31",
     "is_anonymous": false,
     "cost": {"currency": "CNY", "prompt_cost": 0.036, "completion_cost": 0.0304,
              "cache_discount": 0.054, "total_cost": 0.0664,
              "pricing_key": "deepseek-v4-flash",
              "rates": {"prompt_per_million": 2.0, "completion_per_million": 8.0, "cache_hit_per_million": 0.2}}}
  ],
  "total": 3,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```

---

## 6. 元信息接口

### 6.1 GET /api/usage/pricing

返回当前计费单价表（`config/llm_config.json → pricing` 原样透出）。**无需鉴权**。

```bash
curl "http://localhost:8000/api/usage/pricing"
```

```json
{
  "success": true,
  "data": {
    "currency": "CNY",
    "models": {
      "deepseek-v4-flash": {"prompt_per_million": 2.0, "completion_per_million": 8.0, "cache_hit_per_million": 0.2}
    },
    "default": {"prompt_per_million": 2.0, "completion_per_million": 8.0, "cache_hit_per_million": 0.2}
  }
}
```

### 6.2 GET /api/usage/quota

当前登录用户所属租户的**今日**配额使用水位（实时计数器，每日 0 点重置）。

```bash
curl -H "Authorization: Bearer $TOKEN" "http://localhost:8000/api/usage/quota"
```

```json
{
  "success": true,
  "data": {
    "tenant_id": "default",
    "usage":  {"daily_api_calls": 152, "daily_tokens": 830000},
    "limits": {"max_daily_api_calls": 10000, "max_daily_tokens": 1000000},
    "remaining": {"daily_api_calls": 9848, "daily_tokens": 170000},
    "usage_percent": {"daily_api_calls": 1.52, "daily_tokens": 83.0}
  }
}
```

---

## 7. 错误码说明

| HTTP 状态 | 场景 | 说明 |
|-----------|------|------|
| 200 | 正常 | 业务失败通过 `success=false` 表达（本组接口不会出现） |
| 400 | 参数校验 | `start_date > end_date`、`start >= end`、日期格式错误、跨度 > 2 年 |
| 401 | 未认证 | 缺少 / 无效 Bearer Token |
| 422 | 参数类型错误 | 如 `granularity=year`、`page_size=999` |
| 429 | 配额超限 | 入口接口返回 `{"error": "quota_exceeded", "message": "..."}`（见 3.4） |
| 500 | 后端异常 | 通常是 MySQL 不可达：`用量查询失败: ...` |

---

## 8. 前端集成示例

### 8.1 用量统计看板（日/周/月切换）

```javascript
const TOKEN = localStorage.getItem("token");

async function fetchUsage(scale, startDate, endDate) {
  const url = `http://localhost:8000/api/usage/${scale}` +
    `?start_date=${startDate}&end_date=${endDate}`;
  const resp = await fetch(url, {
    headers: { Authorization: `Bearer ${TOKEN}` },
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const body = await resp.json();
  // body.data: [{ stat_date|period, request_count, total_tokens, cost.total_cost, ... }]
  return body.data;
}

// 渲染费用柱状图（ECharts 示例）
const rows = await fetchUsage("daily", "2026-08-01", "2026-08-18");
chart.setOption({
  xAxis: { type: "category", data: rows.map(r => r.stat_date) },
  yAxis: [
    { type: "value", name: "请求数" },
    { type: "value", name: "费用(元)" },
  ],
  series: [
    { name: "请求数", type: "bar", data: rows.map(r => r.request_count) },
    { name: "费用", type: "line", yAxisIndex: 1, data: rows.map(r => r.cost.total_cost) },
  ],
});
```

### 8.2 自定义时间窗（小时粒度）

```javascript
async function fetchCustom(start, end, granularity = "hour") {
  const resp = await fetch(
    `http://localhost:8000/api/usage/custom?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&granularity=${granularity}`,
    { headers: { Authorization: `Bearer ${TOKEN}` } },
  );
  return (await resp.json()).data;
}

const rows = await fetchCustom("2026-08-18 09:00:00", "2026-08-18 18:00:00", "hour");
```

### 8.3 配额水位条（超限前置提醒）

```javascript
async function fetchQuota() {
  const resp = await fetch("http://localhost:8000/api/usage/quota", {
    headers: { Authorization: `Bearer ${TOKEN}` },
  });
  const { data } = await resp.json();
  return data; // { usage_percent: { daily_tokens: 83.0 }, remaining: {...} }
}

const quota = await fetchQuota();
if (quota.usage_percent.daily_tokens > 90) {
  showToast("今日 Token 配额即将用尽，请注意用量");
}
```

### 8.4 处理 429 配额超限

```javascript
async function chat(query) {
  const resp = await fetch("http://localhost:8000/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${TOKEN}` },
    body: JSON.stringify({ query }),
  });
  if (resp.status === 429) {
    const err = await resp.json();
    if (err.detail?.error === "quota_exceeded") {
      showToast(err.detail.message); // 「租户 xx 的每日 Token 消耗 配额已超限 ...」
      return;
    }
  }
  return resp.json(); // body.token_usage: { prompt_tokens, completion_tokens, ... }
}
```

---

## 9. 附录：运维（调度器 / CLI）

### 9.0 首次部署：数据库初始化

`server.py` 启动时会自动建**表**（`init_usage_tables()`，幂等），但**不建库**——连接要求目标数据库已存在。首次部署先执行：

```bash
# 一键建库 + 建表（幂等，可重复执行）
python init_usage_database.py

# 带端到端自检：写入一条测试记录 → 校验日聚合 → 自动清理
python init_usage_database.py --verify
```

- 连接参数读取 `core/config_manager.py`，支持环境变量覆盖：`PLC_DB_HOST` / `PLC_DB_PORT` / `PLC_DB_USER` / `PLC_DB_PASSWORD` / `PLC_DB_NAME`（默认 `127.0.0.1:3306`，root/123456，库 `testdb`）
- 也可手工执行：`CREATE DATABASE testdb CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;` 后启动 server.py 自动建表

### 9.1 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `USAGE_STATS_SCHEDULER_ENABLED` | `0` | `1` 启用用量统计调度器（随服务启动） |
| `USAGE_LOG_RETENTION_DAYS` | `0` | 明细保留天数；`0`=永久保留（**日聚合表永不清理**） |

### 9.2 定时任务

| 时间 | 任务 | 说明 |
|------|------|------|
| 每日 00:30 | 日聚合对账重建 | 删除并按明细重算昨日 `llm_usage_daily`（修复增量竞态漂移） |
| 每日 03:10 | 明细保留期清理 | 仅当 `USAGE_LOG_RETENTION_DAYS > 0` 时注册 |

### 9.3 手动触发（CLI）

```bash
# 重算指定日期（缺省=昨天）的日聚合
python tools/usage_stats_scheduler.py rebuild 2026-08-17

# 按保留期清理明细
python tools/usage_stats_scheduler.py cleanup
```

### 9.4 单元测试

```bash
python -m pytest tests/test_usage_billing.py -v
```
