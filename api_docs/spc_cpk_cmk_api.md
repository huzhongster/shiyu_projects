# SPC / CPK / CMK 监控 API 技术文档（完整版 v3.1）

> **版本**: v3.1（新增整线实时健康总览 line/health；整合前几轮 SPC 升级：Xbar-R 子组图 / Z 值稳定图 / 黄红灯两级预警 / CPK 趋势增强）
> **更新日期**: 2026-08-12
> **Base URL**: `http://<host>:8000`
> **API Prefix**: `/api/quality`
> **面向对象**: 前端开发 / 大屏开发 / 第三方系统集成 / 测试人员
> **多产线**: 所有端点支持 `?line=`（`seat_line` 焊装线=默认 / `seat_rail` 滑轨装配线）
> **配套文档**: `spc_control_chart_frontend.md`（控制图 ECharts 规格）、`cpk_trend_chart_frontend.md`（CPK 趋势图规格）、`SPC_CPK_CMK指标定义.md`（业务概念）

---

## 目录

1. [文档说明与变更汇总](#1-文档说明与变更汇总)
2. [通用约定](#2-通用约定)
3. [核心概念](#3-核心概念)
   - [3.1 SPC / CPK / CMK 三者关系](#31-spc--cpk--cmk-三者关系)
   - [3.2 三种控制图类型](#32-三种控制图类型)
   - [3.3 黄灯 / 红灯两级预警（新增）](#33-黄灯--红灯两级预警新增)
   - [3.4 西部电气 8 准则（保留）](#34-西部电气-8-准则保留)
   - [3.5 能力分级标准（CPK/CMK）](#35-能力分级标准cpkcmk)
   - [3.6 调度任务与数据流](#36-调度任务与数据流)
4. [接口总览](#4-接口总览)
5. [规格限配置 CRUD](#5-规格限配置-crud)
   - [5.1 GET /specifications — 规格列表](#51-get-specifications--规格列表)
   - [5.2 GET /specifications/meta/{device_id} — 设备指标元数据](#52-get-specificationsmetadevice_id--设备指标元数据)
   - [5.3 GET /specifications/{spec_id} — 单条规格](#53-get-specificationsspec_id--单条规格)
   - [5.4 POST /specifications — 创建规格](#54-post-specifications--创建规格)
   - [5.5 PUT /specifications/{spec_id} — 更新规格](#55-put-specificationsspec_id--更新规格)
   - [5.6 DELETE /specifications/{spec_id} — 删除规格](#56-delete-specificationsspec_id--删除规格)
6. [SPC 控制限接口](#6-spc-控制限接口)
   - [6.1 GET /spc/control-limits — 查询单值控制限](#61-get-spccontrol-limits--查询单值控制限)
   - [6.2 POST /spc/calculate — 手动计算单值控制限](#62-post-spccalculate--手动计算单值控制限)
   - [6.3 Xbar-R 控制限落库说明](#63-xbar-r-控制限落库说明)
7. [控制图数据接口（核心）](#7-控制图数据接口核心)
   - [7.1 请求参数（输入）](#71-请求参数输入)
   - [7.2 chart_type=individual 单值图](#72-chart_typeindividual-单值图)
   - [7.3 chart_type=xbar_r 子组均值-极差图](#73-chart_typexbar_r-子组均值-极差图)
   - [7.4 chart_type=stabilized Z 值稳定图](#74-chart_typestabilized-z-值稳定图)
   - [7.5 边界与空态](#75-边界与空态)
8. [CPK / CMK 能力指数接口](#8-cpk--cmk-能力指数接口)
   - [8.1 GET /capability/index — 最新能力指数](#81-get-capabilityindex--最新能力指数)
   - [8.2 GET /capability/trend — 能力趋势（含 gap 增强）](#82-get-capabilitytrend--能力趋势含-gap-增强)
   - [8.3 GET /capability/distribution — 分布直方图](#83-get-capabilitydistribution--分布直方图)
   - [8.4 POST /capability/calculate — 手动计算 CPK/CMK](#84-post-capabilitycalculate--手动计算-cpkcmk)
   - [8.5 GET /capability/dashboard — 整线能力看板](#85-get-capabilitydashboard--整线能力看板)
9. [告警接口](#9-告警接口)
   - [9.1 GET /spc/alarms — SPC 判异告警（tier 筛选）](#91-get-spcalarms--spc-判异告警tier-筛选)
   - [9.2 POST /spc/alarms/{event_id}/ack — 确认告警](#92-post-spcalarmsevent_idack--确认告警)
   - [9.3 GET /alarms/unified — 统一告警（SPC+阈值）](#93-get-alarmsunified--统一告警spc阈值)
10. [汇总与报告](#10-汇总与报告)
    - [10.1 GET /overview — 整线设备质量总览](#101-get-overview--整线设备质量总览)
    - [10.2 GET /summary — 整线质量汇总](#102-get-summary--整线质量汇总)
    - [10.3 GET /report — 单设备参数综合报告](#103-get-report--单设备参数综合报告)
    - [10.4 GET /line/health — 整线实时健康总览](#104-get-linehealth--整线实时健康总览)
11. [错误码与边界](#11-错误码与边界)
12. [完整 curl 测试样例集](#12-完整-curl-测试样例集)
13. [变更记录](#13-变更记录)

---

## 1. 文档说明与变更汇总

本文件是 **SPC / CPK / CMK 监控体系的唯一权威 API 文档**，覆盖 `/api/quality/*` 全部 20 个端点。相比 v2.0，本版本整合了最近几轮的接口改动：

| 变更 | 说明 | 影响端点 |
|------|------|---------|
| **控制图三图型** | `chart-data` 新增 `chart_type`：`individual`（默认）/ `xbar_r`（子组均值-极差）/ `stabilized`（Z 值稳定图，小批量） | 7 控制图数据接口 |
| **子组参数** | 新增 `subgroup_size`（2~10，默认 5） | 7 控制图数据接口 |
| **黄灯/红灯两级预警** | 新增 rule_index 9-12 业务规则（连续 2 点超 2σ / 连续 7 点趋势 / 连续 3 点超 3σ / 连续 8 点同侧），与 WE8 并行 | 7.2 violations、9.1 告警、9.3 统一告警 |
| **tier 筛选与派生** | 告警列表支持 `tier=yellow\|red\|we8` 筛选；每条告警派生 `tier` 字段（不落库） | 9.1、9.3 |
| **Xbar-R 控制限表** | 新表 `spc_xbar_r_limits`，调度器每日 02:05 批量计算 | 6.3、7.3 |
| **Z 稳定图基线** | 复用单值控制限（μ/σ）作基线，实时计算不落库 | 7.4 |
| **CPK 趋势增强** | `capability/trend` 新增 `reference`（1.67/1.33 参考线）、`items[].gap/level/color`、`summary` 统计摘要 | 8.2 |
| **能力看板/总览** | `capability/dashboard`、`overview` 分级分布、平均 Cpk、未确认告警数 | 8.5、10.1 |
| **整线实时健康总览** | 新增 `line/health`：/overview 全部快照 + 每参数 `latest` 实测值与实时判异 `health`（WE8 + 两级规则） | 10.4 |

**向后兼容**：`chart_type` 缺省为 `individual` 时响应与原版完全一致（仅新增 `violations[].tier` 字段）；`capability/trend` 的 items 仅新增字段不改动原有字段。

---

## 2. 通用约定

### 2.1 认证
沿用质量模块现有鉴权（若启用）：请求头 `Authorization: Bearer <token>`。

### 2.2 多产线
- 查询参数 `line`：`seat_line`（焊装线，默认） / `seat_rail`（滑轨装配线）。
- 产线决定 InfluxDB bucket（`seat_line_data` / `seat_rail_line_data`）与设备拓扑。
- 非法 `line` 返回 **400**。

### 2.3 设备 ID
- 大小写不敏感，后端按产线拓扑自动归一化为大写（`fs02` → `FS02`）。
- 不在拓扑中的设备返回 **404**。

### 2.4 时间窗口
- `start` 使用 InfluxDB 相对语法：`-24h` / `-7d` / `-30d` / `-60m`（负号前缀）。
- 响应中时间字段为 ISO8601 字符串（`2026-08-07T02:05:00Z`）或 `YYYY-MM-DD HH:MM:SS`（MySQL DATETIME）。

### 2.5 分页
- `page`（≥1，默认 1）、`page_size`（1~200，默认 50）。
- 响应统一为 `{"total": n, "page": p, "page_size": s, "items": [...]}`。

### 2.6 精度
- SPC 限值/子组统计量保留 6 位小数；CPK/CMK 均值/σ 保留 4 位小数。
- σ 一律采用**样本标准差**（ddof=1，与 Excel STDEV.S / Minitab 一致）。

---

## 3. 核心概念

### 3.1 SPC / CPK / CMK 三者关系

```mermaid
flowchart LR
    A[设备调试完成] --> B[CMK 设备能力验收<br/>连续 50 件 · Cmk≥1.67]
    B -->|不达标 整改设备| A
    B --> C[小批量试产<br/>SPC 控制图确认统计受控]
    C -->|SPC 无异常| D[计算 CPK<br/>安全件 Cpk≥1.67 · 一般件≥1.33]
    D -->|达标| E[正式量产]
    E --> F[SPC 实时监控漂移<br/>每分钟判异 · 黄红灯预警]
    F -->|报警| G[排查根因 · CAPA]
    G --> F
    E --> H[定期复盘 Cpk 趋势]
    H --> F
```

| 指标 | 关注点 | 阶段 | 波动来源 | 判定标准 | 备注 |
|------|--------|------|---------|---------|------|
| **CMK** | 设备单机能力 | 设备验收 / 大修后试生产 | 尽量隔离人、料，只看设备波动 | Cmk ≥ 1.67 | 短周期连续取样（默认最近 50 点）；只代表机器硬件 |
| **CPK** | 完整制造过程能力 | 试产 & 量产 | 5M1E 全部波动（人、机、料、法、环） | 安全件 Cpk ≥ 1.67；一般件 ≥ 1.33 | 前提：SPC 过程统计受控 |
| **SPC** | 过程波动实时监控 | 量产全程 | 识别普通 / 特殊原因变异 | 控制图判异规则（WE8 + 两级预警） | 工具，不输出能力数值，预警漂移 |

### 3.2 三种控制图类型

| chart_type | 名称 | 适用场景 | 数据粒度 | 控制限来源 |
|-----------|------|---------|---------|-----------|
| `individual` | 单值控制图（I 图） | 常规监控 | 单点 | `spc_control_limits`（μ±3σ） |
| `xbar_r` | 子组均值-极差图（Xbar-R） | 每子组 n 个样本（默认 5） | 子组 | `spc_xbar_r_limits`（A2·R̄、D3/D4·R̄） |
| `stabilized` | Z 值稳定图 | 小批量 / 跨参数对比 | 子组 | 恒定 ±3/±2（基线取最新单值控制限 μ/σ） |

### 3.3 黄灯 / 红灯两级预警（新增）

| 层级 | 语义 | 处置 | severity | rule_index | alarm_type | 规则 |
|------|------|------|----------|-----------|-----------|------|
| 🔶 **黄灯** `yellow` | 过程出现异常倾向 | 通知工艺员关注 | `warning` | 9 | `yellow_2sigma_2` | 连续 2 点超出同侧 2σ |
| 🔶 **黄灯** `yellow` | 过程出现异常倾向 | 通知工艺员关注 | `warning` | 10 | `yellow_trend_7` | 连续 7 点单调上升/下降 |
| 🔴 **红灯** `red` | 过程已失控 | 立即停机排查、启动 CAPA | `severe` | 11 | `red_3sigma_3` | 连续 3 点超出同侧 3σ |
| 🔴 **红灯** `red` | 过程已失控 | 立即停机排查、启动 CAPA | `severe` | 12 | `red_run_8` | 连续 8 点位于中心线同侧 |

- 判据均为**严格不等式**（恰好等于 σ 边界不触发）。
- σ 由单值控制限推导：`σ = (UCL − CL) / 3`。
- 与 WE8 **并行触发、互不替代**：同一点可能同时命中黄灯规则与 WE8 规则，各成一条告警。

### 3.4 西部电气 8 准则（保留）

| rule_index | alarm_type | severity | 描述 |
|-----------|-----------|----------|------|
| 1 | `beyond_ucl` / `beyond_lcl` | severe | 单点超出 3σ 控制限 |
| 2 | `run_9` | major | 连续 9 点位于中心线同侧 |
| 3 | `trend_6` | major | 连续 6 点单调上升或下降 |
| 4 | `alternating_14` | warning | 连续 14 点交替上下 |
| 5 | `zone_a_2of3` | warning | 连续 3 点中 2 点落在同侧 2σ 以外 |
| 6 | `zone_b_4of5` | warning | 连续 5 点中 4 点落在同侧 1σ 以外 |
| 7 | `hugging_center_15` | warning | 连续 15 点落在中心线 1σ 以内 |
| 8 | `beyond_1sigma_8` | warning | 连续 8 点落在中心线两侧 1σ 以外 |

**tier 派生规则**（由 `alarm_type` 推导，不落库）：

| alarm_type | tier |
|-----------|------|
| `yellow_2sigma_2` / `yellow_trend_7` | `yellow` |
| `red_3sigma_3` / `red_run_8` | `red` |
| WE8 规则（1-8） | `null`（前端归为 we8） |

前端颜色约定：黄灯 `#FFC107` / 红灯 `#F44336` / WE8 灰 `#9E9E9E`。

### 3.5 能力分级标准（CPK/CMK）

| capability_level | 判定 | 中文标签 | 前端配色 |
|-----------------|------|---------|---------|
| `excellent` | Cpk ≥ 1.67 | 优秀 | `#4CAF50` 绿 |
| `qualified` | 1.33 ≤ Cpk < 1.67 | 合格 | `#FF9800` 橙 |
| `unqualified` | Cpk < 1.33 | 不合格 | `#F44336` 红 |
| `unknown` | 未计算 / σ=0 | 未计算 | `#9E9E9E` 灰 |

计算约定：
- Cp = (USL − LSL) / (6σ)；Cpk = min((USL−μ)/(3σ), (μ−LSL)/(3σ))；双侧规格时附 Cpm。
- 单侧规格（只有 USL 或 LSL）时只算有界一侧的 Cpk。
- **CMK**：取最近连续 `sample_size`（默认 50）点，phase=`commissioning`，记录物料批次与操作员。
- **CPK**：取整个窗口（默认 -30d），phase=`production`，最小样本量 20。

### 3.6 调度任务与数据流

| 调度任务 | 时间 | 说明 |
|---------|------|------|
| SPC 控制限 | 每日 **02:00** | `spc_control_limits` 批量计算（窗口 -30d，样本 ≥20） |
| Xbar-R 控制限 | 每日 **02:05** | `spc_xbar_r_limits` 批量计算（子组 n=5，≥10 个子组） |
| CPK | 每日 **03:00** | `process_capability_index` 批量计算（phase=production） |
| CMK | 每周日 **04:00** | 批量计算（phase=commissioning，最近 50 点） |
| SPC 判异 | **每分钟** | 对最新数据执行 WE8 + 两级规则，命中写 `spc_alarm_events`（10 分钟按 alarm_type 去重） |

```mermaid
flowchart LR
    A[InfluxDB<br/>seat_line_data / seat_rail_line_data] -->|采样| B[统计引擎<br/>mean / std / 能力指数 / 判异]
    B --> C[(MySQL<br/>规格限 / 控制限 / Xbar-R / 能力 / 告警 / 日志)]
    C --> D[FastAPI<br/>/api/quality/*]
    D --> E[前端看板 / 大屏]
    F[调度器<br/>02:00 SPC · 02:05 Xbar-R · 03:00 CPK · 周日04:00 CMK · 每分钟判异] --> B
```

> **数据来源说明**：InfluxDB 原始数据由 MQTT 生产者（模拟器/采集器）实时写入；MySQL 质量表均为调度器批量计算落库，非实时写入。

---

## 4. 接口总览

| # | 方法 | 路径 | 说明 | 变更 |
|---|------|------|------|------|
| 1 | GET | `/specifications` | 规格限列表 | 原样 |
| 2 | GET | `/specifications/meta/{device_id}` | 设备指标元数据 | 原样 |
| 3 | GET | `/specifications/{spec_id}` | 单条规格 | 原样 |
| 4 | POST | `/specifications` | 创建规格 | 原样 |
| 5 | PUT | `/specifications/{spec_id}` | 更新规格 | 原样 |
| 6 | DELETE | `/specifications/{spec_id}` | 删除规格 | 原样 |
| 7 | GET | `/spc/control-limits/{device_id}/{metric_field}` | 单值控制限查询 | 原样 |
| 8 | POST | `/spc/calculate/{device_id}/{metric_field}` | 手动计算单值控制限 | 原样 |
| 9 | GET | `/spc/chart-data/{device_id}/{metric_field}` | **控制图数据（三图型）** | ✅ `chart_type` / `subgroup_size` |
| 10 | GET | `/capability/index/{device_id}/{metric_field}` | 最新 CPK/CMK | 原样 |
| 11 | GET | `/capability/trend/{device_id}/{metric_field}` | 能力趋势 | ✅ `reference`/`gap`/`summary` |
| 12 | GET | `/capability/distribution/{device_id}/{metric_field}` | 分布直方图 | 原样 |
| 13 | POST | `/capability/calculate/{device_id}/{metric_field}` | 手动计算 CPK/CMK | 原样 |
| 14 | GET | `/capability/dashboard` | 整线能力看板 | 原样 |
| 15 | GET | `/spc/alarms` | SPC 判异告警列表 | ✅ `tier` 筛选 + `tier` 字段 |
| 16 | POST | `/spc/alarms/{event_id}/ack` | 确认告警 | 原样 |
| 17 | GET | `/alarms/unified` | 统一告警（SPC+阈值） | ✅ SPC 条目 `tier` 字段 |
| 18 | GET | `/overview` | 整线设备质量总览 | 原样 |
| 19 | GET | `/summary` | 整线质量汇总 | 原样 |
| 20 | GET | `/report/{device_id}/{metric_field}` | 单设备参数综合报告 | 原样 |
| 21 | GET | `/line/health` | **整线实时健康总览（实时增强版）** | ✅ 新增 |

---

## 5. 规格限配置 CRUD

### 5.1 GET /specifications — 规格列表

```
GET /api/quality/specifications?device_id=FS02&bucket=seat_line_data&enabled_only=true&page=1&page_size=50
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` | string | - | - | 按设备过滤 |
| `metric_field` | string | - | - | 按指标字段过滤 |
| `bucket` | string | - | - | 按 bucket 过滤 |
| `enabled_only` | bool | - | false | 仅启用状态（enabled=1） |
| `page` / `page_size` | int | - | 1 / 50 | 分页 |

**响应（返回）**：

```json
{
  "total": 3,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 1, "tenant_id": "default", "device_id": "FS02",
      "metric_field": "weld_current_a", "metric_label": "焊接电流A",
      "bucket": "seat_line_data",
      "usl": 300.0, "lsl": 260.0, "target_value": 280.0,
      "unit": "A", "source_type": "manual",
      "requires_review": 0, "derived_from_window": null,
      "enabled": 1, "remark": "焊接电流规格",
      "created_by": 1, "created_at": "2026-07-01 10:00:00",
      "updated_at": "2026-07-01 10:00:00"
    }
  ]
}
```

**curl**：

```bash
curl -s "http://localhost:8000/api/quality/specifications?device_id=FS02&enabled_only=true"
```

### 5.2 GET /specifications/meta/{device_id} — 设备指标元数据

```
GET /api/quality/specifications/meta/FS02
```

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "device_name": "FS02-焊装工位",
  "key_fields": ["weld_current_a", "weld_voltage_b", "weld_pressure"],
  "latest_values": { "weld_current_a": 282.4, "weld_voltage_b": 22.1 },
  "configured": { "weld_current_a": { "id": 1, "usl": 300.0, "lsl": 260.0, "enabled": 1 } }
}
```

**说明**：`key_fields` 来自拓扑；`latest_values` 为近 1d 各字段最新实测值（辅助填规格）；`configured` 已配置字段（避免重复创建）。

### 5.3 GET /specifications/{spec_id} — 单条规格

```
GET /api/quality/specifications/1
```

**响应**：单条规格行（字段同 5.1 items）。不存在返回 404。

### 5.4 POST /specifications — 创建规格

```
POST /api/quality/specifications
Content-Type: application/json
```

**请求体（输入）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "metric_label": "焊接电流A",
  "usl": 300.0,
  "lsl": 260.0,
  "target_value": 280.0,
  "unit": "A",
  "source_type": "manual",
  "remark": "焊接电流规格"
}
```

**响应（返回）**：

```json
{ "success": true, "spec_id": 4 }
```

**错误场景**：
- 同一 (device_id, metric_field, bucket) 已存在 → **409**：`{"detail": "该设备已配置指标 weld_current_a 的规格限"}`
- `metric_field` 为空 → **400**
- 设备不在拓扑 → **404**

### 5.5 PUT /specifications/{spec_id} — 更新规格

```
PUT /api/quality/specifications/4
Content-Type: application/json
```

**请求体（输入，仅传需要更新的字段）**：

```json
{ "usl": 310.0, "lsl": 250.0, "remark": "2026-08 工艺变更" }
```

**响应（返回）**：

```json
{ "success": true, "spec_id": 4, "changed": 1 }
```

不存在返回 404。

### 5.6 DELETE /specifications/{spec_id} — 删除规格

```
DELETE /api/quality/specifications/4
```

**响应（返回）**：

```json
{ "success": true, "spec_id": 4, "deleted": 1 }
```

不存在返回 404。

---

## 6. SPC 控制限接口

### 6.1 GET /spc/control-limits — 查询单值控制限

```
GET /api/quality/spc/control-limits/FS02/weld_current_a?history=true
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` / `metric_field` | path | ✅ | - | 设备 / 指标 |
| `history` | bool | - | false | true 时附带最近 30 条历史 |
| `line` | query | - | seat_line | 产线 |

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "latest": {
    "id": 12, "device_id": "FS02", "metric_field": "weld_current_a",
    "bucket": "seat_line_data",
    "cl": 284.0, "ucl": 287.0, "lcl": 281.0, "sigma": 1.0,
    "sample_size": 100, "sample_window": "-30d",
    "window_start": "2026-07-08 02:00:00", "window_end": "2026-08-07 02:00:00",
    "calculated_at": "2026-08-07 02:00:00", "source": "scheduler"
  },
  "history": [
    { "id": 11, "cl": 283.5, "ucl": 286.8, "lcl": 280.2, "sigma": 1.1,
      "sample_size": 95, "sample_window": "-30d", "calculated_at": "2026-08-06 02:00:00", "source": "scheduler" }
  ]
}
```

**边界**：未计算过 → `latest: null`（`history=true` 时 `history: []`）。

### 6.2 POST /spc/calculate — 手动计算单值控制限

```
POST /api/quality/spc/calculate/FS02/weld_current_a
Content-Type: application/json
```

**请求体（输入）**：

```json
{ "window": "-30d" }
```

**响应（返回，source=manual）**：

```json
{
  "success": true,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "cl": 284.0, "ucl": 287.0, "lcl": 281.0, "sigma": 1.0,
  "sample_size": 100,
  "window": "-30d",
  "record_id": 12
}
```

**错误场景**：
- 样本不足（< 20）→ **400**：`{"detail": "样本不足：窗口 -30d 内仅 15 个有效点（最少 20）"}`
- InfluxDB 查询失败 → **500**

### 6.3 Xbar-R 控制限落库说明

- **自动**：调度器每日 **02:05** 对启用规格限参数批量计算（窗口 -30d，子组 n=5），写入 `spc_xbar_r_limits`。
- **前置条件**：≥10 个子组（窗口内 ≥ 5×10=50 个有效点），否则该参数跳过。
- 前端通过 `chart_type=xbar_r` 读取 `xbar_limits`；`null` 表示尚未满足计算条件或任务未运行。
- 当前**无** Xbar-R 手动计算端点（如需实时触发请联系后端）。

表字段（响应中直接返回）：`subgroup_size`、`subgroup_count`、`xbar_cl/xbar_ucl/xbar_lcl`、`r_cl/r_ucl/r_lcl`、`sigma_est`、`sample_window`、`window_start/window_end`、`calculated_at`、`source`。

---

## 7. 控制图数据接口（核心）

```
GET /api/quality/spc/chart-data/{device_id}/{metric_field}
```

### 7.1 请求参数（输入）

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` | path | ✅ | - | 设备/工位 ID（如 FS02，大小写不敏感） |
| `metric_field` | path | ✅ | - | 指标字段（如 weld_current_a） |
| `start` | query | - | `-24h` | 回溯窗口（相对语法） |
| `chart_type` | query | - | `individual` | `individual` / `xbar_r` / `stabilized`，非法值 → 400 |
| `subgroup_size` | query | - | `5` | 子组大小 n（2~10，仅 xbar_r / stabilized 生效） |
| `line` | query | - | `seat_line` | 产线 |

**公共响应字段**（三种图型均包含）：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "start": "-24h",
  "sample_count": 120
}
```

### 7.2 chart_type=individual 单值图

```
GET /api/quality/spc/chart-data/FS02/weld_current_a?chart_type=individual
```

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "start": "-24h",
  "sample_count": 120,
  "chart_type": "individual",

  "points": [
    { "t": "2026-08-07T01:59:00Z", "value": 282.4 },
    { "t": "2026-08-07T02:01:00Z", "value": 288.9 }
  ],

  "control_limits": {
    "id": 12, "device_id": "FS02", "metric_field": "weld_current_a",
    "bucket": "seat_line_data", "cl": 284.0, "ucl": 287.0, "lcl": 281.0,
    "sigma": 1.0, "sample_size": 100, "calculated_at": "2026-08-07 02:00:00",
    "source": "scheduler"
  },

  "violations": [
    {
      "point_index": 119,
      "rule_index": 1,
      "alarm_type": "beyond_ucl",
      "tier": null,
      "severity": "severe",
      "detail": "单点超出上控制限 UCL（>3σ）",
      "value": 288.9
    },
    {
      "point_index": 119,
      "rule_index": 9,
      "alarm_type": "yellow_2sigma_2",
      "tier": "yellow",
      "severity": "warning",
      "detail": "连续2点超出同侧2σ（黄灯预警）",
      "value": 288.9
    }
  ]
}
```

**字段说明**：

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `points[].t` / `.value` | 采样时间 / 采样值 | x/y 轴 |
| `control_limits` | 最新单值控制限；`null` = 未生成 | markLine UCL/CL/LCL |
| `violations[].point_index` | 命中规则标注点索引（当前=最新采样点） | 标记坐标 |
| `violations[].rule_index` | 规则编号 1-12 | 图例/调试 |
| `violations[].alarm_type` | 规则标识 | 规则文案映射 |
| `violations[].tier` | `yellow` / `red` / `null`（WE8） | 标记颜色 |
| `violations[].severity` | `severe` / `major` / `warning` | 告警等级 |
| `violations[].detail` | 中文规则描述 | tooltip |
| `violations[].value` | 标注点数值 | tooltip |

> `points` 最多最近 1000 点；`control_limits` 为 `null` 时 `violations` 为空。

### 7.3 chart_type=xbar_r 子组均值-极差图

```
GET /api/quality/spc/chart-data/FS02/weld_current_a?chart_type=xbar_r&subgroup_size=5
```

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "start": "-24h",
  "sample_count": 120,
  "chart_type": "xbar_r",
  "subgroup_size": 5,

  "subgroups": [
    { "index": 1, "n": 5, "xbar": 282.4, "r": 5.0, "t": "2026-08-07T00:00:00Z" },
    { "index": 2, "n": 5, "xbar": 286.6, "r": 6.0, "t": "2026-08-07T00:05:00Z" }
  ],

  "xbar_limits": {
    "id": 1, "device_id": "FS02", "metric_field": "weld_current_a",
    "bucket": "seat_line_data", "subgroup_size": 5, "subgroup_count": 24,
    "xbar_cl": 284.0, "xbar_ucl": 286.88, "xbar_lcl": 281.12,
    "r_cl": 5.0, "r_ucl": 10.57, "r_lcl": 0.0,
    "sigma_est": 2.15,
    "sample_window": "-30d",
    "window_start": "2026-07-08 02:05:00", "window_end": "2026-08-07 02:05:00",
    "calculated_at": "2026-08-07 02:05:00", "source": "scheduler"
  },

  "control_limits": { "cl": 284.0, "ucl": 287.0, "lcl": 281.0, "sigma": 1.0 },
  "violations": []
}
```

**字段说明**：

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `subgroups[].index` | 子组序号（1 起） | x 轴 |
| `subgroups[].n` | 子组实际样本数（恒 = subgroup_size，余数丢弃） | tooltip |
| `subgroups[].xbar` | 子组均值（6 位小数） | Xbar 图折线 |
| `subgroups[].r` | 子组极差 max−min（6 位小数） | R 图折线 |
| `subgroups[].t` | 子组首点时间 | tooltip |
| `xbar_limits` | 最新落库 Xbar-R 控制限；`null` = 未生成 | Xbar 图 UCL/CL/LCL + R 图 UCL/CL/LCL |
| `xbar_limits.sigma_est` | 过程 σ̂ = R̄/d2 | 导出/展示 |
| `control_limits` | 单值限值（供对比，可能 null） | 对比参考 |
| `violations` | 恒 `[]`（子组判异尚未启用） | 占位 |

> 子组拆分仅用本次窗口数据，尾组余数丢弃；`subgroups` 最多最近 500 组。系数：n=5 时 A2=0.577 / D3=0 / D4=2.114 / d2=2.326。

### 7.4 chart_type=stabilized Z 值稳定图

```
GET /api/quality/spc/chart-data/FS02/weld_current_a?chart_type=stabilized&subgroup_size=5
```

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "start": "-24h",
  "sample_count": 120,
  "chart_type": "stabilized",
  "subgroup_size": 5,

  "points": [
    { "t": "2026-08-07T00:00:00Z", "z": 1.2, "n": 5, "xbar": 285.0 },
    { "t": "2026-08-07T00:05:00Z", "z": 2.1, "n": 5, "xbar": 286.1 }
  ],

  "limits":       { "ucl": 3.0, "cl": 0.0, "lcl": -3.0 },
  "limits_2sigma": { "ucl": 2.0, "cl": 0.0, "lcl": -2.0 },

  "baseline": { "cl": 284.0, "sigma": 1.0, "source": "control_limit" },

  "error": null,
  "violations": []
}
```

**字段说明**：

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `points[].z` | 标准化 Z 值 = (x̄−μ)/(σ/√n)（6 位小数） | 折线（y 轴固定 -3~3） |
| `points[].xbar` / `.n` | 子组均值 / 样本数 | tooltip |
| `limits` | 恒定 ±3σ（3/0/-3） | 红线 markLine |
| `limits_2sigma` | 恒定 ±2σ（2/0/-2） | 黄线 markLine |
| `baseline` | 基线 μ/σ（取自最新单值控制限）；`null` = 无基线 | 说明文案 |
| `error` | 错误文案；`null` = 正常 | 非空时前端显示空态 |

**无基线边界（返回）**：

```json
{
  "chart_type": "stabilized",
  "points": [],
  "limits": { "ucl": 3.0, "cl": 0.0, "lcl": -3.0 },
  "limits_2sigma": { "ucl": 2.0, "cl": 0.0, "lcl": -2.0 },
  "baseline": null,
  "error": "缺少有效基线（请先计算 SPC 控制限）"
}
```

> Z 图**实时计算、不落库**，每次请求按当前窗口重新计算。

### 7.5 边界与空态

| 场景 | 行为 |
|------|------|
| `chart_type` 非法 | 400：`{"detail": "chart_type 仅支持 individual / xbar_r / stabilized（收到: xxx）"}` |
| `subgroup_size` 超出 2~10 | 422（FastAPI 参数校验） |
| `device_id` 不在拓扑 | 404 |
| `sample_count == 0` | 200，`points`/`subgroups` 为空数组（空态） |
| 无单值控制限（individual） | 200，`control_limits: null`，`violations: []` |
| 无 Xbar-R 限值 | 200，`xbar_limits: null` |
| 无基线（stabilized） | 200，`error` 非空（见 7.4） |

---

## 8. CPK / CMK 能力指数接口

### 8.1 GET /capability/index — 最新能力指数

```
GET /api/quality/capability/index/FS02/weld_current_a?index_type=CPK&phase=production
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `index_type` | string | - | CPK | `CPK`（量产过程能力）/ `CMK`（设备能力） |
| `phase` | string | - | 自动 | `production` / `commissioning`（不传按最新） |
| `line` | string | - | seat_line | 产线 |

**响应（返回）**：

```json
{
  "id": 36, "device_id": "FS02", "metric_field": "weld_current_a",
  "bucket": "seat_line_data", "index_type": "CPK", "phase": "production",
  "cpk_value": 1.72, "cp_value": 1.85, "mean": 284.1, "sigma": 1.2,
  "usl": 300.0, "lsl": 260.0, "sample_size": 100,
  "capability_level": "excellent",
  "capability_level_label": "优秀",
  "material_batch": null, "operator_id": null,
  "window_start": "2026-07-08 03:00:00", "window_end": "2026-08-07 03:00:00",
  "calculated_at": "2026-08-07 03:00:00", "source": "scheduler"
}
```

**边界**：无计算结果 → **404**：`{"detail": "FS02.weld_current_a 暂无 CPK 计算结果"}`。

### 8.2 GET /capability/trend — 能力趋势（含 gap 增强）

```
GET /api/quality/capability/trend/FS02/weld_current_a?index_type=CPK&limit=90
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `index_type` | string | - | CPK | CPK / CMK |
| `phase` | string | - | - | production / commissioning |
| `start` / `end` | string | - | - | 计算时间范围 |
| `limit` | int | - | 90 | 1~365，返回条数 |

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "index_type": "CPK",
  "phase": "production",
  "reference": {
    "safety_threshold": 1.67,
    "qualified_threshold": 1.33,
    "safety_label": "安全件要求 CPK≥1.67",
    "qualified_label": "一般件合格线 CPK≥1.33"
  },
  "items": [
    {
      "id": 10, "device_id": "FS02", "metric_field": "weld_current_a",
      "cpk_value": 1.88, "cp_value": 1.95, "mean": 284.3, "sigma": 1.15,
      "capability_level": "excellent", "sample_size": 95,
      "calculated_at": "2026-07-28 03:00:00", "source": "scheduler",
      "gap": 0.21, "level": "excellent", "level_label": "优秀",
      "color": "#4CAF50"
    },
    {
      "id": 15, "device_id": "FS02", "metric_field": "weld_current_a",
      "cpk_value": 1.52, "cp_value": 1.9, "mean": 284.6, "sigma": 1.22,
      "capability_level": "qualified", "sample_size": 100,
      "calculated_at": "2026-08-07 03:00:00", "source": "scheduler",
      "gap": -0.15, "level": "qualified", "level_label": "合格",
      "color": "#FF9800"
    }
  ],
  "summary": {
    "safety_threshold": 1.67, "qualified_threshold": 1.33,
    "count": 90,
    "latest": { "cpk": 1.52, "gap": -0.15, "calculated_at": "2026-08-07 03:00:00" },
    "min_cpk": 1.21, "max_cpk": 1.88, "avg_cpk": 1.56,
    "points_below_safety": 12,
    "below_ratio": 0.133,
    "consecutive_below": 2,
    "trend": "down",
    "current_level": "qualified",
    "current_level_label": "合格"
  }
}
```

**字段说明**：

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `reference.safety_threshold` / `qualified_threshold` | 1.67 / 1.33 参考线 | markLine（红/黄虚线） |
| `items[].gap` | cpk − 1.67（可为负） | 逐点标注 |
| `items[].level` / `.level_label` / `.color` | 等级 / 中文 / 配色 | 点色 + tooltip |
| `summary.latest` | 最新值 + gap | 汇总卡片 |
| `summary.min/max/avg_cpk` | 极值 / 均值 | 汇总卡片 |
| `summary.points_below_safety` / `.below_ratio` | 低于 1.67 点数 / 占比 | 汇总卡片 |
| `summary.consecutive_below` | 当前连续低于 1.67 次数 | 状态徽标 |
| `summary.trend` | `up` / `down` / `flat` / `insufficient` | 趋势箭头 |
| `summary.current_level` | 最新点等级 | 状态色 |

> `items` 按时间**升序**返回（旧→新），前端可直接绘制折线。

### 8.3 GET /capability/distribution — 分布直方图

```
GET /api/quality/capability/distribution/FS02/weld_current_a?start=-30d
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `start` | string | - | -30d | 样本窗口 |

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "sample_size": 100,
  "spec": { "usl": 300.0, "lsl": 260.0, "target": 280.0 },
  "statistics": {
    "cp": 1.85, "cpk": 1.72, "cpm": 1.68,
    "mean": 284.1, "sigma": 1.2, "sample_size": 100,
    "capability_level": "excellent"
  },
  "normality": {
    "normal": true, "p_value": 0.342, "statistic": 0.981, "method": "shapiro-wilk"
  },
  "histogram": {
    "edges": [280.0, 281.0, 282.0, 283.0, 284.0, 285.0, 286.0, 287.0, 288.0],
    "counts": [3, 8, 15, 24, 22, 14, 9, 5],
    "centers": [280.5, 281.5, 282.5, 283.5, 284.5, 285.5, 286.5, 287.5],
    "bin_width": 1.0
  },
  "normal_fit": {
    "mu": 284.1, "sigma": 1.2,
    "pdf": [[279.3, 0.012], [279.6, 0.02], "...", [288.9, 0.01]]
  }
}
```

**字段说明**：

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `spec` | USL/LSL/目标值 | 直方图 markLine |
| `statistics` | Cp/Cpk/Cpm/均值/σ/分级 | 能力卡片 |
| `normality` | 正态性检验（p<0.05 非正态，标注警示） | 提示徽标 |
| `histogram` | 分箱边界/频数/中心/箱宽 | 柱状图 |
| `normal_fit` | μ、σ、pdf（μ±4σ 范围 100 点） | 正态曲线叠加 |

**错误场景**：
- 未配置规格限 → **404**
- 样本 < 3 → **400**：`{"detail": "窗口 -30d 内样本不足（2 个）"}`

### 8.4 POST /capability/calculate — 手动计算 CPK/CMK

```
POST /api/quality/capability/calculate/ST10/rail_force
Content-Type: application/json
```

**请求体（输入）**：

```json
{
  "index_type": "CMK",
  "phase": "commissioning",
  "window": "-24h",
  "sample_size": 50,
  "material_batch": "B20260801",
  "operator_id": "op_zhangsan"
}
```

**响应（返回，source=manual）**：

```json
{
  "success": true,
  "device_id": "ST10",
  "metric_field": "rail_force",
  "index_type": "CMK",
  "phase": "commissioning",
  "cpk_value": 1.82, "cp_value": 1.95,
  "mean": 85.2, "sigma": 1.4,
  "capability_level": "excellent",
  "capability_level_label": "优秀",
  "sample_size": 50,
  "record_id": 8
}
```

**请求体默认值**：

| 字段 | 默认 | 说明 |
|------|------|------|
| `index_type` | CPK | 仅支持 CPK / CMK，非法 → 400 |
| `phase` | production（CPK）/ commissioning（CMK） | 仅支持 production / commissioning |
| `window` | -30d（CPK）/ -24h（CMK） | 样本窗口 |
| `sample_size` | 50（仅 CMK） | 取最近 N 个连续样本 |
| `material_batch` / `operator_id` | - | CMK 验收记录 |

**错误场景**：
- 未配置启用规格限 → **400**：`{"detail": "设备 ST10 字段 rail_force 未配置启用状态的规格限（USL/LSL）"}`
- 样本不足 → **400**：`{"detail": "样本不足：窗口 -24h 内仅 12 个有效点"}`（CPK 最少 20，CMK 最少 2）

### 8.5 GET /capability/dashboard — 整线能力看板

```
GET /api/quality/capability/dashboard?index_type=CPK&phase=production
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `index_type` | string | - | CPK | CPK / CMK |
| `phase` | string | - | production | production / commissioning |

**响应（返回）**：

```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "total": 3,
  "by_level": { "excellent": 2, "qualified": 1 },
  "items": [
    {
      "id": 36, "device_id": "FS02", "metric_field": "weld_current_a",
      "cpk_value": 1.72, "cp_value": 1.85, "mean": 284.1, "sigma": 1.2,
      "capability_level": "excellent", "sample_size": 100,
      "calculated_at": "2026-08-07 03:00:00"
    },
    {
      "id": 33, "device_id": "FS03", "metric_field": "weld_pressure",
      "cpk_value": 1.52, "cp_value": 1.7, "mean": 4.2, "sigma": 0.15,
      "capability_level": "qualified", "sample_size": 98,
      "calculated_at": "2026-08-07 03:00:00"
    }
  ]
}
```

**说明**：每个 (device_id, metric_field) 取最新一条快照；`by_level` 为分级分布（前端渲染统计卡）。

---

## 9. 告警接口

### 9.1 GET /spc/alarms — SPC 判异告警（tier 筛选）

```
GET /api/quality/spc/alarms?tier=red&acknowledged=0&page=1&page_size=50
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `tier` | string | - | 全部 | `yellow`=黄灯 / `red`=红灯 / `we8`=西部电气8准则 |
| `device_id` | string | - | - | 按设备过滤 |
| `alarm_type` | string | - | - | 精确规则名（如 red_run_8） |
| `severity` | string | - | - | severe / major / warning |
| `acknowledged` | int | - | - | 0=未确认 / 1=已确认 |
| `start` / `end` | string | - | - | 事件时间范围 |
| `page` / `page_size` | int | - | 1 / 50 | 分页 |
| `line` | string | - | seat_line | 产线 |

**tier 筛选映射**（后端实现，前端直接传参即可）：

| tier 参数 | 实际筛选 |
|-----------|---------|
| `yellow` | `alarm_type IN (yellow_2sigma_2, yellow_trend_7)` |
| `red` | `alarm_type IN (red_3sigma_3, red_run_8)` |
| `we8` | `alarm_type NOT IN (上述 4 个)`，即仅 WE8 1-8 |
| 缺省 | 全部 |

**响应（返回，每条含派生 tier）**：

```json
{
  "total": 2,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 21, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "yellow_2sigma_2",
      "tier": "yellow",
      "severity": "warning",
      "detail": "连续2点超出同侧2σ（黄灯预警）",
      "actual_value": 288.9, "limit_value": 286.0,
      "event_time": "2026-08-07 02:01:27",
      "acknowledged": 0, "ack_by": null, "ack_at": null
    },
    {
      "id": 20, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "red_run_8",
      "tier": "red",
      "severity": "severe",
      "detail": "连续8点位于中心线同侧（红灯行动）",
      "actual_value": 287.2, "limit_value": 284.0,
      "event_time": "2026-08-07 02:00:27",
      "acknowledged": 0, "ack_by": null, "ack_at": null
    }
  ]
}
```

> 同一次采样可能同时命中黄灯与 WE8（各成一条告警）；10 分钟按 `alarm_type` 独立去重。

### 9.2 POST /spc/alarms/{event_id}/ack — 确认告警

```
POST /api/quality/spc/alarms/21/ack
Content-Type: application/json
```

**请求体（输入）**：

```json
{ "ack_by": "operator_zhang" }
```

**响应（返回）**：

```json
{ "success": true, "event_id": 21, "changed": 1 }
```

**错误场景**：事件不存在或已确认 → **404**。

### 9.3 GET /alarms/unified — 统一告警（SPC+阈值）

```
GET /api/quality/alarms/unified?limit=50
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` / `severity` / `start` / `end` / `acknowledged` | - | - | - | 同 9.1 |
| `limit` | int | - | 50 | 1~200，合并后条数 |

**响应（返回，按 event_time 倒序合并）**：

```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "total": 4,
  "spc_count": 3,
  "threshold_count": 1,
  "items": [
    {
      "source": "spc",
      "id": 21, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "yellow_2sigma_2",
      "tier": "yellow",
      "severity": "warning",
      "title": "SPC判异-yellow_2sigma_2",
      "message": "连续2点超出同侧2σ（黄灯预警）",
      "actual_value": 288.9, "limit_value": 286.0,
      "event_time": "2026-08-07 02:01:27",
      "acknowledged": 0
    },
    {
      "source": "threshold",
      "id": 5, "device_id": "FS02", "metric_field": "weld_temp",
      "alarm_type": "threshold_breach",
      "severity": "warning",
      "title": "温度越限",
      "message": "焊接温度 720°C 超过上限 700°C",
      "actual_value": 720.0, "limit_value": 700.0,
      "event_time": "2026-08-07 01:58:00",
      "acknowledged": 0
    }
  ]
}
```

**字段说明**：

| 字段 | 说明 |
|------|------|
| `source` | `spc` / `threshold`，前端区分徽标 |
| `tier` | 仅 SPC 条目有：`yellow` / `red` / `null`；阈值条目无此字段（前端按 null 处理） |
| `total` | 合并后实际返回条数（≤ limit） |
| `spc_count` / `threshold_count` | 两类各自条数 |

---

## 10. 汇总与报告

### 10.1 GET /overview — 整线设备质量总览

```
GET /api/quality/overview?index_type=CPK&phase=production
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `index_type` | string | - | CPK | CPK / CMK |
| `phase` | string | - | production | production / commissioning |

**响应（返回）**：

```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "generated_at": "2026-08-07 10:30:00",
  "summary": {
    "device_count": 5,
    "spec_count": 8,
    "capability_count": 8,
    "by_level": { "excellent": 5, "qualified": 2, "unqualified": 1 },
    "avg_cpk": 1.61,
    "open_alarm_count": 3
  },
  "devices": [
    {
      "device_id": "FS02",
      "device_name": "FS02-焊装工位",
      "worst_level": "excellent",
      "status_color": "green",
      "metrics": [
        {
          "metric_field": "weld_current_a",
          "metric_label": "焊接电流A",
          "unit": "A",
          "spec": { "usl": 300.0, "lsl": 260.0, "target": 280.0 },
          "control_limit": { "cl": 284.0, "ucl": 287.0, "lcl": 281.0,
                             "sigma": 1.0, "sample_size": 100,
                             "calculated_at": "2026-08-07 02:00:00" },
          "capability": { "cpk": 1.72, "cp": 1.85, "mean": 284.1, "sigma": 1.2,
                          "sample_size": 100, "level": "excellent",
                          "level_label": "优秀", "calculated_at": "2026-08-07 03:00:00" },
          "recent_alarm_count": 1
        }
      ]
    }
  ]
}
```

**字段说明**：

| 字段 | 含义 |
|------|------|
| `summary.device_count` / `spec_count` / `capability_count` | 设备数 / 规格参数数 / 已算能力数 |
| `summary.by_level` | 分级分布 |
| `summary.avg_cpk` | 产线级平均 Cpk（4 位小数） |
| `summary.open_alarm_count` | 24h 内未确认 SPC 告警总数 |
| `devices[].worst_level` / `.status_color` | 设备级最差等级（unqualified > qualified > excellent）与状态色（green/red/gray） |
| `metrics[].recent_alarm_count` | 该参数 24h 未确认告警数 |

### 10.2 GET /summary — 整线质量汇总

```
GET /api/quality/summary?index_type=CPK
```

**响应（返回）**：

```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "spec_count": 8,
  "capability_count": 8,
  "capability_by_level": { "excellent": 5, "qualified": 2, "unqualified": 1 },
  "avg_cpk": 1.61,
  "open_alarms": { "spc": 3, "threshold": 2 }
}
```

> 前端首页卡片：规格参数数 / 已算能力数 / 分级分布 / 平均 Cpk / 未确认告警（SPC + 阈值）。

### 10.3 GET /report — 单设备参数综合报告

```
GET /api/quality/report/FS02/weld_current_a?index_type=CPK
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `index_type` | string | - | CPK | CPK / CMK |

**响应（返回）**：

```json
{
  "device_id": "FS02",
  "device_name": "FS02-焊装工位",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "specification": { "id": 1, "usl": 300.0, "lsl": 260.0, "target_value": 280.0, "unit": "A" },
  "control_limit": { "id": 12, "cl": 284.0, "ucl": 287.0, "lcl": 281.0,
                     "sigma": 1.0, "sample_size": 100, "calculated_at": "2026-08-07 02:00:00" },
  "capability": { "id": 36, "index_type": "CPK", "phase": "production",
                  "cpk_value": 1.72, "cp_value": 1.85, "capability_level": "excellent",
                  "sample_size": 100, "calculated_at": "2026-08-07 03:00:00" },
  "capability_trend": [ { "id": 10, "cpk_value": 1.88, "calculated_at": "2026-07-28 03:00:00" } ],
  "recent_alarms": [ { "id": 21, "alarm_type": "yellow_2sigma_2", "tier": "yellow",
                       "severity": "warning", "detail": "连续2点超出同侧2σ（黄灯预警）",
                       "event_time": "2026-08-07 02:01:27", "acknowledged": 0 } ],
  "alarm_total": 3,
  "distribution": {
    "statistics": { "cp": 1.85, "cpk": 1.72, "mean": 284.1, "sigma": 1.2,
                    "sample_size": 100, "capability_level": "excellent" },
    "histogram": { "edges": [280.0, 281.0, 282.0, 283.0, 284.0, 285.0, 286.0, 287.0, 288.0],
                   "counts": [3, 8, 15, 24, 22, 14, 9, 5],
                   "centers": [280.5, 281.5, 282.5, 283.5, 284.5, 285.5, 286.5, 287.5],
                   "bin_width": 1.0 },
    "normal_fit": { "mu": 284.1, "sigma": 1.2, "pdf": [[279.3, 0.012], "..."] }
  }
}
```

> 一次请求聚合规格/控制限/能力/趋势/最近 10 条告警/分布，前端渲染完整报告卡片；`distribution` 在样本 < 3 或未配规格时为 `null`。

### 10.4 GET /line/health — 整线实时健康总览（看板增强版）

```
GET /api/quality/line/health?index_type=CPK&phase=production&start=-24h
```

**请求参数（输入）**：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `index_type` | string | - | CPK | CPK / CMK |
| `phase` | string | - | production | production / commissioning |
| `start` | string | - | -24h | 实时判异数据窗口（InfluxDB 相对语法，如 -1h / -24h） |
| `line` | string | - | seat_line | 产线 |

**与 /overview 的关系**：在 `/overview`（规格限 / 控制限 / 能力指数 / 24h 告警快照）基础上，为每个设备参数叠加实时部分：
- `latest`：窗口内最新实测值 + 时间（InfluxDB 实时）
- `health`：实时 SPC 判异状态（复用 WE8 8 准则 + 黄灯/红灯两级规则，与 chart-data 完全一致）

**响应（返回）**：

```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "window": "-24h",
  "generated_at": "2026-08-07 10:30:00",
  "summary": {
    "device_count": 5,
    "spec_count": 8,
    "capability_count": 8,
    "by_level": { "excellent": 5, "qualified": 2, "unqualified": 1 },
    "avg_cpk": 1.61,
    "open_alarm_count": 3,
    "health_by_tier": { "red": 1, "yellow": 1, "we8": 0, "ok": 5, "unknown": 1 },
    "red_count": 1,
    "yellow_count": 1
  },
  "tier_labels": { "red": "红灯", "yellow": "黄灯", "we8": "WE8判异", "ok": "正常", "unknown": "未评估" },
  "tier_colors": { "red": "#F44336", "yellow": "#FFC107", "we8": "#9E9E9E", "ok": "#4CAF50", "unknown": "#9E9E9E" },
  "devices": [
    {
      "device_id": "FS02",
      "device_name": "FS02-焊装工位",
      "worst_level": "excellent",
      "status_color": "green",
      "health_tier": "red",
      "health_color": "#F44336",
      "metrics": [
        {
          "metric_field": "weld_current_a",
          "metric_label": "焊接电流A",
          "unit": "A",
          "spec": { "usl": 300.0, "lsl": 260.0, "target": 280.0 },
          "control_limit": { "cl": 284.0, "ucl": 287.0, "lcl": 281.0,
                             "sigma": 1.0, "sample_size": 100,
                             "calculated_at": "2026-08-07 02:00:00" },
          "capability": { "cpk": 1.72, "cp": 1.85, "mean": 284.1, "sigma": 1.2,
                          "sample_size": 100, "level": "excellent",
                          "level_label": "优秀", "calculated_at": "2026-08-07 03:00:00" },
          "recent_alarm_count": 1,
          "latest": { "value": 288.9, "time": "2026-08-07T02:01:00Z" },
          "health": {
            "tier": "red",
            "severity": "severe",
            "violation_count": 2,
            "violations": [
              { "rule_index": 11, "alarm_type": "red_3sigma_3", "tier": "red",
                "severity": "severe", "detail": "连续3点超出同侧3σ（红灯行动）",
                "actual_value": 288.9, "limit_value": 287.0 },
              { "rule_index": 1, "alarm_type": "beyond_ucl", "tier": "we8",
                "severity": "severe", "detail": "单点超出上控制限 UCL（>3σ）",
                "actual_value": 288.9, "limit_value": 287.0 }
            ]
          }
        }
      ]
    }
  ]
}
```

**字段说明**：

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `summary.health_by_tier` | 全部指标实时健康状态分布（red/yellow/we8/ok/unknown） | 顶部状态统计卡 |
| `summary.red_count` / `yellow_count` | 红灯 / 黄灯指标数（便捷字段） | 大屏警示徽标 |
| `tier_labels` / `tier_colors` | 各 tier 中文标签与配色 | 前端直接渲染，无需硬编码 |
| `devices[].health_tier` / `health_color` | 设备级最差健康状态（red > yellow > we8 > ok > unknown） | 设备卡片状态灯 |
| `metrics[].latest` | 窗口内最新实测值 + 时间；无数据为 `null` | 实时数值卡片 |
| `metrics[].health.tier` | 该参数实时判异状态；无控制限/样本<2 时 `unknown`（不误报） | 参数级状态灯 |
| `metrics[].health.violations` | 命中的判异规则列表（WE8 + 两级规则并行） | tooltip / 明细 |
| `metrics[].health.severity` | 最严重命中规则的 severity | 颜色/优先级 |

**说明**：
- 实时数据按**设备一次 InfluxDB 查询**（fields=该设备全部已配置指标），非每指标一查，保证大屏响应速度。
- 单个设备 InfluxDB 查询失败时该设备实时部分降级（`latest: null`、`health.tier: unknown`），端点仍返回 200，MySQL 快照部分不受影响。
- `health.violations` 与 `/spc/chart-data` 判异逻辑完全一致（WE8 8 准则 + 黄灯/红灯两级规则，针对最新点判定）。

**curl**：

```bash
curl -s "http://localhost:8000/api/quality/line/health?index_type=CPK&start=-24h"
```

**多产线**：

```bash
curl -s "http://localhost:8000/api/quality/line/health?line=seat_rail"
```

---

## 11. 错误码与边界

| HTTP | 场景 | 前端处理 |
|------|------|---------|
| 400 | `chart_type` 非法 / `line` 非法 / 样本不足 / 规格限缺失 / 未配置启用规格限 / index_type 非法 | 提示用户 |
| 404 | 设备不在拓扑 / 规格不存在 / 告警不存在 / 无能力计算结果 | 提示刷新 |
| 409 | 规格限唯一键冲突（重复创建） | 提示已存在 |
| 422 | 参数校验失败（subgroup_size=11、page_size>200 等） | 前端参数约束 |
| 500 | 计算异常 / InfluxDB 查询失败 | 提示稍后重试 |

**全局空态约定**：
- `control_limits: null`（未计算单值限）→ 控制图不画 markLine，violations 为空
- `xbar_limits: null`（未计算 Xbar-R 限）→ Xbar-R 图不画限值线
- `stabilized.error` 非空（无基线）→ Z 图空态 + 引导文案
- `capability: null` / `latest: null`（未计算）→ 能力卡片显示"未计算"

---

## 12. 完整 curl 测试样例集

```bash
# ═══════════ 规格限配置 ═══════════

# 1) 规格列表（启用状态）
curl -s "http://localhost:8000/api/quality/specifications?enabled_only=true"

# 2) 设备指标元数据
curl -s "http://localhost:8000/api/quality/specifications/meta/FS02"

# 3) 创建规格（输入样例 → 返回 {"success":true,"spec_id":N}）
curl -s -X POST "http://localhost:8000/api/quality/specifications" \
  -H "Content-Type: application/json" \
  -d '{"device_id":"FS02","metric_field":"weld_current_a","metric_label":"焊接电流A","usl":300.0,"lsl":260.0,"target_value":280.0,"unit":"A"}'

# 4) 更新规格
curl -s -X PUT "http://localhost:8000/api/quality/specifications/1" \
  -H "Content-Type: application/json" -d '{"usl":310.0}'

# 5) 删除规格
curl -s -X DELETE "http://localhost:8000/api/quality/specifications/1"

# ═══════════ SPC 控制限 ═══════════

# 6) 查询单值控制限（含历史）
curl -s "http://localhost:8000/api/quality/spc/control-limits/FS02/weld_current_a?history=true"

# 7) 手动计算单值控制限
curl -s -X POST "http://localhost:8000/api/quality/spc/calculate/FS02/weld_current_a" \
  -H "Content-Type: application/json" -d '{"window":"-30d"}'

# ═══════════ 控制图数据 ═══════════

# 8) 单值控制图（默认，含 violations.tier）
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?start=-24h"

# 9) Xbar-R 子组图（n=5）
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?chart_type=xbar_r&subgroup_size=5"

# 10) Z 值稳定图
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?chart_type=stabilized&subgroup_size=5"

# 11) 非法 chart_type → 400
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?chart_type=bogus"

# 12) 多产线（滑轨装配线 ST10）
curl -s "http://localhost:8000/api/quality/spc/chart-data/ST10/rail_force?chart_type=xbar_r&line=seat_rail"

# ═══════════ CPK / CMK 能力指数 ═══════════

# 13) 最新 CPK
curl -s "http://localhost:8000/api/quality/capability/index/FS02/weld_current_a?index_type=CPK"

# 14) 最新 CMK（验收期）
curl -s "http://localhost:8000/api/quality/capability/index/ST10/rail_force?index_type=CMK&phase=commissioning"

# 15) CPK 趋势（含 reference / gap / summary）
curl -s "http://localhost:8000/api/quality/capability/trend/FS02/weld_current_a?limit=90"

# 16) 分布直方图 + 正态拟合
curl -s "http://localhost:8000/api/quality/capability/distribution/FS02/weld_current_a?start=-30d"

# 17) 手动计算 CMK（验收取样 50 件）
curl -s -X POST "http://localhost:8000/api/quality/capability/calculate/ST10/rail_force" \
  -H "Content-Type: application/json" \
  -d '{"index_type":"CMK","phase":"commissioning","window":"-24h","sample_size":50,"material_batch":"B20260801","operator_id":"op_zhangsan"}'

# 18) 整线能力看板
curl -s "http://localhost:8000/api/quality/capability/dashboard?index_type=CPK&phase=production"

# ═══════════ 告警 ═══════════

# 19) SPC 告警（全部，含 tier 字段）
curl -s "http://localhost:8000/api/quality/spc/alarms?page=1&page_size=50"

# 20) 黄灯告警（tier=yellow）
curl -s "http://localhost:8000/api/quality/spc/alarms?tier=yellow"

# 21) 红灯告警（tier=red）
curl -s "http://localhost:8000/api/quality/spc/alarms?tier=red"

# 22) 仅西部电气 8 准则告警（tier=we8）
curl -s "http://localhost:8000/api/quality/spc/alarms?tier=we8"

# 23) 确认告警
curl -s -X POST "http://localhost:8000/api/quality/spc/alarms/21/ack" \
  -H "Content-Type: application/json" -d '{"ack_by":"operator_zhang"}'

# 24) 统一告警（SPC + 阈值）
curl -s "http://localhost:8000/api/quality/alarms/unified?limit=50"

# ═══════════ 汇总与报告 ═══════════

# 25) 整线设备质量总览（首页）
curl -s "http://localhost:8000/api/quality/overview?index_type=CPK"

# 26) 整线质量汇总（首页卡片）
curl -s "http://localhost:8000/api/quality/summary"

# 27) 单设备参数综合报告
curl -s "http://localhost:8000/api/quality/report/FS02/weld_current_a"

# 28) 整线实时健康总览（大屏增强版：最新值 + 实时判异状态）
curl -s "http://localhost:8000/api/quality/line/health?index_type=CPK&start=-24h"
```

---

## 13. 变更记录

| 日期 | 版本 | 变更 |
|------|------|------|
| 2026-08-12 | v3.1.1 | 修复 `GET /report/{device_id}/{metric_field}` 在 seat_rail 线全部 500：`list_capability_trend` 补 `bucket` 参数（process_capability_index 两线共用表，趋势必须按 bucket 隔离防混线）；`list_spc_alarms` 补 `metric_field` 过滤参数；`GET /capability/trend` 同步传 bucket；新增回归测试 `tests/test_quality_report_api.py`（3 用例）；注意 server 须用 shiyu conda 环境 python 启动（base 缺 uvicorn） |
| 2026-08-12 | v3.1 | 新增 `GET /line/health` 整线实时健康总览：在 /overview 基础上为每个设备参数叠加 `latest`（最新实测值+时间）与 `health`（实时 SPC 判异状态 red/yellow/we8/ok/unknown）；设备级 health_tier 取最差；每设备一次 InfluxDB 批量查询；单设备查询失败降级不 500；summary 新增 health_by_tier/red_count/yellow_count，顶层附带 tier_labels/tier_colors |
| 2026-08-07 | v3.0 | 整合全部质量接口为唯一权威文档：新增控制图三图型（individual/xbar_r/stabilized）+ `subgroup_size`；新增黄/红灯两级预警（rule_index 9-12）与 `tier` 筛选/派生；新增 `spc_xbar_r_limits` 表与 02:05 调度；CPK 趋势增强（reference/gap/summary）；每个端点补齐输入参数表、完整 JSON 返回样例与 curl 测试样例 |
| 2026-08-06 | v2.0 | SPC 控制图升级专项文档（`spc_control_chart_api.md`） |
| 2026-08-06 | v1.0 | 原始质量接口文档（`quality_api_frontend.md`） |
