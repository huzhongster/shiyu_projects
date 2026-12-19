---
name: seat-device-query
description: >
  座椅产线设备数据查询技能。从 InfluxDB 查询任意工位/设备（FS01-FS11, A01-A03, EQ01-EQ05）
  的时序数据，默认 24 小时窗口。支持原始查询、窗口聚合、最新状态、物料库存。
  MySQL seat_device_master 表用于设备元数据校验。
allowed_tools:
  - run_in_terminal
  - create_file
  - read_file
---

# 座椅产线设备查询技能 (seat-device-query)

## 技能概述

本技能封装了座椅焊装产线设备的统一数据查询能力。无论是工位（FS01-FS11）、
辅助区（A01-A03）还是设备（EQ01-EQ05），均通过统一接口从 InfluxDB 查询
时序数据。

### 核心能力

| 能力 | 说明 | 对应脚本 |
|------|------|----------|
| 最新状态查询 | 获取设备最新一条实时数据 | `seat_device_query.py --latest` |
| 时间范围查询 | 按时段查询原始数据（默认 24h） | `seat_device_query.py --start -24h` |
| 窗口聚合查询 | 按 5m/1h 窗口聚合（mean/sum/max） | `seat_device_query.py --window 5m` |
| 综合摘要 | 含最新值、统计、拓扑关系的完整摘要 | `seat_device_query.py --summary` |
| 物料库存 | 查询 A03 原料料架仓储区库存 | `seat_device_query.py --stock` |
| 统计指标计算 | 累计产出/不良率/WIP/OEE/低库存报警 | `seat_stats.py FS02` / `seat_stats.py EQ01` / `seat_stats.py --line` |
| 时间窗口计算 | 标准化时间范围生成 | `time_window.py` |

### 已知的设备 ID

| 类别 | ID 列表 |
|------|---------|
| 工位 | FS01 FS02 FS03 FS04 FS05 FS06 FS07 FS08 FS09 FS10 FS11 |
| 辅助区 | A01 A02 A03 |
| 设备 | EQ01 EQ02 EQ03 EQ04 EQ05 |

## 目录结构

```
seat-device-query/
├── SKILL.md                        # 本文件
└── scripts/
    ├── time_window.py              # 时间窗口计算工具
    ├── seat_device_query.py        # 核心查询引擎
    └── seat_stats.py               # 统计指标计算引擎（累计产出/不良率/WIP/OEE/库存报警）
```

## 使用方法

### 1. 查询设备最新状态
```bash
cd skills/seat-device-query/scripts
python seat_device_query.py FS02 --latest
```

### 2. 查询过去 24 小时数据
```bash
python seat_device_query.py FS06 --start -24h
```

### 3. 按字段过滤
```bash
python seat_device_query.py FS02 --start -1h --fields weld_current_a cycle_time_s
```

### 4. 窗口聚合（5 分钟均值）
```bash
python seat_device_query.py FS02 --start -24h --window 5m --fn mean
```

### 5. 获取设备综合摘要
```bash
python seat_device_query.py FS06 --summary
```

### 6. 查询物料库存
```bash
python seat_device_query.py A03 --stock
```

### 7. 查询设备（通过 EQ ID 自动映射到工位）
```bash
python seat_device_query.py EQ01 --latest --summary
# → 自动查询 FS02, FS05, FS07 的所有数据
```

### 8. 单工位统计指标（累计产出/不良率/WIP/OEE）
```bash
python seat_stats.py FS02 --lookback 1h
# → {device_id, device_name, realtime, latest_time, stats:{total_output, total_ng, ng_rate_pct, wip, oee_pct, availability_pct, performance_pct, quality_pct, cycle_time_s, low_stock_alarm}}
```

### 9. 设备统计（EQ ID 自动展开到工位）
```bash
python seat_stats.py EQ01 --lookback 1h
# → {device_id, stations:[...], summary:{...}}
```

### 10. 整线总览
```bash
python seat_stats.py --line --lookback 1h
# → {status, generated_at, lookback, line:{累计指标}, stations:[...], auxiliary:[...]}
```

### 统计口径说明（seat_stats.py）

| 指标 | 公式 | 说明 |
|------|------|------|
| 累计产出 | 各工位累计字段（见 `_OUTPUT_FIELD_PRIORITY`） | FS08 用 `sequence`（attached_count 为单周期件数，非累计） |
| 累计不良 | `ng_count` 最新值 | 无该字段的工位返回 `null` |
| 不良率 | ng/output × 100% | 产出为 0 时返回 `null` |
| WIP | 上游工艺工位产出 − 本工位产出（≥0） | 无上游返回 0 |
| 可用率 | status==RUNNING 或 alarm_code==0 的记录占比 ×100% | status/alarm_code 为 InfluxDB Tag 列 |
| 性能率 | 节拍时间/平均节拍 ×100%（上限 100%） | 无 cycle_time_s 返回 `null` |
| 良品率 | (产出−不良)/产出 ×100% | 无 ng_count 返回 `null` |
| OEE | 可用率×性能率×良品率 / 10000 | 任一为 `null` 则 OEE 为 `null` |
| 低库存报警 | A03 的 `low_stock_alarm` 最新值 | 布尔值转 1/0 |

## 依赖

- `../_shared/seat_topology.py` — 拓扑加载与设备 ID 标准化
- `../../influxdb-skill/scripts/influx_client.py` — InfluxDB 连接
- InfluxDB 2.x: `seat_line_data` bucket, MQTT consumer 持续写入

## 数据源

- **InfluxDB**: bucket=`seat_line_data`, 每个 station_id 一个 measurement
- **MySQL**: `seat_device_master` 表（设备元数据校验）
- 默认查询窗口: 过去 24 小时（可通过 `--start` 自定义）
