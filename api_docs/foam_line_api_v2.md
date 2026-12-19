# 延锋座椅发泡线 API 接口文档（foam_line）

> **版本**: v2.0（权威完整版，替代 v1.0 简版）
> **更新日期**: 2026-08-21
> **Base URL**: `http://<host>:8000`
> **适用产线**: 延锋座椅发泡线（HK1/HK2 高压发泡机 + LOOP 干部环形线 40 模架）
> **接口前缀**: `/api/foam/*`（免 line 参数）；`/api/seat/*` 系列支持 `?line=foam_line`
> **数据源**: InfluxDB bucket `foam_line_data`（measurement = 设备号 HK1 / HK2 / LOOP）
> **产线参数**: 线节拍 TAKT = 22.5s（HK1/HK2 交替浇筑，单机 45s）；目标产量 2,850 件/日、712,500 件/年（250 工作日）
> **交互式文档**: `http://<host>:8000/docs`（FastAPI Swagger UI）

---

## 目录

1. [接口总览](#1-接口总览)
2. [通用约定](#2-通用约定)
3. [拓扑 API](#3-拓扑-api)
   - 3.1 [全量拓扑 `GET /api/foam/topology`](#31-全量拓扑-get-apifoamtopology)
   - 3.2 [设备清单 `GET /api/foam/devices`](#32-设备清单-get-apifoamdevices)
   - 3.3 [座椅线拓扑兼容入口 `GET /api/seat/topology?line=foam_line`](#33-座椅线拓扑兼容入口)
4. [整线总览 `GET /api/foam/overview`](#4-整线总览-get-apifoamoverview)
5. [时序数据 API](#5-时序数据-api)
   - 5.1 [设备最新状态 `GET /api/foam/devices/{device_id}/latest`](#51-设备最新状态)
   - 5.2 [时间范围原始数据 `GET /api/foam/devices/{device_id}/data`](#52-时间范围原始数据)
6. [产线专项 API](#6-产线专项-api)
   - 6.1 [模具温度 `GET /api/foam/molds/temps`](#61-模具温度)
   - 6.2 [浇筑重量偏差 `GET /api/foam/pouring/weight-deviation`](#62-浇筑重量偏差)
   - 6.3 [混合头温度 `GET /api/foam/mixhead/temps`](#63-混合头温度)
   - 6.4 [报警总览 `GET /api/foam/alarms`](#64-报警总览)
7. [整线统计 `GET /api/foam/stats`](#7-整线统计-get-apifoamstats)
8. [错误码](#8-错误码)
9. [测试样例](#9-测试样例)
10. [附录](#10-附录)
    - 10.1 设备/字段/报警码速查
    - 10.2 Tag 与 Field 存储规范
    - 10.3 注意事项

---

## 1. 接口总览

| # | 方法 | 路径 | 说明 |
|---|------|------|------|
| 1 | GET | `/api/foam/topology` | 全量拓扑（节点/边/有效 ID） |
| 2 | GET | `/api/foam/devices` | 设备/物料/产品清单（类别/关键字/字段过滤） |
| 3 | GET | `/api/foam/overview` | 整线总览（浇筑计数/产出/空浇率/重量偏差/混合头温度/报警） |
| 4 | GET | `/api/foam/devices/{device_id}/latest` | 设备最新状态（含运行状态归一化） |
| 5 | GET | `/api/foam/devices/{device_id}/data` | 时间范围原始数据（含字段统计） |
| 6 | GET | `/api/foam/molds/temps` | 模具温度（LOOP 40 模架设定/实际） |
| 7 | GET | `/api/foam/pouring/weight-deviation` | 浇筑重量偏差统计（HK1/HK2） |
| 8 | GET | `/api/foam/mixhead/temps` | 混合头温度（HK1/HK2 ISO/POLY 6 测点） |
| 9 | GET | `/api/foam/alarms` | 报警总览（当前状态 + 窗口内报警次数） |
| 10 | GET | `/api/foam/stats` | 整线统计总览（复用 SeatStatsCalculator） |
| 11 | GET | `/api/seat/topology?line=foam_line` | 座椅线统一拓扑入口（兼容查询发泡线） |

---

## 2. 通用约定

### 2.1 响应信封

所有成功响应 HTTP 200，JSON 顶层含 `"status": "ok"`（`/api/foam/stats` 除外，其顶层为统计字段）。错误时返回 FastAPI 标准错误体：

```json
{"detail": "未知设备 ID: 'XXX'（标准化: 'XXX'）。 已在产线 [...] 中全部查找，均未找到，请确认设备编号是否正确"}
```

### 2.2 时间参数格式

| 参数 | 格式 | 说明 |
|------|------|------|
| `lookback` | 如 `5m` / `1h` / `8h` / `24h` / `48h` | 回溯窗口，内部转换为 Flux `range(start: -{lookback})` |
| `start` | 如 `-24h` 或 RFC3339 `2026-08-21T00:00:00Z` | InfluxDB 起始时间（相对或绝对） |
| `end` | 同 `start`；缺省 = now；空串归一化为 now | InfluxDB 结束时间 |

响应中的时间戳（`_time` / `latest_time`）为 RFC3339 格式，例如
`2026-08-21 00:00:14.500000+00:00`。

### 2.3 设备 ID 与产线

- 本线三台采集设备：`HK1`（高压发泡机1，10.100.100.71）、`HK2`（高压发泡机2，10.100.100.72）、`LOOP`（干部环形线，10.100.100.100）。
- `{device_id}` 路径参数大小写不敏感，会自动归一化；未知设备先在 foam_line 解析，失败后**自动跨产线**（seat_line/seat_rail）解析，全部未命中返回 404。

### 2.4 数据一致性口径

- `HK1.pour_count + HK2.pour_count ≥ LOOP.parts_out`（空浇件不计产出）。
- `overview` 的 `total_pours = hk1_pour_count + hk2_pour_count`。
- InfluxDB `last()` 按 tag 组合返回多条序列，路由层已统一按 `_time` 取**每字段时间最新**记录（v2.0 修复了 v1.0 的"系列首条"缺陷）。

---

## 3. 拓扑 API

### 3.1 全量拓扑 `GET /api/foam/topology`

**功能**: 返回发泡线知识图谱原始拓扑：节点、关系边、有效 ID 列表。

**输入参数**: 无。

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `meta` | object | 产线元信息，见下表 |
| `nodes` | object | 按类别分组的节点映射，见下表 |
| `edges` | object | 按关系类型分组的有向边列表 |
| `eq_to_stations` | object | 设备→工位映射 |
| `station_to_eq` | object | 工位→设备映射 |
| `valid_station_ids` | array[string] | 有效工位 ID：`["LOOP"]` |
| `valid_equipment_ids` | array[string] | 有效设备 ID：`["HK1","HK2","POUR1","POUR2","WAX1"]` |
| `valid_material_ids` | array[string] | 有效物料 ID：`["M-ISO","M-POLY","M-WAX"]` |
| `valid_product_ids` | array[string] | 有效产品 ID：`["P-F01","P-F02"]` |
| `valid_error_ids` | array[string] | 有效缺陷 ID：`["ERR-F1","ERR-F2","ERR-F3"]` |

**`meta` 字段**:

| 字段 | 类型 | 值/说明 |
|------|------|---------|
| `description` | string | 拓扑描述 |
| `version` | string | 拓扑版本 `"1.0"` |
| `generated_from` | string | 数据来源说明 |
| `date` | string | 生成日期 `"2026-08-21"` |
| `takt_time_s` | number | 线节拍 `22.5` |
| `bucket` | string | InfluxDB bucket `"foam_line_data"` |
| `measurement_prefix` | string | `"foam_line"` |
| `target_daily_output` | integer | 目标日产量 `2850` |
| `target_annual_output` | integer | 目标年产量 `712500` |
| `working_days_per_year` | integer | 年工作日 `250` |

**`nodes` 分组**:

| 分组键 | 内容 |
|--------|------|
| `materials` | `M-ISO` ISO 异氰酸酯原料 / `M-POLY` POLY 聚醚多元醇原料 / `M-WAX` 脱模剂 |
| `stations` | `LOOP` 干部环形线（type=loop_conveyor, measurement=LOOP, mqtt_topic=foam_line/LOOP/mold_temp） |
| `auxiliary` | （空对象） |
| `products` | `P-F01` 发泡坐垫 / `P-F02` 发泡靠背 |
| `equipment` | `HK1`/`HK2`（type=foam_machine，含 ip_address）、`POUR1`/`POUR2` 浇筑机器人、`WAX1` 脱模剂机器人（type=robot） |
| `errors` | `ERR-F1` 温度超差件 / `ERR-F2` 重量偏差件 / `ERR-F3` 空浇废品 |

**`edges` 关系类型**: `material_supply`（原料供给）、`material_input`（投入设备）、`process_flow`（POUR1/POUR2→LOOP 浇筑入模）、`production_output`（LOOP→成品）、`equipment_mount`（搭载设备）、`defect_production`（LOOP→缺陷品）、`defect_flow`、`rework_return`。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/topology"
```

**响应示例**（截取）:

```json
{
  "status": "ok",
  "meta": {
    "description": "延锋座椅发泡线知识图谱拓扑结构（可程序化遍历）",
    "version": "1.0",
    "date": "2026-08-21",
    "takt_time_s": 22.5,
    "bucket": "foam_line_data",
    "target_daily_output": 2850,
    "target_annual_output": 712500,
    "working_days_per_year": 250
  },
  "nodes": {
    "materials": {"M-ISO": {"name": "ISO 异氰酸酯原料", "category": "material"}},
    "stations": {"LOOP": {"name": "干部环形线", "type": "loop_conveyor", "measurement": "LOOP", "mqtt_topic": "foam_line/LOOP/mold_temp"}},
    "equipment": {"HK1": {"name": "高压发泡机1", "type": "foam_machine", "measurement": "HK1", "mqtt_topic": "foam_line/HK1/pouring", "ip_address": "10.100.100.71"}}
  },
  "valid_station_ids": ["LOOP"],
  "valid_equipment_ids": ["HK1", "HK2", "POUR1", "POUR2", "WAX1"]
}
```

---

### 3.2 设备清单 `GET /api/foam/devices`

**功能**: 获取全部 14 个节点（3 物料 + 1 工位 + 5 设备 + 2 产品 + 3 缺陷）的清单，支持类别过滤、关键字模糊搜索、返回字段选择。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 约束/说明 |
|------|------|------|------|------|-----------|
| `category` | query | string | 否 | 无（全部） | 类别，逗号分隔可多选。别名: `station(s)/equipment/device(s)/auxiliary/aux/area/material(s)/product(s)/error(s)/defect` |
| `fields` | query | string | 否 | `id,name` | 逗号分隔，白名单: `id/name/category/type/measurement/mqtt_topic` |
| `keyword` | query | string | 否 | 无 | 按设备号(ID)或名称模糊过滤，大小写不敏感 |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `count` | integer | 过滤后的节点数（全量=14） |
| `devices` | array[object] | 节点列表，元素字段由 `fields` 参数决定 |
| `summary.by_category` | object | 各非空类别节点计数（如 `{"materials":3,"stations":1,"products":2,"equipment":5,"errors":3}`） |
| `summary.n_categories` | integer | 非空类别数 |

**节点元素字段**（按 `fields` 选择返回）:

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 节点 ID（如 HK1、M-ISO） |
| `name` | string | 中文名称（如 高压发泡机1） |
| `category` | string | 所属类别（materials/stations/products/equipment/errors） |
| `type` | string | 节点类型（如 foam_machine/robot/loop_conveyor） |
| `measurement` | string/null | InfluxDB measurement（仅 HK1/HK2/LOOP 有） |
| `mqtt_topic` | string/null | MQTT 主题（仅 HK1/HK2/LOOP 有） |

**错误**: 未知类别/未知字段 → 400。

**测试样例**:

```bash
# 全部节点
curl "http://localhost:8000/api/foam/devices"
# 仅设备类别
curl "http://localhost:8000/api/foam/devices?category=equipment"
# 关键字模糊搜索
curl "http://localhost:8000/api/foam/devices?keyword=发泡"
# 选择字段
curl "http://localhost:8000/api/foam/devices?fields=id,name,measurement,mqtt_topic&category=equipment"
```

**响应示例**:

```json
{
  "status": "ok",
  "count": 14,
  "devices": [
    {"id": "M-ISO", "name": "ISO 异氰酸酯原料"},
    {"id": "HK1", "name": "高压发泡机1"}
  ],
  "summary": {
    "by_category": {"materials": 3, "stations": 1, "products": 2, "equipment": 5, "errors": 3},
    "n_categories": 5
  }
}
```

---

### 3.3 座椅线拓扑兼容入口

**接口**: `GET /api/seat/topology?line=foam_line`

**功能**: 座椅产线统一拓扑接口，通过 `line=foam_line` 读取发泡线同一拓扑 JSON。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|------|
| `line` | query | string | 否 | `seat_line` | 产线名：`seat_line` / `seat_rail` / `foam_line` |

**输出字段**: 与 3.1 相同（`status`/`meta`/`nodes`/`edges`/`eq_to_stations`/`station_to_eq`/各类 `valid_*_ids`）。校验要点：`meta.bucket == "foam_line_data"`、`meta.takt_time_s == 22.5`。

**测试样例**:

```bash
curl "http://localhost:8000/api/seat/topology?line=foam_line"
```

---

## 4. 整线总览 `GET /api/foam/overview`

**功能**: 汇总 HK1/HK2/LOOP 三台设备的实时生产/质量/工艺/报警数据。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 约束/说明 |
|------|------|------|------|------|-----------|
| `lookback` | query | string | 否 | `1h` | 回溯窗口，如 `5m/30m/1h/8h/24h/48h`。⚠ 模拟数据从当天 08:00 班次开始，实跑验证请用 `48h` |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `lookback` | string | 回显查询窗口 |
| `latest_time` | string | 三设备最新数据时间（RFC3339） |
| `production.hk1_pour_count` | number/null | HK1 累计浇筑数（时间最新值） |
| `production.hk2_pour_count` | number/null | HK2 累计浇筑数（时间最新值） |
| `production.total_pours` | number/null | 总浇筑数 = hk1 + hk2（任一为 null 则为 null） |
| `production.loop_parts_out` | number/null | LOOP 累计下线件数 |
| `production.total_output_today` | number/null | 当日总产出（LOOP 每日清零字段） |
| `production.empty_pour_count` | integer | 窗口内非计划空浇次数（HK1 `unplanned_empty_pour>0` 计数） |
| `production.empty_pour_slots` | integer | 窗口内 HK1 浇筑槽位数（该信号点记录数） |
| `production.empty_pour_rate_pct` | number/null | 空浇率 % = count/slots×100（round 2 位；slots=0 为 null） |
| `quality.avg_weight_deviation_g.HK1` | number/null | HK1 窗口内重量偏差均值（g，round 3 位） |
| `quality.avg_weight_deviation_g.HK2` | number/null | HK2 窗口内重量偏差均值（g） |
| `quality.mold_temp_exceed_count` | number/null | 模具温度超差计数（LOOP 最新值） |
| `process.hk1_iso_mixhead_temp_c` | number/null | HK1 ISO 混合头温度（°C） |
| `process.hk1_poly_mixhead_temp_c` | number/null | HK1 POLY 混合头温度（°C） |
| `process.hk2_iso_mixhead_temp_c` | number/null | HK2 ISO 混合头温度（°C） |
| `process.hk2_poly_mixhead_temp_c` | number/null | HK2 POLY 混合头温度（°C） |
| `process.loop_line_speed_m_min` | number/null | LOOP 线速度（m/min） |
| `alarms` | array[object] | 三设备当前状态，见下表 |

**`alarms[]` 元素**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `device_id` | string | HK1/HK2/LOOP |
| `name` | string | 设备中文名 |
| `status` | string | `RUNNING`/`ALARM`/`WAITING`/`IDLE`/`UNKNOWN` |
| `status_label` | string | 中文: 运行中/报警/等待/空闲/未知 |
| `alarm_code` | string/int | 当前报警码（`"0.0"`=正常） |

**错误**: InfluxDB 查询失败 → 502。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/overview?lookback=48h"
```

**响应示例**（实跑值，lookback=48h）:

```json
{
  "status": "ok",
  "lookback": "48h",
  "latest_time": "2026-08-21 00:00:15+00:00",
  "production": {
    "hk1_pour_count": 15.0,
    "hk2_pour_count": 13.0,
    "total_pours": 28.0,
    "loop_parts_out": 28.0,
    "total_output_today": 28.0,
    "empty_pour_count": 0,
    "empty_pour_slots": 30,
    "empty_pour_rate_pct": 0.0
  },
  "quality": {
    "avg_weight_deviation_g": {"HK1": -12.6, "HK2": -17.111},
    "mold_temp_exceed_count": 2.0
  },
  "process": {
    "hk1_iso_mixhead_temp_c": 23.7,
    "hk1_poly_mixhead_temp_c": 33.5,
    "hk2_iso_mixhead_temp_c": 23.2,
    "hk2_poly_mixhead_temp_c": 30.3,
    "loop_line_speed_m_min": 11.7
  },
  "alarms": [
    {"device_id": "HK1", "name": "高压发泡机1", "status": "RUNNING", "status_label": "运行中", "alarm_code": "0.0"},
    {"device_id": "HK2", "name": "高压发泡机2", "status": "RUNNING", "status_label": "运行中", "alarm_code": "0.0"},
    {"device_id": "LOOP", "name": "干部环形线", "status": "RUNNING", "status_label": "运行中", "alarm_code": "0.0"}
  ]
}
```

---

## 5. 时序数据 API

### 5.1 设备最新状态 `GET /api/foam/devices/{device_id}/latest`

**功能**: 返回单台设备最新一条实时数据 + 各字段时间最新值 + 运行状态归一化。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 约束/说明 |
|------|------|------|------|------|-----------|
| `device_id` | path | string | 是 | — | `HK1`/`HK2`/`LOOP`（大小写不敏感；跨产线自动解析） |
| `lookback` | query | string | 否 | `5m` | 回溯窗口（⚠ 模拟数据建议 `48h`） |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `device_id` | string | 归一化设备号 |
| `device_name` | string | 设备中文名 |
| `lookback` | string | 回显查询窗口 |
| `count` | integer | 底层 `last()` 返回记录数（= 系列数，含多 tag 组合） |
| `records` | array[object] | 原始 Flux 记录（含 `_field/_value/_time/_measurement` 及全部 tag） |
| `latest_values` | object | 各 field 的**时间最新值**（field→value，排除 status/alarm_code） |
| `latest_time` | string | 最新数据时间 |
| `run_status` | string | `RUNNING`/`ALARM`/`WAITING`/`IDLE`/`UNKNOWN`（归一化） |
| `run_status_label` | string | 中文标签 |
| `alarm_code` | string/int | 当前报警码 |
| `n_fields` | integer | latest_values 字段数 |

**运行状态归一化规则**: `status` tag 不在四态则归为 `UNKNOWN`；若为 `UNKNOWN` 且 `alarm_code` 非空非 0，则提升为 `ALARM`。

**错误**: 未知设备 → 404；查询失败 → 502。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/devices/HK2/latest?lookback=48h"
curl "http://localhost:8000/api/foam/devices/LOOP/latest?lookback=48h"
```

**响应示例**（HK2，截取）:

```json
{
  "status": "ok",
  "device_id": "HK2",
  "device_name": "高压发泡机2",
  "lookback": "48h",
  "count": 150,
  "latest_values": {
    "power_on": 1.0,
    "pour_count": 13.0,
    "weight_deviation_g": -17.2,
    "iso1_mixhead_temp_c": 23.2,
    "poly1_mixhead_temp_c": 30.3
  },
  "latest_time": "2026-08-21 00:00:15+00:00",
  "run_status": "RUNNING",
  "run_status_label": "运行中",
  "alarm_code": "0.0",
  "n_fields": 15
}
```

---

### 5.2 时间范围原始数据 `GET /api/foam/devices/{device_id}/data`

**功能**: 按时间范围查询设备原始时序数据，附逐字段统计（count/min/max/sum/mean）。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 约束/说明 |
|------|------|------|------|------|-----------|
| `device_id` | path | string | 是 | — | `HK1`/`HK2`/`LOOP` |
| `start` | query | string | 否 | `-24h` | 起始时间（InfluxDB 格式：相对 `-24h` 或绝对 RFC3339）；空串归一化为 `-24h` |
| `end` | query | string | 否 | now | 结束时间；空串归一化为 now |
| `fields` | query | string | 否 | 全部 | 逗号分隔字段过滤（如 `pour_count,parts_out`） |
| `limit` | query | integer | 否 | `5000` | 最大记录数，**1 ≤ limit ≤ 100000**（超出报 422） |

⚠ 本端点没有 `lookback` 参数——查询 48 小时窗口请用 `start=-48h`。

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `device_id` | string | 归一化设备号 |
| `device_name` | string | 设备中文名 |
| `start` | string | 回显起始时间 |
| `end` | string | 回显结束时间（缺省为 `"now"`） |
| `count` | integer | 返回记录数（**全局**截断到 limit，含全部 tag 系列） |
| `records` | array[object] | 原始记录: `{result, table, _start, _stop, _time, _value, _field, _measurement, + tags}` |
| `field_summary` | object | `{字段名: {count, min, max, sum, mean}}`（仅数值字段；mean/sum/min/max 均 round 4 位） |
| `n_fields` | integer | field_summary 字段数 |

**错误**: 未知设备 → 404；查询失败 → 502。

**测试样例**:

```bash
# 查询 LOOP 最近 48h 的下线数（限制 5 条）
curl "http://localhost:8000/api/foam/devices/LOOP/data?start=-48h&fields=parts_out&limit=5"
# 查询 HK1 浇筑重量全量记录（取满 limit 用于重算校验）
curl "http://localhost:8000/api/foam/devices/HK1/data?start=-48h&fields=pour_actual_weight_kg&limit=100000"
```

**响应示例**:

```json
{
  "status": "ok",
  "device_id": "LOOP",
  "device_name": "干部环形线",
  "start": "-48h",
  "end": "now",
  "count": 5,
  "records": [
    {
      "result": "_result", "table": 0,
      "_start": "2026-08-19T00:00:00Z", "_stop": "2026-08-21T00:00:00Z",
      "_time": "2026-08-21 00:00:14+00:00", "_value": 28.0,
      "_field": "parts_out", "_measurement": "LOOP",
      "device_id": "LOOP", "device_name": "干部环形线", "status": "RUNNING",
      "alarm_code": "0.0", "shift_no": "A", "part_no": "F-01"
    }
  ],
  "field_summary": {
    "parts_out": {"count": 5, "min": 24.0, "max": 28.0, "sum": 130.0, "mean": 26.0}
  },
  "n_fields": 1
}
```

---

## 6. 产线专项 API

### 6.1 模具温度 `GET /api/foam/molds/temps`

**功能**: 返回 LOOP 干部环形线 40 个模架的设定/实际温度及整线统计。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|------|
| `lookback` | query | string | 否 | `5m` | 回溯窗口（模拟数据建议 `48h`） |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `lookback` | string | 回显窗口 |
| `summary.n_molds` | integer | 模架总数（=40） |
| `summary.mold_temp_exceed_count` | number/null | 模温超差计数（时间最新值） |
| `summary.min_actual_temp_c` | number/null | 实际温度最小值（°C，round 2 位） |
| `summary.max_actual_temp_c` | number/null | 实际温度最大值（°C） |
| `summary.mean_actual_temp_c` | number/null | 实际温度均值（°C） |
| `molds[]` | array[object] | 每模架一条，按 mold_no 升序 |
| `molds[].mold_no` | integer | 模架号 1~40 |
| `molds[].set_temp_c` | number/null | 设定温度（°C，时间最新值） |
| `molds[].actual_temp_c` | number/null | 实际温度（°C，时间最新值） |

**错误**: 查询失败 → 502。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/molds/temps?lookback=48h"
```

**响应示例**:

```json
{
  "status": "ok",
  "lookback": "48h",
  "summary": {
    "n_molds": 40,
    "mold_temp_exceed_count": 2.0,
    "min_actual_temp_c": 52.2,
    "max_actual_temp_c": 66.3,
    "mean_actual_temp_c": 58.9
  },
  "molds": [
    {"mold_no": 1, "set_temp_c": 62.0, "actual_temp_c": 61.1},
    {"mold_no": 40, "set_temp_c": 60.5, "actual_temp_c": 59.8}
  ]
}
```

---

### 6.2 浇筑重量偏差 `GET /api/foam/pouring/weight-deviation`

**功能**: 统计 HK1/HK2 窗口内浇筑重量偏差（g），并返回最近一次浇筑的设定/实际重量。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 约束/说明 |
|------|------|------|------|------|-----------|
| `device_id` | query | string | 否 | `HK1` | 浇筑设备，逗号分隔可查多台：`HK1,HK2` |
| `lookback` | query | string | 否 | `1h` | 回溯窗口 |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `lookback` | string | 回显窗口 |
| `data.{设备}` | object | 每台设备一个键；不支持设备则该键值为 `{"error": "不支持的浇筑设备: ..."}` |
| `data.{设备}.device_id` | string | 设备号 |
| `data.{设备}.device_name` | string | 中文名（如 高压发泡机1） |
| `data.{设备}.n_samples` | integer | 窗口内 weight_deviation_g 样本数 |
| `data.{设备}.mean_deviation_g` | number/null | 平均偏差（g，round 3 位） |
| `data.{设备}.min_deviation_g` | number/null | 最小偏差（g） |
| `data.{设备}.max_deviation_g` | number/null | 最大偏差（g） |
| `data.{设备}.latest_pour` | object | 最近一次浇筑: `{pour_set_weight_kg, pour_actual_weight_kg}`（各自时间最新；空浇时无 actual） |
| `data.{设备}.latest_time` | string | 最近一次浇筑时间 |

**错误**: 查询失败 → 设备键值为 `{"error": ...}`（不中断整体响应）。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/pouring/weight-deviation?device_id=HK1&lookback=48h"
curl "http://localhost:8000/api/foam/pouring/weight-deviation?device_id=HK1,HK2&lookback=48h"
```

**响应示例**:

```json
{
  "status": "ok",
  "lookback": "48h",
  "data": {
    "HK1": {
      "device_id": "HK1",
      "device_name": "高压发泡机1",
      "n_samples": 15,
      "mean_deviation_g": -12.6,
      "min_deviation_g": -62.0,
      "max_deviation_g": 16.0,
      "latest_pour": {"pour_set_weight_kg": 2.8, "pour_actual_weight_kg": 2.812},
      "latest_time": "2026-08-21 00:00:14.500000+00:00"
    }
  }
}
```

---

### 6.3 混合头温度 `GET /api/foam/mixhead/temps`

**功能**: 返回 HK1/HK2 混合头 6 个测点（ISO1/ISO2/POLY1-4）的最新温度。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 约束/说明 |
|------|------|------|------|------|-----------|
| `device_id` | query | string | 否 | `HK1` | 逗号分隔可查多台：`HK1,HK2`；仅支持 HK1/HK2 |
| `lookback` | query | string | 否 | `5m` | 回溯窗口（模拟数据建议 `48h`） |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `lookback` | string | 回显窗口 |
| `data.{设备}.device_id` | string | 设备号 |
| `data.{设备}.device_name` | string | 中文名 |
| `data.{设备}.latest_time` | string | 最新温度时间 |
| `data.{设备}.temps` | object | 6 个测点（每点取时间最新值）: `iso1_mixhead_temp_c`、`iso2_mixhead_temp_c`、`poly1_mixhead_temp_c`、`poly2_mixhead_temp_c`、`poly3_mixhead_temp_c`、`poly4_mixhead_temp_c`（单位 °C，物理区间 15~45） |

不支持设备 → 键值为 `{"error": "不支持的浇筑设备: 'XXX'，可选: HK1, HK2"}`。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/mixhead/temps?device_id=HK1,HK2&lookback=48h"
```

**响应示例**:

```json
{
  "status": "ok",
  "lookback": "48h",
  "data": {
    "HK1": {
      "device_id": "HK1",
      "device_name": "高压发泡机1",
      "latest_time": "2026-08-21 00:00:15+00:00",
      "temps": {
        "iso1_mixhead_temp_c": 26.8, "iso2_mixhead_temp_c": 20.0,
        "poly1_mixhead_temp_c": 30.3, "poly2_mixhead_temp_c": 31.3,
        "poly3_mixhead_temp_c": 35.0, "poly4_mixhead_temp_c": 30.5
      }
    }
  }
}
```

---

### 6.4 报警总览 `GET /api/foam/alarms`

**功能**: 返回三台设备当前报警码/状态 + 窗口内报警记录次数。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|------|
| `lookback` | query | string | 否 | `1h` | 统计回溯窗口（模拟数据建议 `48h`） |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `lookback` | string | 回显窗口 |
| `line_status` | string | 整线状态: 任一设备 ALARM→`ALARM`；全部 UNKNOWN→`UNKNOWN`；否则 `NORMAL` |
| `active_alarm_devices` | array[object] | 当前 ALARM 状态的设备（同 devices 元素结构） |
| `devices[]` | array[object] | 三设备状态，见下表 |

**`devices[]` 元素**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `device_id` | string | HK1/HK2/LOOP |
| `device_name` | string | 中文名 |
| `status` | string | `RUNNING`/`ALARM`/`WAITING`/`IDLE`/`UNKNOWN` |
| `status_label` | string | 中文标签 |
| `alarm_code` | string/int | 当前报警码 |
| `alarm_records_in_window` | integer | 窗口内报警记录条数（alarm_code 非空且 ≠0 的记录；上限 20000 条原始记录） |
| `latest_time` | string | 最新数据时间 |

**报警判定口径**: `alarm_code ∈ {null, "", 0, "0"}` → 正常；否则 `float(alarm_code) != 0` 视为报警。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/alarms?lookback=48h"
```

**响应示例**:

```json
{
  "status": "ok",
  "lookback": "48h",
  "line_status": "NORMAL",
  "active_alarm_devices": [],
  "devices": [
    {
      "device_id": "HK1", "device_name": "高压发泡机1",
      "status": "RUNNING", "status_label": "运行中", "alarm_code": "0.0",
      "alarm_records_in_window": 176,
      "latest_time": "2026-08-21 00:00:15+00:00"
    }
  ]
}
```

---

## 7. 整线统计 `GET /api/foam/stats`

**功能**: 整线统计总览（复用 SeatStatsCalculator），包含产量/OEE/工位统计/当日达成率。

**输入参数**:

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|------|
| `lookback` | query | string | 否 | `1h` | 统计窗口（模拟数据建议 `48h`） |

**输出字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |
| `generated_at` | string | 生成时间 |
| `lookback` | string | 回显窗口 |
| `line_status` | string | `RUNNING`/`ALARM`/`WAITING`/`UNKNOWN` |
| `alarm_stations` | array[object] | 报警工位列表 |
| `waiting_stations` | array[object] | 等待工位列表 |
| `line` | object | 整线汇总，见下表 |
| `stations` | array[object] | 工位统计（发泡线为 LOOP 单工位） |
| `auxiliary` | array[object] | 辅助区统计（发泡线为空） |
| `daily` | object | 当日产量与达成率，见下表 |
| `line_name` | string | `"延锋座椅发泡线"` |

**`line` 字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `total_output` | integer/null | 累计产出（LOOP parts_out 最新值） |
| `total_ng` | integer/null | 累计不良（发泡线无此信号 → null） |
| `ng_rate_pct` | number/null | 不良率 %（null） |
| `wip` | integer | 在制品数 |
| `oee_pct` | number/null | OEE %（发泡线缺性能/质量信号 → null） |
| `availability_pct` | number/null | 可用率 %（窗口内 RUNNING 或 alarm_code=0 占比×100） |
| `performance_pct` | number/null | 性能率 %（null） |
| `quality_pct` | number/null | 良品率 %（null） |
| `cycle_time_s` | number/null | 平均节拍（s，null） |
| `low_stock_alarm` | string/null | 低库存报警 |

**`daily` 字段**:

| 字段 | 类型 | 说明 |
|------|------|------|
| `production_date` | string/null | 生产日期（LOOP 班次口径） |
| `shift` | string/null | 班次（A/B） |
| `output_today` | integer/null | 当日下线件数 |
| `target_daily_output` | integer | 目标日产量 `2850` |
| `achievement_pct` | number | 达成率 % = output_today/2850×100（round 1 位） |
| `target_annual_output` | integer | 目标年产量 `712500` |
| `working_days_per_year` | integer | 年工作日 `250` |

**错误**: 统计计算异常 → 502。

**测试样例**:

```bash
curl "http://localhost:8000/api/foam/stats?lookback=48h"
```

**响应示例**（截取）:

```json
{
  "status": "ok",
  "generated_at": "2026-08-21T09:00:00",
  "lookback": "48h",
  "line_status": "RUNNING",
  "line": {
    "total_output": 28, "total_ng": null, "ng_rate_pct": null, "wip": 0,
    "oee_pct": null, "availability_pct": 83.9, "performance_pct": null,
    "quality_pct": null, "cycle_time_s": null, "low_stock_alarm": null
  },
  "daily": {
    "production_date": "2026-08-21", "shift": "A",
    "output_today": 28, "target_daily_output": 2850, "achievement_pct": 1.0,
    "target_annual_output": 712500, "working_days_per_year": 250
  },
  "line_name": "延锋座椅发泡线"
}
```

---

## 8. 错误码

| HTTP | 场景 | 响应体 |
|------|------|--------|
| 200 | 成功 | 各端点正常结构 |
| 400 | 未知产线名 / 未知类别 / 未知返回字段 | `{"detail": "..."}` |
| 404 | 设备 ID 在所有产线均未解析 | `{"detail": "未知设备 ID: 'XXX'（标准化: ...）。 已在产线 [...] 中全部查找..."}` |
| 422 | 参数约束违规（如 limit 超出 1~100000） | FastAPI 校验错误体 |
| 500 | 拓扑 JSON 读取失败 | `{"detail": "拓扑数据读取失败: ..."}` |
| 502 | InfluxDB 连接/查询失败 | `{"detail": "InfluxDB 连接失败: ..." 或 "查询执行失败: ..."}` |

---

## 9. 测试样例

### 9.1 冒烟测试（curl 全接口）

```bash
BASE="http://localhost:8000"
LOOKBACK="48h"

# 1 拓扑
curl -s "$BASE/api/foam/topology" | python3 -m json.tool | head -20
# 2 设备清单（仅设备 + 完整字段）
curl -s "$BASE/api/foam/devices?category=equipment&fields=id,name,measurement,mqtt_topic"
# 3 整线总览
curl -s "$BASE/api/foam/overview?lookback=$LOOKBACK"
# 4 设备最新状态
curl -s "$BASE/api/foam/devices/HK2/latest?lookback=$LOOKBACK"
# 5 原始数据（字段过滤 + limit）
curl -s "$BASE/api/foam/devices/LOOP/data?start=-48h&fields=parts_out&limit=10"
# 6 模具温度
curl -s "$BASE/api/foam/molds/temps?lookback=$LOOKBACK"
# 7 浇筑重量偏差（双机）
curl -s "$BASE/api/foam/pouring/weight-deviation?device_id=HK1,HK2&lookback=$LOOKBACK"
# 8 混合头温度
curl -s "$BASE/api/foam/mixhead/temps?device_id=HK1,HK2&lookback=$LOOKBACK"
# 9 报警总览
curl -s "$BASE/api/foam/alarms?lookback=$LOOKBACK"
# 10 整线统计
curl -s "$BASE/api/foam/stats?lookback=$LOOKBACK"
# 11 座椅线拓扑兼容入口
curl -s "$BASE/api/seat/topology?line=foam_line"

# 异常路径
curl -s "$BASE/api/foam/devices/NOT_EXIST/latest?lookback=$LOOKBACK"   # 期望 404
curl -s "$BASE/api/foam/devices?category=xxx"                          # 期望 400
curl -s "$BASE/api/foam/devices/LOOP/data?start=-48h&limit=999999"     # 期望 422
```

### 9.2 自动化测试（pytest，40 用例）

```bash
cd /root/projects/shiyu_project/deepagent_plc
# Mock 回归测试（15 用例，不依赖外部服务）
/root/anaconda3/envs/shiyu/bin/python -m pytest tests/test_foam_line_api.py -v
# Live 集成校验（25 用例，需 server :8000 + InfluxDB 有数据，否则自动 skip）
/root/anaconda3/envs/shiyu/bin/python -m pytest tests/test_foam_line_api_live.py -v
# 两套一起
/root/anaconda3/envs/shiyu/bin/python -m pytest tests/test_foam_line_api.py tests/test_foam_line_api_live.py -q
```

Live 校验要点（`tests/test_foam_line_api_live.py`）:
- 全部 11 接口 200 且 `status=ok`；未知设备 404
- `overview` 浇铸数 = `/data` 原始记录时间最新值（防多系列取值回归）
- 空浇 slots/rate 与原始 `unplanned_empty_pour` 记录重算一致
- `field_summary` 与 records 重算一致；模具 40 架温度 40~75°C 且 min≤mean≤max
- 重量偏差统计与原始记录重算一致（容差 0.11）
- 报警记录数与原始 `alarm_code≠0` 计数一致
- `stats.total_output` = LOOP parts_out 最新值；日目标 2850/年目标 712500

### 9.3 数据准备（实跑验证环境）

```bash
# 1) EMQX + InfluxDB 已启动（docker, :1883 / :8086）
# 2) 启动 consumer（订阅 foam_line/# → foam_line_data）
cd /root/projects/shiyu_project/mqtt_project
/root/anaconda3/envs/shiyu/bin/python consumer_foam/foam_line_consumer.py --topic "foam_line/#" --bucket foam_line_data
# 3) 发布模拟数据（30 轮，加速 50 倍）
/root/anaconda3/envs/shiyu/bin/python producer_foam/foam_line_producer.py --rounds 30 --accel 50 --interval 0.5
# 4) 启动 API 服务
cd /root/projects/shiyu_project/deepagent_plc
/root/anaconda3/envs/shiyu/bin/python server.py
```

---

## 10. 附录

### 10.1 设备/字段/报警码速查

| 设备 | 名称 | IP | MQTT 主题 | measurement | 关键字段 |
|------|------|-----|-----------|-------------|----------|
| HK1 | 高压发泡机1 | 10.100.100.71 | foam_line/HK1/pouring | HK1 | pour_count、fill_complete、unplanned_empty_pour、pour_set/actual_weight_kg、weight_deviation_g、cycle_time_s、iso1-2/poly1-4_mixhead_temp_c、pour_pressure_iso1/2_bar |
| HK2 | 高压发泡机2 | 10.100.100.72 | foam_line/HK2/pouring | HK2 | 同 HK1（无 unplanned_empty_pour） |
| LOOP | 干部环形线 | 10.100.100.100 | foam_line/LOOP/mold_temp | LOOP | run_indicator、line_speed_m_min、mold_temp_exceed_count、mold01-40_actual/set_temp_c、parts_out、total_output_today |

| 设备 | 报警码 | 含义 |
|------|--------|------|
| HK1/HK2 | 101 | 混合头温度异常 |
| HK1/HK2 | 102 | 浇筑压力异常 |
| HK1/HK2 | 103 | 流量超差 |
| HK1 | 104 | 非计划空浇 |
| HK1/HK2 | 105 | 设备故障 |
| LOOP | 201 | 模温超差 |
| LOOP | 202 | 线速异常 |
| LOOP | 203 | 计数异常 |

### 10.2 Tag 与 Field 存储规范

| 存储 | 字段 | 说明 |
|------|------|------|
| Tag | `device_id`、`device_name`、`status`、`alarm_code`、`shift_no`、`part_no`、`ip_address`（LOOP 另有 `run_indicator`） | 可索引、低基数；**会拆分查询系列** |
| Field | 其余全部（pour_count、mold01_actual_temp_c、unplanned_empty_pour 等） | `unplanned_empty_pour` 必须为 field（overview 按 `_field` 扫描统计空浇） |

### 10.3 注意事项

1. **时间窗口**: 生产模拟器从当天 08:00 班次开始生成数据，实跑查询必须使用 `lookback=48h`（或 `/data` 用 `start=-48h`）；默认 `5m`/`1h` 窗口可能查不到数据（属预期行为）。
2. **`/data` 无 lookback 参数**: 查询窗口用 `start`/`end`（如 `start=-48h`）。
3. **limit 语义**: 为全局最大记录数（1~100000），路由层已对多系列结果做全局截断。
4. **多系列取最新**: `last()` 按 tag 组合返回多系列，接口统一按 `_time` 取每字段最新记录；不同系列时间仅秒级差异属正常。
5. **时间格式**: 响应时间戳可能带微秒（`.500000`）或省略，比较时建议解析为 datetime 而非字符串比较。
6. **空浇语义**: `latest_pour` 缺 `pour_actual_weight_kg` 表示最近一次浇筑为空浇（未产出），属正常业务语义。
7. **服务热更新**: 修改路由代码后必须重启 `server.py`（无热加载）。
