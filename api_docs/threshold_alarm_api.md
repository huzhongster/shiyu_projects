# 设备指标阈值告警 API 接口文档

> **版本**: v1.1  
> **更新日期**: 2026-08-06  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/thresholds`  
> **面向对象**: 前端开发 / 第三方系统集成
> **多产线**: 规则按 `bucket` 归属产线（默认 `seat_line_data`），创建/查询可通过 `?line=` 或 `bucket` 参数切换

---

## 目录

1. [系统概述](#1-系统概述)
2. [通用说明](#2-通用说明)
3. [核心概念](#3-核心概念)
   - [3.1 告警级别与分级标准](#31-告警级别与分级标准)
   - [3.2 规则数据模型](#32-规则数据模型)
   - [3.3 两种判定模式](#33-两种判定模式-range--target)
4. [接口总览](#4-接口总览)
5. [规则管理接口](#5-规则管理接口)
   - [5.1 POST /api/thresholds](#51-post-apithresholds) — 创建规则
   - [5.2 GET /api/thresholds](#52-get-apithresholds) — 规则列表（分页）
   - [5.3 GET /api/thresholds/meta/{device_id}](#53-get-apithresholdsmetadevice_id) — 设备可用指标字段
   - [5.4 GET /api/thresholds/{rule_id}](#54-get-apithresholdsrule_id) — 查询单条规则
   - [5.5 PUT /api/thresholds/{rule_id}](#55-put-apithresholdsrule_id) — 更新规则
   - [5.6 PATCH /api/thresholds/{rule_id}/enabled](#56-patch-apithresholdsrule_idenabled) — 启用/停用
   - [5.7 DELETE /api/thresholds/{rule_id}](#57-delete-apithresholdsrule_id) — 删除规则
6. [评估与事件接口](#6-评估与事件接口)
   - [6.1 POST /api/thresholds/{rule_id}/evaluate](#61-post-apithresholdsrule_idevaluate) — 干跑评估
   - [6.2 GET /api/thresholds/events](#62-get-apithresholdsevents) — 告警事件历史
7. [错误码说明](#7-错误码说明)
8. [前端集成示例](#8-前端集成示例)
9. [附录：测试样例集](#9-附录测试样例集)

---

## 1. 系统概述

设备指标阈值告警模块允许用户为**某个设备 + 某个指标字段**手动设置告警阈值（如焊接电流上限 150A、下限 120A）。服务端轮询调度器定期读取 InfluxDB 时序数据，当指标越界超过 **10% / 20% / 30%** 时，分别触发 **warning / major / severe** 三级告警，通过短信、邮件等渠道推送，并将评估过程与告警事件持久化到 MySQL。

> 🆕 **v1.1 多产线支持**：规则通过 `bucket` 字段归属产线（`seat_line_data`=座椅焊装线 / `seat_rail_line_data`=第二排座椅骨架装配线），调度器按 bucket 读取对应 InfluxDB 数据；`bucket` 未显式指定时按 `?line=` 推导（默认 `seat_line_data`）。

```mermaid
flowchart LR
    A[前端 / 第三方系统] -->|HTTP REST| B[FastAPI 路由层<br/>/api/thresholds]
    B --> C[规则 CRUD<br/>MySQL 持久化]
    B --> D[干跑评估<br/>evaluate]
    B --> E[事件历史<br/>events]
    F[轮询调度器<br/>每60s] --> G[InfluxDB 时序数据]
    G --> H[评估引擎<br/>越界 10%/20%/30% 分级]
    H --> I[通知服务<br/>短信 / 邮件]
    H --> J[(MySQL<br/>状态 + 事件流水)]
```

| 能力 | 说明 |
|------|------|
| 规则管理 | 增删查改设备-指标告警阈值规则，支持 range / target 两种模式 |
| 自动巡检 | 调度器每 60 秒（可配）轮询启用规则，越界自动分级告警 |
| 告警推送 | 等级升级或首次越界时推送；同级别持续越界自动去重 |
| 事件追溯 | 每次评估记录写入事件流水，支持按设备/等级/时间过滤查询 |

---

## 2. 通用说明

### 2.1 请求格式

- 除查询外均为 **JSON Body** 请求，**Content-Type**: `application/json`
- 查询参数通过 **URL Query String** 传递
- **编码**: UTF-8

### 2.2 响应格式

- **单对象接口**：成功返回 `{"status": "ok", ...}`
- **列表接口**：成功返回 `{"success": true, "total": n, "page": p, "page_size": s, "items": [...]}`
- **错误**：统一返回 `{"detail": "错误信息"}`，通过 HTTP 状态码区分错误类型

### 2.3 设备 ID 输入规则

| 规则 | 说明 | 示例 |
|------|------|------|
| 大小写不敏感 | 服务端自动转大写并标准化 | `fs02` / `FS02` 等价 |
| 合法性校验 | 必须为拓扑已知设备，否则 **404** | 工位 `FS01`-`FS11`、`A01`-`A03`，设备 `EQ01`-`EQ05` |

### 2.4 指标字段校验规则

| 场景 | 行为 |
|------|------|
| 字段在「拓扑 key_fields ∪ InfluxDB 实测字段」内 | 通过 |
| 字段不在候选列表且未传 `force` | **422**（返回可用字段提示） |
| 字段不在候选列表但传 `?force=true` | 通过（信任用户输入） |
| 候选列表为空（设备未定义 key_fields 且 Influx 不可达） | 跳过字段校验 |

### 2.5 多产线参数 `line` 与规则字段 `bucket`

- **`?line=`（Query 参数）**：创建 / 列表 / 元信息 / 更新接口均支持，用于**按产线上下文校验设备与推导 bucket**：

  | 取值 | 产线 | InfluxDB bucket | 设备范围 |
  |------|------|-----------------|---------|
  | `seat_line`（默认） | 座椅焊装产线 | `seat_line_data` | FS01-FS11 / A01-A03 / EQ01-EQ05 |
  | `seat_rail` | 第二排座椅骨架装配线 | `seat_rail_line_data` | ST00-ST90 / RA01 / EQ-R10~R90 |

- **`bucket`（规则字段）**：每条规则归属一个 InfluxDB bucket。创建时未显式传 `bucket`，则按 `?line=` 推导（默认 `seat_line_data`）。
- **未知产线**：返回 `400`，`detail` 附可选产线列表。
- **向后兼容**：不传 `line` 也不传 `bucket` 时，行为与 v1.0 完全一致（bucket = `seat_line_data`）。
- **⚠️ 唯一性**：同一 `(tenant_id, device_id, metric_field, bucket)` 只能存在一条规则；不同产线可对同一设备字段分别配置（如 `FS02/weld_current_a` 在 `seat_line_data` 与 `seat_rail_line_data` 各自独立）。

---

## 3. 核心概念

### 3.1 告警级别与分级标准

| 级别 | 偏离百分比 | 默认推送渠道 | 说明 |
|------|-----------|-------------|------|
| `warning` | ≥ 10% | 邮件 | 提示性告警 |
| `major` | ≥ 20% | 邮件 + 短信 | 重要告警 |
| `severe` | ≥ 30% | 邮件 + 短信 | 严重告警 |

> 三个阈值（`pct_warning` / `pct_major` / `pct_severe`）均可按规则自定义，但必须满足 `0 <= warning <= major <= severe <= 100`。

**偏离百分比计算**（`deviation_pct`）：

- **range 模式越上限**：`(实际值 - upper_limit) / base × 100`
- **range 模式越下限**：`(lower_limit - 实际值) / base × 100`
- **target 模式**：`|实际值 - target_value| / base × 100`
- **base**：默认取 `|upper_limit|`、`|lower_limit|` 或 `|target_value|`；当阈值接近 0 时建议显式传 `deviation_base` 覆盖分母

**通知策略**：

| 场景 | 是否通知 |
|------|---------|
| 等级升级（normal → warning → major → severe） | ✅ 通知 |
| 同等级首次达到连续命中阈值 | ✅ 通知（去抖后） |
| 同等级持续越界（未升级） | ❌ 去重，不重复通知 |
| 恢复 normal / 等级回落 | ❌ 不通知 |

### 3.2 规则数据模型

创建/查询规则时返回的完整字段：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | int | - | 规则 ID（服务端生成） |
| `tenant_id` | string | 否 | 租户 ID（预留），默认 `default` |
| `created_by` | int | 否 | 创建人用户 ID（预留） |
| `device_id` | string | **是** | 设备/工位 ID，如 `FS02`（新产线如 `ST50`） |
| `measurement` | string | 否 | Influx measurement，留空按设备推导 |
| `bucket` | string | 否 | **v1.1 新增** — InfluxDB bucket，如 `seat_line_data` / `seat_rail_line_data`；留空按 `?line=` 产线推导（默认 `seat_line_data`） |
| `metric_field` | string | **是** | 指标字段名，如 `weld_current_a` |
| `metric_label` | string | 否 | 指标中文名（用于告警文案） |
| `mode` | enum | 否 | `range`（默认）/ `target` |
| `upper_limit` | float | 条件 | range 模式上限 |
| `lower_limit` | float | 条件 | range 模式下限 |
| `target_value` | float | 条件 | target 模式目标值 |
| `deviation_base` | float | 否 | 偏离百分比分母覆盖值 |
| `pct_warning` | float | 否 | warning 阈值，默认 `10` |
| `pct_major` | float | 否 | major 阈值，默认 `20` |
| `pct_severe` | float | 否 | severe 阈值，默认 `30` |
| `agg_fn` | enum | 否 | 取数聚合：`last`（默认）/ `mean` / `max` / `min` |
| `window_sec` | int | 否 | 取数回溯窗口秒数，默认 `300`（30~86400） |
| `consecutive_required` | int | 否 | 连续命中次数（去抖），默认 `1`（1~100） |
| `throttle_sec` | int | 否 | 覆盖全局节流窗口秒数（10~86400） |
| `notify_channels` | array | 否 | 覆盖渠道，如 `["email","sms"]`；留空按级别默认路由 |
| `notify_groups` | array | 否 | 覆盖收件人分组，如 `["line_managers"]` |
| `enabled` | bool | 否 | 是否启用，默认 `true` |
| `remark` | string | 否 | 备注（≤255 字符） |
| `created_at` | datetime | - | 创建时间 |
| `updated_at` | datetime | - | 更新时间 |

> ⚠️ **唯一性约束**：同一 `(tenant_id, device_id, metric_field, bucket)` 只能存在一条规则，重复创建返回 **409**。不同 bucket（产线）可对同一设备字段分别配置。

### 3.3 两种判定模式（range / target）

```mermaid
flowchart TB
    subgraph range[range 模式]
        r1[实际值 > upper_limit → 越上限<br/>按超出上限百分比分级]
        r2[实际值 < lower_limit → 越下限<br/>按低于下限百分比分级]
    end
    subgraph target[target 模式]
        t1[|实际值 - target_value| / base<br/>双向偏离，按绝对值分级]
    end
```

| 模式 | 必须参数 | 禁止参数 | 适用场景 |
|------|---------|---------|---------|
| `range` | `upper_limit` 或 `lower_limit` 至少一个 | `target_value` | 有明确上下限的工艺参数（如电流、温度、节拍） |
| `target` | `target_value` | `upper_limit` / `lower_limit` | 目标值型参数（如良率、效率、转速） |

---

## 4. 接口总览

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/thresholds` | 创建规则（201 / 409 / 404 / 422） |
| GET | `/api/thresholds` | 规则列表（分页 + 过滤） |
| GET | `/api/thresholds/meta/{device_id}` | 设备可用指标字段 |
| GET | `/api/thresholds/{rule_id}` | 查询单条规则 |
| PUT | `/api/thresholds/{rule_id}` | 更新规则（部分更新） |
| PATCH | `/api/thresholds/{rule_id}/enabled` | 启用 / 停用 |
| DELETE | `/api/thresholds/{rule_id}` | 删除规则（事件历史保留） |
| POST | `/api/thresholds/{rule_id}/evaluate` | 干跑评估 |
| GET | `/api/thresholds/events` | 告警事件历史 |

> ⚠️ **路由声明顺序注意**：`/meta/{device_id}` 与 `/events` 需在 `/{rule_id}` 之前声明（服务端已处理，前端无需关心）。
> 🆕 **多产线**：创建/列表/元信息/更新接口支持 `?line=` 参数（默认 `seat_line`）；规则携带 `bucket` 字段归属产线，列表支持 `?bucket=` 过滤。

---

## 5. 规则管理接口

### 5.1 POST /api/thresholds

创建告警阈值规则。

**URL**: `POST /api/thresholds`

**Query 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `force` | bool | 否 | `true` 时跳过指标字段白名单校验，默认 `false` |
| `line` | string | 否 | 产线：`seat_line`（默认，bucket `seat_line_data`）/ `seat_rail`（bucket `seat_rail_line_data`）；用于设备校验与 bucket 推导 |

**请求体**（`Content-Type: application/json`）:

```json
{
  "device_id": "FS02",
  "measurement": "weld_robot",
  "bucket": "seat_line_data",
  "metric_field": "weld_current_a",
  "metric_label": "焊接电流A",
  "mode": "range",
  "upper_limit": 150,
  "lower_limit": 120,
  "pct_warning": 10,
  "pct_major": 20,
  "pct_severe": 30,
  "agg_fn": "last",
  "window_sec": 300,
  "consecutive_required": 1,
  "notify_channels": ["email", "sms"],
  "remark": "FS02 焊接电流阈值"
}
```

> 💡 `bucket` 可省略：未传时按 `?line=` 推导（不传 `line` 则默认 `seat_line_data`）。例如 `POST /api/thresholds?line=seat_rail` + body 设备 `ST50`、字段 `push_force_n`，自动落库 `bucket=seat_rail_line_data`。

**响应 201**（创建成功）:

```json
{
  "status": "ok",
  "rule": {
    "id": 5,
    "tenant_id": "default",
    "created_by": null,
    "device_id": "FS02",
    "measurement": "weld_robot",
    "bucket": "seat_line_data",
    "metric_field": "weld_current_a",
    "metric_label": "焊接电流A",
    "mode": "range",
    "upper_limit": 150.0,
    "lower_limit": 120.0,
    "target_value": null,
    "deviation_base": null,
    "pct_warning": 10.0,
    "pct_major": 20.0,
    "pct_severe": 30.0,
    "agg_fn": "last",
    "window_sec": 300,
    "consecutive_required": 1,
    "throttle_sec": null,
    "notify_channels": ["email", "sms"],
    "notify_groups": null,
    "enabled": 1,
    "remark": "FS02 焊接电流阈值",
    "created_at": "2026-08-03T13:31:07",
    "updated_at": "2026-08-03T13:31:07"
  }
}
```

**错误响应**:

| 状态码 | 场景 | 响应示例 |
|--------|------|---------|
| 409 | 同设备同字段规则已存在 | `{"detail": "该设备已配置指标 weld_current_a 的告警阈值"}` |
| 404 | 设备不存在 | `{"detail": "未知设备 ID: 'XX99'。 已知工位: [...]， 已知设备: [...]"}` |
| 422 | 字段不在白名单 | `{"detail": "指标字段 'bogus_field' 不在设备 FS02 的已知字段列表中。 可用字段（部分）: [...]. 若确认字段存在，请携带 ?force=true 强制创建。"}` |
| 422 | range 模式缺上下限 | `{"detail": "range 模式至少需要 upper_limit 或 lower_limit 之一"}` |
| 422 | lower ≥ upper | `{"detail": "lower_limit 必须小于 upper_limit"}` |
| 422 | target 模式缺目标值 | `{"detail": "target 模式必须提供 target_value"}` |
| 422 | 分档顺序错误 | `{"detail": "分档需满足 0 <= pct_warning <= pct_major <= pct_severe <= 100"}` |
| 422 | 渠道非法 | `{"detail": "不支持的渠道: ['wechat']（仅支持 ['email', 'sms', 'webhook']）"}` |

---

### 5.2 GET /api/thresholds

分页查询规则列表，支持多条件过滤。

**URL**: `GET /api/thresholds`

**Query 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `device_id` | string | 否 | 按设备过滤 |
| `metric_field` | string | 否 | 按指标字段过滤 |
| `enabled` | bool | 否 | 按启用状态过滤（`true` / `false`） |
| `keyword` | string | 否 | 按设备/字段/备注模糊搜索 |
| `line` | string | 否 | 产线：`seat_line`（默认）/ `seat_rail`（仅影响 `bucket` 未传时的过滤语义） |
| `bucket` | string | 否 | **v1.1 新增** — 按 InfluxDB bucket 精确过滤，如 `seat_rail_line_data`；不传则返回全部 bucket |
| `page` | int | 否 | 页码，默认 `1` |
| `page_size` | int | 否 | 每页条数，默认 `20`（1~200） |

**响应 200**:

```json
{
  "success": true,
  "total": 2,
  "page": 1,
  "page_size": 20,
  "items": [
    {
      "id": 5,
      "device_id": "FS02",
      "bucket": "seat_line_data",
      "metric_field": "weld_current_a",
      "metric_label": "焊接电流A",
      "mode": "range",
      "upper_limit": 150.0,
      "lower_limit": 120.0,
      "pct_warning": 10.0,
      "pct_major": 20.0,
      "pct_severe": 30.0,
      "enabled": 1,
      "created_at": "2026-08-03T13:31:07",
      "updated_at": "2026-08-03T13:31:07"
    }
  ]
}
```

> `items` 内为完整规则对象（字段同 5.1 响应），此处省略部分字段仅为示例。

**示例请求**:

```bash
# 查询 FS02 所有启用的规则
GET /api/thresholds?device_id=FS02&enabled=true

# 模糊搜索
GET /api/thresholds?keyword=weld&page=1&page_size=50

# 查询某产线 bucket 的全部规则（seat_rail 第二排骨架线）
GET /api/thresholds?bucket=seat_rail_line_data
```

---

### 5.3 GET /api/thresholds/meta/{device_id}

查询设备可用的指标字段（拓扑关键字段 ∪ InfluxDB 实测数值字段），用于前端下拉选项。

**URL**: `GET /api/thresholds/meta/{device_id}`

**Path 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `device_id` | string | 是 | 设备/工位 ID |

**Query 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `line` | string | 否 | 产线：`seat_line`（默认）/ `seat_rail`；决定设备校验所用的拓扑与实测字段来源 bucket |

**响应 200**:

```json
{
  "status": "ok",
  "device_id": "FS02",
  "device_name": "坐垫机器人焊接工作站",
  "key_fields": ["weld_current_a", "weld_voltage_v", "wire_feed_speed_mm_s", "shield_gas_flow_l_min", "weld_time_s", "spot_count", "robot_joint_temp_c", "robot_power_kw", "robot_speed_percent", "output_count", "ng_count", "cycle_time_s"],
  "live_fields": ["cycle_time_s", "ng_count", "output_count", "robot_joint_temp_c", "robot_power_kw", "robot_speed_percent", "sequence", "shield_gas_flow_l_min", "spot_count", "weld_current_a", "weld_time_s", "weld_voltage_v", "wire_feed_speed_mm_s"],
  "suggested": ["cycle_time_s", "ng_count", "output_count", "..."]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `key_fields` | array | 拓扑知识图谱中定义的该设备关键字段 |
| `live_fields` | array | InfluxDB 中实测存在的数值字段（网络异常时为空表） |
| `suggested` | array | 并集去重排序，**前端下拉推荐用此字段** |

**错误响应**: 设备不存在 → **404**（同 5.1）。

---

### 5.4 GET /api/thresholds/{rule_id}

查询单条规则详情。

**URL**: `GET /api/thresholds/{rule_id}`

**Path 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `rule_id` | int | 是 | 规则 ID |

**响应 200**:

```json
{
  "status": "ok",
  "rule": { "...完整规则对象，同 5.1..." }
}
```

**错误响应**: 规则不存在 → **404** `{"detail": "规则 99999 不存在"}`。

---

### 5.5 PUT /api/thresholds/{rule_id}

更新规则，**只更新显式传入的字段**（部分更新）。

**URL**: `PUT /api/thresholds/{rule_id}`

**Query 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `force` | bool | 否 | 设备/字段变更时跳过白名单校验 |
| `line` | string | 否 | 产线：`seat_line`（默认）/ `seat_rail`；设备/字段变更时按此产线校验（含 bucket 联动） |

**请求体**: 任意规则字段（同 5.1），只传需要修改的字段：

```json
{
  "upper_limit": 160,
  "remark": "更新后的备注"
}
```

> 💡 **传 `null` 表示清空**该字段（如 range → target 切换时清 `upper_limit`）。
> 💡 设备或指标字段变更时会重新做白名单校验；阈值相关字段（limits/target/pct/mode/agg_fn/window_sec）变更会自动**复位运行态**（连续命中计数清零）。

**响应 200**:

```json
{
  "status": "ok",
  "updated": 1,
  "rule": { "...更新后的完整规则对象..." }
}
```

**错误响应**: 规则不存在 → **404**；设备/字段校验失败 → **404 / 422**（同 5.1）。

---

### 5.6 PATCH /api/thresholds/{rule_id}/enabled

启用或停用规则。停用后调度器不再巡检该规则，同时复位运行态。

**URL**: `PATCH /api/thresholds/{rule_id}/enabled`

**请求体**:

```json
{
  "enabled": false
}
```

**响应 200**:

```json
{
  "status": "ok",
  "updated": 1,
  "enabled": false
}
```

**错误响应**: 规则不存在 → **404**。

---

### 5.7 DELETE /api/thresholds/{rule_id}

删除规则。**规则与运行态一并删除，但告警事件历史保留**（可继续通过 `/events` 查询）。

**URL**: `DELETE /api/thresholds/{rule_id}`

**响应 200**:

```json
{
  "status": "ok",
  "deleted": 1
}
```

**错误响应**: 规则不存在 → **404**。

---

## 6. 评估与事件接口

### 6.1 POST /api/thresholds/{rule_id}/evaluate

干跑评估：给定一个值或实时读取 InfluxDB 当前值，输出判定等级与是否应通知。**不影响运行态**（不写库、不发通知），用于前端「试算 / 预览」。

**URL**: `POST /api/thresholds/{rule_id}/evaluate`

**请求体**:

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `value` | float | 否 | 指定评估值；**为空则实时读取 InfluxDB** |
| `current_level` | string | 否 | 当前已知等级（用于通知判定），默认 `normal` |
| `streak` | int | 否 | 当前连续命中次数，默认 `1` |

**请求示例**:

```json
{ "value": 200 }
```

**响应 200**:

```json
{
  "rule_id": 5,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "level": "severe",
  "deviation_pct": 33.33,
  "breach_side": "above",
  "limit_value": 150.0,
  "should_notify": true,
  "notify_reason": "等级升级 (normal→severe)，连续命中 1 次",
  "value": 200.0,
  "note": "input"
}
```

**响应字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `level` | string | 判定等级：`normal` / `warning` / `major` / `severe` |
| `deviation_pct` | float | 偏离百分比（%），normal 时为 0 或负值回退 |
| `breach_side` | string | 越界方向：`above` / `below`，未越界为 `null` |
| `limit_value` | float | 命中的阈值（上限/下限/目标值），未越界为 `null` |
| `should_notify` | bool | 按通知策略是否应推送 |
| `notify_reason` | string | 通知/不通知原因文案 |
| `value` | float | 实际评估值 |
| `note` | string | 数据来源：`input`（手动传值）或 `influx:<时间戳>`（实时读取） |

**响应 200**（实时取数，不传 `value`）:

```json
{
  "rule_id": 5,
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "level": "severe",
  "deviation_pct": 84.19,
  "breach_side": "above",
  "limit_value": 160.0,
  "should_notify": true,
  "notify_reason": "等级升级 (normal→severe)，连续命中 1 次",
  "value": 294.7,
  "note": "influx:2026-08-03 05:31:26.676887+00:00"
}
```

**错误响应**:

| 状态码 | 场景 | 说明 |
|--------|------|------|
| 404 | 规则不存在 | `{"detail": "规则 5 不存在"}` |
| 502 | 实时取数失败 | `{"detail": "实时取值失败: ..."}`（Influx 不可达或字段无数据，前端可降级提示） |

---

### 6.2 GET /api/thresholds/events

分页查询告警事件历史（每次巡检评估都会写入一条记录，含未通知的评估）。

**URL**: `GET /api/thresholds/events`

**Query 参数**:

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `rule_id` | int | 否 | 按规则 ID 过滤 |
| `device_id` | string | 否 | 按设备过滤 |
| `level` | string | 否 | 按等级过滤：`warning` / `major` / `severe` |
| `start` | string | 否 | 起始时间，如 `2026-08-01 00:00:00` |
| `end` | string | 否 | 结束时间 |
| `page` | int | 否 | 页码，默认 `1` |
| `page_size` | int | 否 | 每页条数，默认 `50`（1~200） |

**响应 200**:

```json
{
  "success": true,
  "total": 2,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 2,
      "rule_id": 8,
      "device_id": "FS02",
      "metric_field": "weld_current_a",
      "level": "severe",
      "prev_level": "normal",
      "actual_value": 263.0,
      "limit_value": 150.0,
      "breach_side": "above",
      "deviation_pct": 75.33,
      "title": "【severe】FS02 焊接电流A 越界告警",
      "message": "FS02 焊接电流A 当前值 263.0，超出上限 150.0 达 75.33%",
      "notified": 0,
      "notify_result": "{\"sent\": false, \"channels\": {\"webhook\": {\"error\": \"渠道未启用\", \"skipped\": true, \"success\": false}}, \"throttled\": false}",
      "event_time": "2026-08-03 13:32:51"
    }
  ]
}
```

**字段说明**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | int | 事件 ID |
| `rule_id` | int | 关联规则 ID |
| `level` | string | 本次评估等级 |
| `prev_level` | string | 上一次评估等级 |
| `actual_value` | float | 实际值 |
| `limit_value` | float | 命中的阈值 |
| `breach_side` | string | 越界方向 `above` / `below` |
| `deviation_pct` | float | 偏离百分比 |
| `title` / `message` | string | 告警标题 / 正文 |
| `notified` | int | 是否已通知：`0` 未通知 / `1` 已通知 |
| `notify_result` | string | 通知结果 JSON 字符串（渠道逐项状态） |
| `event_time` | datetime | 事件时间 |

---

## 7. 错误码说明

| HTTP 状态码 | 含义 | 常见场景 |
|-------------|------|---------|
| `200` | 成功 | 查询 / 更新 / 启用停用 / 删除 / 评估 |
| `201` | 创建成功 | 规则创建 |
| `400` | 未知产线 | `line` 不在可选范围（`seat_line` / `seat_rail`），响应 `detail` 附列表 |
| `404` | 资源不存在 | 设备不在指定产线拓扑 / 规则 ID 不存在 |
| `409` | 冲突 | 同 `(device_id, metric_field, bucket)` 规则已存在（唯一约束） |
| `422` | 参数校验失败 | 字段不在白名单、缺必填参数、阈值逻辑错误、渠道非法、分档顺序错误 |
| `502` | 上游服务错误 | evaluate 实时取数失败（InfluxDB 不可达） |

> 所有错误响应体统一为 `{"detail": "错误信息"}`；422 时 `detail` 为校验错误数组（FastAPI 标准格式）。

---

## 8. 前端集成示例

### 8.1 典型交互流程

```mermaid
sequenceDiagram
    participant U as 前端用户
    participant F as 前端页面
    participant S as 后端 /api/thresholds
    U->>F: 选择设备（下拉）
    F->>S: GET /meta/{device_id} 获取可用指标字段
    S-->>F: suggested 字段列表
    U->>F: 填写阈值（模式/上下限/百分比/渠道）
    F->>S: POST /api/thresholds 创建规则
    S-->>F: 201 + 规则详情
    F->>S: POST /{rule_id}/evaluate {"value": 试算值} 预览等级
    S-->>F: 判定等级 + should_notify
    U->>F: 确认保存
    Note over S: 调度器每 60s 巡检，越界自动告警
    F->>S: GET /events?device_id=FS02 展示告警记录
```

### 8.2 前端代码示例（fetch）

```javascript
// 0. 全局产线（与 /api/seat/* 保持一致）
let CURRENT_LINE = 'seat_line'; // 'seat_line' | 'seat_rail'

// 1. 获取设备可用指标字段
async function getDeviceMeta(deviceId) {
  const res = await fetch(`/api/thresholds/meta/${deviceId}?line=${CURRENT_LINE}`);
  if (!res.ok) throw new Error((await res.json()).detail);
  return (await res.json()).suggested; // 下拉选项
}

// 2. 创建阈值规则（bucket 不传时服务端按 ?line= 自动推导）
async function createRule(payload) {
  const res = await fetch(`/api/thresholds?line=${CURRENT_LINE}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (res.status === 409) {
    // 已存在同 (设备, 指标, bucket) 规则 → 提示用户改用更新
    throw new Error('该设备该指标在该产线下已配置阈值，请直接修改');
  }
  if (!res.ok) throw new Error((await res.json()).detail);
  return (await res.json()).rule;
}

// 2.1 新产线规则示例：ST50 滑轨推力（bucket 自动 = seat_rail_line_data）
// await createRule({ device_id: 'ST50', metric_field: 'push_force_n',
//   metric_label: '滑轨推力', mode: 'range', upper_limit: 80, lower_limit: 40,
//   window_sec: 86400, remark: 'seat_rail' });

// 3. 试算等级（保存前预览）
async function previewLevel(ruleId, value) {
  const res = await fetch(`/api/thresholds/${ruleId}/evaluate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ value }),
  });
  if (!res.ok) throw new Error((await res.json()).detail);
  return await res.json(); // { level, deviation_pct, should_notify, ... }
}

// 4. 拉取告警事件列表（含分页）
async function listEvents({ deviceId, page = 1, pageSize = 20 }) {
  const qs = new URLSearchParams({ page, page_size: pageSize });
  if (deviceId) qs.set('device_id', deviceId);
  const res = await fetch(`/api/thresholds/events?${qs}`);
  return await res.json(); // { success, total, page, page_size, items }
}
```

### 8.3 规则表单字段建议

| 表单项 | 控件 | 对应 API 字段 | 必填 |
|--------|------|--------------|------|
| 产线 | 下拉（`seat_line` / `seat_rail`） | Query `line` | 建议 |
| 设备 | 下拉（当前产线拓扑设备） | `device_id` | ✅ |
| 指标字段 | 下拉（`/meta/{device_id}?line=` 的 `suggested`） | `metric_field` | ✅ |
| 指标名称 | 文本 | `metric_label` | 建议 |
| 判定模式 | 单选（区间/目标） | `mode` | ✅ |
| 上限 / 下限 | 数字输入 | `upper_limit` / `lower_limit` | 按模式 |
| 目标值 | 数字输入 | `target_value` | 按模式 |
| 分档百分比 | 三个数字输入 | `pct_warning` / `pct_major` / `pct_severe` | 可选 |
| 通知渠道 | 多选 | `notify_channels` | 可选 |
| 连续命中次数 | 数字 | `consecutive_required` | 可选 |
| 备注 | 文本域 | `remark` | 可选 |

> 🆕 产线（`line`）建议作为全局切换器置于表单顶部；选中产线后，设备下拉与字段下拉自动切换为该产线的拓扑与 bucket。

---

## 9. 附录：测试样例集

以下为已验证通过的完整测试样例（curl 可直接执行），覆盖全部成功与错误分支。

### 9.1 正常流程

```bash
BASE=http://127.0.0.1:8000/api/thresholds

# ① 创建 range 规则（焊接电流，上限150 下限120）→ 201
curl -s -X POST "$BASE" -H 'Content-Type: application/json' -d '{
  "device_id": "FS02", "metric_field": "weld_current_a", "metric_label": "焊接电流A",
  "mode": "range", "upper_limit": 150, "lower_limit": 120,
  "pct_warning": 10, "pct_major": 20, "pct_severe": 30,
  "notify_channels": ["email", "sms"], "remark": "verify"
}'

# ①b 新产线规则（ST50 滑轨推力，bucket 自动推导 seat_rail_line_data）→ 201
# 注：若已创建过同 (ST50, push_force_n, seat_rail_line_data) 规则，再次执行将返回 409
curl -s -X POST "$BASE?line=seat_rail" -H 'Content-Type: application/json' -d '{
  "device_id": "ST50", "metric_field": "push_force_n", "metric_label": "滑轨推力",
  "mode": "range", "upper_limit": 80, "lower_limit": 40,
  "pct_warning": 10, "pct_major": 20, "pct_severe": 30,
  "window_sec": 86400, "remark": "seat_rail verify"
}'

# ② 查询列表 → 200, success=true
curl -s "$BASE?device_id=FS02"

# ②b 按 bucket 过滤（第二排骨架线全部规则）
curl -s "$BASE?bucket=seat_rail_line_data"

# ③ 查询设备可用字段 → 200
curl -s "$BASE/meta/FS02"

# ③b 新产线设备可用字段（ST50 滑轨力检测）→ 200
curl -s "$BASE/meta/ST50?line=seat_rail"

# ④ 查询单条（假设 rule_id=5）→ 200
curl -s "$BASE/5"

# ⑤ 更新上限为 160 → 200, upper_limit=160
curl -s -X PUT "$BASE/5" -H 'Content-Type: application/json' -d '{"upper_limit": 160, "remark": "verify-updated"}'

# ⑥ 停用 → 200, enabled=false
curl -s -X PATCH "$BASE/5/enabled" -H 'Content-Type: application/json' -d '{"enabled": false}'

# ⑦ 干跑评估：传值 200（上限160 → 偏差25% → major）→ 200
curl -s -X POST "$BASE/5/evaluate" -H 'Content-Type: application/json' -d '{"value": 200}'

# ⑧ 干跑评估：实时取数 → 200（note 为 influx:时间戳）
curl -s -X POST "$BASE/5/evaluate" -H 'Content-Type: application/json' -d '{}'

# ⑨ 查询事件历史 → 200
curl -s "$BASE/events"

# ⑨b 干跑评估新产线规则（实时从 seat_rail_line_data 取数）→ 200
# curl -s -X POST "$BASE/11/evaluate" -H 'Content-Type: application/json' -d '{}'

# ⑩ 删除 → 200
curl -s -X DELETE "$BASE/5"
```

### 9.2 错误分支

```bash
# 未知产线 → 400
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE?line=bad" -H 'Content-Type: application/json' \
  -d '{"device_id": "ST50", "metric_field": "push_force_n", "mode": "range", "upper_limit": 80, "lower_limit": 40}'

# 新产线设备不带 line（默认查 seat_line）→ 404
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "ST50", "metric_field": "push_force_n", "mode": "range", "upper_limit": 80, "lower_limit": 40}'

# 重复创建同 (设备, 指标, bucket) 规则 → 409
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "weld_current_a", "mode": "range", "upper_limit": 150, "lower_limit": 120}'

# 未知设备 → 404
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "XX99", "metric_field": "weld_current_a", "mode": "range", "upper_limit": 150, "lower_limit": 120}'

# 未知字段（不带 force）→ 422
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "bogus_field", "mode": "range", "upper_limit": 150, "lower_limit": 120}'

# 未知字段（带 ?force=true）→ 201 强制创建
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE?force=true" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "bogus_field", "mode": "range", "upper_limit": 150, "lower_limit": 120}'

# range 模式缺上下限 → 422
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "weld_voltage_v", "mode": "range"}'

# lower >= upper → 422
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "weld_voltage_v", "mode": "range", "upper_limit": 100, "lower_limit": 200}'

# target 模式缺 target_value → 422
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "weld_voltage_v", "mode": "target"}'

# 分档顺序错误 → 422
curl -s -w "HTTP %{http_code}\n" -X POST "$BASE" -H 'Content-Type: application/json' \
  -d '{"device_id": "FS02", "metric_field": "weld_voltage_v", "mode": "range", "upper_limit": 150, "lower_limit": 120, "pct_warning": 30, "pct_major": 10, "pct_severe": 20}'

# 查询不存在的规则 → 404
curl -s -w "HTTP %{http_code}\n" "$BASE/99999"

# 更新不存在的规则 → 404
curl -s -w "HTTP %{http_code}\n" -X PUT "$BASE/99999" -H 'Content-Type: application/json' -d '{"upper_limit": 160}'
```

### 9.3 分级边界样例（干跑评估，规则 upper=150, lower=120, base=150）

| 传入 value | 判定等级 | deviation_pct | 计算 |
|-----------|---------|---------------|------|
| `150` | normal | 0 | 未越界 |
| `165` | warning | 10 | (165-150)/150=10% |
| `180` | major | 20 | (180-150)/150=20% |
| `195` | severe | 30 | (195-150)/150=30% |
| `200` | severe | 33.33 | 超过 30% |
| `120` | normal | 0 | 未越界 |
| `108` | warning | 10 | (120-108)/150=8% ❌ 注意：分母为 base=150 |

> ⚠️ **说明**：偏差百分比以 `base`（默认 `|upper_limit|`）为分母，而非阈值间距。上表中 `108` 低于下限 120 的偏离为 (120-108)/150 = 8% < 10%，仍为 **normal**。若需按下限为基准，可传 `deviation_base=120`。

---

## 附：变更记录

| 日期 | 版本 | 说明 |
|------|------|------|
| 2026-08-03 | v1.0 | 首次发布：规则 CRUD、干跑评估、事件历史、分级告警说明 |
