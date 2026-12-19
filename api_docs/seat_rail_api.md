# 第二排座椅骨架装配线 API 接口文档（seat_rail）

> **版本**: v1.0  
> **更新日期**: 2026-08-06  
> **Base URL**: `http://<host>:8000`  
> **适用产线**: 第二排座椅骨架装配线（ST00-ST90）  
> **产线参数**: 所有接口需携带 `?line=seat_rail`（不传则默认查 `seat_line` 产线，ST 设备会返回 404）
> **数据源**: InfluxDB bucket `seat_rail_line_data`，节拍 `TAKT = 218s`

---

## 目录

1. [数据链路](#1-数据链路)
2. [时序数据 API（/api/seat/*）](#2-时序数据-apiseat)
   - [2.1 拓扑](#21-拓扑)
   - [2.2 设备清单](#22-设备清单)
   - [2.3 单工位拓扑摘要](#23-单工位拓扑摘要)
   - [2.4 原始时序数据](#24-原始时序数据)
   - [2.5 单工位统计](#25-单工位统计)
   - [2.6 整线统计](#26-整线统计)
3. [阈值告警 API（/api/thresholds/*）](#3-阈值告警-apithresholds)
   - [3.1 设备可用指标字段](#31-设备可用指标字段)
   - [3.2 创建阈值规则](#32-创建阈值规则)
   - [3.3 按 bucket 过滤规则列表](#33-按-bucket-过滤规则列表)
4. [注意事项](#4-注意事项)
5. [参考文档](#5-参考文档)

---

## 1. 数据链路

| 环节 | 组件 | 说明 |
|------|------|------|
| 生产者 | `mqtt_project/producer_seatrail/seat_rail_producer.py` | 10 个工位生成器，topic `seat_rail_line/{station}/{category}` |
| 消费者 | `mqtt_project/consumer_seatrail/seat_rail_consumer.py` | 默认 bucket `seat_rail_line_data`，自动建 bucket |
| 时序库 | InfluxDB `seat_rail_line_data` | measurement = 工位 ID（ST00-ST90 / RA01） |
| 拓扑 | `deepagent_plc/skills/_shared/seat_rail_topology.json` | 工艺流向、设备 EQ-R10~R90、返修 RA01，TAKT=218s |
| 阈值 | MySQL `device_metric_thresholds.bucket` | 规则按 bucket 归属产线 |

---

## 2. 时序数据 API（`/api/seat/*`）

> 所有请求必须携带 `?line=seat_rail`。设备范围：工位 ST00-ST90、辅助区 RA01、设备 EQ-R10~R90。

### 2.1 拓扑

```bash
# 全量拓扑（含 bucket 元信息: seat_rail_line_data, takt_time_s=218）
curl "http://localhost:8000/api/seat/topology?line=seat_rail"
```

**响应要点**：`meta.bucket` = `seat_rail_line_data`；`meta.takt_time_s` = `218`；节点为 ST00-ST90 / RA01 / EQ-R10~R90。

### 2.2 设备清单

```bash
# 工位清单（ST00-ST90，共 10 个）
curl "http://localhost:8000/api/seat/devices?line=seat_rail&category=station"

# 全部节点（含辅助区 RA01、设备 EQ-R10~R90）
curl "http://localhost:8000/api/seat/devices?line=seat_rail"
```

### 2.3 单工位拓扑摘要

```bash
# 上下游 + 关键字段（ST50 滑轨力检测）
curl "http://localhost:8000/api/seat/topology/ST50?line=seat_rail"
```

### 2.4 原始时序数据

```bash
# ST50 滑轨力检测的推力（mock 数据为历史写入，需用大窗口）
curl "http://localhost:8000/api/seat/devices/ST50/data?line=seat_rail&start=-72h&fields=push_force_n"

# 批量查询（ST10 座盆装配 / ST50 滑轨力检测 / RA01 返修隔离区）
curl "http://localhost:8000/api/seat/devices/batch?ids=ST10,ST50,RA01&line=seat_rail&start=-72h"
```

### 2.5 单工位统计

```bash
# 产出口径: ST00=load_count / ST10-40=output_count / ST50-80=ok_count / ST90=output_count（当日下线数见 total_output_today）
curl "http://localhost:8000/api/seat/devices/ST50/stats?line=seat_rail"

# 设备展开（EQ-R50 自动汇总到 ST50）
curl "http://localhost:8000/api/seat/devices/EQ-R50/stats?line=seat_rail"
```

### 2.6 整线统计

```bash
# 10 工位 + RA01；无 A03 仓储区，low_stock_alarm 恒为 null
curl "http://localhost:8000/api/seat/line/stats?line=seat_rail"
```

---

## 3. 阈值告警 API（`/api/thresholds/*`）

### 3.1 设备可用指标字段

```bash
BASE=http://127.0.0.1:8000/api/thresholds

# 查询 ST50 可用字段（拓扑 key_fields ∪ bucket 实测字段）
curl "$BASE/meta/ST50?line=seat_rail"
```

### 3.2 创建阈值规则

```bash
# bucket 自动推导为 seat_rail_line_data；同 (设备, 字段, bucket) 已存在时返回 409
curl -s -X POST "$BASE?line=seat_rail" -H 'Content-Type: application/json' -d '{
  "device_id": "ST50", "metric_field": "push_force_n", "metric_label": "滑轨推力",
  "mode": "range", "upper_limit": 80, "lower_limit": 40,
  "pct_warning": 10, "pct_major": 20, "pct_severe": 30,
  "window_sec": 86400, "remark": "seat_rail verify"
}'
```

**说明**：请求体不传 `bucket` 时，服务端按 `?line=seat_rail` 自动落库 `bucket=seat_rail_line_data`。

### 3.3 按 bucket 过滤规则列表

```bash
# 第二排骨架线全部阈值规则
curl "$BASE?bucket=seat_rail_line_data"
```

---

## 4. 注意事项

- **必须携带 `?line=seat_rail`**：不带 `line` 时默认查 `seat_line` 产线，ST 设备会返回 404（`{"detail": "未知设备 ID: 'ST50'…"}`）。
- **未知产线**：`line` 拼写错误返回 `400`，`detail` 附可选产线列表 `['seat_line', 'seat_rail']`。
- **时间窗口**：mock 数据为历史写入（约 2026-08-06 05:13 UTC），5m/10m 窗口查不到数据，建议使用大窗口（`start=-72h`、`lookback=24h`、`window_sec=86400`）。
- **无 A03 仓储区**：`/stats`、`/line/stats` 的 `low_stock_alarm` 恒为 `null`，前端渲染为「—」；`/stock` 接口返回空库存。
- **统计口径差异**：产出口径为 ST00=`load_count`、ST10~ST40=`output_count`、ST50~ST80=`ok_count`、ST90=`output_count`（全局累计合格下线；当日下线数见 `total_output_today`，生产日重置）。
- **阈值唯一性**：规则唯一键为 `(tenant_id, device_id, metric_field, bucket)`，与 seat_line 产线规则互不冲突。

---

## 5. 参考文档

| 文档 | 内容 |
|------|------|
| [`seat_line_api.md`](seat_line_api.md) | 全量 `/api/seat/*` 接口说明（§3.5 本产线设备清单 / §12 多产线示例） |
| [`threshold_alarm_api.md`](threshold_alarm_api.md) | 全量 `/api/thresholds/*` 接口说明（§2.5 多产线参数 / §5 规则管理） |
| [`第二排座椅骨架装配线.md`](第二排座椅骨架装配线.md) | 本产线工艺流描述（工位上下游、节拍） |
