# 质量管控（SPC / CPK / CMK）前端集成 API 文档

> **版本**: v1.0  
> **更新日期**: 2026-08-06  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/quality`  
> **面向对象**: 前端开发 / 第三方系统集成  
> **多产线**: 所有端点支持 `?line=`（`seat_line` 焊装线=默认 / `seat_rail` 装配线）

---

## 目录

1. [系统概述](#1-系统概述)
2. [通用说明](#2-通用说明)
3. [核心概念](#3-核心概念)
   - [3.1 能力指数定义](#31-能力指数定义)
   - [3.2 能力分级标准](#32-能力分级标准)
   - [3.3 SPC 判异规则（西部电气 8 准则）](#33-spc-判异规则西部电气-8-准则)
   - [3.4 多产线映射](#34-多产线映射)
4. [接口总览](#4-接口总览)
5. [质量看板聚合接口（推荐优先对接）](#5-质量看板聚合接口推荐优先对接)
   - [5.1 GET /api/quality/overview — 整线设备质量总览](#51-get-apiqualityoverview--整线设备质量总览)
6. [规格限配置管理](#6-规格限配置管理)
   - [6.1 GET /api/quality/specifications — 规格列表](#61-get-apiqueryspecifications--规格列表)
   - [6.2 GET /api/quality/specifications/meta/{device_id} — 设备指标元数据](#62-get-apiqueryspecificationsmetadevice_id--设备指标元数据)
   - [6.3 GET /api/quality/specifications/{spec_id} — 单条规格](#63-get-apiqueryspecificationsspec_id--单条规格)
   - [6.4 POST /api/quality/specifications — 创建规格](#64-post-apiqueryspecifications--创建规格)
   - [6.5 PUT /api/quality/specifications/{spec_id} — 更新规格](#65-put-apiqueryspecificationsspec_id--更新规格)
   - [6.6 DELETE /api/quality/specifications/{spec_id} — 删除规格](#66-delete-apiqueryspecificationsspec_id--删除规格)
7. [SPC 控制限与控制图](#7-spc-控制限与控制图)
   - [7.1 GET /api/quality/spc/control-limits/{device_id}/{metric_field} — 查询控制限](#71-get-apiqueryspccontrol-limitsdevice_idmetric_field--查询控制限)
   - [7.2 POST /api/quality/spc/calculate/{device_id}/{metric_field} — 手动计算控制限](#72-post-apiqueryspccalculatedevice_idmetric_field--手动计算控制限)
   - [7.3 GET /api/quality/spc/chart-data/{device_id}/{metric_field} — 控制图数据](#73-get-apiqueryspcchart-datadevice_idmetric_field--控制图数据)
8. [能力指数（CPK / CMK）](#8-能力指数cpk--cmk)
   - [8.1 GET /api/quality/capability/index/{device_id}/{metric_field} — 最新能力指数](#81-get-apiquerycapabilityindexdevice_idmetric_field--最新能力指数)
   - [8.2 GET /api/quality/capability/trend/{device_id}/{metric_field} — 能力趋势](#82-get-apiquerycapabilitytrenddevice_idmetric_field--能力趋势)
   - [8.3 GET /api/quality/capability/distribution/{device_id}/{metric_field} — 分布直方图](#83-get-apiquerycapabilitydistributiondevice_idmetric_field--分布直方图)
   - [8.4 POST /api/quality/capability/calculate/{device_id}/{metric_field} — 手动计算能力指数](#84-post-apiquerycapabilitycalculatedevice_idmetric_field--手动计算能力指数)
   - [8.5 GET /api/quality/capability/dashboard — 整线能力看板](#85-get-apiquerycapabilitydashboard--整线能力看板)
9. [告警管理](#9-告警管理)
   - [9.1 GET /api/quality/spc/alarms — SPC 判异告警列表](#91-get-apiqueryspcalarms--spc-判异告警列表)
   - [9.2 POST /api/quality/spc/alarms/{event_id}/ack — 确认告警](#92-post-apiqueryspcalarmsevent_idack--确认告警)
   - [9.3 GET /api/quality/alarms/unified — 统一告警（SPC+阈值）](#93-get-apiqueryalarmsunified--统一告警spc阈值)
10. [汇总与报告](#10-汇总与报告)
    - [10.1 GET /api/quality/summary — 整线质量汇总](#101-get-apiquerysummary--整线质量汇总)
    - [10.2 GET /api/quality/report/{device_id}/{metric_field} — 单设备参数综合报告](#102-get-apiqueryreportdevice_idmetric_field--单设备参数综合报告)
11. [前端集成示例](#11-前端集成示例)
12. [附录：完整测试样例集（curl）](#12-附录完整测试样例集curl)

---

## 1. 系统概述

质量管控模块对**设备的关键工艺参数**（如焊接电流、压装力、位移偏差等）进行统计过程控制（SPC）与过程能力分析（CPK/CMK）：

- **SPC 控制限**：从 InfluxDB 时序数据计算样本均值 CL（μ）、上控制限 UCL（μ+3σ）、下控制限 LCL（μ−3σ），用于控制图实时监控；
- **CPK**：量产期过程能力指数，衡量过程输出与规格限（USL/LSL）的匹配程度；
- **CMK**：设备能力指数（验收期使用），通常取最近 50 个连续样本；
- **SPC 判异**：每分钟对最新数据执行西部电气 8 准则，命中即产生告警。

```mermaid
flowchart LR
    A[InfluxDB 时序库<br/>seat_line_data / seat_rail_line_data] -->|采样| B[统计引擎<br/>mean / std / 能力指数 / 判异]
    B --> C[(MySQL<br/>6 张质量表)]
    C --> D[FastAPI 路由层<br/>/api/quality/*]
    D --> E[前端看板<br/>overview / chart-data / trend]
    F[调度器<br/>每日 SPC/CPK · 周日 CMK · 每分钟判异] --> B
    B --> G[SPC 判异告警]
    G --> D
```

| 能力 | 说明 |
|------|------|
| 规格配置 | 为「设备 + 指标」配置 USL/LSL/目标值，作为能力计算与判异的依据 |
| 控制图监控 | 实时返回原始点序列 + UCL/CL/LCL，前端直接绘制 Xbar 控制图 |
| 能力分析 | CPK/CMK 最新值、历史趋势、直方图+正态拟合、分级评估 |
| 判异告警 | 8 条 Nelson 准则每分钟自动巡检，命中生成告警并可人工确认 |
| 整线看板 | 一次请求返回全部设备质量状态，前端一屏渲染 |

---

## 2. 通用说明

### 2.1 请求格式

- 查询接口使用 **URL Query String**；写操作使用 **JSON Body**（`Content-Type: application/json`）
- 编码统一 **UTF-8**

### 2.2 认证方式

- 与其他接口一致，如系统启用鉴权，请在请求头携带：`Authorization: Bearer <token>`
- 质量路由本身未强制鉴权（与阈值告警模块一致），由网关/代理层统一控制

### 2.3 多产线参数 `line`

| 值 | 产线 | 对应 InfluxDB bucket |
|----|------|----------------------|
| `seat_line`（默认） | 座椅焊装线（FS01-FS11 / A01-A03） | `seat_line_data` |
| `seat_rail` | 第二排座椅骨架装配线（ST00-ST90 / RA01） | `seat_rail_line_data` |

> 📌 设备 ID 会自动标准化（如 `fs02` → `FS02`），未知设备返回 404。

### 2.4 响应格式

- **列表接口**：`{"total": n, "page": p, "page_size": s, "items": [...]}`
- **单对象接口**：直接返回对象字段
- **错误**：统一 `{"detail": "错误信息"}`，HTTP 状态码区分：`400` 参数错误 / `404` 不存在 / `409` 冲突 / `500` 服务错误

### 2.5 能力等级字段说明

所有返回 `capability_level` 的地方同时提供 `capability_level_label`（中文），前端可直接展示：

| capability_level | 中文 | 含义 |
|------------------|------|------|
| `excellent` | 优秀 | Cpk ≥ 1.67 |
| `qualified` | 合格 | 1.33 ≤ Cpk < 1.67 |
| `unqualified` | 不合格 | Cpk < 1.33 |
| `unknown` | 未计算 | 无规格限或样本不足 |

---

## 3. 核心概念

### 3.1 能力指数定义

$$Cp = \frac{USL - LSL}{6\sigma}$$

$$Cpk = \min\left(\frac{USL - \mu}{3\sigma},\ \frac{\mu - LSL}{3\sigma}\right)$$

- 单侧规格（仅 USL 或仅 LSL）时只计算对应一侧
- σ 为样本标准差（ddof=1），μ 为样本均值
- CMK 与 CPK 公式相同，但 CMK 取**最近连续样本**（默认 50 点）且用于**验收/设备能力**场景

### 3.2 能力分级标准

| 等级 | 判定 | 建议 |
|------|------|------|
| 优秀 excellent | Cpk ≥ 1.67 | 过程能力充分，可维持 |
| 合格 qualified | 1.33 ≤ Cpk < 1.67 | 过程能力可接受，需持续监控 |
| 不合格 unqualified | Cpk < 1.33 | 需停机排查/工艺调整 |
| 验收通过（CMK） | CMK ≥ 1.67 | 设备验收合格 |

### 3.3 SPC 判异规则（西部电气 8 准则）

| rule_index | 规则 | alarm_type | severity |
|-----------|------|------------|----------|
| 1 | 单点超出 UCL/LCL | beyond_ucl / beyond_lcl | severe |
| 2 | 连续 9 点同侧（中心线一侧） | run_9 | major |
| 3 | 连续 6 点递增/递减 | trend_6 | major |
| 4 | 连续 14 点上下交替 | alternating_14 | warning |
| 5 | 连续 3 点中 2 点落入 A 区（2σ-3σ） | zone_a_2of3 | major |
| 6 | 连续 5 点中 4 点落入 B 区及以上（1σ-3σ） | zone_b_4of5 | warning |
| 7 | 连续 15 点聚集在中心线 1σ 内（hugging） | hugging_center_15 | warning |
| 8 | 连续 8 点超出 1σ（但未达 2σ） | beyond_1sigma_8 | warning |

### 3.4 多产线映射

| 产线 | bucket | 已配置规格的设备/指标 |
|------|--------|----------------------|
| seat_line | seat_line_data | FS02/FS05/FS07（焊接电流、焊接电压）、FS06（压装力、位移）、FS09（最大偏差） |
| seat_rail | seat_rail_line_data | ST20（焊接电流、铆接力）、ST50（推力、滑阻、摩擦系数） |

---

## 4. 接口总览

| # | 方法 | 路径 | 说明 |
|---|------|------|------|
| 1 | GET | `/api/quality/overview` | 🆕 整线设备质量总览（看板首页推荐） |
| 2 | GET | `/api/quality/specifications` | 规格限列表（分页） |
| 3 | GET | `/api/quality/specifications/meta/{device_id}` | 设备可配置指标元数据 |
| 4 | GET | `/api/quality/specifications/{spec_id}` | 单条规格 |
| 5 | POST | `/api/quality/specifications` | 创建规格 |
| 6 | PUT | `/api/quality/specifications/{spec_id}` | 更新规格 |
| 7 | DELETE | `/api/quality/specifications/{spec_id}` | 删除规格 |
| 8 | GET | `/api/quality/spc/control-limits/{device_id}/{metric_field}` | 最新 SPC 控制限 |
| 9 | POST | `/api/quality/spc/calculate/{device_id}/{metric_field}` | 手动计算控制限 |
| 10 | GET | `/api/quality/spc/chart-data/{device_id}/{metric_field}` | 控制图数据（点+控制限+判异） |
| 11 | GET | `/api/quality/capability/index/{device_id}/{metric_field}` | 最新 CPK/CMK |
| 12 | GET | `/api/quality/capability/trend/{device_id}/{metric_field}` | 能力趋势 |
| 13 | GET | `/api/quality/capability/distribution/{device_id}/{metric_field}` | 分布直方图+正态拟合 |
| 14 | POST | `/api/quality/capability/calculate/{device_id}/{metric_field}` | 手动计算能力指数 |
| 15 | GET | `/api/quality/capability/dashboard` | 整线能力看板 |
| 16 | GET | `/api/quality/spc/alarms` | SPC 判异告警列表 |
| 17 | POST | `/api/quality/spc/alarms/{event_id}/ack` | 确认告警 |
| 18 | GET | `/api/quality/alarms/unified` | 统一告警（SPC+阈值） |
| 19 | GET | `/api/quality/summary` | 整线质量汇总 |
| 20 | GET | `/api/quality/report/{device_id}/{metric_field}` | 单设备参数综合报告 |

---

## 5. 质量看板聚合接口（推荐优先对接）

### 5.1 GET /api/quality/overview — 整线设备质量总览

前端质量看板**首页只需调用这一个接口**即可完成整页渲染。

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| line | string | ❌ | seat_line | 产线：`seat_line` / `seat_rail` |
| index_type | string | ❌ | CPK | 指数类型：`CPK` / `CMK` |
| phase | string | ❌ | production | 阶段：`production` 量产 / `commissioning` 验收 |

**成功响应** `200`
```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "generated_at": "2026-08-06 18:30:00",
  "summary": {
    "device_count": 5,
    "spec_count": 9,
    "capability_count": 9,
    "by_level": {"unqualified": 9},
    "avg_cpk": -0.5474,
    "open_alarm_count": 0
  },
  "devices": [
    {
      "device_id": "FS02",
      "device_name": "FS02",
      "worst_level": "unqualified",
      "status_color": "red",
      "metrics": [
        {
          "metric_field": "weld_current_a",
          "metric_label": "weld_current_a",
          "unit": "A",
          "spec": {"usl": 310.0, "lsl": 250.0, "target": 280.0},
          "control_limit": {
            "cl": 279.85, "ucl": 325.04, "lcl": 234.67,
            "sigma": 15.06, "sample_size": 21528,
            "calculated_at": "2026-08-06 18:22:45"
          },
          "capability": {
            "cpk": 0.6661, "cp": 0.6667,
            "mean": 279.85, "sigma": 15.06,
            "sample_size": 11528,
            "level": "unqualified",
            "level_label": "不合格",
            "calculated_at": "2026-08-06 18:23:15"
          },
          "recent_alarm_count": 0
        }
      ]
    }
  ]
}
```

**字段说明**

| 字段 | 说明 |
|------|------|
| summary.device_count | 有规格配置的设备数 |
| summary.spec_count | 启用规格参数总数 |
| summary.capability_count | 已计算出能力指数的参数数 |
| summary.by_level | 能力等级分布 `{excellent, qualified, unqualified, unknown}` |
| summary.avg_cpk | 整线平均 Cpk（无数据为 null） |
| summary.open_alarm_count | 24h 内未确认 SPC 告警总数 |
| devices[].worst_level | 设备级最差等级（取该设备所有指标中最差者） |
| devices[].status_color | 前端状态色：`green` 合格 / `red` 不合格 / `gray` 未计算 |
| devices[].metrics[].recent_alarm_count | 该指标 24h 内未确认告警数 |

**测试样例**
```bash
# 焊装线整线总览
curl -s "http://127.0.0.1:8000/api/quality/overview?line=seat_line&index_type=CPK" | python -m json.tool

# 装配线 CMK（验收期）
curl -s "http://127.0.0.1:8000/api/quality/overview?line=seat_rail&index_type=CMK&phase=commissioning" | python -m json.tool
```

---

## 6. 规格限配置管理

### 6.1 GET /api/quality/specifications — 规格列表

**查询参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| device_id | string | ❌ | 按设备过滤 |
| metric_field | string | ❌ | 按指标字段过滤 |
| bucket | string | ❌ | 按 bucket 过滤（默认按 line 推导） |
| enabled_only | boolean | ❌ | 仅启用（true） |
| page / page_size | int | ❌ | 分页（默认 1 / 50，page_size ≤ 200） |
| line | string | ❌ | 产线 |

**成功响应** `200`
```json
{
  "total": 9,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 1,
      "tenant_id": 1,
      "device_id": "FS02",
      "metric_field": "weld_current_a",
      "metric_label": "焊接电流",
      "bucket": "seat_line_data",
      "usl": 310.0,
      "lsl": 250.0,
      "target_value": 280.0,
      "unit": "A",
      "source_type": "historical_derived",
      "requires_review": 1,
      "enabled": 1,
      "remark": "焊装机器人焊接电流规格",
      "created_by": 0,
      "created_at": "2026-08-06 18:20:00",
      "updated_at": "2026-08-06 18:20:00"
    }
  ]
}
```

**测试样例**
```bash
# 查询 FS02 全部规格
curl -s "http://127.0.0.1:8000/api/quality/specifications?device_id=FS02&line=seat_line" | python -m json.tool

# 仅查询启用中的规格
curl -s "http://127.0.0.1:8000/api/quality/specifications?enabled_only=true&page_size=100" | python -m json.tool
```

### 6.2 GET /api/quality/specifications/meta/{device_id} — 设备指标元数据

返回设备可配置规格的指标字段（复用拓扑 key_fields）、各字段最新实测值、已配置规格，**用于前端"新增规格"表单自动填充**。

**路径参数**：`device_id`（如 `FS02`）

**成功响应** `200`
```json
{
  "device_id": "FS02",
  "device_name": "坐垫机器人焊接工作站",
  "key_fields": ["weld_current_a", "weld_voltage_v"],
  "latest_values": {
    "weld_current_a": 281.2,
    "weld_voltage_v": 23.9
  },
  "configured": {
    "weld_current_a": {"id": 1, "usl": 310.0, "lsl": 250.0, "enabled": 1}
  }
}
```

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/specifications/meta/FS02?line=seat_line" | python -m json.tool
```

### 6.3 GET /api/quality/specifications/{spec_id} — 单条规格

**成功响应** `200`：单条规格对象（同 6.1 items 元素）。不存在返回 `404`。

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/specifications/1" | python -m json.tool
```

### 6.4 POST /api/quality/specifications — 创建规格

**请求 Body (JSON)**

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| device_id | string | ✅ | 设备/工位 ID |
| metric_field | string | ✅ | 指标字段名 |
| usl | number | ❌ | 规格上限 |
| lsl | number | ❌ | 规格下限 |
| target_value | number | ❌ | 目标值 |
| unit | string | ❌ | 单位 |
| metric_label | string | ❌ | 指标中文名（默认=metric_field） |
| source_type | string | ❌ | `manual`（默认）/ `historical_derived` |
| enabled | int | ❌ | 1 启用（默认）/ 0 停用 |
| remark | string | ❌ | 备注 |
| bucket | string | ❌ | 默认按 line 推导 |
| line | string | ❌ | 产线（query） |

**成功响应** `200`
```json
{"success": true, "spec_id": 15, "message": "创建成功"}
```

**测试样例**
```bash
curl -s -X POST "http://127.0.0.1:8000/api/quality/specifications?line=seat_line" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "FS02",
    "metric_field": "weld_current_a",
    "metric_label": "焊接电流",
    "usl": 310,
    "lsl": 250,
    "target_value": 280,
    "unit": "A",
    "source_type": "manual",
    "remark": "前端创建测试"
  }' | python -m json.tool
```

### 6.5 PUT /api/quality/specifications/{spec_id} — 更新规格

仅更新传入字段。

**成功响应** `200`
```json
{"success": true, "spec_id": 1, "message": "更新成功"}
```

**测试样例**
```bash
curl -s -X PUT "http://127.0.0.1:8000/api/quality/specifications/1" \
  -H "Content-Type: application/json" \
  -d '{"usl": 315, "remark": "规格更新测试"}' | python -m json.tool
```

### 6.6 DELETE /api/quality/specifications/{spec_id} — 删除规格

**成功响应** `200`
```json
{"success": true, "spec_id": 1, "message": "删除成功"}
```

**测试样例**
```bash
curl -s -X DELETE "http://127.0.0.1:8000/api/quality/specifications/15" | python -m json.tool
```

---

## 7. SPC 控制限与控制图

### 7.1 GET /api/quality/spc/control-limits/{device_id}/{metric_field} — 查询控制限

**路径参数**：`device_id`、`metric_field`

**查询参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| line | string | ❌ | 产线 |
| history | boolean | ❌ | true 时附最近 30 条历史记录 |

**成功响应** `200`
```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "latest": {
    "id": 1,
    "device_id": "FS02",
    "metric_field": "weld_current_a",
    "bucket": "seat_line_data",
    "cl": 279.852,
    "ucl": 325.036,
    "lcl": 234.668,
    "sigma": 15.0613,
    "sample_size": 21528,
    "sample_window": "-3d",
    "window_start": null,
    "window_end": null,
    "calculated_at": "2026-08-06 18:22:45",
    "source": "scheduler"
  }
}
```

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/spc/control-limits/FS02/weld_current_a?line=seat_line&history=true" | python -m json.tool
```

### 7.2 POST /api/quality/spc/calculate/{device_id}/{metric_field} — 手动计算控制限

触发即时计算（CL=μ，UCL=μ+3σ，LCL=μ−3σ），结果写入 `spc_control_limits`。

**请求 Body (JSON)（可选）**

| 字段 | 类型 | 说明 |
|------|------|------|
| window | string | 计算窗口，如 `-24h` / `-7d` / `-30d`（默认 -30d） |

**成功响应** `200`
```json
{
  "success": true,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "window": "-7d",
  "sample_size": 50012,
  "cl": 280.01,
  "ucl": 325.2,
  "lcl": 234.82,
  "sigma": 15.06,
  "control_limit_id": 2,
  "calculated_at": "2026-08-06 18:35:00"
}
```

**测试样例**
```bash
curl -s -X POST "http://127.0.0.1:8000/api/quality/spc/calculate/FS02/weld_current_a?line=seat_line" \
  -H "Content-Type: application/json" \
  -d '{"window": "-7d"}' | python -m json.tool
```

### 7.3 GET /api/quality/spc/chart-data/{device_id}/{metric_field} — 控制图数据

**前端控制图直接对接此接口**：返回原始点序列（≤1000 点）、最新控制限、判异标记。

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| start | string | ❌ | -24h | 回溯窗口：`-1h` / `-24h` / `-7d` |
| line | string | ❌ | seat_line | 产线 |

**成功响应** `200`
```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "start": "-24h",
  "points": [
    {"t": "2026-08-06T10:00:00Z", "value": 281.2},
    {"t": "2026-08-06T10:01:00Z", "value": 279.8}
  ],
  "control_limits": {
    "cl": 279.852, "ucl": 325.036, "lcl": 234.668, "calculated_at": "2026-08-06 18:22:45"
  },
  "violations": [
    {
      "point_index": 1439,
      "rule_index": 1,
      "alarm_type": "beyond_ucl",
      "severity": "severe",
      "detail": "单点超出上控制限",
      "value": 330.1
    }
  ],
  "sample_count": 1440
}
```

**测试样例**
```bash
# 最近 24h 控制图数据
curl -s "http://127.0.0.1:8000/api/quality/spc/chart-data/FS02/weld_current_a?line=seat_line&start=-24h" | python -m json.tool
```

---

## 8. 能力指数（CPK / CMK）

### 8.1 GET /api/quality/capability/index/{device_id}/{metric_field} — 最新能力指数

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| index_type | string | ❌ | CPK | `CPK` / `CMK` |
| phase | string | ❌ | 无 | `production` / `commissioning` |
| line | string | ❌ | seat_line | 产线 |

**成功响应** `200`
```json
{
  "id": 1,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "cpk_value": 0.6648,
  "cp_value": 0.6648,
  "mean": 279.85,
  "sigma": 15.06,
  "usl": 310.0,
  "lsl": 250.0,
  "sample_size": 11528,
  "capability_level": "unqualified",
  "capability_level_label": "不合格",
  "material_batch": null,
  "operator_id": null,
  "window_start": null,
  "window_end": null,
  "calculated_at": "2026-08-06 18:23:15",
  "source": "scheduler"
}
```

**测试样例**
```bash
# 最新 CPK
curl -s "http://127.0.0.1:8000/api/quality/capability/index/FS02/weld_current_a?index_type=CPK" | python -m json.tool

# 最新 CMK（验收期）
curl -s "http://127.0.0.1:8000/api/quality/capability/index/ST20/weld_current_a?line=seat_rail&index_type=CMK&phase=commissioning" | python -m json.tool
```

### 8.2 GET /api/quality/capability/trend/{device_id}/{metric_field} — 能力趋势

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| index_type | string | ❌ | CPK | `CPK` / `CMK` |
| phase | string | ❌ | 无 | 阶段 |
| start / end | string | ❌ | 无 | 时间范围 `YYYY-MM-DD HH:MM:SS` |
| limit | int | ❌ | 90 | 返回条数（≤365） |
| line | string | ❌ | seat_line | 产线 |

**成功响应** `200`
```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "index_type": "CPK",
  "phase": null,
  "items": [
    {
      "id": 1,
      "cpk_value": 0.6648,
      "capability_level": "unqualified",
      "calculated_at": "2026-08-06 18:23:15"
    }
  ]
}
```

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/capability/trend/FS02/weld_current_a?index_type=CPK&limit=30" | python -m json.tool
```

### 8.3 GET /api/quality/capability/distribution/{device_id}/{metric_field} — 分布直方图

**返回直方图分箱 + 正态拟合 PDF + 过程统计量 + 正态性检验**，前端直接绘制直方图叠加正态曲线。

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| start | string | ❌ | -30d | 样本窗口 |
| line | string | ❌ | seat_line | 产线 |

**成功响应** `200`
```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "sample_size": 11528,
  "spec": {"usl": 310.0, "lsl": 250.0, "target": 280.0},
  "statistics": {
    "cpk": 0.6648, "cp": 0.6648, "cpm": 0.6648,
    "mean": 279.85, "sigma": 15.06,
    "level": "unqualified"
  },
  "normality": {
    "test": "shapiro", "statistic": 0.9998, "p_value": 0.05,
    "is_normal": true
  },
  "histogram": {
    "bins": [250.0, 251.5, 253.0, 254.5, 256.0],
    "counts": [12, 45, 120, 380, 900]
  },
  "normal_fit": {
    "x": [225.0, 227.5, 230.0],
    "pdf": [0.0001, 0.0003, 0.0008]
  }
}
```

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/capability/distribution/FS02/weld_current_a?start=-7d" | python -m json.tool
```

### 8.4 POST /api/quality/capability/calculate/{device_id}/{metric_field} — 手动计算能力指数

**请求 Body (JSON)（可选）**

| 字段 | 类型 | 说明 |
|------|------|------|
| index_type | string | `CPK`（默认）/ `CMK` |
| phase | string | `production`（默认）/ `commissioning`（CMK 默认） |
| window | string | 窗口（CPK 默认 -30d，CMK 默认 -24h） |
| sample_size | int | 仅 CMK 有效：取最近 N 个连续样本（默认 50） |
| material_batch | string | 仅 CMK：物料批次号（验收记录用） |
| operator_id | string | 仅 CMK：操作员 ID（验收记录用） |

**成功响应** `200`
```json
{
  "success": true,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "window": "-7d",
  "sample_size": 50012,
  "cpk_value": 0.6701,
  "cp_value": 0.6701,
  "mean": 280.02,
  "sigma": 15.02,
  "capability_level": "unqualified",
  "capability_level_label": "不合格",
  "capability_index_id": 2,
  "calculated_at": "2026-08-06 18:36:00"
}
```

**测试样例**
```bash
# 手动计算 CPK（最近 7 天）
curl -s -X POST "http://127.0.0.1:8000/api/quality/capability/calculate/FS02/weld_current_a?line=seat_line" \
  -H "Content-Type: application/json" \
  -d '{"index_type": "CPK", "window": "-7d"}' | python -m json.tool

# CMK 设备验收（最近 50 个连续样本）
curl -s -X POST "http://127.0.0.1:8000/api/quality/capability/calculate/ST20/weld_current_a?line=seat_rail" \
  -H "Content-Type: application/json" \
  -d '{"index_type": "CMK", "phase": "commissioning", "sample_size": 50, "material_batch": "B20260701", "operator_id": "op_zhangsan"}' | python -m json.tool
```

### 8.5 GET /api/quality/capability/dashboard — 整线能力看板

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| index_type | string | ❌ | CPK | `CPK` / `CMK` |
| phase | string | ❌ | production | 阶段 |
| line | string | ❌ | seat_line | 产线 |

**成功响应** `200`
```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "index_type": "CPK",
  "phase": "production",
  "total": 9,
  "by_level": {"unqualified": 9},
  "items": [
    {
      "device_id": "FS02",
      "metric_field": "weld_current_a",
      "index_type": "CPK",
      "phase": "production",
      "cpk_value": 0.6648,
      "cp_value": 0.6648,
      "mean": 279.85,
      "sigma": 15.06,
      "sample_size": 11528,
      "capability_level": "unqualified",
      "capability_level_label": "不合格",
      "calculated_at": "2026-08-06 18:23:15"
    }
  ]
}
```

**测试样例**
```bash
# 焊装线 CPK 看板
curl -s "http://127.0.0.1:8000/api/quality/capability/dashboard?line=seat_line&index_type=CPK" | python -m json.tool
```

---

## 9. 告警管理

### 9.1 GET /api/quality/spc/alarms — SPC 判异告警列表

**查询参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| device_id | string | ❌ | 设备过滤 |
| alarm_type | string | ❌ | 规则类型（beyond_ucl / run_9 / trend_6 ...） |
| severity | string | ❌ | `severe` / `major` / `warning` |
| acknowledged | int | ❌ | 0 未确认 / 1 已确认 |
| start / end | string | ❌ | 时间范围 |
| page / page_size | int | ❌ | 分页（默认 1 / 50） |
| line | string | ❌ | 产线 |

**成功响应** `200`
```json
{
  "total": 3,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 1,
      "device_id": "FS02",
      "metric_field": "weld_current_a",
      "bucket": "seat_line_data",
      "alarm_type": "beyond_ucl",
      "rule_index": 1,
      "actual_value": 330.1,
      "limit_value": 325.04,
      "severity": "severe",
      "detail": "单点超出上控制限 UCL",
      "event_time": "2026-08-06 18:40:00",
      "acknowledged": 0,
      "ack_by": null,
      "ack_at": null
    }
  ]
}
```

**测试样例**
```bash
# 未确认的严重告警
curl -s "http://127.0.0.1:8000/api/quality/spc/alarms?severity=severe&acknowledged=0&line=seat_line" | python -m json.tool

# FS02 全部告警
curl -s "http://127.0.0.1:8000/api/quality/spc/alarms?device_id=FS02&page_size=100" | python -m json.tool
```

### 9.2 POST /api/quality/spc/alarms/{event_id}/ack — 确认告警

**请求 Body (JSON)（可选）**

| 字段 | 类型 | 说明 |
|------|------|------|
| ack_by | string | 确认人（默认 system） |

**成功响应** `200`
```json
{"success": true, "event_id": 1, "changed": 1}
```

**测试样例**
```bash
curl -s -X POST "http://127.0.0.1:8000/api/quality/spc/alarms/1/ack" \
  -H "Content-Type: application/json" \
  -d '{"ack_by": "frontend_user"}' | python -m json.tool
```

### 9.3 GET /api/quality/alarms/unified — 统一告警（SPC+阈值）

合并 SPC 判异告警与设备阈值越限告警，按时间倒序，每条带 `source` 字段区分来源，**前端告警中心可直接对接**。

**查询参数**

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| device_id | string | ❌ | 设备过滤 |
| severity | string | ❌ | 级别过滤 |
| start / end | string | ❌ | 时间范围 |
| acknowledged | int | ❌ | 0 / 1 |
| limit | int | ❌ | 返回条数（默认 50，≤200） |
| line | string | ❌ | 产线 |

**成功响应** `200`
```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "total": 1,
  "spc_count": 1,
  "threshold_count": 0,
  "items": [
    {
      "source": "spc",
      "id": 1,
      "device_id": "FS02",
      "metric_field": "weld_current_a",
      "alarm_type": "beyond_ucl",
      "severity": "severe",
      "title": "SPC判异-beyond_ucl",
      "message": "单点超出上控制限 UCL",
      "actual_value": 330.1,
      "limit_value": 325.04,
      "event_time": "2026-08-06 18:40:00",
      "acknowledged": 0
    },
    {
      "source": "threshold",
      "id": 5,
      "device_id": "FS05",
      "metric_field": "weld_voltage_v",
      "alarm_type": "threshold_breach",
      "severity": "warning",
      "title": "焊接电压越限",
      "message": "当前值 27.8V 超过上限 27.0V",
      "actual_value": 27.8,
      "limit_value": 27.0,
      "event_time": "2026-08-06 17:55:00",
      "acknowledged": 0
    }
  ]
}
```

**测试样例**
```bash
# 统一告警中心（最新 20 条）
curl -s "http://127.0.0.1:8000/api/quality/alarms/unified?limit=20" | python -m json.tool

# 只看未确认告警
curl -s "http://127.0.0.1:8000/api/quality/alarms/unified?acknowledged=0&line=seat_rail" | python -m json.tool
```

---

## 10. 汇总与报告

### 10.1 GET /api/quality/summary — 整线质量汇总

前端**首页顶部卡片**数据源。

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| line | string | ❌ | seat_line | 产线 |
| index_type | string | ❌ | CPK | 指数类型 |

**成功响应** `200`
```json
{
  "line": "seat_line",
  "bucket": "seat_line_data",
  "spec_count": 9,
  "capability_count": 9,
  "capability_by_level": {"unqualified": 9},
  "avg_cpk": -0.5474,
  "open_alarms": {"spc": 0, "threshold": 0}
}
```

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/summary?line=seat_line" | python -m json.tool
```

### 10.2 GET /api/quality/report/{device_id}/{metric_field} — 单设备参数综合报告

聚合规格限、控制限、能力指数、趋势、分布、最近告警，**前端设备详情页一次渲染完整报告卡片**。

**查询参数**

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| index_type | string | ❌ | CPK | 指数类型 |
| line | string | ❌ | seat_line | 产线 |

**成功响应** `200`
```json
{
  "device_id": "FS02",
  "device_name": "坐垫机器人焊接工作站",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "specification": {"id": 1, "usl": 310.0, "lsl": 250.0, "target_value": 280.0, "unit": "A"},
  "control_limit": {"cl": 279.852, "ucl": 325.036, "lcl": 234.668, "sample_size": 21528},
  "capability": {"cpk_value": 0.6648, "capability_level": "unqualified", "capability_level_label": "不合格"},
  "capability_trend": [{"cpk_value": 0.6648, "calculated_at": "2026-08-06 18:23:15"}],
  "recent_alarms": [{"id": 1, "alarm_type": "beyond_ucl", "severity": "severe"}],
  "alarm_total": 1,
  "distribution": {
    "statistics": {"cpk": 0.6648, "mean": 279.85, "sigma": 15.06},
    "histogram": {"bins": [250.0, 251.5], "counts": [12, 45]},
    "normal_fit": {"x": [225.0], "pdf": [0.0001]}
  }
}
```

**测试样例**
```bash
curl -s "http://127.0.0.1:8000/api/quality/report/FS02/weld_current_a?line=seat_line" | python -m json.tool
```

---

## 11. 前端集成示例

### 11.1 质量看板首页（一个请求渲染整页）

```javascript
// 页面加载时一次请求
const res = await fetch('/api/quality/overview?line=seat_line&index_type=CPK');
const data = await res.json();

// 顶部统计卡片
renderCards([
  { label: '监控设备', value: data.summary.device_count },
  { label: '规格参数', value: data.summary.spec_count },
  { label: '平均 Cpk', value: data.summary.avg_cpk?.toFixed(3) ?? '-' },
  { label: '未确认告警', value: data.summary.open_alarm_count },
]);

// 设备卡片矩阵（按 status_color 着色）
data.devices.forEach(dev => {
  const card = document.createElement('div');
  card.className = `device-card status-${dev.status_color}`; // green/red/gray
  card.innerHTML = `
    <h3>${dev.device_name} <span class="badge">${dev.worst_level}</span></h3>
    ${dev.metrics.map(m => `
      <div class="metric-row">
        <span>${m.metric_label || m.metric_field}</span>
        <span>Cpk=${m.capability?.cpk?.toFixed(3) ?? '-'}</span>
        <span class="level ${m.capability?.level}">${m.capability?.level_label ?? '未计算'}</span>
        ${m.recent_alarm_count ? `<i class="alarm-dot">${m.recent_alarm_count}</i>` : ''}
      </div>`).join('')}
  `;
  // 点击卡片 → 跳转设备详情（用 /report 接口）
  card.onclick = () => location.href = `/quality/detail?device=${dev.device_id}`;
  container.appendChild(card);
});
```

### 11.2 控制图（ECharts 示例）

```javascript
const res = await fetch('/api/quality/spc/chart-data/FS02/weld_current_a?start=-24h');
const d = await res.json();
const { points, control_limits: cl, violations } = d;

// 控制限参考线
const controlLines = cl ? [
  { name: 'UCL', value: cl.ucl },
  { name: 'CL', value: cl.cl },
  { name: 'LCL', value: cl.lcl },
] : [];

const option = {
  title: { text: 'FS02 焊接电流控制图' },
  tooltip: { trigger: 'axis' },
  xAxis: { type: 'category', data: points.map(p => p.t) },
  yAxis: { type: 'value' },
  series: [
    {
      name: '实测值', type: 'line', symbolSize: 4,
      data: points.map(p => p.value),
      markLine: {
        symbol: 'none',
        data: controlLines.map(l => ({
          name: l.name, yAxis: l.value,
          lineStyle: { color: l.name === 'CL' ? '#67C23A' : '#F56C6C', type: 'dashed' },
        })),
      },
      // 判异点高亮
      markPoint: {
        data: violations.map(v => ({
          coord: [v.point_index, v.value],
          itemStyle: { color: '#F56C6C' },
          label: { formatter: `R${v.rule_index}`, position: 'top' },
        })),
      },
    },
  ],
};
```

### 11.3 能力分布图（直方图 + 正态曲线）

```javascript
const res = await fetch('/api/quality/capability/distribution/FS02/weld_current_a?start=-30d');
const d = await res.json();

const bins = d.histogram.bins, counts = d.histogram.counts;
const barData = bins.slice(0, -1).map((b, i) => ({
  bin: `${b.toFixed(2)}~${bins[i + 1].toFixed(2)}`, count: counts[i],
}));

const option = {
  xAxis: { type: 'category', data: barData.map(x => x.bin) },
  yAxis: { type: 'value' },
  series: [
    { name: '频数', type: 'bar', data: barData.map(x => x.count) },
    // 正态拟合曲线（次 y 轴）
    {
      name: '正态拟合', type: 'line', yAxisIndex: 1, smooth: true,
      data: d.normal_fit.pdf,
    },
  ],
  // 规格限 markLine：d.spec.usl / d.spec.lsl / d.spec.target
};
```

### 11.4 告警中心

```javascript
const res = await fetch('/api/quality/alarms/unified?acknowledged=0&limit=50');
const d = await res.json();
d.items.forEach(a => {
  // a.source: 'spc' | 'threshold'，前端可显示不同图标
  // a.severity: severe(红) / major(橙) / warning(黄)
  // 点击"确认"按钮 → POST /api/quality/spc/alarms/{a.id}/ack
});
```

---

## 12. 附录：完整测试样例集（curl）

> 假设服务运行在 `127.0.0.1:8000`。`python -m json.tool` 用于格式化输出，可去掉。

### 12.1 看板与汇总

```bash
# ① 整线质量总览（焊装线 CPK）
curl -s "http://127.0.0.1:8000/api/quality/overview?line=seat_line&index_type=CPK" | python -m json.tool

# ② 整线质量总览（装配线 CMK 验收期）
curl -s "http://127.0.0.1:8000/api/quality/overview?line=seat_rail&index_type=CMK&phase=commissioning" | python -m json.tool

# ③ 整线能力看板
curl -s "http://127.0.0.1:8000/api/quality/capability/dashboard?line=seat_line&index_type=CPK" | python -m json.tool

# ④ 整线质量汇总（首页卡片）
curl -s "http://127.0.0.1:8000/api/quality/summary?line=seat_line" | python -m json.tool
```

### 12.2 规格限配置

```bash
# ⑤ 规格列表（启用中的）
curl -s "http://127.0.0.1:8000/api/quality/specifications?enabled_only=true&page_size=100" | python -m json.tool

# ⑥ 设备指标元数据（新增规格表单辅助）
curl -s "http://127.0.0.1:8000/api/quality/specifications/meta/FS02?line=seat_line" | python -m json.tool

# ⑦ 创建规格
curl -s -X POST "http://127.0.0.1:8000/api/quality/specifications?line=seat_line" \
  -H "Content-Type: application/json" \
  -d '{"device_id":"FS02","metric_field":"weld_current_a","metric_label":"焊接电流","usl":310,"lsl":250,"target_value":280,"unit":"A"}' | python -m json.tool

# ⑧ 更新规格
curl -s -X PUT "http://127.0.0.1:8000/api/quality/specifications/1" \
  -H "Content-Type: application/json" -d '{"usl": 315}' | python -m json.tool

# ⑨ 删除规格（把 ⑦ 返回的 spec_id 填入）
curl -s -X DELETE "http://127.0.0.1:8000/api/quality/specifications/15" | python -m json.tool
```

### 12.3 SPC 控制限与控制图

```bash
# ⑩ 查询最新控制限（含历史）
curl -s "http://127.0.0.1:8000/api/quality/spc/control-limits/FS02/weld_current_a?line=seat_line&history=true" | python -m json.tool

# ⑪ 手动计算控制限（最近 7 天）
curl -s -X POST "http://127.0.0.1:8000/api/quality/spc/calculate/FS02/weld_current_a?line=seat_line" \
  -H "Content-Type: application/json" -d '{"window":"-7d"}' | python -m json.tool

# ⑫ 控制图数据（最近 24h）
curl -s "http://127.0.0.1:8000/api/quality/spc/chart-data/FS02/weld_current_a?line=seat_line&start=-24h" | python -m json.tool
```

### 12.4 能力指数

```bash
# ⑬ 最新 CPK
curl -s "http://127.0.0.1:8000/api/quality/capability/index/FS02/weld_current_a?index_type=CPK" | python -m json.tool

# ⑭ 最新 CMK（装配线 ST20）
curl -s "http://127.0.0.1:8000/api/quality/capability/index/ST20/weld_current_a?line=seat_rail&index_type=CMK&phase=commissioning" | python -m json.tool

# ⑮ 能力趋势
curl -s "http://127.0.0.1:8000/api/quality/capability/trend/FS02/weld_current_a?index_type=CPK&limit=30" | python -m json.tool

# ⑯ 分布直方图 + 正态拟合
curl -s "http://127.0.0.1:8000/api/quality/capability/distribution/FS02/weld_current_a?start=-7d" | python -m json.tool

# ⑰ 手动计算 CPK
curl -s -X POST "http://127.0.0.1:8000/api/quality/capability/calculate/FS02/weld_current_a?line=seat_line" \
  -H "Content-Type: application/json" -d '{"index_type":"CPK","window":"-7d"}' | python -m json.tool

# ⑱ CMK 设备验收计算（最近 50 点）
curl -s -X POST "http://127.0.0.1:8000/api/quality/capability/calculate/ST20/weld_current_a?line=seat_rail" \
  -H "Content-Type: application/json" \
  -d '{"index_type":"CMK","phase":"commissioning","sample_size":50,"material_batch":"B20260701","operator_id":"op_zhangsan"}' | python -m json.tool
```

### 12.5 告警

```bash
# ⑲ SPC 判异告警（未确认）
curl -s "http://127.0.0.1:8000/api/quality/spc/alarms?acknowledged=0&line=seat_line" | python -m json.tool

# ⑳ 确认告警
curl -s -X POST "http://127.0.0.1:8000/api/quality/spc/alarms/1/ack" \
  -H "Content-Type: application/json" -d '{"ack_by":"frontend_user"}' | python -m json.tool

# ㉑ 统一告警中心（SPC + 阈值）
curl -s "http://127.0.0.1:8000/api/quality/alarms/unified?acknowledged=0&limit=20" | python -m json.tool
```

### 12.6 综合报告

```bash
# ㉒ 单设备参数综合报告（详情页）
curl -s "http://127.0.0.1:8000/api/quality/report/FS02/weld_current_a?line=seat_line" | python -m json.tool
```

---

## 附：能力指数分级速查

| Cpk/CMK 值 | 等级 | 前端展示 | 状态色 |
|------------|------|----------|--------|
| ≥ 1.67 | excellent（优秀） | 绿标 | green |
| 1.33 ~ 1.67 | qualified（合格） | 蓝标 | green |
| < 1.33 | unqualified（不合格） | 红标 | red |
| 无数据 | unknown（未计算） | 灰标 | gray |
