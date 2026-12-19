# 汽车座椅产线 API 接口文档

> **版本**: v1.2  
> **更新日期**: 2026-08-06  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/seat`  
> **面向对象**: 前端开发 / 第三方系统集成
> **多产线**: 所有接口支持 `?line=` 参数切换产线（默认 `seat_line`，完全向后兼容）

---

## 目录

1. [系统概述](#1-系统概述)
2. [通用说明](#2-通用说明)
3. [已知设备 ID 与节点类型](#3-已知设备-id-与节点类型)
4. [接口总览](#4-接口总览)
5. [拓扑查询接口](#5-拓扑查询接口)
   - [5.1 GET /api/seat/topology](#51-get-apiseattopology) — 全量拓扑
   - [5.2 GET /api/seat/topology/devices](#52-get-apiseattopologydevices) — 设备清单
   - [5.3 GET /api/seat/topology/{device_id}](#53-get-apiseattopologydevice_id) — 单设备摘要
   - [5.4 GET /api/seat/topology/{device_id}/neighbors](#54-get-apiseattopologydevice_idneighbors) — 上下游邻居
   - [5.5 GET /api/seat/topology/{device_id}/upstream](#55-get-apiseattopologydevice_idupstream) — 上游链路
   - [5.6 GET /api/seat/topology/{device_id}/downstream](#56-get-apiseattopologydevice_iddownstream) — 下游链路
6. [设备清单接口](#6-设备清单接口)
   - [6.1 GET /api/seat/devices](#61-get-apiseatdevices) — 设备清单列表
7. [时序数据查询接口](#7-时序数据查询接口)
   - [7.1 GET /api/seat/devices/batch](#71-get-apiseatdevicesbatch) — 批量查询
   - [7.2 GET /api/seat/devices/{device_id}](#72-get-apiseatdevicesdevice_id) — 设备综合摘要
   - [7.3 GET /api/seat/devices/{device_id}/latest](#73-get-apiseatdevicesdevice_idlatest) — 最新状态
   - [7.4 GET /api/seat/devices/{device_id}/data](#74-get-apiseatdevicesdevice_iddata) — 原始时序数据
   - [7.5 GET /api/seat/devices/{device_id}/aggregate](#75-get-apiseatdevicesdevice_idaggregate) — 窗口聚合
   - [7.6 GET /api/seat/devices/{device_id}/stock](#76-get-apiseatdevicesdevice_idstock) — 物料库存
   - [7.7 GET /api/seat/devices/{device_id}/stats](#77-get-apiseatdevicesdevice_idstats) — 统计指标（产出/不良率/WIP/OEE）
   - [7.8 GET /api/seat/line/stats](#78-get-apiseatlinestats) — 整线统计总览
8. [错误码说明](#8-错误码说明)
9. [前端集成示例](#9-前端集成示例)
10. [附录：主要工位关键字段说明](#10-附录主要工位关键字段说明)
11. [统计指标轮询示例（实时看板）](#11-统计指标轮询示例实时看板)
12. [多产线 API 使用示例（seat_rail）](#12-多产线-api-使用示例seat_rail)

---

## 1. 系统概述

汽车座椅产线模块提供**产线拓扑查询**与**设备时序数据查询**两类能力，目前已接入**两条产线**，全部接口通过统一查询参数 `line` 切换：

| `line` 取值 | 产线 | InfluxDB bucket | 设备范围 |
|------------|------|----------------|---------|
| `seat_line`（默认） | 座椅焊装产线 | `seat_line_data` | FS01-FS11 / A01-A03 / EQ01-EQ05（32 节点） |
| `seat_rail` | 第二排座椅骨架装配线 | `seat_rail_line_data` | ST00-ST90 / RA01 / EQ-R10~R90 |

```mermaid
flowchart LR
    A[前端 / 第三方系统] -->|HTTP GET ?line=| B[FastAPI 路由层<br/>/api/seat/*]
    B --> C1[拓扑查询<br/>SeatTopology]
    B --> C2[时序数据查询<br/>SeatDeviceQuery]
    C1 --> D1[(seat_line_topology.json<br/>座椅焊装产线)]
    C1 --> D2[(seat_rail_topology.json<br/>第二排骨架线)]
    C2 --> E1[(InfluxDB<br/>bucket: seat_line_data)]
    C2 --> E2[(InfluxDB<br/>bucket: seat_rail_line_data)]
```

| 能力 | 数据来源 | 说明 |
|------|---------|------|
| 拓扑查询 | `skills/_shared/seat_line_topology.json`、`seat_rail_topology.json` | 按 `line` 切换；工艺流向、设备安装工位、物料供给、返修/缺陷关系 |
| 时序查询 | InfluxDB `seat_line_data` / `seat_rail_line_data` | 按 `line` 切换 bucket；焊接电流/电压、节拍时间、产出/不良数、物料库存等实时数据 |

---

## 2. 通用说明

### 2.1 请求格式

- 全部为 **GET** 请求，参数通过 **URL Query String** 传递
- **Content-Type**: `application/json`（响应）
- **编码**: UTF-8

### 2.2 响应格式

成功时统一返回 `status: "ok"`：

```json
{
  "status": "ok",
  "data": { ... }
}
```

### 2.3 设备 ID 输入规则

| 规则 | 说明 | 示例 |
|------|------|------|
| 大小写不敏感 | 服务端自动转大写 | `fs02` / `FS02` 等价 |
| 允许首尾空格 | 自动去除 | `" FS02 "` |
| 未知 ID | 返回 `404`，附已知 ID 列表提示 | — |

### 2.4 时间参数格式（InfluxDB 语法）

| 类型 | 示例 | 说明 |
|------|------|------|
| 相对时间 | `-1h` `-24h` `-30m` | 相对当前时刻 |
| 绝对时间 | `2026-07-31T00:00:00Z` | ISO 8601 UTC 格式 |

### 2.5 认证说明

当前版本该组接口**未强制要求认证**，可直接调用；如系统后续启用全局鉴权，请携带 `Authorization: Bearer <token>` 请求头。

### 2.6 多产线查询参数 `line`

**全部接口**均支持可选查询参数 `line`，用于切换查询的产线（拓扑与 InfluxDB bucket 自动联动）：

| 取值 | 产线 | 拓扑文件 | InfluxDB bucket | 设备范围 |
|------|------|---------|-----------------|---------|
| `seat_line`（默认） | 座椅焊装产线 | `seat_line_topology.json` | `seat_line_data` | FS01-FS11 / A01-A03 / EQ01-EQ05 |
| `seat_rail` | 第二排座椅骨架装配线 | `seat_rail_topology.json` | `seat_rail_line_data` | ST00-ST90 / RA01 / EQ-R10~R90 |

- **默认值**：`seat_line`。不传 `line` 时，所有接口行为与旧版本完全一致（**向后兼容**）。
- **未知产线**：返回 `400`，响应 `detail` 附可选产线列表，例如：
  `{"detail": "未知产线 'xxx'，可选: ['seat_line', 'seat_rail']"}`
- **联动关系**：`line` 同时决定拓扑（节点/边/有效 ID）与数据源 bucket，前端只需传一个参数即可切换整套数据。
- **典型用法**：产线切换器选中后，将 `line` 拼接到所有 `/api/seat/*` 请求，例如 `?line=seat_rail`。
- **设备 ID 提示**：新产线设备（STxx）仅在其所属产线上下文中有效——不带 `line` 查询 `ST10` 会返回 `404`，需携带 `?line=seat_rail`。

---

## 3. 已知设备 ID 与节点类型

### 3.1 工位（Station）

| ID | 名称 | 关键字段 |
|----|------|---------|
| FS01 | 坐垫散件上料预定位工位 | `load_count` `cycle_time_s` `part_present_left` `part_present_right` `fixture_clamped` `safety_door_closed` |
| FS02 | 坐垫机器人焊接工作站 | `weld_current_a` `weld_voltage_v` `wire_feed_speed_mm_s` `shield_gas_flow_l_min` `weld_time_s` `spot_count` `robot_joint_temp_c` `robot_power_kw` `robot_speed_percent` `output_count` `ng_count` `cycle_time_s` |
| FS03 | 坐垫初检+转运工位 | 检测类字段 |
| FS04 | 靠背散件上料预定位工位 | 与 FS01 类似 |
| FS05 | 靠背机器人焊接工作站 | 与 FS02 类似 |
| FS06 | 调角器压装+骨架合拼工位 | `press_force_kn` `press_displacement_mm` `press_speed_mm_s` `recliner_torque_nm` `alignment_ok` `cushion_present` `backrest_present` `recliner_left_present` |
| FS07 | 总成补焊机器人工作站 | 与 FS02 类似 |
| FS08 | 装配工位 | 装配类字段 |
| FS09 | 尺寸检测工位 | 尺寸类字段 |
| FS10 | 终检工位 | 检测类字段 |
| FS11 | 下线工位 | `output_count` 等 |

### 3.2 辅助区（Auxiliary）

| ID | 名称 | 说明 |
|----|------|------|
| A01 | 滑轨预装辅线 | 预装滑轨组件 |
| A02 | 返修区 | 接收缺陷件（`defect_flow`），修复后回流（`rework_return`） |
| A03 | 原料料架仓储区 | 物料库存，字段含 `*_stock` 与 `low_stock_alarm` |

### 3.3 设备（Equipment）

| ID | 名称 | 安装工位 |
|----|------|---------|
| EQ01 | 焊接机器人 | FS02, FS05, FS07 |
| EQ02 | 压装机 | FS06 |
| EQ03 | 视觉检测设备 | FS10 |
| EQ04 | 尺寸检测设备 | FS09 |
| EQ05 | 装配机器人 | FS08 |

> **注意**：设备（EQxx）本身无上下游概念，接口会自动展开到其**安装工位**后再追溯上下游。

### 3.4 工艺流向

```
FS01 → FS02 → FS03 → FS04 → FS05 → FS06 → FS07 → FS08 → FS09 → FS10 → FS11
       ↑        ↓                                                   |
       └────────A02（返修回流）──────────────────────────────────────┘
  物料: A03 / A01 供给各工位       缺陷: 检出工位 → A02
```

---

### 3.5 第二排座椅骨架装配线（seat_rail，`?line=seat_rail`）

> 本产线通过 `?line=seat_rail` 访问，数据源为 bucket `seat_rail_line_data`，节拍 `TAKT = 218s`。

**工位（Station，按工艺流向 ST00 → ST10 → … → ST90）**：

| ID | 名称 | 类型 | 关键字段（节选） |
|----|------|------|-----------------|
| ST00 | 滑轨装配（起点） | loading | `load_count` `cycle_time_s` `rail_length_mm` `rail_straightness_mm_m` `slider_position_ok` |
| ST10 | 滑轨座盆装配 | assembly | `bolt_torque_nm` `seat_pan_gap_mm` `press_force_kn` `bolt_count` `cycle_time_s` `output_count` |
| ST20 | 靠背骨架装配 | assembly | `weld_current_a` `weld_voltage_v` `rivet_force_kn` `frame_alignment_mm` `cycle_time_s` `output_count` |
| ST30 | 拧紧线装配 | assembly | `spindle_count` `axis_torque_nm` `tighten_angle_deg` `ok_tighten_count` `cycle_time_s` `output_count` |
| ST40 | 线束装配 | assembly | `clip_count` `connector_count` `connector_insert_force_n` `continuity_test_ok` `cycle_time_s` `output_count` |
| ST50 | 滑轨力检测 | inspection | `slide_resistance_n` `push_force_n` `return_force_n` `friction_coeff` `cycle_time_s` `ok_count` `ng_count` |
| ST60 | 40%靠背骨架性能测试 | inspection | `load_percent` `applied_load_n` `max_displacement_mm` `hinge_slip_ok` `cycle_time_s` `ok_count` `ng_count` |
| ST70 | 60%靠背骨架性能测试 | inspection | `load_percent` `applied_load_n` `recliner_lock_ok` `recliner_torque_nm` `cycle_time_s` `ok_count` `ng_count` |
| ST80 | 终检质量墙 | inspection | `appearance_ok` `dimension_ok` `function_ok` `quality_score` `cycle_time_s` `ok_count` `ng_count` |
| ST90 | 卸装（终点） | offline | `serial_number` `label_printed` `barcode_readable` `cycle_time_s` `output_count` `total_output_today` |

**辅助区（Auxiliary）**：

| ID | 名称 | 说明 |
|----|------|------|
| RA01 | 返修隔离区 | 接收 ST50/ST60/ST70/ST80 检出不良件（`defect_flow`），修复后回流 ST20（`rework_return`）；字段 `pending_rework_count` `completed_rework_count` `scrap_count` |

**设备（Equipment）**：EQ-R10 ~ EQ-R90，分别安装于 ST10 ~ ST90 各工位。

**产品（Product）**：P10 ~ P90；**不良类型（Error）**：ERR-R1（滑轨力不良） / ERR-R2（性能测试不良） / ERR-R3（终检不良）。

**工艺流向**：

```
ST00 → ST10 → ST20 → ST30 → ST40 → ST50 → ST60 → ST70 → ST80 → ST90
                          ↑                                      |
                          └──────────RA01（返修回流）──────────────┘
  缺陷: ST50/ST60/ST70/ST80 检出不良 → RA01
```

> ⚠️ **统计口径差异**：本产线无 A03 原料料架仓储区，`/stats` 与 `/line/stats` 中 `low_stock_alarm` 恒为 `null`；产出字段口径为 ST00=`load_count`、ST10~ST40=`output_count`、ST50~ST80=`ok_count`、ST90=`output_count`（全局累计合格下线，当日下线数见 `total_output_today`）。

---

## 4. 接口总览

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/seat/topology` | 全量拓扑（节点+边） |
| GET | `/api/seat/topology/devices` | 设备/工位清单 |
| GET | `/api/seat/devices` | 设备清单列表（设备号/名称/ID，支持过滤） |
| GET | `/api/seat/topology/{device_id}` | 单设备完整拓扑摘要 |
| GET | `/api/seat/topology/{device_id}/neighbors` | 直接上下游邻居 |
| GET | `/api/seat/topology/{device_id}/upstream` | 上游链路（可指定深度） |
| GET | `/api/seat/topology/{device_id}/downstream` | 下游链路（可指定深度） |
| GET | `/api/seat/devices/batch` | 批量多设备时序查询 |
| GET | `/api/seat/devices/{device_id}` | 设备综合摘要（最新值+统计+拓扑） |
| GET | `/api/seat/devices/{device_id}/latest` | 设备最新一条实时数据 |
| GET | `/api/seat/devices/{device_id}/data` | 时间范围原始数据 |
| GET | `/api/seat/devices/{device_id}/aggregate` | 窗口聚合数据 |
| GET | `/api/seat/devices/{device_id}/stock` | 物料库存（A03） |
| GET | `/api/seat/devices/{device_id}/stats` | 统计指标（累计产出/不良率/WIP/OEE/低库存报警） |
| GET | `/api/seat/line/stats` | 整线统计总览（FS01-FS11 + 辅助区） |

> 💡 **所有接口均支持 `line` 查询参数**（默认 `seat_line`），用于切换产线（拓扑 + bucket 联动）。下文各接口的参数表均标注了 `line` 行；完整说明见 [2.6 多产线查询参数](#26-多产线查询参数-line)。

---

## 5. 拓扑查询接口

### 5.1 GET /api/seat/topology

> **全量产线拓扑**：返回节点、各关系边、有效 ID 列表。适合前端一次性加载构建拓扑图。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `line` | query | `string` | ❌ | 产线：`seat_line`（默认，座椅焊装线）/ `seat_rail`（第二排座椅骨架装配线） |

#### 响应 (200)

```json
{
  "status": "ok",
  "meta": {
    "description": "汽车座椅焊装产线知识图谱拓扑结构（可程序化遍历）",
    "version": "1.0",
    "takt_time_s": 90,
    "bucket": "seat_line_data",
    "measurement_prefix": "seat_line"
  },
  "nodes": {
    "materials":  { "M01": { "name": "坐垫散件", "category": "material" }, "M02": { ... } },
    "stations":   { "FS01": { "name": "坐垫散件上料预定位工位", "type": "loading", "measurement": "FS01", "mqtt_topic": "seat_line/FS01/loading" }, ... },
    "auxiliary":  { "A01": { "name": "滑轨预装辅线", ... }, ... },
    "products":   { "P01": { "name": "坐垫焊接半成品", ... }, ... },
    "equipment":  { "EQ01": { "name": "焊接机器人", "type": "robot" }, ... },
    "errors":     { "ERR01": { "name": "焊接不良件", ... }, ... }
  },
  "edges": {
    "process_flow":      [ { "from": "FS01", "to": "FS02", "label": "输出半成品至下游工位", "product": "坐垫预定位工件" }, ... ],
    "material_supply":   [ ... ],
    "material_input":    [ ... ],
    "production_output": [ ... ],
    "equipment_mount":   [ { "equipment": "EQ01", "station": "FS02" }, ... ],
    "defect_flow":       [ ... ],
    "defect_production": [ ... ],
    "rework_return":     [ ... ]
  },
  "eq_to_stations": { "EQ01": { "stations": ["FS02", "FS05", "FS07"] }, ... },
  "station_to_eq":  { "FS02": "EQ01", "FS06": "EQ02", ... },
  "valid_station_ids":  ["FS01", "FS02", ..., "A01", "A02", "A03"],
  "valid_equipment_ids": ["EQ01", "EQ02", "EQ03", "EQ04", "EQ05"],
  "valid_material_ids": ["M01", ..., "M06"],
  "valid_product_ids":  ["P01", "P02", "P03"],
  "valid_error_ids":    ["ERR01", "ERR02", "ERR03"]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `meta` | `object` | 图谱元信息（节拍时间、bucket 等） |
| `nodes` | `object` | 六类节点：`materials` `stations` `auxiliary` `products` `equipment` `errors` |
| `edges` | `object` | 八类关系边（见下表） |
| `eq_to_stations` | `object` | 设备 → 安装工位列表 |
| `station_to_eq` | `object` | 工位 → 搭载设备 |
| `valid_*_ids` | `array` | 各类有效 ID 列表 |

**edges 关系边类型**：

| 边类型 | 含义 |
|--------|------|
| `process_flow` | 工艺流向（FS01→FS02→…→FS11） |
| `material_supply` | 物料供给（辅助区 → 工位） |
| `material_input` | 物料投入 |
| `production_output` | 产品产出 |
| `equipment_mount` | 设备安装关系 |
| `defect_flow` | 缺陷流向（检出工位 → A02） |
| `defect_production` | 缺陷产品 |
| `rework_return` | 返修回流（A02 → 工位） |

#### 测试样例

```bash
curl http://localhost:8000/api/seat/topology
# 第二排座椅骨架装配线拓扑（ST00-ST90 + RA01，bucket: seat_rail_line_data）
curl "http://localhost:8000/api/seat/topology?line=seat_rail"
```

---

### 5.2 GET /api/seat/topology/devices

> **设备/工位清单**：返回全部节点的 ID、名称、类型、measurement、MQTT topic。适合前端生成下拉选择器（默认产线 32 个节点，`seat_rail` 产线为 ST00-ST90 / RA01 / EQ-R10~R90）。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `line` | query | `string` | ❌ | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "count": 32,
  "devices": [
    {
      "id": "FS01",
      "name": "坐垫散件上料预定位工位",
      "category": "stations",
      "type": "loading",
      "measurement": "FS01",
      "mqtt_topic": "seat_line/FS01/loading"
    },
    {
      "id": "EQ01",
      "name": "焊接机器人",
      "category": "equipment",
      "type": "robot",
      "measurement": null,
      "mqtt_topic": null
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `count` | `int` | 节点总数 |
| `devices[].id` | `string` | 节点 ID（如 FS01 / EQ01 / M01） |
| `devices[].name` | `string` | 中文名称 |
| `devices[].category` | `string` | 分类：`stations` `auxiliary` `equipment` `materials` `products` `errors` |
| `devices[].type` | `string?` | 类型（`loading` `robot` `material` 等） |
| `devices[].measurement` | `string?` | InfluxDB measurement（工位/辅助区有值，其余为 null） |
| `devices[].mqtt_topic` | `string?` | MQTT 主题（工位/辅助区有值） |

#### 测试样例

```bash
curl http://localhost:8000/api/seat/topology/devices
```

---

### 5.3 GET /api/seat/topology/{device_id}

> **单设备完整拓扑摘要**：上下游、搭载设备/安装工位、物料、返修、缺陷、关键字段，一站式返回。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `device_id` | path | `string` | ✅ | 工位/辅助区/设备 ID（如 `FS06`、`EQ01`、`A02`；新产线如 `ST50`、`RA01`） |
| `line` | query | `string` | ❌ | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — 工位 FS06 示例

```json
{
  "status": "ok",
  "data": {
    "id": "FS06",
    "name": "调角器压装+骨架合拼工位",
    "is_station": true,
    "is_equipment": false,
    "equipment": "EQ02",
    "stations": null,
    "upstream": ["FS05"],
    "downstream": ["FS07"],
    "materials": ["M03", "M06"],
    "material_source": ["A03", "A01"],
    "defect_dest": null,
    "rework_sources": [],
    "rework_return": null,
    "key_fields": ["press_force_kn", "press_displacement_mm", "press_speed_mm_s", "recliner_torque_nm", "alignment_ok", "cushion_present", "backrest_present", "recliner_left_present"]
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | `string` | 节点 ID |
| `name` | `string` | 中文名称 |
| `is_station` | `bool` | 是否为工位/辅助区 |
| `is_equipment` | `bool` | 是否为设备 |
| `equipment` | `string?` | 工位搭载的设备 ID（工位时有效） |
| `stations` | `array?` | 设备安装的工位列表（设备时有效） |
| `upstream` | `array` | 直接上游节点 |
| `downstream` | `array` | 直接下游节点 |
| `materials` | `array` | 本工位所需物料 ID |
| `material_source` | `array` | 物料供给来源（辅助区） |
| `defect_dest` | `string?` | 缺陷流向（如 `A02`） |
| `rework_sources` | `array` | 返修来源辅助区 |
| `rework_return` | `string?` | 返修回流目标工位 |
| `key_fields` | `array` | 该工位在 InfluxDB 中的关键测量字段 |

#### 响应 (200) — 设备 EQ01 示例

```json
{
  "status": "ok",
  "data": {
    "id": "EQ01",
    "name": "焊接机器人",
    "is_station": false,
    "is_equipment": true,
    "equipment": null,
    "stations": ["FS02", "FS05", "FS07"],
    "upstream": [],
    "downstream": [],
    "materials": [],
    "material_source": [],
    "defect_dest": null,
    "rework_sources": [],
    "rework_return": null,
    "key_fields": []
  }
}
```

#### 测试样例

```bash
# 工位
curl http://localhost:8000/api/seat/topology/FS06
# 设备（返回安装工位列表）
curl http://localhost:8000/api/seat/topology/EQ01
# 小写输入自动规范化
curl http://localhost:8000/api/seat/topology/fs02
# 新产线工位（必须携带 ?line=seat_rail，否则 404）
curl "http://localhost:8000/api/seat/topology/ST50?line=seat_rail"
# 新产线设备（自动展开到安装工位）
curl "http://localhost:8000/api/seat/topology/EQ-R50?line=seat_rail"
```

---

### 5.4 GET /api/seat/topology/{device_id}/neighbors

> **直接上下游邻居**（depth=1）。设备（EQxx）自动展开到安装工位，返回各工位邻居 + 去重汇总。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `device_id` | path | `string` | ✅ | 设备 ID |
| `line` | query | `string` | ❌ | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — 工位 FS06 示例

```json
{
  "status": "ok",
  "data": {
    "device_id": "FS06",
    "name": "调角器压装+骨架合拼工位",
    "is_station": true,
    "is_equipment": false,
    "upstream": ["FS05"],
    "downstream": ["FS07"]
  }
}
```

#### 响应 (200) — 设备 EQ01 示例（展开到 FS02/FS05/FS07）

```json
{
  "status": "ok",
  "data": {
    "device_id": "EQ01",
    "name": "焊接机器人",
    "is_station": false,
    "is_equipment": true,
    "stations": [
      { "station": "FS02", "name": "坐垫机器人焊接工作站", "upstream": ["FS01"], "downstream": ["FS03"] },
      { "station": "FS05", "name": "靠背机器人焊接工作站", "upstream": ["FS04"], "downstream": ["FS06"] },
      { "station": "FS07", "name": "总成补焊机器人工作站", "upstream": ["FS06"], "downstream": ["FS08"] }
    ],
    "upstream": ["FS01", "FS04", "FS06"],
    "downstream": ["FS03", "FS06", "FS08"]
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `upstream` | `array` | 直接上游（设备时为各工位上游去重汇总） |
| `downstream` | `array` | 直接下游（同上） |
| `stations` | `array?` | 仅设备返回：各安装工位的邻居明细 |

#### 测试样例

```bash
curl http://localhost:8000/api/seat/topology/FS06/neighbors
curl http://localhost:8000/api/seat/topology/EQ01/neighbors
```

---

### 5.5 GET /api/seat/topology/{device_id}/upstream

> **上游链路**：按工艺流向逐级向上追溯，可指定深度。设备自动展开到安装工位。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 约束 | 说明 |
|------|------|------|------|--------|------|------|
| `device_id` | path | `string` | ✅ | — | — | 设备 ID |
| `depth` | query | `int` | ❌ | `1` | `-1 ≤ depth` | 追溯层数：`1`=直接上游，`2`=前两层，`-1`=追溯到源头（含物料/返修来源） |
| `line` | query | `string` | ❌ | `seat_line` | — | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — FS06 追溯 2 层

```json
{
  "status": "ok",
  "data": {
    "device_id": "FS06",
    "name": "调角器压装+骨架合拼工位",
    "depth": 2,
    "upstream": ["FS05", "A03", "A01", "FS04"],
    "detail_by_station": [
      { "station": "FS06", "upstream": ["FS05", "A03", "A01", "FS04"] }
    ]
  }
}
```

#### 响应 (200) — FS06 追溯到源头（depth=-1）

```json
{
  "status": "ok",
  "data": {
    "device_id": "FS06",
    "name": "调角器压装+骨架合拼工位",
    "depth": -1,
    "upstream": ["FS05", "A03", "A01", "FS04", "FS03", "FS02", "FS01"],
    "detail_by_station": [
      { "station": "FS06", "upstream": ["FS05", "A03", "A01", "FS04", "FS03", "FS02", "FS01"] }
    ]
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `depth` | `int` | 实际生效的追溯深度 |
| `upstream` | `array` | 上游节点编号列表（按距离由近及远，BFS 顺序） |
| `detail_by_station` | `array` | 设备展开时各安装工位的独立链路（工位输入时仅一项） |

> **上游包含**：工艺流上游 + 物料来源辅助区（A03/A01）+ 返修回流来源（A02）。

#### 测试样例

```bash
# 直接上游
curl "http://localhost:8000/api/seat/topology/FS06/upstream"
# 追溯 3 层
curl "http://localhost:8000/api/seat/topology/FS06/upstream?depth=3"
# 追溯到源头（含物料/返修来源）
curl "http://localhost:8000/api/seat/topology/FS06/upstream?depth=-1"
# 设备展开追溯
curl "http://localhost:8000/api/seat/topology/EQ01/upstream?depth=-1"
```

---

### 5.6 GET /api/seat/topology/{device_id}/downstream

> **下游链路**：按工艺流向逐级向下追溯，可指定深度。设备自动展开到安装工位。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 约束 | 说明 |
|------|------|------|------|--------|------|------|
| `device_id` | path | `string` | ✅ | — | — | 设备 ID |
| `depth` | query | `int` | ❌ | `1` | `-1 ≤ depth` | 追溯层数：`-1`=追溯到底（含缺陷/返修去向） |
| `line` | query | `string` | ❌ | `seat_line` | — | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — FS06 追溯到底（depth=-1）

```json
{
  "status": "ok",
  "data": {
    "device_id": "FS06",
    "name": "调角器压装+骨架合拼工位",
    "depth": -1,
    "downstream": ["FS07", "FS08", "FS09", "FS10", "A02", "FS11"],
    "detail_by_station": [
      { "station": "FS06", "downstream": ["FS07", "FS08", "FS09", "FS10", "A02", "FS11"] }
    ]
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `downstream` | `array` | 下游节点编号列表（BFS 顺序） |

> **下游包含**：工艺流下游 + 缺陷流向（A02）+ 返修回流目标。

#### 测试样例

```bash
# 直接下游
curl "http://localhost:8000/api/seat/topology/FS06/downstream"
# 追溯到底
curl "http://localhost:8000/api/seat/topology/FS06/downstream?depth=-1"
```

---

## 6. 设备清单接口

### 6.1 GET /api/seat/devices

> **设备清单列表**：返回全部节点的设备号（ID）、设备名称等列表信息，支持按类别、关键字过滤与返回字段选择。适合前端生成设备下拉选择器 / 搜索框。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|--------|------|
| `category` | query | `string` | ❌ | 全部 | 按类别过滤，逗号分隔可多选。可选：`station` `equipment` `auxiliary` `material` `product` `error`（支持单复数） |
| `keyword` | query | `string` | ❌ | — | 按设备号(ID)或名称模糊过滤，大小写不敏感 |
| `fields` | query | `string` | ❌ | `id,name` | 返回字段（逗号分隔）。可选：`id` `name` `category` `type` `measurement` `mqtt_topic` |
| `line` | query | `string` | ❌ | `seat_line` | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "count": 32,
  "devices": [
    { "id": "FS01", "name": "坐垫散件上料预定位工位" },
    { "id": "EQ01", "name": "焊接机器人" },
    { "id": "A03",  "name": "原料料架仓储区" },
    { "id": "M01",  "name": "坐垫散件" }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `count` | `int` | 返回节点总数 |
| `devices` | `array` | 节点列表，元素字段由 `fields` 决定（默认 `id` + `name`） |
| `devices[].id` | `string` | 设备号/节点 ID（如 FS01 / EQ01 / M01） |
| `devices[].name` | `string` | 中文名称 |
| `devices[].category` | `string?` | 分类：`stations` `auxiliary` `equipment` `materials` `products` `errors`（`fields` 含 `category` 时返回） |
| `devices[].type` | `string?` | 类型（`loading` `robot` 等） |
| `devices[].measurement` | `string?` | InfluxDB measurement |
| `devices[].mqtt_topic` | `string?` | MQTT 主题 |

#### 测试样例

```bash
# 全部节点（默认 id + name）
curl http://localhost:8000/api/seat/devices

# 仅设备（EQxx）
curl "http://localhost:8000/api/seat/devices?category=equipment"

# 工位 + 辅助区（多选）并返回更多字段
curl "http://localhost:8000/api/seat/devices?category=station,auxiliary&fields=id,name,type,measurement,mqtt_topic"

# 关键字搜索
curl "http://localhost:8000/api/seat/devices?keyword=FS02"
curl "http://localhost:8000/api/seat/devices?keyword=焊接"

# 仅返回设备号列表
curl "http://localhost:8000/api/seat/devices?category=equipment&fields=id"
# 新产线工位清单（ST00-ST90，共 10 个）
curl "http://localhost:8000/api/seat/devices?line=seat_rail&category=station"
```

#### 错误响应

| 状态码 | 说明 |
|--------|------|
| `400` | `category` 或 `fields` 传入了不支持的值（响应 `detail` 附可选列表） |
| `500` | 拓扑数据读取失败 |

---

## 7. 时序数据查询接口

### 7.1 GET /api/seat/devices/batch

> **批量多设备时序查询**：一次请求查询多个设备的原始数据。单设备失败不影响整体（该设备返回 `error` 字段）。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 约束 | 说明 |
|------|------|------|------|--------|------|------|
| `ids` | query | `string` | ✅ | — | 最多 20 个 | 逗号分隔的设备 ID，如 `FS02,FS03,A03`；新产线如 `ST10,ST20,ST50` |
| `start` | query | `string` | ❌ | `-24h` | — | 起始时间 |
| `end` | query | `string` | ❌ | `now` | — | 结束时间 |
| `fields` | query | `string` | ❌ | 全部 | — | 限定字段（逗号分隔） |
| `line` | query | `string` | ❌ | `seat_line` | — | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "start": "-1h",
  "end": "now",
  "data": {
    "FS02": {
      "device_id": "FS02",
      "device_name": "坐垫机器人焊接工作站",
      "count": 10080,
      "records": [
        {
          "result": "_result",
          "table": 0,
          "_time": "2026-08-02T16:25:37.303008Z",
          "_value": 84.9,
          "_field": "cycle_time_s",
          "_measurement": "FS02",
          "alarm_code": "0.0",
          "equipment_id": "EQ01",
          "input_from": "FS01",
          "output_to": "FS03"
        }
      ]
    },
    "FS03": { "device_id": "FS03", "device_name": "...", "count": 0, "records": [] },
    "XX99": { "error": "未知设备 ID: 'XX99'（标准化: 'XX99'）。 已知工位: [...]，已知设备: [...]" }
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `data` | `object` | 键 = 设备 ID（标准大写），值 = 查询结果 |
| `data[].count` | `int` | 记录数 |
| `data[].records` | `array` | 原始记录列表（见 7.4 记录结构） |
| `data[].error` | `string?` | 该设备查询失败的原因（未知 ID / InfluxDB 错误） |

#### 测试样例

```bash
curl "http://localhost:8000/api/seat/devices/batch?ids=FS02,FS03,A03&start=-1h"
curl "http://localhost:8000/api/seat/devices/batch?ids=FS02,FS05&start=-24h&fields=weld_current_a,cycle_time_s"
# 新产线批量查询（ST10 座盆装配 / ST50 滑轨力检测 / RA01 返修隔离区）
curl "http://localhost:8000/api/seat/devices/batch?ids=ST10,ST50,RA01&line=seat_rail&start=-72h"
```

---

### 7.2 GET /api/seat/devices/{device_id}

> **设备综合摘要**：最新各字段值 + 1 小时内数据点数量 + 拓扑关系，适合设备详情页首屏。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|--------|------|
| `device_id` | path | `string` | ✅ | — | 设备 ID |
| `lookback` | query | `string` | ❌ | `1h` | 统计回溯窗口 |
| `line` | query | `string` | ❌ | `seat_line` | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — FS02 示例

```json
{
  "status": "ok",
  "data": {
    "device_id": "FS02",
    "device_name": "坐垫机器人焊接工作站",
    "latest": {
      "cycle_time_s": 86.0,
      "weld_current_a": 298.8,
      "weld_voltage_v": 25.4,
      "wire_feed_speed_mm_s": 9.8,
      "shield_gas_flow_l_min": 19.3,
      "weld_time_s": 38.3,
      "spot_count": 29.0,
      "robot_joint_temp_c": 41.2,
      "robot_power_kw": 6.09,
      "robot_speed_percent": 92.1,
      "output_count": 43908.0,
      "ng_count": 0.0,
      "sequence": 43908.0,
      "datetime": "2026-08-02T17:25:33.373646+00:00"
    },
    "count_1h": 252,
    "topology": {
      "id": "FS02",
      "name": "坐垫机器人焊接工作站",
      "equipment": "EQ01",
      "upstream": ["FS01"],
      "downstream": ["FS03"],
      "materials": ["M01", "M05"],
      "material_source": ["A03"],
      "key_fields": ["weld_current_a", "..."]
    }
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `latest` | `object` | 各字段最新值（键 = 字段名） |
| `count_1h` | `int` | lookback 窗口内数据点数量 |
| `topology` | `object` | 节点拓扑信息（同 5.3 摘要结构） |

#### 测试样例

```bash
curl http://localhost:8000/api/seat/devices/FS02
curl "http://localhost:8000/api/seat/devices/FS02?lookback=24h"
```

---

### 7.3 GET /api/seat/devices/{device_id}/latest

> **设备最新一条实时数据**。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|--------|------|
| `device_id` | path | `string` | ✅ | — | 设备 ID |
| `lookback` | query | `string` | ❌ | `5m` | 回溯窗口（在此窗口内取最新一条） |
| `line` | query | `string` | ❌ | `seat_line` | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "device_id": "FS02",
  "device_name": "坐垫机器人焊接工作站",
  "lookback": "5m",
  "count": 42,
  "records": [
    {
      "result": "_result",
      "table": 0,
      "_time": "2026-08-02T17:25:33.373646Z",
      "_value": 86.0,
      "_field": "cycle_time_s",
      "_measurement": "FS02",
      "alarm_code": "0.0",
      "equipment_id": "EQ01",
      "input_from": "FS01",
      "output_to": "FS03"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `count` | `int` | 返回记录数（= 字段数量，每个字段一条 `last()` 记录） |
| `records` | `array` | 最新记录列表 |

#### 测试样例

```bash
curl http://localhost:8000/api/seat/devices/FS02/latest
curl "http://localhost:8000/api/seat/devices/FS02/latest?lookback=1h"
# 新产线最新数据（mock 数据为历史写入，建议用 data 接口加大窗口查询）
curl "http://localhost:8000/api/seat/devices/ST50/latest?line=seat_rail"
```

---

### 7.4 GET /api/seat/devices/{device_id}/data

> **时间范围原始数据**：按时段查询设备全部/指定字段的时序记录。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 约束 | 说明 |
|------|------|------|------|--------|------|------|
| `device_id` | path | `string` | ✅ | — | — | 设备 ID |
| `start` | query | `string` | ❌ | `-24h` | — | 起始时间 |
| `end` | query | `string` | ❌ | `now` | — | 结束时间 |
| `fields` | query | `string` | ❌ | 全部 | — | 限定字段（逗号分隔） |
| `limit` | query | `int` | ❌ | `5000` | `1 ≤ limit ≤ 100000` | 最大记录数 |
| `line` | query | `string` | ❌ | `seat_line` | — | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "device_id": "FS02",
  "device_name": "坐垫机器人焊接工作站",
  "start": "-1h",
  "end": "now",
  "count": 252,
  "records": [
    {
      "result": "_result",
      "table": 0,
      "_time": "2026-08-02T16:25:37.303008Z",
      "_value": 84.9,
      "_field": "cycle_time_s",
      "_measurement": "FS02",
      "alarm_code": "0.0",
      "equipment_id": "EQ01",
      "input_from": "FS01",
      "output_to": "FS03"
    }
  ]
}
```

**records 记录结构说明**：

| 字段 | 类型 | 说明 |
|------|------|------|
| `_time` | `string` | 数据时间戳（RFC3339） |
| `_field` | `string` | 字段名（如 `weld_current_a`） |
| `_value` | `number/string` | 字段值 |
| `_measurement` | `string` | measurement 名（= 设备 ID） |
| `alarm_code` | `string` | 报警代码（`0.0` 表示无报警） |
| `equipment_id` | `string` | 关联设备 ID |
| `input_from` | `string` | 上游工位 |
| `output_to` | `string` | 下游工位 |

> 一条记录 = 一个字段的一个时间点。同一时刻多个字段会返回多条记录，前端可按 `_time` 分组或按 `_field` 提取序列。

#### 测试样例

```bash
# 最近 1 小时全部字段
curl "http://localhost:8000/api/seat/devices/FS02/data?start=-1h"
# 指定字段
curl "http://localhost:8000/api/seat/devices/FS02/data?start=-24h&fields=weld_current_a,cycle_time_s"
# 限制条数
curl "http://localhost:8000/api/seat/devices/FS02/data?start=-1h&limit=100"
# 绝对时间范围
curl "http://localhost:8000/api/seat/devices/FS02/data?start=2026-08-02T00:00:00Z&end=2026-08-02T08:00:00Z"
# 新产线原始数据（72 小时窗口查询 ST50 滑轨力检测的推力）
curl "http://localhost:8000/api/seat/devices/ST50/data?line=seat_rail&start=-72h&fields=push_force_n"
```

---

### 7.5 GET /api/seat/devices/{device_id}/aggregate

> **窗口聚合**：按固定时间窗口聚合（mean/sum/max/min/count/last），适合趋势图/统计面板。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 约束 | 说明 |
|------|------|------|------|--------|------|------|
| `device_id` | path | `string` | ✅ | — | — | 设备 ID |
| `start` | query | `string` | ❌ | `-24h` | — | 起始时间 |
| `end` | query | `string` | ❌ | `now` | — | 结束时间 |
| `window` | query | `string` | ❌ | `5m` | — | 聚合窗口（`5m` / `10m` / `1h` / `1d`） |
| `fn` | query | `string` | ❌ | `mean` | `mean` `sum` `min` `max` `count` `last` | 聚合函数 |
| `fields` | query | `string` | ❌ | 数值字段自动探测 | — | 限定字段（逗号分隔） |
| `line` | query | `string` | ❌ | `seat_line` | — | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "device_id": "FS02",
  "device_name": "坐垫机器人焊接工作站",
  "start": "-1h",
  "end": "now",
  "window": "5m",
  "fn": "mean",
  "fallback_numeric_fields": ["cycle_time_s", "ng_count", "output_count", "robot_joint_temp_c", "robot_power_kw", "robot_speed_percent", "sequence", "shield_gas_flow_l_min", "spot_count", "weld_current_a", "weld_time_s", "weld_voltage_v", "wire_feed_speed_mm_s"],
  "count": 62,
  "records": [
    {
      "result": "_result",
      "table": 0,
      "_time": "2026-08-02T16:30:00Z",
      "_value": 85.2204,
      "_field": "weld_current_a",
      "_measurement": "FS02"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `fallback_numeric_fields` | `array?` | 当未指定 `fields` 且聚合含字符串字段（如 `datetime`）失败时，自动降级为仅数值字段聚合；此字段列出实际使用的数值字段；指定了 `fields` 时为 `null` |
| `count` | `int` | 聚合结果记录数 |
| `records[]._time` | `string` | 窗口起始时间（对齐到窗口边界） |

> **自动降级机制**：数据中混有字符串字段（如 `datetime`）时，直接对全字段 `mean/sum` 会报错。接口会自动探测数值字段后重试（`fallback_numeric_fields` 标识），前端无需额外处理。

#### 测试样例

```bash
# 5 分钟均值（自动降级为数值字段）
curl "http://localhost:8000/api/seat/devices/FS02/aggregate?start=-1h&window=5m&fn=mean"
# 指定字段聚合
curl "http://localhost:8000/api/seat/devices/FS02/aggregate?start=-24h&window=1h&fn=mean&fields=weld_current_a,cycle_time_s"
# 每 10 分钟产出总和
curl "http://localhost:8000/api/seat/devices/FS02/aggregate?start=-24h&window=10m&fn=sum&fields=output_count"
# 最大值
curl "http://localhost:8000/api/seat/devices/FS02/aggregate?start=-1h&window=5m&fn=max&fields=weld_current_a"
# 新产线聚合（ST50 滑轨力 1 小时均值）
curl "http://localhost:8000/api/seat/devices/ST50/aggregate?line=seat_rail&start=-72h&window=1h&fn=mean&fields=push_force_n"
```

---

### 7.6 GET /api/seat/devices/{device_id}/stock

> **物料库存**：查询 A03 原料料架仓储区的当前库存（字段名含 `_stock` 后缀）。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|--------|------|
| `device_id` | path | `string` | ❌ | `A03` | 辅助区 ID（默认 A03） |
| `lookback` | query | `string` | ❌ | `10m` | 回溯窗口 |
| `line` | query | `string` | ❌ | `seat_line` | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — A03 示例

```json
{
  "status": "ok",
  "device_id": "A03",
  "device_name": "原料料架仓储区",
  "lookback": "10m",
  "count": 7,
  "stock": {
    "M01_坐垫散件_stock": 121.0,
    "M02_靠背散件_stock": 103.0,
    "M03_调角器组件_stock": 220.0,
    "M04_标准紧固件_stock": 3877.0,
    "M05_焊接辅料_stock": 89.0,
    "M06_滑轨组件_stock": 234.0,
    "low_stock_alarm": 1.0
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `count` | `int` | 库存字段数量 |
| `stock` | `object` | 键 = 物料库存字段名（`{物料ID}_{名称}_stock`），值 = 库存数量 |
| `stock.low_stock_alarm` | `number` | 低库存报警标志（`1` = 有物料低于安全库存） |

#### 测试样例

```bash
curl http://localhost:8000/api/seat/devices/A03/stock
curl "http://localhost:8000/api/seat/devices/A03/stock?lookback=1h"
```

> ⚠️ **seat_rail 产线无 A03 仓储区**：`?line=seat_rail` 下该接口返回空库存，`low_stock_alarm` 恒为 `null`（详见 3.5）。

---

### 7.7 GET /api/seat/devices/{device_id}/stats

> **统计指标**：单设备实时统计，含累计产出、累计不良、不良率、WIP、OEE 及低库存报警。
> 设备 ID（`EQxx` / `EQ-Rxx`）自动展开到其安装工位，返回 `stations` 明细 + `summary` 汇总；
> 工位/辅助区 ID（`FSxx` / `Axx` / `STxx` / `RA01`）返回单工位统计。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|--------|------|
| `device_id` | path | `string` | ✅ | — | 设备/工位/辅助区 ID（如 `FS02`、`EQ01`、`A03`；新产线如 `ST50`、`EQ-R50`、`RA01`） |
| `lookback` | query | `string` | ❌ | `1h` | 统计回溯窗口（`5m`/`30m`/`1h`/`8h`/`24h`，用于可用率/节拍均值） |
| `line` | query | `string` | ❌ | `seat_line` | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200) — 工位 FS02 示例

```json
{
  "status": "ok",
  "data": {
    "device_id": "FS02",
    "device_name": "坐垫机器人焊接工作站",
    "generated_at": "2026-08-05T12:26:12.062155+00:00",
    "lookback": "1h",
    "realtime": {
      "cycle_time_s": 89.0,
      "weld_current_a": 256.5,
      "weld_voltage_v": 23.8,
      "output_count": 92078.0,
      "ng_count": 0.0,
      "status": "RUNNING",
      "alarm_code": 0
    },
    "latest_time": "2026-08-05 12:20:56.744896+00:00",
    "stats": {
      "total_output": 92078,
      "total_ng": 0,
      "ng_rate_pct": 0.0,
      "wip": 0,
      "oee_pct": 96.4,
      "availability_pct": 96.4,
      "performance_pct": 100.0,
      "quality_pct": 100.0,
      "cycle_time_s": 85.4,
      "low_stock_alarm": 0.0
    }
  }
}
```

#### 响应 (200) — 设备 EQ01 示例（展开到工位）

```json
{
  "status": "ok",
  "data": {
    "device_id": "EQ01",
    "device_name": "机器人焊接机器人01",
    "generated_at": "2026-08-05T12:26:12.062155+00:00",
    "lookback": "1h",
    "is_equipment": true,
    "stations": [
      { "device_id": "FS02", "device_name": "坐垫机器人焊接工作站", "stats": { "...": "同单工位结构" } },
      { "device_id": "FS05", "device_name": "靠背机器人焊接工作站", "stats": { "...": "..." } },
      { "device_id": "FS07", "device_name": "调角器焊接工作站", "stats": { "...": "..." } }
    ],
    "summary": {
      "total_output": 276252,
      "total_ng": 0,
      "ng_rate_pct": 0.0,
      "wip": 0,
      "oee_pct": 96.6,
      "availability_pct": 96.5,
      "performance_pct": 100.0,
      "quality_pct": 100.0,
      "cycle_time_s": 82.8,
      "low_stock_alarm": 0.0
    }
  }
}
```

#### `stats` 字段说明

| 字段 | 类型 | 说明 |
|------|------|------|
| `total_output` | `int \| null` | 累计产出（工位累计字段最新值；检测工位 = ok_count + ng_count） |
| `total_ng` | `int \| null` | 累计不良（`ng_count` 最新值；无该字段的工位为 `null`） |
| `ng_rate_pct` | `number \| null` | 不良率 = 不良 ÷ 产出 × 100% |
| `wip` | `int` | 在制 = 上游工艺工位产出 − 本工位产出（≥0；无上游为 0） |
| `oee_pct` | `number \| null` | OEE = 可用率 × 性能率 × 良品率 ÷ 10000（任一缺失为 `null`） |
| `availability_pct` | `number \| null` | 可用率 = 窗口内 `status=="RUNNING"` 或 `alarm_code==0` 记录占比 × 100% |
| `performance_pct` | `number \| null` | 性能率 = 节拍时间 ÷ 平均节拍 × 100%（上限 100%） |
| `quality_pct` | `number \| null` | 良品率 = (产出 − 不良) ÷ 产出 × 100% |
| `cycle_time_s` | `number \| null` | 窗口内平均节拍（秒） |
| `low_stock_alarm` | `number \| null` | A03 低库存报警（`1` = 有物料低于安全库存，`0` = 正常） |

> **注意**：`null` 表示该工位无对应数据源字段（如检测工位无 `ng_count`），
> 前端应显示 "—" 而非 0，避免误导。

#### 测试样例

```bash
curl "http://localhost:8000/api/seat/devices/FS02/stats?lookback=1h"
curl "http://localhost:8000/api/seat/devices/EQ01/stats?lookback=5m"
# 新产线统计（ST50 滑轨力检测，产出口径=ok_count）
curl "http://localhost:8000/api/seat/devices/ST50/stats?line=seat_rail"
# 新产线设备展开（EQ-R50 自动汇总到 ST50）
curl "http://localhost:8000/api/seat/devices/EQ-R50/stats?line=seat_rail"
```

---

### 7.8 GET /api/seat/line/stats

> **整线统计总览**：一次请求返回主工艺流工位统计 + 整线合计 + 辅助区统计，
> 适合产线实时看板轮询。默认产线返回 FS01-FS11 + A01-A03；`?line=seat_rail` 返回 ST00-ST90 + RA01。

#### 参数

| 参数 | 位置 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|--------|------|
| `lookback` | query | `string` | ❌ | `1h` | 统计回溯窗口（`5m`/`30m`/`1h`/`8h`/`24h`） |
| `line` | query | `string` | ❌ | `seat_line` | 产线：`seat_line`（默认）/ `seat_rail` |

#### 响应 (200)

```json
{
  "status": "ok",
  "data": {
    "status": "ok",
    "generated_at": "2026-08-05T12:26:12.062155+00:00",
    "lookback": "1h",
    "line": {
      "total_output": 1011553,
      "total_ng": 9176,
      "ng_rate_pct": 0.9,
      "wip": 1443,
      "oee_pct": 96.6,
      "availability_pct": 98.2,
      "performance_pct": 100.0,
      "quality_pct": 98.0,
      "cycle_time_s": 76.5,
      "low_stock_alarm": 0.0
    },
    "stations": [
      {
        "device_id": "FS01",
        "device_name": "坐垫散件上料预定位工位",
        "stats": { "total_output": 92110, "total_ng": null, "ng_rate_pct": null, "wip": 0, "oee_pct": null, "...": "同 7.7 stats 结构" }
      }
    ],
    "auxiliary": [
      {
        "device_id": "A03",
        "device_name": "原料料架仓储区",
        "stats": { "total_output": null, "total_ng": null, "ng_rate_pct": null, "wip": 0, "oee_pct": null, "low_stock_alarm": 1.0, "...": "同 7.7 stats 结构" }
      }
    ]
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `line` | `object` | 整线合计：产出/不良为各工位求和，百分比指标为加权汇总（同 `summary` 结构） |
| `stations` | `array` | FS01-FS11 各工位统计（每项含 `device_id`/`device_name`/`stats`） |
| `auxiliary` | `array` | A01-A03 辅助区统计（A03 主要看 `low_stock_alarm` 与库存） |

#### 测试样例

```bash
curl "http://localhost:8000/api/seat/line/stats?lookback=1h"
# 新产线整线总览（ST00-ST90 共 10 工位 + RA01 辅助区）
curl "http://localhost:8000/api/seat/line/stats?line=seat_rail"
```

---

## 8. 错误码说明

| 状态码 | 场景 | 响应体示例 |
|--------|------|-----------|
| `400` | 参数非法（如不支持的聚合函数） | `{"detail": "不支持的聚合函数: avg，可选: ['count', 'last', 'max', 'mean', 'min', 'sum']"}` |
| `400` | 未知产线（`line` 不在可选范围） | `{"detail": "未知产线 'xxx'，可选: ['seat_line', 'seat_rail']"}` |
| `404` | 未知设备 ID | `{"detail": "未知设备 ID: 'XX99'（标准化: 'XX99'）。 已知工位: [...], 已知设备: [...]"}` |
| `422` | 缺少必填参数 / 类型错误 / 约束越界 | `{"detail": [{"type": "missing", "loc": ["query", "ids"], "msg": "Field required"}]}` |
| `502` | InfluxDB 连接失败 / 查询执行失败 | `{"detail": "查询执行失败: ..."}` |
| `500` | 服务端异常（如拓扑数据读取失败） | `{"detail": "拓扑数据读取失败: ..."}` |

---

## 9. 前端集成示例

### 9.1 设备详情页 — 一键加载（摘要 + 上下游 + 库存）

```javascript
// 设备详情页：输入设备号，加载综合信息
async function loadDevicePage(deviceId) {
  const base = 'http://localhost:8000/api/seat';
  const [summary, neighbors, stock] = await Promise.all([
    fetch(`${base}/devices/${deviceId}`).then(r => r.json()),
    fetch(`${base}/topology/${deviceId}/neighbors`).then(r => r.json()),
    fetch(`${base}/devices/${deviceId}/stock`).then(r => r.json()),
  ]);

  // 渲染设备名 & 最新状态
  const s = summary.data;
  renderHeader(s.device_name, s.topology.name);
  renderLatest(s.latest);

  // 上下游导航
  renderFlow(neighbors.data.upstream, '← 上游', neighbors.data.downstream, '下游 →');

  // 库存面板（仅辅助区有数据）
  if (stock.stock && Object.keys(stock.stock).length > 0) {
    renderStock(stock.stock);
  }
}
```

### 9.2 设备趋势图 — 窗口聚合数据

```javascript
// 焊接电流 5 分钟均值趋势（折线图数据）
async function loadTrend(deviceId, hours = 24) {
  const res = await fetch(
    `http://localhost:8000/api/seat/devices/${deviceId}/aggregate` +
    `?start=-${hours}h&window=5m&fn=mean&fields=weld_current_a`
  );
  const body = await res.json();
  if (body.status !== 'ok') throw new Error(body.detail);

  // [{ time: '16:30', value: 85.22 }, ...]
  return body.records.map(r => ({
    time: new Date(r._time).toLocaleTimeString('zh-CN', { hour12: false }),
    value: r._value,
  }));
}
```

### 9.3 产线拓扑图 — 全量拓扑

```javascript
// 用全量拓扑构建 ECharts 关系图
async function loadTopologyGraph() {
  const { status, nodes, edges } = await fetch(
    'http://localhost:8000/api/seat/topology'
  ).then(r => r.json());
  if (status !== 'ok') return;

  const nodesMap = { ...nodes.stations, ...nodes.auxiliary, ...nodes.equipment };
  const graph = {
    nodes: Object.entries(nodesMap).map(([id, info]) => ({
      id, name: `${id}\n${info.name}`
    })),
    links: edges.process_flow.map(e => ({ source: e.from, target: e.to })),
  };
  renderECharts(graph); // 传入 echarts 实例
}
```

### 9.4 用 axios 批量对比上下游设备

```javascript
// 设备异常排查：对比 FS06 与上下游设备最近数据
async function compareWithNeighbors(deviceId) {
  const { data } = await axios.get(
    `http://localhost:8000/api/seat/topology/${deviceId}/neighbors`
  );
  const all = [deviceId, ...data.data.upstream, ...data.data.downstream];
  const { data: batch } = await axios.get(
    `http://localhost:8000/api/seat/devices/batch`,
    { params: { ids: all.join(','), start: '-1h', limit: 200 } }
  );
  return batch.data; // { FS05: {...}, FS06: {...}, FS07: {...} }
}
```

---

## 10. 附录：主要工位关键字段说明

| 字段 | 类型 | 说明 |
|------|------|------|
| `weld_current_a` | `float` | 焊接电流 (A) |
| `weld_voltage_v` | `float` | 焊接电压 (V) |
| `wire_feed_speed_mm_s` | `float` | 送丝速度 (mm/s) |
| `shield_gas_flow_l_min` | `float` | 保护气流量 (L/min) |
| `weld_time_s` | `float` | 焊接时间 (s) |
| `spot_count` | `float` | 焊点数量 |
| `robot_joint_temp_c` | `float` | 机器人关节温度 (℃) |
| `robot_power_kw` | `float` | 机器人功率 (kW) |
| `robot_speed_percent` | `float` | 机器人运行速度 (%) |
| `press_force_kn` | `float` | 压装压力 (kN) |
| `press_displacement_mm` | `float` | 压装位移 (mm) |
| `recliner_torque_nm` | `float` | 调角器扭矩 (N·m) |
| `cycle_time_s` | `float` | 节拍时间 (s) |
| `output_count` | `float` | 累计产出数量 |
| `ng_count` | `float` | 累计不良数量 |
| `low_stock_alarm` | `float` | 低库存报警标志 (0/1) |
| `datetime` | `string` | 数据时间戳（字符串字段，不可用于数值聚合） |

---

## 11. 统计指标轮询示例（实时看板）

> 实时看板推荐使用 **HTTP 轮询**（3~5 秒间隔），比 WebSocket 更简单可靠、易于水平扩展。
> 轻量接口（`/stats`、`/line/stats`）由后端从 InfluxDB 实时计算，前端只需定时拉取并渲染。

### 11.1 产线总览看板（整线 KPI 轮询）

```javascript
// 每 5 秒刷新整线总览（累计产出 / 不良率 / WIP / OEE / 低库存报警）
const BASE = 'http://localhost:8000/api/seat';

async function fetchLineStats() {
  const res = await fetch(`${BASE}/line/stats?lookback=1h`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = await res.json();
  if (body.status !== 'ok') throw new Error(body.detail);
  return body.data;
}

// 渲染整线 KPI 卡片
function renderLineKpi(d) {
  const line = d.line;
  setText('#kpi-output', line.total_output?.toLocaleString() ?? '—');
  setText('#kpi-ng-rate', line.ng_rate_pct != null ? `${line.ng_rate_pct}%` : '—');
  setText('#kpi-wip', line.wip?.toLocaleString() ?? '—');
  setText('#kpi-oee', line.oee_pct != null ? `${line.oee_pct}%` : '—');
  setText('#kpi-cycle', line.cycle_time_s != null ? `${line.cycle_time_s}s` : '—');
  // 低库存报警高亮
  const alarm = document.querySelector('#kpi-stock-alarm');
  alarm.textContent = line.low_stock_alarm ? '⚠ 低库存' : '正常';
  alarm.className = line.low_stock_alarm ? 'badge badge-danger' : 'badge badge-success';
}

// 启动轮询（组件卸载时记得 clearInterval）
const lineTimer = setInterval(async () => {
  try { renderLineKpi(await fetchLineStats()); } catch (e) { console.warn(e); }
}, 5000);
```

### 11.2 单设备详情卡片（OEE / 不良率 / WIP）

```javascript
// 每 3 秒刷新指定设备统计（工位 FS02 或设备 EQ01 均可）
async function fetchDeviceStats(deviceId) {
  const res = await fetch(`${BASE}/devices/${deviceId}/stats?lookback=1h`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = await res.json();
  if (body.status !== 'ok') throw new Error(body.detail);
  return body.data;
}

function renderDeviceStats(d) {
  const s = d.is_equipment ? d.summary : d.stats; // 设备展开取 summary
  setText('#dev-oee', s.oee_pct != null ? `${s.oee_pct}%` : '—');
  setText('#dev-avail', s.availability_pct != null ? `${s.availability_pct}%` : '—');
  setText('#dev-perf', s.performance_pct != null ? `${s.performance_pct}%` : '—');
  setText('#dev-qual', s.quality_pct != null ? `${s.quality_pct}%` : '—');
  setText('#dev-ng-rate', s.ng_rate_pct != null ? `${s.ng_rate_pct}%` : '—');
  setText('#dev-wip', s.wip != null ? s.wip.toLocaleString() : '—');
  setText('#dev-cycle', s.cycle_time_s != null ? `${s.cycle_time_s}s` : '—');
  // 设备展开时展示各工位明细
  if (d.is_equipment && d.stations) {
    renderStationTable(d.stations); // 每行: 工位 | 产出 | 不良率 | WIP | OEE
  }
}

const devTimer = setInterval(async () => {
  try { renderDeviceStats(await fetchDeviceStats('EQ01')); } catch (e) { console.warn(e); }
}, 3000);
```

### 11.3 单工位实时参数 + 统计组合

```javascript
// 大屏单工位面板：最新实时参数（/latest 轻量） + 统计指标（/stats）
async function loadStationPanel(deviceId) {
  const [latest, stats] = await Promise.all([
    fetch(`${BASE}/devices/${deviceId}/latest?lookback=5m`).then(r => r.json()),
    fetch(`${BASE}/devices/${deviceId}/stats?lookback=1h`).then(r => r.json()),
  ]);
  // latest.records → { _field, _value, _time, status, alarm_code } 列表
  // stats.data.stats → 统计指标
  const l = Object.fromEntries(latest.records.map(r => [r._field, r._value]));
  renderRealtimeParams(l);   // 电流/电压/节拍等实时参数
  renderStats(stats.data.stats); // OEE/不良率/WIP
}
```

### 11.4 轮询最佳实践

| 场景 | 推荐接口 | 间隔 | 说明 |
|------|----------|------|------|
| 产线总览大屏 | `/line/stats` | 5s | 整线 KPI 一次拉齐，避免 N 次请求 |
| 单设备详情 | `/devices/{id}/stats` | 3~5s | 设备展开（EQxx）自动汇总 |
| 实时参数面板 | `/devices/{id}/latest` | 3s | 轻量，仅最新一条 |
| 趋势曲线 | `/devices/{id}/aggregate` | 30~60s | 5m 窗口聚合，数据变化慢 |
| 物料库存 | `/devices/A03/stock` | 10~30s | 库存变化慢 |

- **页面隐藏时暂停轮询**：`document.visibilitychange` 时 `clearInterval`，恢复可见再启动，节省服务端查询。
- **请求失败降级**：轮询回调内 `try/catch`，失败保留上一次渲染，不弹错打断大屏。
- **`null` 语义**：字段为 `null` 表示数据源缺失，渲染为 `—`，切勿当成 0。
- **设备展开成本**：`EQxx/stats` 会并发查询多个工位，看板默认用 `FSxx` 或 `/line/stats` 更省资源。
- **多产线**：所有轮询 URL 追加 `?line=`（如 `?line=seat_rail`）即可切换看板数据源；切换时先 `clearInterval` 旧定时器再重建。

---

## 12. 多产线 API 使用示例（seat_rail）

> 本节以第二排座椅骨架装配线（`seat_rail`）为例，演示完整调用链。所有请求仅比默认产线多一个 `line=seat_rail` 参数。

### 12.1 一键切换示例（前端）

```javascript
// 产线切换器：选中后把 line 拼到所有请求
let CURRENT_LINE = 'seat_line'; // 'seat_line' | 'seat_rail'

async function api(path, params = {}) {
  const qs = new URLSearchParams({ line: CURRENT_LINE, ...params });
  const res = await fetch(`http://localhost:8000/api/seat${path}?${qs}`);
  if (!res.ok) throw new Error((await res.json()).detail);
  return res.json();
}

// 切换产线后刷新整线看板
async function switchLine(line) {
  CURRENT_LINE = line;
  const [topo, lineStats, devices] = await Promise.all([
    api('/topology'),
    api('/line/stats', { lookback: '1h' }),
    api('/devices', { category: 'station' }),
  ]);
  renderTopology(topo);       // 节点/边自动来自 seat_rail_topology.json
  renderLineKpi(lineStats);   // bucket 自动切换 seat_rail_line_data
  renderStationPicker(devices); // ST00-ST90 下拉
}
```

### 12.2 完整 curl 调用链

```bash
# ① 拓扑（含 bucket 元信息: seat_rail_line_data, takt_time_s=218）
curl "http://localhost:8000/api/seat/topology?line=seat_rail"

# ② 工位清单
curl "http://localhost:8000/api/seat/devices?line=seat_rail&category=station"

# ③ 单设备拓扑摘要（上下游/关键字段）
curl "http://localhost:8000/api/seat/topology/ST50?line=seat_rail"

# ④ 原始时序数据（mock 为历史写入，用大窗口）
curl "http://localhost:8000/api/seat/devices/ST50/data?line=seat_rail&start=-72h&fields=push_force_n"

# ⑤ 单工位统计（产出口径 ok_count；low_stock_alarm 恒为 null）
curl "http://localhost:8000/api/seat/devices/ST50/stats?line=seat_rail"

# ⑥ 整线统计（10 工位 + RA01）
curl "http://localhost:8000/api/seat/line/stats?line=seat_rail"

# ⑦ 批量对比上下游
curl "http://localhost:8000/api/seat/devices/batch?ids=ST40,ST50,ST60&line=seat_rail&start=-72h"
```

### 12.3 常见错误排查

| 现象 | 原因 | 解决 |
|------|------|------|
| `404 未知设备 ID: 'ST50'` | 未带 `line`，默认查 `seat_line` 产线 | 追加 `?line=seat_rail` |
| `400 未知产线 'xxx'` | `line` 拼写错误 | 使用 `seat_line` / `seat_rail` |
| 数据接口返回空记录 | mock 数据写入时间较早，5m/10m 窗口无数据 | 使用大窗口如 `start=-72h`、`lookback=24h`、`window_sec=86400` |
| `low_stock_alarm: null` | 新产线无 A03 原料料架仓储区 | 属正常现象，前端渲染为 `—` |
| `bucket` 混线 | 阈值规则创建时未指定 bucket | 见 `threshold_alarm_api.md` §5.1（bucket 字段） |

---

## 接口返回字段丰富（Phase 3，2026-08）

> 全部为**纯新增字段**，既有字段与结构不变（`devices` 键、`data` 结构均保持原样）。

### 产线域 /api/seat
- `GET /devices`：根级新增 `summary`（`by_category` 分类计数、`n_categories`）。
- `GET /devices/{device_id}/latest`：新增 `latest_values`（字段名→最新值）、`latest_time`、`run_status`（RUNNING/ALARM/WAITING/IDLE/UNKNOWN）、`run_status_label`、`alarm_code`、`n_fields`。
- `GET /devices/{device_id}/data`：新增 `field_summary`（数值字段的 `count`/`min`/`max`/`sum`/`mean`）、`n_fields`（字符串字段不参与统计）。
- `GET /line/stats`：根级新增 `meta`（`takt_time_s`/`target_daily_output`/`target_annual_output`/`working_days_per_year`）、`station_count`、`auxiliary_count`、`n_alarm_stations`。

### 质量域 /api/quality
- `GET /specifications`：根级新增 `summary`（`n_devices`/`n_metrics`/`enabled_count`）、`generated_at`。
- `GET /capability/dashboard`：新增 `avg_cpk`/`min_cpk`/`max_cpk`/`worst_items`（CPK 最低 3 项）、`generated_at`。
- `GET /overview`：`summary` 新增 `worst_devices`（TOP3 低 CPK 设备）、`red_device_count`。
- `GET /line/health`：每设备新增 `n_metrics`/`n_violations`；`summary` 新增 `device_tier_counts`、`n_devices_with_violations`。
- `GET /spc/alarms`：每行新增 `tier_label`；根级新增 `summary`（`by_tier`/`by_severity`/`unacknowledged`，页内口径）。
- `GET /alarms/unified`：根级新增 `summary`（`by_source`/`by_severity`/`by_tier`/`unacknowledged`/`n_devices`）、`generated_at`。
- `GET /summary`：新增 `min_cpk`/`max_cpk`/`worst_device_id`/`worst_metric_field`/`n_unqualified`/`n_excellent`/`generated_at`。
