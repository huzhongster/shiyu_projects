# 延锋座椅发泡线 API 接口文档（foam_line）

> **版本**: v1.0
> **更新日期**: 2026-08-21
> **Base URL**: `http://<host>:8000`
> **适用产线**: 延锋座椅发泡线（HK1/HK2 高压发泡机 + LOOP 干部环形线）
> **产线参数**: 本路由所有接口前缀为 `/api/foam/*`，无需 `line` 参数；同时 `/api/seat/*` 接口支持 `?line=foam_line` 查询同一拓扑
> **数据源**: InfluxDB bucket `foam_line_data`，节拍 `TAKT = 22.5s`（HK1/HK2 交替浇筑，单机 45s）

---

## 目录

1. [数据链路](#1-数据链路)
2. [拓扑 API](#2-拓扑-api)
   - [2.1 全量拓扑](#21-全量拓扑)
   - [2.2 设备清单](#22-设备清单)
3. [整线总览 API](#3-整线总览-api)
4. [时序数据 API](#4-时序数据-api)
   - [4.1 设备最新状态](#41-设备最新状态)
   - [4.2 时间范围原始数据](#42-时间范围原始数据)
5. [产线专项 API](#5-产线专项-api)
   - [5.1 模具温度](#51-模具温度)
   - [5.2 浇筑重量偏差](#52-浇筑重量偏差)
   - [5.3 混合头温度](#53-混合头温度)
   - [5.4 报警总览](#54-报警总览)
6. [整线统计 API](#6-整线统计-api)
7. [设备与字段速查](#7-设备与字段速查)
8. [注意事项](#8-注意事项)

---

## 1. 数据链路

| 环节 | 组件 | 说明 |
|------|------|------|
| 生产者 | `mqtt_project/producer_foam/foam_line_producer.py` | HK1/HK2 浇筑 + LOOP 模具温度生成器，topic `foam_line/{device}/{category}` |
| 消费者 | `mqtt_project/consumer_foam/foam_line_consumer.py` | 默认 bucket `foam_line_data`，自动建 bucket（90 天保留） |
| 时序库 | InfluxDB `foam_line_data` | measurement = 设备号（HK1 / HK2 / LOOP） |
| 拓扑 | `deepagent_plc/skills/_shared/foam_line_topology.json` | 工艺流向、物料/产品/缺陷节点、字段语义，TAKT=22.5s |
| 信号表 | 延锋座椅发泡线数据采集信号表 | HK1 10.100.100.71 / HK2 10.100.100.72 / LOOP 10.100.100.100 |

**产量口径**：HK1/HK2 各 45s 浇筑一件、交替进行 → 线节拍 22.5s → 约 2,850 件/日、约 71 万件/年。
**一致性约定**：HK1.pour_count + HK2.pour_count ≥ LOOP.parts_out（空浇件不计产出）；有效浇筑次数（fill_complete=1 且 actual_weight 非空）== LOOP.parts_out。

---

## 2. 拓扑 API

### 2.1 全量拓扑

```bash
curl "http://localhost:8000/api/foam/topology"
```

**响应要点**：

| 字段 | 说明 |
|------|------|
| `meta.bucket` | `foam_line_data`；`meta.takt_time_s` = `22.5` |
| `meta.target_daily_output` | `2850`；`target_annual_output` = `712500` |
| `nodes.stations` | `LOOP` 干部环形线 |
| `nodes.equipment` | `HK1`/`HK2` 高压发泡机、`POUR1`/`POUR2` 浇筑机器人、`WAX1` 脱模剂机器人 |
| `nodes.materials` | `M-ISO` 异氰酸酯 / `M-POLY` 多元醇 / `M-WAX` 脱模剂 |
| `nodes.products` | `P-F01` 发泡坐垫 / `P-F02` 发泡靠背 |
| `nodes.errors` | `ERR-F1` 温度超差件 / `ERR-F2` 重量偏差件 / `ERR-F3` 空浇废品 |
| `edges.process_flow` | `POUR1→LOOP`（奇数 slot）、`POUR2→LOOP`（偶数 slot） |
| `edges.defect_production` | `LOOP→ERR-F1/F2/F3` |

### 2.2 设备清单

```bash
# 全部节点（工位 + 设备 + 物料 + 产品 + 缺陷）
curl "http://localhost:8000/api/foam/devices"

# 仅设备
curl "http://localhost:8000/api/foam/devices?category=equipment"

# 按关键字模糊搜索（设备号或名称）
curl "http://localhost:8000/api/foam/devices?keyword=发泡"

# 选择返回字段
curl "http://localhost:8000/api/foam/devices?fields=id,name,measurement,mqtt_topic"
```

---

## 3. 整线总览 API

```bash
# 默认回溯 1h
curl "http://localhost:8000/api/foam/overview"

# 自定义窗口
curl "http://localhost:8000/api/foam/overview?lookback=8h"
```

**响应结构**（JSON）：

```json
{
  "status": "ok",
  "lookback": "1h",
  "latest_time": "2026-08-21T16:32:10+08:00",
  "production": {
    "hk1_pour_count": 8123, "hk2_pour_count": 8122, "total_pours": 16245,
    "loop_parts_out": 15993, "total_output_today": 2231,
    "empty_pour_count": 2, "empty_pour_slots": 133,
    "empty_pour_rate_pct": 1.5
  },
  "quality": {
    "avg_weight_deviation_g": {"HK1": 1.28, "HK2": -0.83},
    "mold_temp_exceed_count": 3
  },
  "process": {
    "hk1_iso_mixhead_temp_c": 28.1, "hk1_poly_mixhead_temp_c": 27.6,
    "hk2_iso_mixhead_temp_c": 28.3, "hk2_poly_mixhead_temp_c": 27.4,
    "loop_line_speed_m_min": 11.9
  },
  "alarms": [
    {"device_id": "HK1", "name": "高压发泡机1", "status": "RUNNING", "status_label": "运行中", "alarm_code": 0},
    {"device_id": "HK2", "name": "高压发泡机2", "status": "RUNNING", "status_label": "运行中", "alarm_code": 0},
    {"device_id": "LOOP", "name": "干部环形线", "status": "ALARM", "status_label": "报警", "alarm_code": 201}
  ]
}
```

**字段说明**：

| 分组 | 字段 | 说明 |
|------|------|------|
| production | `hk1_pour_count` / `hk2_pour_count` | 各机累计浇筑次数（含空浇） |
| production | `loop_parts_out` | 环形线累计下线件数 |
| production | `empty_pour_rate_pct` | 窗口内空浇率（HK1 `unplanned_empty_pour` 信号统计） |
| quality | `avg_weight_deviation_g` | 窗口内浇筑重量偏差均值（g） |
| quality | `mold_temp_exceed_count` | LOOP 当前模架温度超差计数 |
| process | `*_mixhead_temp_c` | ISO/POLY 混合头温度 |
| alarms | `status` / `alarm_code` | RUNNING=运行中 / ALARM=报警 |

---

## 4. 时序数据 API

### 4.1 设备最新状态

```bash
# HK1 高压发泡机1 最新一条（默认回溯 5m）
curl "http://localhost:8000/api/foam/devices/HK1/latest"

# LOOP 干部环形线（自定义回溯）
curl "http://localhost:8000/api/foam/devices/LOOP/latest?lookback=10m"
```

**响应要点**：`latest_values` 各字段最新值字典；`run_status` 归一化状态（RUNNING/ALARM/WAITING/IDLE/UNKNOWN）+ `run_status_label` 中文标签；`alarm_code` 当前报警码（0=正常）。

### 4.2 时间范围原始数据

```bash
# HK1 最近 24h 原始数据（默认 limit=5000）
curl "http://localhost:8000/api/foam/devices/HK1/data"

# 限定字段 + 时间范围
curl "http://localhost:8000/api/foam/devices/HK1/data?start=-8h&fields=pour_count,weight_deviation_g,pour_actual_weight_kg"

# LOOP 模具温度字段
curl "http://localhost:8000/api/foam/devices/LOOP/data?fields=mold01_actual_temp_c,mold_temp_exceed_count,line_speed_m_min"
```

**响应要点**：`records` 原始记录（含 `_time`/`_field`/`_value` + tag 列 status/alarm_code 等）；`field_summary` 每字段 count/min/max/sum/mean。

---

## 5. 产线专项 API

### 5.1 模具温度

```bash
# 40 个模架设定/实际温度 + 超差计数
curl "http://localhost:8000/api/foam/molds/temps?lookback=5m"
```

**响应要点**：`molds` 数组（`mold_no` 1-40、`set_temp_c`、`actual_temp_c`）；`summary` 含 `mold_temp_exceed_count`、min/max/mean 实际温度。

### 5.2 浇筑重量偏差

```bash
# HK1 窗口内重量偏差统计（默认 1h）
curl "http://localhost:8000/api/foam/pouring/weight-deviation?device_id=HK1"

# 双机对比
curl "http://localhost:8000/api/foam/pouring/weight-deviation?device_id=HK1,HK2&lookback=8h"
```

**响应要点**：每台设备返回 `n_samples`、`mean_deviation_g`、`min/max_deviation_g`、`latest_pour`（最新一次设定/实际浇筑重量）。

### 5.3 混合头温度

```bash
# HK1 混合头温度（ISO1/ISO2/POLY1-4，默认回溯 5m）
curl "http://localhost:8000/api/foam/mixhead/temps"

# 双机对比
curl "http://localhost:8000/api/foam/mixhead/temps?device_id=HK1,HK2"
```

### 5.4 报警总览

```bash
# 三设备当前报警码 + 窗口内报警记录次数（默认 1h）
curl "http://localhost:8000/api/foam/alarms"
```

**响应要点**：`devices` 每台设备的 `status`/`alarm_code`/`alarm_records_in_window`；`active_alarm_devices` 当前报警设备列表；`line_status` 整线状态（ALARM/NORMAL/UNKNOWN）。

**报警码对照**（模拟数据约定）：

| 设备 | 报警码 | 含义 |
|------|--------|------|
| HK1/HK2 | 101 | 混合头温度异常 |
| HK1/HK2 | 102 | 原料流量偏差 |
| HK1/HK2 | 103 | 浇筑压力异常 |
| HK1 | 104 | 非计划空浇 |
| LOOP | 201 | 模架温度超差（批量故障） |
| LOOP | 202 | 线速异常 |
| LOOP | 203 | 下线计数异常 |

---

## 6. 整线统计 API

```bash
# 整线统计总览（复用 SeatStatsCalculator，默认回溯 1h）
curl "http://localhost:8000/api/foam/stats"
```

**响应结构**：`line`（整线汇总：总产出/不良率/OEE/可用率/性能率/良品率）、`stations`（LOOP 工位统计）、`daily`（当日产量 `output_today` + 目标达成率 `achievement_pct`，目标 2,850 件/日）。

---

## 7. 设备与字段速查

| 设备 | measurement | 产出字段 | 关键质量字段 | 状态标签 |
|------|-------------|----------|--------------|----------|
| HK1 高压发泡机1 | `HK1` | `pour_count` | `pour_actual_weight_kg` / `weight_deviation_g` / `unplanned_empty_pour` | status / alarm_code |
| HK2 高压发泡机2 | `HK2` | `pour_count` | `pour_actual_weight_kg` / `weight_deviation_g` | status / alarm_code |
| LOOP 干部环形线 | `LOOP` | `parts_out` / `total_output_today` | `mold_temp_exceed_count` / `mold01-40_actual_temp_c` | status / alarm_code |

> HK2 无 `unplanned_empty_pour` 信号点（与信号表一致），空浇率仅从 HK1 统计。

---

## 8. 注意事项

1. **无 hot reload**：修改 `routes/foam_line_routes.py` / `seat_lines_config.py` 后需重启服务（`/root/anaconda3/envs/shiyu/bin/python server.py`）。
2. **数值类型一致性**：所有数值字段由消费者统一转 float 写入，同一 measurement 内字段类型一致（InfluxDB 强制约束）。
3. **空浇与产出口径**：`pour_count` 含空浇、`parts_out` 不含；`total_output_today` 为生产日（08:00 起）口径。
4. **数据可用性**：无数据时 `latest_values` 为空、`run_status=UNKNOWN`；InfluxDB 不可达时返回 502。
5. **批量查询上限**：`/api/seat/devices/batch` 单次最多 20 个设备（`?line=foam_line` 可用）。
6. **字段语义字典**：拓扑 JSON `field_semantics` 提供各字段语义/存储类别/单位/聚合方式，供程序化消费。
