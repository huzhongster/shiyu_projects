# AI 人效价值分析 API 接口文档

> **版本**: v1.0  
> **更新日期**: 2026-09-14  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/ai-efficiency`  
> **面向对象**: 前端开发 / 运营人效评估 / 第三方系统集成  
> **鉴权**: 全部接口需 `Authorization: Bearer <JWT>`；admin 角色可查全部用户，普通用户只能查自己  
> **交付范围**: 本版本为**后端交付**（数据表 + 埋点 + REST API）。前端页面与左侧导航入口为二期，本版本不做前端改动。

---

## 目录

1. [系统概述](#1-系统概述)
2. [通用说明](#2-通用说明)
3. [核心概念](#3-核心概念)
   - [3.1 数据模型](#31-数据模型)
   - [3.2 人效核算公式](#32-人效核算公式)
   - [3.3 折算系数与工时单价](#33-折算系数与工时单价)
   - [3.4 去重口径（重要）](#34-去重口径重要)
   - [3.5 埋点来源（source_type）](#35-埋点来源source_type)
4. [接口总览](#4-接口总览)
5. [统计查询接口](#5-统计查询接口)
   - [5.1 GET /api/ai-efficiency/summary](#51-get-apiai-efficiencysummary) — 人效总量汇总
   - [5.2 GET /api/ai-efficiency/overview](#52-get-apiai-efficiencyoverview) — 人效总览（一次取全）
   - [5.3 GET /api/ai-efficiency/timeline](#53-get-apiai-efficiencytimeline) — 人效趋势
   - [5.4 GET /api/ai-efficiency/by-intent](#54-get-apiai-efficiencyby-intent) — 按分析类型下钻
   - [5.5 GET /api/ai-efficiency/by-skill](#55-get-apiai-efficiencyby-skill) — 按技能下钻
   - [5.6 GET /api/ai-efficiency/by-source](#56-get-apiai-efficiencyby-source) — 按来源下钻
   - [5.7 GET /api/ai-efficiency/by-user](#57-get-apiai-efficiencyby-user) — Top 用户排行（仅 admin）
6. [明细与溯源接口](#6-明细与溯源接口)
   - [6.1 GET /api/ai-efficiency/records](#61-get-apiai-efficiencyrecords) — 人效明细分页审计
   - [6.2 GET /api/ai-efficiency/conversation/{thread_id}](#62-get-apiai-efficiencyconversationthread_id) — 按会话溯源
7. [元信息接口](#7-元信息接口)
   - [7.1 GET /api/ai-efficiency/config](#71-get-apiai-efficiencyconfig) — 当前核算配置
8. [与现有模块的联动](#8-与现有模块的联动)
9. [错误码说明](#9-错误码说明)
10. [前端集成示例](#10-前端集成示例)
11. [附录：部署与运维](#11-附录部署与运维)

---

## 1. 系统概述

平台把「AI 协作实际耗时」按可配置的**折算系数**换算为**等效节省的人工工时**，再乘以**工时单价**得到**节省价值**，形成可量化、可审计的人效数据域。

埋点覆盖四个 LLM 入口（`/chat`、`/chat/stream`、`/api/approve`、`/recommended_questions`），以及办公 Agent 的**技能/工具调用**（按技能维度下钻）。每次 AI 协作落库一行明细，并按「日 + 用户 + 维度」实时聚合。

```mermaid
flowchart LR
    A[LLM 入口<br/>/chat /chat/stream<br/>/api/approve /recommended_questions] --> B[_finalize_usage_tracking<br/>请求收尾钩子]
    B --> C[core/ai_efficiency.py<br/>耗时 × 系数 = 节省工时]
    C --> D[(ai_efficiency_record<br/>人效明细)]
    C --> E[(ai_efficiency_daily<br/>日聚合)]
    F[config/ai_efficiency_config.json<br/>系数/单价] -.热生效.-> C
    G[GET /api/ai-efficiency/*] --> E
    G --> D
    B --> H[ChatResponse.efficiency<br/>SSE done.efficiency<br/>对话归档 metadata.efficiency]
```

| 能力 | 说明 |
|------|------|
| 总量核算 | 区间内 AI 协作次数、AI 实际耗时、等效节省工时、节省价值、有效平均折算系数 |
| 多维下钻 | 按分析类型（intent）/ 技能（skill）/ 来源（source）/ 用户（user）/ 日期趋势 |
| 明细审计 | 每次 AI 协作一行：入口、意图、技能、会话、系数、单价、节省工时与价值 |
| 会话溯源 | 按 `thread_id` 汇总，历史分析记录可关联对应人效数据 |
| 口径热更新 | 系数与单价改 `config/ai_efficiency_config.json` 即生效，**历史数据不回溯** |
| 报告联动 | 产能/OEE 报告生成时自动在末尾附加「AI 人效价值分析」章节（含 PDF） |

---

## 2. 通用说明

| 项 | 说明 |
|----|------|
| 请求方法 | 全部为 `GET`（只读查询） |
| 鉴权头 | `Authorization: Bearer <JWT>` |
| 权限收敛 | 非 admin 传 `user_id` 会被忽略，强制按 token 内的 `user_id` 查询 |
| 日期格式 | `YYYY-MM-DD` |
| 默认时间窗 | 近 30 天（含今日） |
| 最大跨度 | 1098 天（3 年） |
| 返回结构 | `{"success": true, "data": ..., "start_date": ..., "end_date": ..., "currency": ..., "dedupe_tool_under_conversation": ...}` |
| 金额精度 | 保留 4 位小数（元）；工时保留 4 位小数（小时） |

**公共响应头字段（除 `/config`、`/conversation/{thread_id}` 外均有）**

| 字段 | 类型 | 说明 |
|------|------|------|
| `start_date` / `end_date` | string | 实际生效的统计区间 |
| `currency` | string | 币种，默认 `CNY` |
| `dedupe_tool_under_conversation` | bool | 当前去重口径开关，前端据此决定是否展示「技能维度不可与总量相加」提示 |

---

## 3. 核心概念

### 3.1 数据模型

**`ai_efficiency_record` — 人效价值明细表（每次 AI 协作一行）**

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | BIGINT | 自增主键 |
| `event_id` | VARCHAR(64) | 事件唯一 ID，唯一索引，用于幂等去重 |
| `source_type` | VARCHAR(32) | 来源：`conversation` / `tool` / `skill` / `report` |
| `user_id` | BIGINT | 用户 ID（`NULL` = 匿名请求） |
| `username` | VARCHAR(64) | 用户名快照 |
| `endpoint` | VARCHAR(64) | 入口：`/chat` / `/chat/stream` / `/api/approve` / `/recommended_questions` |
| `intent` | VARCHAR(64) | 意图（`root_cause` / `capacity` / `oee` / `compare` / `data_query` …） |
| `skill_name` | VARCHAR(128) | 技能名（`source_type=tool/skill` 时有值） |
| `thread_id` | VARCHAR(64) | 会话线程 ID（关联原对话，供历史记录回溯） |
| `request_id` | VARCHAR(64) | 关联 `llm_usage_log.request_id` |
| `ai_elapsed_ms` | DECIMAL(14,2) | **AI 实际耗时（ms）**，人效计算基数 |
| `multiplier` | DECIMAL(10,4) | 折算系数（AI 1 单位时间 ≈ 人工 N 单位时间） |
| `multiplier_key` | VARCHAR(64) | 系数命中键：`skill:xxx` / `intent:xxx` / `endpoint:xxx` / `default` |
| `hourly_rate` | DECIMAL(10,4) | 工时单价（元/小时） |
| `saved_hours` | DECIMAL(12,4) | **等效节省工时（小时）** |
| `saved_value` | DECIMAL(14,4) | **节省价值（元）** |
| `currency` | VARCHAR(8) | 币种 |
| `capped` | TINYINT(1) | 是否触发 `max_saved_hours` 封顶（异常值保护） |
| `status` | VARCHAR(16) | `ok` / `error`（仅 `ok` 计入人效） |
| `metadata_json` | JSON | 扩展元数据（模型、LLM 调用次数、技能列表） |
| `created_at` | DATETIME | 创建时间 |

**`ai_efficiency_daily` — 人效价值日聚合表**

| 字段 | 类型 | 说明 |
|------|------|------|
| `stat_date` | DATE | 统计日期 |
| `user_id` | BIGINT | 用户 ID（**0 = 匿名哨兵**） |
| `dimension` | VARCHAR(16) | 聚合维度：`all` / `intent` / `skill` / `source` |
| `dimension_value` | VARCHAR(128) | 维度取值（`dimension=all` 时为空串） |
| `event_count` | INT | AI 协作次数 |
| `total_elapsed_ms` | DECIMAL(18,2) | AI 总耗时 |
| `total_saved_hours` | DECIMAL(14,4) | 等效节省工时合计 |
| `total_saved_value` | DECIMAL(16,4) | 节省价值合计 |
| `currency` | VARCHAR(8) | 币种 |
| `updated_at` | DATETIME | 更新时间 |

唯一键：`uk_date_user_dim (stat_date, user_id, dimension, dimension_value)`

### 3.2 人效核算公式

$$
\text{saved\_hours} = \frac{\text{ai\_elapsed\_ms}}{3\,600\,000} \times \text{multiplier}
\qquad
\text{saved\_value} = \text{saved\_hours} \times \text{hourly\_rate}
$$

有效平均折算系数（供汇总展示）：

$$
\text{avg\_multiplier} = \frac{\text{total\_saved\_hours} \times 3\,600\,000}{\text{total\_ai\_elapsed\_ms}}
$$

**保护性规则**

| 规则 | 说明 |
|------|------|
| 未启用 | `enabled=false` 时完全不埋点，接口返回 `enabled:false` |
| 最短耗时 | `ai_elapsed_ms < min_elapsed_ms`（默认 3000ms）不计入，避免碎片请求虚增 |
| 单次封顶 | `saved_hours` 超过 `max_saved_hours`（默认 40h）时截断并置 `capped=1` |
| 失败不计 | `status != 'ok'` 的事件不写入聚合 |
| 幂等 | 同一 `event_id` 重复写入不会重复累计日聚合 |
| 静默降级 | 人效统计任何异常只记日志，**绝不阻断聊天主流程** |

### 3.3 折算系数与工时单价

配置文件：`config/ai_efficiency_config.json`（**改后热生效，历史数据不回溯**）

**系数匹配优先级**：`by_skill` → `by_intent` → `by_endpoint` → `default`

| 配置项 | 示例值 | 说明 |
|--------|--------|------|
| `default_multiplier` | `10` | 兜底系数（AI 1 分钟 ≈ 人工 10 分钟） |
| `multipliers.by_skill` | `{"root-cause-analysis": 60, "capacity-analysis": 40, ...}` | 按技能覆盖（17 项） |
| `multipliers.by_intent` | `{"root_cause": 60, "oee": 40, "data_query": 15, ...}` | 按分析类型覆盖 |
| `multipliers.by_endpoint` | `{"/chat": 10, "/api/approve": 20, "/recommended_questions": 3}` | 按入口覆盖 |
| `labor_rate.default_hourly_rate` | `80.0` | 默认工时单价（元/小时） |
| `labor_rate.rates` | `{"root_cause": 120, "oee": 120, "data_query": 70}` | 按分析类型的工时单价 |

**环境变量覆盖**：`AI_EFFICIENCY_ENABLED` / `AI_EFFICIENCY_DEFAULT_MULTIPLIER` / `AI_EFFICIENCY_HOURLY_RATE` / `AI_EFFICIENCY_MIN_ELAPSED_MS` / `AI_EFFICIENCY_MAX_SAVED_HOURS` / `AI_EFFICIENCY_CURRENCY`

### 3.4 去重口径（重要）

开关：`aggregation.dedupe_tool_under_conversation`（默认 `true`）

同一次会话已经按 `source_type=conversation` 计过人效，其内部触发的技能调用若再计入总量，会导致**同一份工时被计两次**。因此：

| 口径 | 规则 |
|------|------|
| **总量**（`dimension=all` / `intent` / `source`） | 仅累加**主记录**（`source_type ∈ {conversation, report}`） |
| **技能维度**（`dimension=skill`） | 累加**全部**技能调用，仅作维度下钻 |

> ⚠️ **前端注意**：当 `dedupe_tool_under_conversation=true` 时，`/by-skill` 的节省工时**不可与 `/summary` 相加**。

### 3.5 埋点来源（source_type）

| 取值 | 触发时机 | 是否计入总量 |
|------|----------|--------------|
| `conversation` | `/chat`、`/chat/stream`、`/api/approve`、`/recommended_questions` 请求收尾 | ✅ |
| `report` | 报告生成（产能/OEE 报告章节） | ✅ |
| `tool` | 办公 Agent 工具调用完成 | ❌（仅技能下钻） |
| `skill` | 办公 Agent 技能（office skill）调用完成 | ❌（仅技能下钻） |

技能维度受**白名单/黑名单**约束（`skill_whitelist` / `skill_blacklist`）：黑名单优先，用于排除 `mysql-skill`、`text2sql`、`db_fetch` 等只读查询类技能，避免把「查数据」算作高价值产出。

---

## 4. 接口总览

| # | 方法 | 路径 | 说明 | 权限 |
|---|------|------|------|------|
| 5.1 | GET | `/api/ai-efficiency/summary` | 人效总量汇总 | 登录用户 |
| 5.2 | GET | `/api/ai-efficiency/overview` | 人效总览（summary + by_intent + by_skill） | 登录用户 |
| 5.3 | GET | `/api/ai-efficiency/timeline` | 人效趋势（day/week/month） | 登录用户 |
| 5.4 | GET | `/api/ai-efficiency/by-intent` | 按分析类型下钻 | 登录用户 |
| 5.5 | GET | `/api/ai-efficiency/by-skill` | 按技能下钻 | 登录用户 |
| 5.6 | GET | `/api/ai-efficiency/by-source` | 按来源下钻 | 登录用户 |
| 5.7 | GET | `/api/ai-efficiency/by-user` | Top 用户排行 | **仅 admin** |
| 6.1 | GET | `/api/ai-efficiency/records` | 人效明细分页审计 | 登录用户 |
| 6.2 | GET | `/api/ai-efficiency/conversation/{thread_id}` | 按会话溯源 | 登录用户 |
| 7.1 | GET | `/api/ai-efficiency/config` | 当前核算配置 | 登录用户 |

---

## 5. 统计查询接口

### 5.1 GET /api/ai-efficiency/summary

人效总量汇总（读日聚合 `dimension=all`，已含去重口径）。

**Query 参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `start_date` | string | 否 | 近 30 天起 | `YYYY-MM-DD` |
| `end_date` | string | 否 | 今天 | `YYYY-MM-DD` |
| `user_id` | int | 否 | — | admin 可指定；非 admin 自动限定为自己 |

**响应示例**

```json
{
  "success": true,
  "data": {
    "total_events": 1284,
    "total_ai_elapsed_ms": 98213400.0,
    "total_ai_hours": 27.2815,
    "total_saved_hours": 1420.6733,
    "total_saved_value": 141234.56,
    "avg_multiplier": 52.08,
    "currency": "CNY",
    "start_date": "2026-08-16",
    "end_date": "2026-09-14"
  },
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

| data 字段 | 说明 |
|-----------|------|
| `total_events` | AI 协作次数 |
| `total_ai_elapsed_ms` | AI 实际耗时合计（ms） |
| `total_ai_hours` | AI 实际耗时合计（小时），便于对比 |
| `total_saved_hours` | **等效节省人工工时（小时）** |
| `total_saved_value` | **节省价值（元）** |
| `avg_multiplier` | 有效平均折算系数（节省工时 ÷ AI 耗时） |

**curl**

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/ai-efficiency/summary?start_date=2026-09-01&end_date=2026-09-14"
```

### 5.2 GET /api/ai-efficiency/overview

一次性返回 `summary` + `by_intent` + `by_skill`，适合总览看板首屏加载（减少 3 次往返）。

**Query 参数**：`start_date` / `end_date` / `user_id` / `top`（默认 10，1–100）

**响应示例**

```json
{
  "success": true,
  "data": {
    "summary": { "total_events": 1284, "total_saved_hours": 1420.6733, "...": "..." },
    "by_intent": [
      { "dimension_value": "root_cause", "event_count": 402, "ai_elapsed_ms": 31000000.0,
        "saved_hours": 516.6667, "saved_value": 62000.0 }
    ],
    "by_skill": [
      { "dimension_value": "capacity-analysis", "event_count": 96, "ai_elapsed_ms": 7200000.0,
        "saved_hours": 80.0, "saved_value": 9600.0 }
    ]
  },
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

> ⚠️ `by_skill` 为技能维度独立口径，**不可与 `summary` 相加**（见 [3.4 去重口径](#34-去重口径重要)）。

### 5.3 GET /api/ai-efficiency/timeline

人效趋势（从日聚合表实时 `GROUP BY`，周用 ISO 周 `2026-W37`，月用 `2026-09`）。

**Query 参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `start_date` | string | 否 | 近 30 天起 | `YYYY-MM-DD` |
| `end_date` | string | 否 | 今天 | `YYYY-MM-DD` |
| `granularity` | string | 否 | `day` | `day` / `week` / `month` |
| `user_id` | int | 否 | — | admin 可指定 |

**响应示例**

```json
{
  "success": true,
  "data": [
    { "period": "2026-09-13", "event_count": 62, "ai_elapsed_ms": 4210000.0,
      "saved_hours": 88.5417, "saved_value": 10625.0 },
    { "period": "2026-09-14", "event_count": 71, "ai_elapsed_ms": 4880000.0,
      "saved_hours": 102.0833, "saved_value": 12250.0 }
  ],
  "total": 2,
  "granularity": "day",
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

### 5.4 GET /api/ai-efficiency/by-intent

按分析类型下钻，按节省工时倒序。

**Query 参数**：`start_date` / `end_date` / `user_id` / `limit`（默认 50，1–500）

```json
{
  "success": true,
  "data": [
    { "dimension_value": "root_cause", "event_count": 402, "ai_elapsed_ms": 31000000.0,
      "saved_hours": 516.6667, "saved_value": 62000.0 },
    { "dimension_value": "oee", "event_count": 188, "ai_elapsed_ms": 14200000.0,
      "saved_hours": 157.7778, "saved_value": 18933.33 }
  ],
  "total": 2,
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

### 5.5 GET /api/ai-efficiency/by-skill

按技能下钻（办公 Agent 技能人效排行）。响应额外带 `note` 提示不可与总量相加。

**Query 参数**：`start_date` / `end_date` / `user_id` / `limit`（默认 50，1–500）

```json
{
  "success": true,
  "data": [
    { "dimension_value": "capacity-analysis", "event_count": 96, "ai_elapsed_ms": 7200000.0,
      "saved_hours": 80.0, "saved_value": 9600.0 }
  ],
  "total": 1,
  "note": "skill 维度为全部技能调用明细，独立于总量口径；当去重开启时不可与 /summary 相加",
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

### 5.6 GET /api/ai-efficiency/by-source

按来源下钻（`conversation` / `report`）。参数同 5.5。

```json
{
  "success": true,
  "data": [
    { "dimension_value": "conversation", "event_count": 1240, "ai_elapsed_ms": 96000000.0,
      "saved_hours": 1388.8889, "saved_value": 138000.0 }
  ],
  "total": 1,
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

### 5.7 GET /api/ai-efficiency/by-user

Top 用户人效排行。**仅 admin 可访问**，非 admin 返回 `403`。

**Query 参数**：`start_date` / `end_date` / `limit`（默认 50，1–500）

```json
{
  "success": true,
  "data": [
    { "user_id": 1002, "username": "张三", "event_count": 288, "ai_elapsed_ms": 21000000.0,
      "saved_hours": 350.0, "saved_value": 42000.0, "is_anonymous": false },
    { "user_id": 0, "username": "匿名用户", "event_count": 41, "ai_elapsed_ms": 2900000.0,
      "saved_hours": 48.3333, "saved_value": 5800.0, "is_anonymous": true }
  ],
  "total": 2,
  "start_date": "2026-08-16",
  "end_date": "2026-09-14",
  "currency": "CNY",
  "dedupe_tool_under_conversation": true
}
```

---

## 6. 明细与溯源接口

### 6.1 GET /api/ai-efficiency/records

人效明细分页审计。

**Query 参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `start_date` | string | 否 | — | `YYYY-MM-DD`（含当天） |
| `end_date` | string | 否 | — | `YYYY-MM-DD`（含当天） |
| `user_id` | int | 否 | — | admin 可指定 |
| `source_type` | string | 否 | — | `conversation` / `tool` / `skill` / `report` |
| `skill_name` | string | 否 | — | 按技能精确过滤 |
| `intent` | string | 否 | — | 按分析类型精确过滤 |
| `thread_id` | string | 否 | — | 按会话线程过滤 |
| `page` | int | 否 | `1` | 页码 |
| `page_size` | int | 否 | `20` | 每页条数，1–200 |
| `order_by` | string | 否 | `created_at` | `created_at` / `saved_hours` / `saved_value` / `ai_elapsed_ms` / `id` |
| `order_desc` | bool | 否 | `true` | 是否倒序 |

**响应示例**

```json
{
  "success": true,
  "items": [
    {
      "id": 10241,
      "event_id": "8f3c1a2b-...",
      "source_type": "conversation",
      "user_id": 1002,
      "username": "张三",
      "endpoint": "/chat/stream",
      "intent": "root_cause",
      "skill_name": null,
      "thread_id": "a1b2c3d4e5f6-1001",
      "request_id": "5b7e....",
      "ai_elapsed_ms": 92000.0,
      "multiplier": 60.0,
      "multiplier_key": "intent:root_cause",
      "hourly_rate": 120.0,
      "saved_hours": 1.5333,
      "saved_value": 184.0,
      "currency": "CNY",
      "capped": false,
      "status": "ok",
      "metadata_json": { "model": "deepseek-v4-flash", "llm_call_count": 6,
                         "skills": ["root-cause-analysis"] },
      "created_at": "2026-09-14 10:23:41"
    }
  ],
  "data": [ "…同上…" ],
  "total": 342,
  "page": 1,
  "page_size": 20,
  "pages": 18
}
```

> `items` 与 `data` 内容一致，`data` 为兼容其他接口命名习惯保留。

### 6.2 GET /api/ai-efficiency/conversation/{thread_id}

按会话线程汇总人效，用于「历史分析记录」关联对应的人效节省数据。

**路径参数**：`thread_id` — 会话线程 ID

**响应示例**

```json
{
  "success": true,
  "data": {
    "thread_id": "a1b2c3d4e5f6-1001",
    "total_events": 3,
    "total_ai_elapsed_ms": 210000.0,
    "total_ai_hours": 0.0583,
    "total_saved_hours": 3.6667,
    "total_saved_value": 440.0,
    "avg_multiplier": 62.86,
    "currency": "CNY",
    "by_skill": [
      { "skill_name": "root-cause-analysis", "event_count": 1, "saved_hours": 1.5333 },
      { "skill_name": "capacity-analysis", "event_count": 1, "saved_hours": 0.8 }
    ]
  }
}
```

> `total_events` / `total_saved_*` 为该线程**全部事件**（会话级 + 技能级）汇总，因此会大于「计入总量的主记录」口径，用于单会话溯源展示。

---

## 7. 元信息接口

### 7.1 GET /api/ai-efficiency/config

返回当前生效的人效核算配置，供前端展示口径说明。

**响应示例（启用）**

```json
{
  "success": true,
  "enabled": true,
  "data": {
    "enabled": true,
    "currency": "CNY",
    "default_multiplier": 10.0,
    "min_elapsed_ms": 3000.0,
    "max_saved_hours": 40.0,
    "multipliers": { "default": 10.0, "by_intent": { "...": 0 }, "by_endpoint": { "...": 0 }, "by_skill": { "...": 0 } },
    "labor_rate": { "default_hourly_rate": 80.0, "rates": { "root_cause": 120.0 } },
    "skill_whitelist": ["root-cause-analysis", "..."],
    "skill_blacklist": ["mysql-skill", "text2sql", "..."],
    "dedupe_tool_under_conversation": true,
    "formula": "saved_hours = ai_elapsed_ms / 3600000 * multiplier; saved_value = saved_hours * hourly_rate"
  }
}
```

**响应示例（未启用）**

```json
{ "success": true, "enabled": false, "data": { "enabled": false, "message": "人效价值分析当前未启用" } }
```

---

## 8. 与现有模块的联动

| 联动模块 | 联动方式 | 状态 |
|----------|----------|------|
| **AI 对话分析** | `/chat` 响应体新增 `efficiency` 字段；`/chat/stream` 的 SSE `done` 事件新增 `efficiency`；文案可直接取 `saved_hours` → 「本次节省 X 小时」 | ✅ 已交付 |
| **产线分析 / OEE 分析** | `tools/capacity_tools.py::finalize_capacity_report()` 在 MD→PDF 转换前自动追加「AI 人效价值分析」章节（含按分析类型/按技能表格，PDF 同步包含）；幂等不重复追加 | ✅ 已交付 |
| **办公 Agent 平台** | 工具/技能调用完成时按技能累计耗时，落 `source_type=skill` 记录；按 `skill_whitelist` 白名单计数、`skill_blacklist` 排除只读查询类技能 | ✅ 已交付 |
| **企业 AI 工业数据底座** | 新增数据域 `ai_efficiency`（2 张业务表 + 启动 init 钩子 + `dict/ai_efficiency_*_meta.json` 元数据，纳入 schema_registry 统一管理） | ✅ 已交付 |
| **历史分析记录** | 对话归档 metadata 新增 `efficiency`；`GET /api/ai-efficiency/conversation/{thread_id}` 支持按会话回溯 | ✅ 已交付 |
| **平台左侧导航入口** | 需前端源码重新编译，当前 `frontend/` 为编译产物 SPA | ⏸ 二期 |

**对话入口返回的 `efficiency` 结构**

```json
{
  "saved_hours": 1.5333,
  "saved_value": 184.0,
  "currency": "CNY",
  "multiplier": 60.0,
  "multiplier_key": "intent:root_cause",
  "hourly_rate": 120.0,
  "rate_key": "intent:root_cause",
  "ai_elapsed_ms": 92000.0,
  "source_type": "conversation",
  "capped": false
}
```

---

## 9. 错误码说明

| HTTP | 场景 | 响应体示例 |
|------|------|-----------|
| 400 | 日期格式错误 | `{"detail": "start_date 格式应为 YYYY-MM-DD"}` |
| 400 | 起止倒置 | `{"detail": "start_date 不能晚于 end_date"}` |
| 400 | 跨度过大 | `{"detail": "时间跨度不能超过 1098 天"}` |
| 400 | `thread_id` 为空 | `{"detail": "thread_id 不能为空"}` |
| 400 | 未知聚合维度（内部调用） | `{"detail": "未知聚合维度: 'xxx'，可选 ('all', 'intent', 'skill', 'source')"}` |
| 401 | 缺少 / 无效 Token | `{"detail": "未提供有效的 Bearer Token"}` |
| 403 | 非 admin 访问 `/by-user` | `{"detail": "仅管理员可查看跨用户人效排行"}` |
| 500 | 查询异常 | `{"detail": "人效数据查询失败: ..."}` |

---

## 10. 前端集成示例

**JavaScript（总览看板）**

```javascript
const BASE = 'http://localhost:8000';
const headers = { Authorization: `Bearer ${token}` };

// 首屏：一次取全
const res = await fetch(`${BASE}/api/ai-efficiency/overview?top=10`, { headers });
const { data, dedupe_tool_under_conversation } = await res.json();

console.log(`累计节省 ${data.summary.total_saved_hours.toFixed(2)} 小时，`
          + `折合 ¥${data.summary.total_saved_value.toLocaleString()}`);

// 图表数据
const trend = data.by_intent.map(r => ({ name: r.dimension_value, value: r.saved_hours }));

// 注意：技能维度不可与总量相加
if (dedupe_tool_under_conversation) {
  console.warn('技能维度统计独立于总量，请勿求和');
}
```

**Python（按会话回溯人效）**

```python
import requests

r = requests.get(
    "http://localhost:8000/api/ai-efficiency/conversation/a1b2c3d4e5f6-1001",
    headers={"Authorization": f"Bearer {token}"},
    timeout=10,
)
d = r.json()["data"]
print(f"会话 {d['thread_id']}：节省 {d['total_saved_hours']:.2f} 小时 / ¥{d['total_saved_value']:.2f}")
```

**「本次节省 X 小时」提示（后端已给出字段，前端二期接入）**

```javascript
// SSE done 事件
eventSource.onmessage = (e) => {
  const msg = JSON.parse(e.data);
  if (msg.type === 'done' && msg.efficiency) {
    const h = msg.efficiency.saved_hours;
    if (h >= 0.1) showToast(`本次节省 ${h.toFixed(2)} 小时`);
  }
};
```

---

## 11. 附录：部署与运维

### 11.1 首次部署

```bash
# 建库 + 建表 + 打印当前核算配置 + 端到端自检（幂等，可重复执行）
python init_ai_efficiency_database.py --verify
```

`server.py` 启动时会自动调用 `init_ai_efficiency_tables()`（只建表不建库），因此首次部署必须先执行上面的脚本。

### 11.2 业务配置热更新

编辑 `config/ai_efficiency_config.json` 后**无需重启**（按 mtime 自动重载），但：

> ⚠️ 配置变更**只对之后产生的人效记录生效**，历史 `saved_hours` / `saved_value` 保持当时写入值，**不回溯重算**。这是为了保证人效数据可审计。

### 11.3 对账

日聚合由明细增量 UPSERT 得到；若怀疑不一致，可从明细全量重建某日聚合（幂等）：

```python
from ai_efficiency.repo import rebuild_daily
rebuild_daily("2026-09-14")   # 返回重建后的聚合行数
```

### 11.4 数据保留

```python
from ai_efficiency.repo import cleanup_old_records
cleanup_old_records(730)   # 清理 730 天前的明细，返回删除行数
```

### 11.5 演示数据（联调 / 前端可视化）

前端联调或演示环境若暂无真实数据，可用一键脚本生成 **近 90 天** 的拟真明细：

```bash
python mock_ai_efficiency_data.py --days 90 --reset --preview
```

脚本流程：

1. `ensure_database()` —— 数据库不存在则创建（含字符集）；
2. `init_ai_efficiency_tables()` —— 幂等建表；
3. `--reset` —— 仅删除 `event_id LIKE 'mock-%'` 的演示明细（幂等覆盖，不动真实数据）；
4. 生成明细并批量写入 `ai_efficiency_record`（`created_at` 显式回填到历史日期）；
5. 按日调用 `rebuild_daily()` 重建 `ai_efficiency_daily` 聚合。

| 参数 | 说明 |
|------|------|
| `--days N` | 生成最近 N 天，默认 `90`（1–1090） |
| `--seed N` | 随机种子，默认 `20260914`（同种子结果可复现） |
| `--reset` | 先删 `mock-` 前缀明细再生成（推荐） |
| `--truncate` | **清空两张表**并重置自增（会删除真实数据，谨慎） |
| `--clean` | 删除全部演示数据，并按受影响日期重建聚合 |
| `--no-rebuild` | 跳过日聚合重建 |
| `--preview` | 生成后打印各接口返回样例 |
| `--dry-run` | 只生成不写库 |

生成的数据刻意贴近真实使用形态，便于图表自然：

- 身份取自 `users` 表真实账号，并按活跃度加权（含约 2.5% 匿名事件，`user_id` 为 `0` 哨兵 / `NULL`）；
- 双峰工作时段（9–11 点、14–17 点），周末显著回落，周一为峰值；
- 全期呈缓慢上升趋势，便于观察趋势线的斜率；
- 约 1.8% 事件 `status='error'`（不计入聚合，用于验证过滤逻辑）；
- 固定注入少量超长会话，触发 `max_saved_hours` 封顶（`capped=true`），用于展示封顶标记；
- 意图覆盖 `root_cause / capacity / oee / compare / complex / health_inspection / device_report / data_query / chat / finance`，并带少量办公 Agent 技能事件。

> ⚠️ 演示数据仅用于可视化与联调，**上线前务必执行 `python mock_ai_efficiency_data.py --clean` 清除**。

### 11.6 独立本地预览页（联调 / 演示）

除了 `mock_ai_efficiency_data.py`，还提供一个**零依赖、离线可用**的单文件预览页生成器：

```bash
python gen_ai_efficiency_preview.py --days 90        # 生成 ai_efficiency_preview.html
python gen_ai_efficiency_preview.py --days 30 -o /tmp/preview.html
python gen_ai_efficiency_preview.py --days 90 --open  # 生成后尝试用浏览器打开
```

产物 `ai_efficiency_preview.html`：

- **零依赖**：不引用任何 CDN / 外部 JS / 字体 / 图片，图表（折线、横向条形、环形）全部用原生 SVG + 原生 JS 手绘；
- **零服务**：直接双击或 `file://` 打开即可，**无需启动 `server.py`**，也不经过 JWT 鉴权；
- **数据为快照**：生成时把接口数据内联在 HTML 内，之后不随数据库变化；刷新数据只需重跑脚本。

页面包含：KPI 总览卡（事件数 / AI 实际耗时 / 等效节省工时 / 节省价值 / 平均折算系数）、人效趋势（按日 / 周 / 月切换，带悬浮提示）、分析类型分布、技能分布、来源构成环形图、用户人效排行、人效明细表（点击 `conversation` 行可下钻该会话的技能构成）、核算参数、口径说明。

> 用途说明：该页面是**独立演示页**，不修改编译后的前端产物，也不依赖平台的导航菜单，仅用于接口联调可视化与效果演示。

### 11.7 相关文件

| 文件 | 职责 |
|------|------|
| `config/ai_efficiency_config.json` | 折算系数 / 工时单价 / 白黑名单（热更新） |
| `core/ai_efficiency.py` | 计算核心（配置加载、系数匹配、人效计算、报告章节渲染） |
| `ai_efficiency/models.py` | 表结构 DDL 委派 + 幂等初始化 |
| `ai_efficiency/repo.py` | 数据访问层（唯一接触 DB 的模块） |
| `routes/ai_efficiency_routes.py` | REST API 路由 |
| `tools/capacity_tools.py` | 报告末尾追加人效章节 |
| `dict/ai_efficiency_record_meta.json` | 表元数据（schema_registry 数据底座） |
| `dict/ai_efficiency_daily_meta.json` | 表元数据（schema_registry 数据底座） |
| `skills/mysql-skill/schema/ai_efficiency.json` | MySQL schema 真相源（domain=`ai_efficiency`） |
| `init_ai_efficiency_database.py` | 一键初始化脚本 |
| `mock_ai_efficiency_data.py` | 演示数据生成 / 清理脚本 |
| `gen_ai_efficiency_preview.py` | 独立本地 HTML 预览页生成器 |
| `test_ai_efficiency.py` | 单元测试 |

---

*文档由 AI 人效价值分析模块维护。人效口径变更请同步更新本文件第 3 章。*
