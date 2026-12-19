# SPC 控制图与两级预警 — 前端对接 API 文档（v2 升级版）

> **版本**: v2.0（SPC 升级：Xbar-R / Z 稳定图 / 黄红灯两级预警）
> **更新日期**: 2026-08-07
> **Base URL**: `http://<host>:8000`
> **API Prefix**: `/api/quality`
> **面向对象**: 前端开发 / 大屏开发 / 第三方系统集成
> **多产线**: 所有端点支持 `?line=`（`seat_line` 焊装线=默认 / `seat_rail` 装配线）
> **配套文档**: `spc_control_chart_frontend.md`（ECharts 图表实现规格）、`quality_api_frontend.md`（质量模块全量接口）

---

## 目录

1. [升级说明](#1-升级说明)
2. [通用说明](#2-通用说明)
3. [核心概念](#3-核心概念)
   - [3.1 三种控制图类型](#31-三种控制图类型)
   - [3.2 黄灯 / 红灯两级预警](#32-黄灯--红灯两级预警)
   - [3.3 西部电气 8 准则（保留）](#33-西部电气-8-准则保留)
   - [3.4 tier 派生规则](#34-tier-派生规则)
4. [接口总览](#4-接口总览)
5. [控制图数据接口（核心）](#5-控制图数据接口核心)
   - [5.1 请求参数](#51-请求参数)
   - [5.2 chart_type=individual 单值图](#52-chart_typeindividual-单值图)
   - [5.3 chart_type=xbar_r 子组均值-极差图](#53-chart_typexbar_r-子组均值-极差图)
   - [5.4 chart_type=stabilized Z 值稳定图](#54-chart_typestabilized-z-值稳定图)
   - [5.5 错误与边界](#55-错误与边界)
6. [控制限接口](#6-控制限接口)
   - [6.1 查询单值控制限](#61-查询单值控制限)
   - [6.2 手动计算单值控制限](#62-手动计算单值控制限)
   - [6.3 Xbar-R 控制限落库说明](#63-xbar-r-控制限落库说明)
7. [告警接口](#7-告警接口)
   - [7.1 SPC 判异告警列表（支持 tier 筛选）](#71-spc-判异告警列表支持-tier-筛选)
   - [7.2 确认告警](#72-确认告警)
   - [7.3 统一告警（SPC + 阈值，附带 tier）](#73-统一告警spc--阈值附带-tier)
8. [错误码](#8-错误码)
9. [前端对接建议](#9-前端对接建议)
10. [curl 测试样例](#10-curl-测试样例)
11. [变更记录](#11-变更记录)

---

## 1. 升级说明

本版本在原有 SPC 单值控制图基础上新增：

| 能力 | 说明 | 涉及接口 |
|------|------|---------|
| **三种控制图** | `individual` 单值图（默认）/ `xbar_r` 子组均值-极差图 / `stabilized` Z 值稳定图（小批量） | `GET /spc/chart-data` 新增 `chart_type` / `subgroup_size` |
| **两级预警** | 黄灯（通知工艺员）/ 红灯（停机排查、启动 CAPA），与 WE8 并行不互斥 | `GET /spc/chart-data`（violations.tier）、`GET /spc/alarms`（tier 筛选） |
| **Xbar-R 控制限** | 新表 `spc_xbar_r_limits`，调度器每日 02:05 批量计算落库 | `GET /spc/chart-data?chart_type=xbar_r` 读取 |
| **Z 稳定图基线** | 复用 `spc_control_limits` 最新控制限（μ/σ）作为基线，实时计算不落库 | `GET /spc/chart-data?chart_type=stabilized` |

**向后兼容**：`chart_type` 缺省为 `individual`，响应结构与原版本完全一致（仅新增 `violations[].tier` 字段）。

---

## 2. 通用说明

### 2.1 认证

接口沿用质量模块现有鉴权（若启用）：请求头 `Authorization: Bearer <token>`。

### 2.2 时间与窗口

- 窗口参数 `start` 使用 InfluxDB 相对语法：`-24h` / `-7d` / `-30d`（负号前缀）。
- 响应中时间字段统一为 ISO8601 字符串（如 `2026-08-07T02:05:00Z`）或 `YYYY-MM-DD HH:MM:SS`。

### 2.3 设备 ID 归一化

`device_id` 大小写不敏感，后端按产线拓扑自动归一化为大写（如 `fs02` → `FS02`）。

### 2.4 分页

`/spc/alarms` 使用 `page` / `page_size`（page_size 最大 200）。

---

## 3. 核心概念

### 3.1 三种控制图类型

| chart_type | 名称 | 适用场景 | 数据粒度 | 控制限来源 |
|-----------|------|---------|---------|-----------|
| `individual` | 单值控制图（I 图） | 常规监控，点数为原始采样值 | 单点 | `spc_control_limits`（μ±3σ） |
| `xbar_r` | 子组均值-极差图（Xbar-R） | 每子组 n 个样本（默认 5），监控子组均值与极差 | 子组 | `spc_xbar_r_limits`（A2·R̄、D3/D4·R̄） |
| `stabilized` | Z 值稳定图 | 小批量 / 跨参数对比，`z=(x̄−μ)/(σ/√n)`，限值恒定 ±3/±2 | 子组 | 恒定 ±3/±2（基线取最新单值控制限） |

### 3.2 黄灯 / 红灯两级预警

面向座椅骨架/滑轨安全件（IATF16949，Cpk≥1.67），两级业务预警与 WE8 判异**并行触发、互不替代**：

| 层级 | 语义 | 处置 | severity | 规则（rule_index 9-12） |
|------|------|------|----------|------------------------|
| 🔶 **黄灯** `yellow` | 过程出现异常倾向 | 通知工艺员关注 | `warning` | 9 `yellow_2sigma_2`：连续 2 点超出同侧 2σ；10 `yellow_trend_7`：连续 7 点单调上升/下降 |
| 🔴 **红灯** `red` | 过程已失控 | 立即停机排查、启动 CAPA | `severe` | 11 `red_3sigma_3`：连续 3 点超出同侧 3σ；12 `red_run_8`：连续 8 点位于中心线同侧 |

判据均为**严格不等式**（恰好等于 σ 边界不触发）。σ 由单值控制限推导：`σ = (UCL − CL) / 3`。

### 3.3 西部电气 8 准则（保留）

原有规则保留，`tier` 归为 `null`（前端按灰色展示），rule_index 1-8：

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

### 3.4 tier 派生规则

`tier` 字段**由 `alarm_type` 派生**，不额外落库：

| alarm_type | tier |
|-----------|------|
| `yellow_2sigma_2` / `yellow_trend_7` | `yellow` |
| `red_3sigma_3` / `red_run_8` | `red` |
| 其余 WE8 规则（1-8） | `null`（前端归为 we8） |

前端颜色约定：黄灯 `#FFC107` / 红灯 `#F44336` / WE8 灰 `#9E9E9E`。

---

## 4. 接口总览

| 方法 | 路径 | 说明 | 变更 |
|------|------|------|------|
| GET | `/api/quality/spc/chart-data/{device_id}/{metric_field}` | 控制图数据（三种图型） | ✅ 新增 `chart_type` / `subgroup_size` |
| GET | `/api/quality/spc/control-limits/{device_id}/{metric_field}` | 单值控制限查询 | 原样 |
| POST | `/api/quality/spc/calculate/{device_id}/{metric_field}` | 手动计算单值控制限 | 原样 |
| GET | `/api/quality/spc/alarms` | SPC 判异告警列表 | ✅ 新增 `tier` 筛选参数与 `tier` 字段 |
| POST | `/api/quality/spc/alarms/{event_id}/ack` | 确认告警 | 原样 |
| GET | `/api/quality/alarms/unified` | 统一告警（SPC+阈值） | ✅ SPC 条目新增 `tier` 字段 |

---

## 5. 控制图数据接口（核心）

```
GET /api/quality/spc/chart-data/{device_id}/{metric_field}
```

### 5.1 请求参数

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` | path | ✅ | - | 设备/工位 ID（如 FS02，大小写不敏感） |
| `metric_field` | path | ✅ | - | 指标字段（如 `weld_current_a`） |
| `start` | query | - | `-24h` | 回溯窗口（相对语法） |
| `chart_type` | query | - | `individual` | `individual` / `xbar_r` / `stabilized`，非法值返回 400 |
| `subgroup_size` | query | - | `5` | 子组大小 n（2~10），仅 xbar_r / stabilized 生效 |
| `line` | query | - | `seat_line` | 产线：`seat_line` / `seat_rail` |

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

### 5.2 chart_type=individual 单值图

```
GET /api/quality/spc/chart-data/FS02/weld_current_a?chart_type=individual
```

**响应**：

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
| `points[].t` | 采样时间 | x 轴 |
| `points[].value` | 采样值 | y 轴折线 |
| `control_limits` | 最新单值控制限；`null` = 尚未生成 | markLine：UCL/CL/LCL（`null` 时不画） |
| `violations[].point_index` | 命中规则标注的点索引（当前为**最新采样点**） | 标记点坐标 |
| `violations[].rule_index` | 规则编号 1-12 | 调试/图例 |
| `violations[].alarm_type` | 规则标识 | 前端可据其查规则文案 |
| `violations[].tier` | `yellow` / `red` / `null`（WE8） | 标记颜色 |
| `violations[].severity` | `severe` / `major` / `warning` | 告警等级 |
| `violations[].detail` | 中文规则描述 | tooltip |
| `violations[].value` | 标注点数值 | tooltip |

> `points` 最多返回最近 1000 点；`control_limits` 为 `null` 时 `violations` 为空（无 σ 可判异）。

### 5.3 chart_type=xbar_r 子组均值-极差图

```
GET /api/quality/spc/chart-data/FS02/weld_current_a?chart_type=xbar_r&subgroup_size=5
```

**响应**：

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
| `subgroups[].n` | 子组实际样本数（尾组不足 n 时被丢弃，恒为 n） | tooltip |
| `subgroups[].xbar` | 子组均值（6 位小数） | Xbar 图折线 |
| `subgroups[].r` | 子组极差 max−min（6 位小数） | R 图折线 |
| `subgroups[].t` | 子组首点时间 | tooltip |
| `xbar_limits` | 最新落库 Xbar-R 控制限；`null` = 尚未生成（需每日 02:05 任务或手动计算） | Xbar 图 UCL/CL/LCL + R 图 UCL/CL/LCL |
| `xbar_limits.xbar_ucl/lcl` | Xbar 图限值 = x̄̄ ± A2·R̄ | markLine |
| `xbar_limits.r_ucl/lcl` | R 图限值 = D4·R̄ / D3·R̄（n≤6 时 `r_lcl=0`） | markLine |
| `xbar_limits.sigma_est` | 过程 σ̂ = R̄/d2 | 导出/展示 |
| `control_limits` | 单值限值（供对比，可能 `null`） | 对比参考 |
| `violations` | 恒为 `[]`（子组判异尚未启用） | 占位 |

> `subgroups` 最多返回最近 500 组；原始点数非子组大小整数倍时，**尾组余数丢弃**（标准做法）。
> 子组拆分仅用本次窗口数据（不跨窗口补足）。

### 5.4 chart_type=stabilized Z 值稳定图

```
GET /api/quality/spc/chart-data/FS02/weld_current_a?chart_type=stabilized&subgroup_size=5
```

**响应**：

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
| `points[].xbar` | 子组均值 | tooltip |
| `points[].n` | 子组样本数 | tooltip |
| `limits` | 恒定 ±3σ 控制限（固定值 3/0/-3） | 红线 markLine |
| `limits_2sigma` | 恒定 ±2σ 警戒限（固定值 2/0/-2） | 黄线 markLine |
| `baseline` | 基线 μ/σ（取自最新单值控制限）；`null` = 无基线 | 说明文案 |
| `error` | 错误文案；`null` = 正常 | `error` 非空时前端显示空态 |

**边界**：

- **无有效基线**（`spc_control_limits` 无记录或 σ≤0）时返回：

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

### 5.5 错误与边界

| 场景 | 行为 |
|------|------|
| `chart_type` 非法（非上述三值） | HTTP 400，`detail: "chart_type 仅支持 individual / xbar_r / stabilized（收到: xxx）"` |
| `subgroup_size` 超出 2~10 | HTTP 422（FastAPI 参数校验） |
| `device_id` 不在拓扑 | HTTP 404 |
| `sample_count == 0` | 正常 200，`points`/`subgroups` 为空数组，前端显示空态 |
| 无控制限（individual） | 200，`control_limits: null`，`violations: []` |
| 无 Xbar-R 限值 | 200，`xbar_limits: null` |
| 无基线（stabilized） | 200，`error` 非空（见 5.4） |

---

## 6. 控制限接口

### 6.1 查询单值控制限

```
GET /api/quality/spc/control-limits/{device_id}/{metric_field}?history=true&line=seat_line
```

**响应**：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "latest": {
    "id": 12, "cl": 284.0, "ucl": 287.0, "lcl": 281.0,
    "sigma": 1.0, "sample_size": 100,
    "calculated_at": "2026-08-07 02:00:00", "source": "scheduler"
  },
  "history": [  // history=true 时返回最近 30 条
    { "id": 11, "cl": 283.5, "ucl": 286.8, "lcl": 280.2, "sigma": 1.1, "...": "..." }
  ]
}
```

| 参数 | 说明 |
|------|------|
| `history` | `true` 时附带 `history` 数组（最近 30 条） |

### 6.2 手动计算单值控制限

```
POST /api/quality/spc/calculate/{device_id}/{metric_field}
Content-Type: application/json

{ "window": "-30d" }
```

**响应**（`source=manual`）：

```json
{
  "success": true,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "cl": 284.0, "ucl": 287.0, "lcl": 281.0, "sigma": 1.0,
  "sample_size": 100, "window": "-30d", "record_id": 12, "error": null
}
```

| 场景 | 行为 |
|------|------|
| 样本不足（窗口内 < 20 个有效点） | HTTP 400，`detail: "样本不足：窗口 -30d 内仅 N 个有效点（最少 20）"` |
| InfluxDB 查询失败 | HTTP 500 |

### 6.3 Xbar-R 控制限落库说明

- **自动**：`tools/quality_scheduler.py` 每日 **02:05** 对启用规格限的参数批量计算（窗口 -30d，子组 n=5），写入 `spc_xbar_r_limits`。
- **前置条件**：≥10 个子组（即窗口内 ≥ 5×10=50 个有效点），否则该参数跳过（不落库）。
- 前端通过 `chart_type=xbar_r` 读取 `xbar_limits`；`null` 表示尚未满足计算条件或任务未运行。
- （当前无 Xbar-R 手动计算端点；如需实时触发请告知后端。）

---

## 7. 告警接口

### 7.1 SPC 判异告警列表（支持 tier 筛选）

```
GET /api/quality/spc/alarms
    ?device_id=FS02
    &tier=red                 # yellow | red | we8 | 缺省=全部
    &severity=severe
    &alarm_type=red_run_8
    &acknowledged=0
    &start=2026-08-01&end=2026-08-07
    &page=1&page_size=50
    &line=seat_line
```

**请求参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `tier` | string | 业务层级筛选：`yellow`=黄灯 / `red`=红灯 / `we8`=西部电气 8 准则；缺省=全部 |
| `alarm_type` | string | 精确规则名（如 `red_run_8`），与 tier 可叠加 |
| `severity` | string | `severe` / `major` / `warning` |
| `acknowledged` | int | 0=未确认 / 1=已确认 |
| `start` / `end` | string | 时间范围（`YYYY-MM-DD` 或 ISO） |
| `page` / `page_size` | int | 分页（page_size ≤ 200） |

**响应**（每条 item 新增 `tier` 派生字段）：

```json
{
  "total": 3,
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
      "acknowledged": 0, "ack_by": null, "ack_time": null
    },
    {
      "id": 20, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "red_run_8",
      "tier": "red",
      "severity": "severe",
      "detail": "连续8点位于中心线同侧（红灯行动）",
      "actual_value": 287.2, "limit_value": 284.0,
      "event_time": "2026-08-07 02:00:27",
      "acknowledged": 0, "ack_by": null, "ack_time": null
    },
    {
      "id": 19, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "beyond_ucl",
      "tier": null,
      "severity": "severe",
      "detail": "单点超出上控制限 UCL（>3σ）",
      "actual_value": 288.9, "limit_value": 287.0,
      "event_time": "2026-08-07 02:00:27",
      "acknowledged": 0, "ack_by": null, "ack_time": null
    }
  ]
}
```

**tier 筛选映射**（后端实现，前端可直接调用）：

| tier 参数 | 实际筛选 |
|-----------|---------|
| `yellow` | `alarm_type IN (yellow_2sigma_2, yellow_trend_7)` |
| `red` | `alarm_type IN (red_3sigma_3, red_run_8)` |
| `we8` | `alarm_type NOT IN (上述 4 个)`，即仅西部电气 1-8 |
| 缺省 | 全部 |

> 同一次采样可能同时命中黄灯规则与 WE8 规则（如连续 2 点超 2σ 且最后一点超 UCL），会各成一条告警（10 分钟去重，按 `alarm_type` 独立去重）。

### 7.2 确认告警

```
POST /api/quality/spc/alarms/{event_id}/ack
Content-Type: application/json

{ "ack_by": "operator_zhang" }
```

**响应**：

```json
{ "success": true, "changed": true, "event_id": 21 }
```

| 场景 | 行为 |
|------|------|
| 事件不存在或已确认 | HTTP 404 |

### 7.3 统一告警（SPC + 阈值，附带 tier）

```
GET /api/quality/alarms/unified?limit=50&line=seat_line
```

**响应**（`items` 按 `event_time` 倒序合并，SPC 条目新增 `tier`）：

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

| 字段 | 说明 |
|------|------|
| `source` | `spc` / `threshold`，前端据此区分徽标 |
| `tier` | 仅 SPC 条目有：`yellow` / `red` / `null`；阈值条目无此字段（前端按 null 处理） |
| `total` | 合并后实际返回条数（≤ limit） |
| `spc_count` / `threshold_count` | 两类各自条数 |

---

## 8. 错误码

| HTTP | 场景 | 处理 |
|------|------|------|
| 400 | `chart_type` 非法 / 手动计算样本不足 | 提示用户 |
| 404 | 设备不在拓扑 / 告警不存在 | 提示刷新 |
| 422 | 参数校验失败（如 `subgroup_size=11`） | 前端参数约束 2~10 |
| 500 | 计算异常 / 数据源故障 | 提示稍后重试 |

---

## 9. 前端对接建议

1. **图表切换**：Tab 绑定 `chart_type`，切换时传 `subgroup_size`（2~10 可选，默认 5）。
2. **判异标记**：`individual` 的 `violations` 标注在当前最新点，若需历史点位标注请轮询（建议 1~5 分钟一次）刷新。
3. **Xbar-R 双图**：Xbar 图与 R 图**上下堆叠两个 grid**（不要双 y 轴合并），共享 `dataZoom`（xAxisIndex: [0,1]）；`r_lcl=0`（n≤6）时不画 LCL 虚线。
4. **稳定图**：y 轴固定 [-3, 3]，±2 黄线、±3 红线、CL 蓝线；`error` 非空时展示空态并引导「先计算控制限」。
5. **空态**：`control_limits: null` / `xbar_limits: null` / `error` 非空分别处理（详见 `spc_control_chart_frontend.md` 第 7 节）。
6. **告警列表**：`tier` 直接用于 Tag 颜色（黄 `#FFC107` / 红 `#F44336` / 灰 `#9E9E9E`）；统一告警按 `source` 区分图标。
7. **刷新策略**：控制图建议 1~5 分钟轮询；控制限（02:00/02:05）与 CPK（03:00）任务完成后次日生效，无需前端主动触发。

---

## 10. curl 测试样例

```bash
# 1) 单值控制图（默认）
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?start=-24h"

# 2) Xbar-R 子组图（n=5）
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?chart_type=xbar_r&subgroup_size=5"

# 3) Z 值稳定图
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?chart_type=stabilized&subgroup_size=5"

# 4) 非法 chart_type → 400
curl -s "http://localhost:8000/api/quality/spc/chart-data/FS02/weld_current_a?chart_type=bogus"

# 5) SPC 告警（全部，含 tier 字段）
curl -s "http://localhost:8000/api/quality/spc/alarms?page=1&page_size=50"

# 6) 黄灯告警
curl -s "http://localhost:8000/api/quality/spc/alarms?tier=yellow"

# 7) 红灯告警
curl -s "http://localhost:8000/api/quality/spc/alarms?tier=red"

# 8) 仅西部电气 8 准则告警
curl -s "http://localhost:8000/api/quality/spc/alarms?tier=we8"

# 9) 统一告警（SPC + 阈值）
curl -s "http://localhost:8000/api/quality/alarms/unified?limit=50"

# 10) 手动计算单值控制限
curl -s -X POST "http://localhost:8000/api/quality/spc/calculate/FS02/weld_current_a" \
  -H "Content-Type: application/json" -d '{"window":"-30d"}'

# 11) 多产线（滑轨装配线）
curl -s "http://localhost:8000/api/quality/spc/chart-data/ST10/rail_force?chart_type=xbar_r&line=seat_rail"
```

---

## 11. 变更记录

| 日期 | 版本 | 变更 |
|------|------|------|
| 2026-08-07 | v2.0 | SPC 升级：`chart-data` 新增 `chart_type`（individual/xbar_r/stabilized）与 `subgroup_size`；`spc/alarms` 新增 `tier` 筛选与 `tier` 派生字段；`alarms/unified` SPC 条目新增 `tier`；新增 `spc_xbar_r_limits` 表（调度器 02:05 落库）；新增黄灯/红灯两级规则（rule_index 9-12） |
| 2026-08-06 | v1.0 | 原始 SPC 单值控制图接口（quality_api_frontend.md 基础上拆分） |
