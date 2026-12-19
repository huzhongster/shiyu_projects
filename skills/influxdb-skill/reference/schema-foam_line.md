<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# foam_line 产线 InfluxDB 数据字典

- **Bucket**: `foam_line_data`　**保留期**: 90 天　
- **别名**: foam, 发泡线
- **说明**: 延锋座椅发泡产线：HK1/HK2 高压发泡机 + LOOP 干部环形线
- **measurement 建模**: measurement = 工位/设备 ID（拓扑节点 normalize 后直通）

## 通用字段（全 measurement 共有）

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `timestamp` | float | - | instant | last | Unix 秒级时间戳（主时间索引）（例: `1753935000.123`） |
| `datetime` | string | - | instant | last | ISO 8601 UTC 时间字符串（例: `2026-07-31T12:30:00+00:00`） |
| `sequence` | float | 件 | cumulative | last | 产线全局 slot 序号（三设备同步递增）（例: `1, 2, 3, ...`） |
| `power_on` | float | bool | instant | last | 开机标志（Bool 信号，周期 5s）（例: `0` / `1`） |
| `shift_change_signal` | float | bool | instant | last | 切班信号（HK1/HK2）（例: `0` / `1`） |


## measurement 一览

| measurement | 名称 | 类型 | MQTT topic |
|---|---|---|---|
| `LOOP` | 干部环形线 | loop_conveyor | `foam_line/LOOP/mold_temp` |
| `HK1` | 高压发泡机1 | foam_machine | `foam_line/HK1/pouring` |
| `HK2` | 高压发泡机2 | foam_machine | `foam_line/HK2/pouring` |

## LOOP — 干部环形线

上游: POUR1, POUR2　

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `device_id` | string | instant | last | 设备编号（例: `LOOP`） |
| `device_name` | string | instant | last | 设备名称（例: `干部环形线`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING` / `ALARM`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `201`, `202`, `203`） |
| `shift_no` | string | instant | last | 班次号（例: `A`, `B`） |
| `part_no` | string | per_cycle | last | 零件号（当前浇筑配方对应零件）（例: `F-01`, `F-02`） |
| `ip_address` | string | instant | last | 设备 IP（例: `10.100.100.100`） |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `foam_line/HK1/pouring`） |
| `run_indicator` | string | instant | last | 开机运行指示（Q91.2）（例: `0` / `1`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `line_speed_m_min` | float | m/min | instant | mean | 环形线线速（例: ~11.9 ±0.15 m/min（停机为 0）） |
| `mold_temp_exceed_count` | float | 个 | instant | sum | 模架车温度超差数量（例: 0~40（常态 ~1-2，超差率 ~2%/车）） |
| `mold01_actual_temp_c` | float | °C | instant | mean | - |
| `mold40_actual_temp_c` | float | °C | instant | mean | - |
| `parts_out` | float | 件 | cumulative | last | 累计下线成品数（产出代理字段，全局累计）（例: 递增整数） |
| `total_output_today` | float | 件 | per_day | last | 当日下线成品数（每日清零）（例: 0 ~ ~2,850） |
| `mold01~40_set_temp_c` | float | - | instant | last | 各模架车设置温度（每车固定）（例: 55 ~65°C）；展开: mold01…mold40_set_temp_c（共 40 个字段） |
| `mold01~40_actual_temp_c` | float | - | instant | last | 各模架车实际温度（例: 设置 ±N(0,2.15)）；展开: mold01…mold40_actual_temp_c（共 40 个字段） |

## HK1 — 高压发泡机1

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `device_id` | string | instant | last | 设备编号（例: `HK1`） |
| `device_name` | string | instant | last | 设备名称（例: `高压发泡机1`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING` / `ALARM`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0` ~ `105`） |
| `shift_no` | string | instant | last | 班次号（例: `A`, `B`） |
| `part_no` | string | per_cycle | last | 零件号（例: `F-01`(70%) / `F-02`(30%)） |
| `ip_address` | string | instant | last | 设备 IP（例: `10.100.100.71`） |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `foam_line/HK1/pouring`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `fill_complete` | float | bool | per_cycle | last | 加注完成（Bool）（例: `0` / `1`） |
| `unplanned_empty_pour` | string | bool | per_cycle | last | 是否非计划空浇（仅 HK1 有该点位）（例: `0` / `1`） |
| `pour_count` | float | 件 | cumulative | last | 累计浇筑次数（产出代理字段，全局累计）（例: 递增整数） |
| `pour_combo_no` | float | 组合号 | per_cycle | last | 浇筑组合号（例: `1`(F-01) / `2`(F-02)） |
| `recipe_no` | float | 配方号 | per_cycle | last | 配方号（例: `101`(F-01) / `102`(F-02)） |
| `pour_set_time_s` | float | s | per_cycle | mean | 浇筑设定时间（例: `4.5`(F-01) / `4.0`(F-02)） |
| `pour_set_weight_kg` | float | kg | per_cycle | mean | 浇筑设定重量（例: `2.8`(F-01) / `2.2`(F-02)） |
| `pour_actual_time_s` | float | s | per_cycle | mean | 浇筑实际时间（例: 设定 ±0.5%） |
| `pour_actual_weight_kg` | float | kg | per_cycle | mean | 浇筑实际重量（例: 设定 ±0.8%） |
| `weight_deviation_g` | float | g | per_cycle | mean | 重量偏差（实际-设定，g）（例: ~N(0, ±22g)） |
| `cycle_time_s` | float | s | instant | mean | 浇筑周期（含开合模）（例: ~46.8s 均值） |
| `iso1_mixhead_temp_c` | float | °C | instant | mean | ISO1 混合头温度（例: ~24 ±1.5°C） |
| `iso2_mixhead_temp_c` | float | °C | instant | mean | ISO2 混合头温度（例: ~24 ±1.5°C） |
| `poly1_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly2_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly3_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly4_mixhead_temp_c` | float | °C | instant | mean | - |
| `pour_pressure_iso1_bar` | float | bar | instant | mean | ISO 浇筑压力（例: ~110 ±8 bar（回料时 ~25）） |
| `pour_pressure_iso2_bar` | float | bar | instant | mean | ISO 浇筑压力（例: ~110 ±8 bar（回料时 ~25）） |
| `station_no` | float | 工位号 | instant | last | 工位号（例: `1`） |
| `poly1~4_mixhead_temp_c` | float | - | instant | last | POLY1-4 混合头温度（例: ~32 ±2°C）；展开: poly1…poly4_mixhead_temp_c（共 4 个字段） |
| `iso1_set_flow_kg_min` | float | kg/min | instant | mean | ISO 设定流量（例: `5.0`（非浇筑 slot 为 0）） |
| `iso2_set_flow_kg_min` | float | kg/min | instant | mean | ISO 设定流量（例: `5.0`（非浇筑 slot 为 0）） |
| `iso1_actual_flow_kg_min` | float | kg/min | instant | mean | ISO 实际流量（例: 设定 ±1%） |
| `iso2_actual_flow_kg_min` | float | kg/min | instant | mean | ISO 实际流量（例: 设定 ±1%） |
| `poly1~4_set_flow_kg_min` | float | - | instant | last | POLY 设定流量（例: `6.75`（非浇筑 slot 为 0））；展开: poly1…poly4_set_flow_kg_min（共 4 个字段） |
| `poly1~4_actual_flow_kg_min` | float | - | instant | last | POLY 实际流量（例: 设定 ±1%）；展开: poly1…poly4_actual_flow_kg_min（共 4 个字段） |
| `pour_pressure_poly1~4_bar` | float | - | instant | last | POLY 浇筑压力（例: ~130 ±10 bar（回料时 ~30））；展开: pour_pressure_poly1…pour_pressure_poly4_bar（共 4 个字段） |

## HK2 — 高压发泡机2

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `device_id` | string | instant | last | `HK2` |
| `device_name` | string | instant | last | `高压发泡机2` |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `ALARM`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), 见各设备报警码表） |
| `shift_no` | string | instant | last | 班次号（例: `A`, `B`） |
| `part_no` | string | per_cycle | last | 零件号（当前浇筑配方对应零件）（例: `F-01`, `F-02`） |
| `ip_address` | string | instant | last | `10.100.100.72` |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `foam_line/HK1/pouring`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `fill_complete` | bool | bool | per_cycle | last | - |
| `pour_count` | float | 件 | cumulative | last | - |
| `pour_combo_no` | float | 组合号 | per_cycle | last | - |
| `recipe_no` | float | 配方号 | per_cycle | last | - |
| `pour_set_time_s` | float | s | per_cycle | mean | - |
| `pour_set_weight_kg` | float | kg | per_cycle | mean | - |
| `pour_actual_time_s` | float | s | per_cycle | mean | - |
| `pour_actual_weight_kg` | float | kg | per_cycle | mean | - |
| `weight_deviation_g` | float | g | per_cycle | mean | - |
| `cycle_time_s` | float | s | instant | mean | - |
| `iso1_mixhead_temp_c` | float | °C | instant | mean | - |
| `iso2_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly1_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly2_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly3_mixhead_temp_c` | float | °C | instant | mean | - |
| `poly4_mixhead_temp_c` | float | °C | instant | mean | - |
| `pour_pressure_iso1_bar` | float | bar | instant | mean | - |
| `pour_pressure_iso2_bar` | float | bar | instant | mean | - |
| `station_no` | string | 工位号 | instant | last | `2` |

## 字段语义约定（field_semantics）

| 字段 | storage_class | semantics | aggregation | 单位 | 备注 |
|---|---|---|---|---|---|
| `pour_count` | field | cumulative | last | 件 | - |
| `parts_out` | field | cumulative | last | 件 | - |
| `total_output_today` | field | per_day | last | 件 | - |
| `sequence` | field | cumulative | last | 件 | - |
| `fill_complete` | field | per_cycle | last | bool | - |
| `unplanned_empty_pour` | field | per_cycle | last | bool | - |
| `power_on` | field | instant | last | bool | - |
| `run_indicator` | field | instant | last | bool | - |
| `shift_change_signal` | field | instant | last | bool | - |
| `pour_combo_no` | field | per_cycle | last | 组合号 | - |
| `recipe_no` | field | per_cycle | last | 配方号 | - |
| `station_no` | field | instant | last | 工位号 | - |
| `pour_set_time_s` | field | per_cycle | mean | s | - |
| `pour_set_weight_kg` | field | per_cycle | mean | kg | - |
| `pour_actual_time_s` | field | per_cycle | mean | s | - |
| `pour_actual_weight_kg` | field | per_cycle | mean | kg | - |
| `weight_deviation_g` | field | per_cycle | mean | g | - |
| `cycle_time_s` | field | instant | mean | s | - |
| `iso1_mixhead_temp_c` | field | instant | mean | °C | - |
| `iso2_mixhead_temp_c` | field | instant | mean | °C | - |
| `poly1_mixhead_temp_c` | field | instant | mean | °C | - |
| `poly2_mixhead_temp_c` | field | instant | mean | °C | - |
| `poly3_mixhead_temp_c` | field | instant | mean | °C | - |
| `poly4_mixhead_temp_c` | field | instant | mean | °C | - |
| `iso1_set_flow_kg_min` | field | instant | mean | kg/min | - |
| `iso2_set_flow_kg_min` | field | instant | mean | kg/min | - |
| `iso1_actual_flow_kg_min` | field | instant | mean | kg/min | - |
| `iso2_actual_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly1_set_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly2_set_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly3_set_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly4_set_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly1_actual_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly2_actual_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly3_actual_flow_kg_min` | field | instant | mean | kg/min | - |
| `poly4_actual_flow_kg_min` | field | instant | mean | kg/min | - |
| `pour_pressure_iso1_bar` | field | instant | mean | bar | - |
| `pour_pressure_iso2_bar` | field | instant | mean | bar | - |
| `pour_pressure_poly1_bar` | field | instant | mean | bar | - |
| `pour_pressure_poly2_bar` | field | instant | mean | bar | - |
| `pour_pressure_poly3_bar` | field | instant | mean | bar | - |
| `pour_pressure_poly4_bar` | field | instant | mean | bar | - |
| `line_speed_m_min` | field | instant | mean | m/min | - |
| `mold_temp_exceed_count` | field | instant | sum | 个 | - |
| `mold01_set_temp_c` | field | instant | last | °C | - |
| `mold01_actual_temp_c` | field | instant | mean | °C | - |
| `mold40_set_temp_c` | field | instant | last | °C | - |
| `mold40_actual_temp_c` | field | instant | mean | °C | - |
| `status` | tag | instant | last | enum | - |
| `alarm_code` | tag | instant | last | code | - |
| `device_id` | tag | instant | last | string | - |
| `device_name` | tag | instant | last | string | - |
| `shift_no` | tag | instant | last | string | - |
| `part_no` | tag | per_cycle | last | string | - |
| `ip_address` | tag | instant | last | string | - |
| `mqtt_topic` | tag | instant | last | string | - |
