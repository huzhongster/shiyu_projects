<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# seat_line 产线 InfluxDB 数据字典

- **Bucket**: `seat_line_data`　**保留期**: 90 天　（默认 bucket）
- **别名**: seat, yanfeng, 焊装线
- **说明**: 汽车座椅焊装产线（延锋）：FS01~FS11 焊装工位 + A01~A03 辅助区
- **measurement 建模**: measurement = 工位/设备 ID（拓扑节点 normalize 后直通）

## 通用字段（全 measurement 共有）

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `timestamp` | float | - | instant | last | Unix 秒级时间戳（主时间索引）（例: `1753935000.123`） |
| `datetime` | string | - | instant | last | ISO 8601 UTC 时间字符串（例: `2026-07-31T12:30:00.123456+00:00`） |
| `sequence` | int | 件 | cumulative | last | 全局生产序列号，所有工位同步递增（例: `1, 2, 3, ...`） |


## measurement 一览

| measurement | 名称 | 类型 | MQTT topic |
|---|---|---|---|
| `FS01` | 坐垫散件上料预定位工位 | loading | `seat_line/FS01/loading` |
| `FS02` | 坐垫机器人焊接工作站 | welding | `seat_line/FS02/welding` |
| `FS03` | 坐垫焊后校正&初检工位 | inspection | `seat_line/FS03/inspection` |
| `FS04` | 靠背散件上料工位 | loading | `seat_line/FS04/loading` |
| `FS05` | 靠背机器人焊接工作站 | welding | `seat_line/FS05/welding` |
| `FS06` | 调角器压装+骨架合拼工位 | assembly | `seat_line/FS06/assembly` |
| `FS07` | 总成补焊机器人工作站 | welding | `seat_line/FS07/welding` |
| `FS08` | 功能附件装配工位 | assembly | `seat_line/FS08/assembly` |
| `FS09` | 激光尺寸检测工位 | inspection | `seat_line/FS09/inspection` |
| `FS10` | AI视觉&PT抽检工位 | inspection | `seat_line/FS10/inspection` |
| `FS11` | 激光打码&成品下线工位 | offline | `seat_line/FS11/offline` |
| `A01` | 滑轨预装辅线 | auxiliary | `seat_line/A01/pre_assembly` |
| `A02` | 返修隔离区 | auxiliary | `seat_line/A02/rework` |
| `A03` | 原料料架仓储区 | auxiliary | `seat_line/A03/inventory` |

## FS01 — 坐垫散件上料预定位工位

下游: FS02

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS01`） |
| `station_name` | string | instant | last | 工位名称（例: `坐垫散件上料预定位`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(98%) / `WAITING`(2%)） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `101`(缺料), `102`(定位故障)） |
| `operator_id` | string | instant | last | 操作员编号（例: `OP01` ~ `OP04`） |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `output_to` | string | instant | last | 下游工位（例: `FS02`） |
| `input_from` | string | instant | last | 上游来源（例: `A03`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `load_count` | int | 件 | cumulative | last | 累计上料计数（例: 等于 sequence） |
| `cycle_time_s` | float | s | instant | mean | 上料周期耗时（秒）（例: ~76.5s（均值），正态分布） |
| `part_present_left` | int | bool | instant | last | 左零件在位传感器（例: `0`(缺失) / `1`(在位)） |
| `part_present_right` | int | bool | instant | last | 右零件在位传感器（例: `0`(缺失) / `1`(在位)） |
| `fixture_clamped` | int | bool | instant | last | 夹具夹紧状态（例: `0`(未夹紧) / `1`(已夹紧)） |
| `safety_door_closed` | int | bool | instant | last | 安全门闭合状态（例: `0`(开) / `1`(闭合)） |

## FS02 — 坐垫机器人焊接工作站

上游: FS01　下游: FS03

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS02`） |
| `station_name` | string | instant | last | 工位名称（例: `坐垫机器人焊接工作站`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(97%) / `ALARM`(3%)） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ01`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `201`(焊枪堵塞), `202`(电弧不稳), `203`(机器人异常)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出半成品（例: `P01_坐垫焊接半成品`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `output_to` | string | instant | last | 下游工位（例: `FS03`） |
| `input_from` | string | instant | last | 上游来源（例: `FS01`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `weld_current_a` | float | A | instant | mean | 焊接电流（安培）（例: μ=280, σ=15） |
| `weld_voltage_v` | float | V | instant | mean | 焊接电压（伏特）（例: μ=24, σ=1.2） |
| `wire_feed_speed_mm_s` | float | mm/s | instant | mean | 送丝速度（mm/s）（例: μ=120, σ=5） |
| `shield_gas_flow_l_min` | float | L/min | instant | mean | 保护气体流量（L/min）（例: μ=18, σ=1） |
| `weld_time_s` | float | s | instant | mean | 焊接时间（秒）（例: μ=38, σ=2） |
| `spot_count` | int | 点/周期 | per_cycle | last | 焊点数量（例: 24~32 个） |
| `robot_joint_temp_c` | float | ℃ | instant | mean | 机器人关节温度（℃）（例: μ=45℃, σ=5） |
| `robot_power_kw` | float | kW | instant | mean | 机器人实时功率（kW）（例: μ=6.5, σ=0.5） |
| `robot_speed_percent` | float | % | instant | mean | 机器人运行速度百分比（例: μ=90%, σ=3） |
| `output_count` | int | 件 | cumulative | last | 累计产出计数（例: 等于 sequence） |
| `ng_count` | int | 件 | cumulative | last | 不良品计数（例: 报警时 1~3 件） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ=85.5s） |

## FS03 — 坐垫焊后校正&初检工位

上游: FS02　下游: FS04

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS03`） |
| `station_name` | string | instant | last | 工位名称（例: `坐垫焊后校正&初检`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | 操作员编号（例: `OP01` ~ `OP04`） |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `FS02`） |
| `output_to_ok` | string | instant | last | 合格品去向（例: `FS04`） |
| `output_to_ng` | string | instant | last | 不良品去向（例: `A02`） |
| `inspection_result` | string | instant | last | 检测结果（例: `OK`(96%) / `NG`(4%)） |
| `defect_type` | string | instant | last | 缺陷类型（例: `虚焊`, `焊瘤`, `气孔`, `咬边`, `裂纹`, `飞溅`） |
| `defect_severity` | string | instant | last | 缺陷严重等级（例: `MAJOR`(严重) / `MINOR`(轻微)） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `ok_count` | int | 件 | cumulative | last | 累计合格计数（例: seq - ng_count） |
| `ng_count` | int | 件 | cumulative | last | 累计不良计数（例: seq × 4%） |
| `cycle_time_s` | float | s | instant | mean | 检测周期耗时（秒）（例: μ=67.5s） |
| `corrective_action` | string | - | instant | last | 校正措施（例: `人工校正` 或 null） |

## FS04 — 靠背散件上料工位

上游: FS03　下游: FS05

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS04`） |
| `station_name` | string | instant | last | 工位名称（例: `靠背散件上料`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(98%) / `WAITING`(2%)） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `401`, `402`） |
| `operator_id` | string | instant | last | 操作员编号（例: `OP01` ~ `OP04`） |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `A03`） |
| `output_to` | string | instant | last | 下游工位（例: `FS05`） |
| `part_type` | string | instant | last | 来料类型（例: `M02_靠背散件`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `load_count` | int | 件 | cumulative | last | 累计上料计数（例: 等于 sequence） |
| `cycle_time_s` | float | s | instant | mean | 上料周期耗时（秒）（例: μ=74.7s） |
| `part_present` | int | bool | instant | last | 零件在位传感器（例: `0`(缺失) / `1`(在位)） |
| `fixture_clamped` | int | bool | instant | last | 夹具夹紧状态（例: `0`(未夹紧) / `1`(已夹紧)） |

## FS05 — 靠背机器人焊接工作站

上游: FS04　下游: FS06

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS05`） |
| `station_name` | string | instant | last | 工位名称（例: `靠背机器人焊接工作站`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(97%) / `ALARM`(3%)） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ01`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `501`, `502`, `503`） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出半成品（例: `P02_靠背焊接半成品`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `FS04`） |
| `output_to` | string | instant | last | 下游工位（例: `FS06`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `weld_current_a` | float | A | instant | mean | 焊接电流（安培）（例: μ=290, σ=15（高于坐垫）） |
| `weld_voltage_v` | float | V | instant | mean | 焊接电压（伏特）（例: μ=25, σ=1.2） |
| `wire_feed_speed_mm_s` | float | mm/s | instant | mean | 送丝速度（mm/s）（例: μ=125, σ=5） |
| `shield_gas_flow_l_min` | float | L/min | instant | mean | 保护气体流量（L/min）（例: μ=18, σ=1） |
| `weld_time_s` | float | s | instant | mean | 焊接时间（秒）（例: μ=42, σ=3（比坐垫长）） |
| `spot_count` | int | 点/周期 | per_cycle | last | 焊点数量（例: 36~48 个（比坐垫多）） |
| `robot_joint_temp_c` | float | ℃ | instant | mean | 机器人关节温度（℃）（例: μ=47℃, σ=5） |
| `robot_power_kw` | float | kW | instant | mean | 机器人实时功率（kW）（例: μ=7.0, σ=0.5） |
| `robot_speed_percent` | float | % | instant | mean | 机器人运行速度百分比（例: μ=88%, σ=3） |
| `output_count` | int | 件 | cumulative | last | 累计产出计数（例: 等于 sequence） |
| `ng_count` | int | 件 | cumulative | last | 不良品计数（例: 报警时 1~3 件） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ=83.7s） |

## FS06 — 调角器压装+骨架合拼工位

上游: FS05　下游: FS07

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS06`） |
| `station_name` | string | instant | last | 工位名称（例: `调角器压装+骨架合拼`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(97.5%) / `ALARM`(2.5%)） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ02`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `601`~`604`） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出半成品（例: `P03_座椅骨架合装半成品`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `output_to` | string | instant | last | 下游工位（例: `FS07`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `press_force_kn` | float | kN | instant | mean | 压装力（千牛）（例: μ=25, σ=1.5） |
| `press_displacement_mm` | float | mm | instant | mean | 压装位移（mm）（例: μ=12.5, σ=0.3） |
| `press_speed_mm_s` | float | mm/s | instant | mean | 压装速度（mm/s）（例: μ=5, σ=0.3） |
| `recliner_torque_nm` | float | N·m | instant | mean | 调角器扭矩（Nm）（例: μ=45, σ=2） |
| `alignment_ok` | int | bool | instant | last | 合装对位是否合格（例: `0`(不合格1%) / `1`(合格99%)） |
| `cushion_present` | int | bool | instant | last | 坐垫骨架在位（例: `0` / `1`） |
| `backrest_present` | int | bool | instant | last | 靠背骨架在位（例: `0` / `1`） |
| `recliner_left_present` | int | bool | instant | last | 左调角器在位（例: `0` / `1`） |
| `recliner_right_present` | int | bool | instant | last | 右调角器在位（例: `0` / `1`） |
| `slide_rail_left_present` | int | bool | instant | last | 左滑轨在位（例: `0` / `1`） |
| `slide_rail_right_present` | int | bool | instant | last | 右滑轨在位（例: `0` / `1`） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ=81s） |
| `output_count` | int | 件 | cumulative | last | 累计产出计数（例: 等于 sequence） |
| `bolt_torque_nm` | string | - | instant | last | 四颗螺栓扭矩数组（JSON）（例: `[34.2, 36.1, 35.5, 33.8]`） |

## FS07 — 总成补焊机器人工作站

上游: FS06　下游: FS08

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS07`） |
| `station_name` | string | instant | last | 工位名称（例: `总成补焊机器人工作站`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(97%) / `ALARM`(3%)） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ01`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `701`, `702`） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出半成品（例: `补焊后骨架半成品`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `output_to` | string | instant | last | 下游工位（例: `FS08`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `weld_current_a` | float | A | instant | mean | 补焊电流（安培）（例: μ=270, σ=12（低于主焊）） |
| `weld_voltage_v` | float | V | instant | mean | 补焊电压（伏特）（例: μ=23.5, σ=1） |
| `wire_feed_speed_mm_s` | float | mm/s | instant | mean | 送丝速度（mm/s）（例: μ=115, σ=5） |
| `shield_gas_flow_l_min` | float | L/min | instant | mean | 保护气体流量（L/min）（例: μ=17, σ=1） |
| `weld_time_s` | float | s | instant | mean | 补焊时间（秒）（例: μ=20, σ=2） |
| `supplement_spot_count` | int | 点/周期 | per_cycle | last | 补焊焊点数量（例: 8~16 个） |
| `rework_input_count` | int | 件 | cumulative | last | 返修件回流数量（例: 0~2 件/周期） |
| `robot_joint_temp_c` | float | ℃ | instant | mean | 机器人关节温度（℃）（例: μ=48℃, σ=5） |
| `robot_power_kw` | float | kW | instant | mean | 机器人实时功率（kW）（例: μ=6.0, σ=0.5） |
| `robot_speed_percent` | float | % | instant | mean | 机器人运行速度百分比（例: μ=87%, σ=3） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ=79.2s） |
| `output_count` | int | 件 | cumulative | last | 累计产出计数（例: 等于 sequence） |

## FS08 — 功能附件装配工位

上游: FS07　下游: FS09

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS08`） |
| `station_name` | string | instant | last | 工位名称（例: `功能附件装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(98%) / `WAITING`(2%)） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | 报警代码（例: `0`(正常), `801`, `802`） |
| `operator_id` | string | instant | last | 操作员编号（例: `OP01` ~ `OP04`） |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `FS07`） |
| `output_to` | string | instant | last | 下游工位（例: `FS09`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `attached_count` | int | 件/周期 | per_cycle | last | 已装配附件数量（例: 4~6 件） |
| `screw_torque_nm` | float | N·m | instant | mean | 螺钉拧紧扭矩（Nm）（例: μ=8.5, σ=0.5） |
| `clip_engage_ok` | int | bool | instant | last | 卡扣啮合是否正常（例: `0`(异常1%) / `1`(正常99%)） |
| `cycle_time_s` | float | s | instant | mean | 装配周期耗时（秒）（例: μ=72s） |
| `attached_parts` | string | - | instant | last | 已装配附件清单（JSON数组）（例: `["头枕导管","塑料护盖_L","线束卡扣"]`） |

## FS09 — 激光尺寸检测工位

上游: FS08　下游: FS10

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS09`） |
| `station_name` | string | instant | last | 工位名称（例: `激光尺寸检测`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ03`） |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `FS08`） |
| `output_to_ok` | string | instant | last | 合格品去向（例: `FS10`） |
| `output_to_ng` | string | instant | last | 不良品去向（例: `A02`） |
| `inspection_result` | string | instant | last | 检测结果（例: `OK`(96.5%) / `NG`(3.5%)） |
| `max_deviation_point` | string | instant | last | 最大偏差部位（例: `H_point_x_mm`, `seat_width_mm` 等） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `max_deviation_mm` | float | mm | instant | max | 最大偏差绝对值（mm）（例: OK: <0.2 / NG: ≥0.2） |
| `scan_time_s` | float | s | instant | mean | 扫描耗时（秒）（例: μ=25, σ=2） |
| `scan_points_count` | int | 点/周期 | per_cycle | last | 扫描采集点数（例: 48~64 点） |
| `laser_power_percent` | float | % | instant | mean | 激光功率百分比（例: μ=85%, σ=3） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ=76.5s） |
| `ok_count` | int | 件 | cumulative | last | 累计合格计数（例: seq - ng_count） |
| `ng_count` | int | 件 | cumulative | last | 累计超差计数（例: seq × 3.5%） |
| `measurements` | string | - | instant | last | 全部尺寸偏差（JSON对象，6个维度）（例: 见下方子字段） |
| `H_point_x_mm` | string | - | instant | last | H点 X 方向偏差（例: OK: μ=0, σ=0.05 / NG: μ=0, σ=0.15） |
| `H_point_y_mm` | string | - | instant | last | H点 Y 方向偏差（例: 同上） |
| `H_point_z_mm` | string | - | instant | last | H点 Z 方向偏差（例: 同上） |
| `seat_width_mm` | string | - | instant | last | 座椅宽度偏差（例: OK: μ=0, σ=0.08 / NG: μ=0, σ=0.20） |
| `backrest_angle_deg` | string | - | instant | last | 靠背角度偏差（例: OK: μ=0, σ=0.1° / NG: μ=0, σ=0.3°） |
| `mounting_hole_distance_mm` | string | - | instant | last | 安装孔距偏差（例: OK: μ=0, σ=0.04 / NG: μ=0, σ=0.12） |
| `tolerance_mm` | float | - | instant | last | 公差阈值（例: `0.2`） |

## FS10 — AI视觉&PT抽检工位

上游: FS09　下游: FS11

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS10`） |
| `station_name` | string | instant | last | 工位名称（例: `AI视觉PT抽检`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ04`） |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `FS09`） |
| `output_to_ok` | string | instant | last | 合格品去向（例: `FS11`） |
| `output_to_ng` | string | instant | last | 不良品去向（例: `A02`） |
| `inspection_result` | string | instant | last | 检测结果（例: `OK`(97.5%) / `NG`(2.5%)） |
| `defect_type` | string | instant | last | 缺陷类型（例: `焊道外观不良`, `划伤`, `护盖未卡紧`, `标签歪斜`, `线束未固定`, `异物残留`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `ai_score` | float | 分 | instant | mean | AI 检测综合评分（0-100）（例: OK: μ=92 / NG: μ=60） |
| `confidence` | float | % | instant | mean | AI 模型置信度（例: OK: μ=0.95 / NG: μ=0.70） |
| `defect_bbox_count` | int | 个/周期 | per_cycle | last | 检测到的缺陷框数量（例: OK: 0 / NG: 1~3） |
| `capture_count` | int | 次/周期 | per_cycle | last | 单次拍照张数（例: 4~8 张） |
| `inference_time_ms` | int | ms | instant | mean | AI 推理耗时（毫秒）（例: μ=350ms, σ=50） |
| `camera_exposure_us` | int | µs | instant | mean | 相机曝光时间（微秒）（例: 2000~5000μs） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ=73.8s） |
| `ok_count` | int | 件 | cumulative | last | 累计合格计数（例: seq - ng_count） |
| `ng_count` | int | 件 | cumulative | last | 累计缺陷计数（例: seq × 2.5%） |
| `is_sampling_inspection` | int | - | instant | last | 是否为 PT 抽检（例: `0`(全检90%) / `1`(抽检10%)） |

## FS11 — 激光打码&成品下线工位

上游: FS10　

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `FS11`） |
| `station_name` | string | instant | last | 工位名称（例: `激光打码成品下线`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`） |
| `equipment_id` | string | instant | last | 搭载设备（例: `EQ05`） |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出成品（例: `P04_座椅总成成品`） |
| `shift` | string | instant | last | 生产班次（例: `A`(08:00-20:00) / `B`(20:00-次日08:00)） |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 上游来源（例: `FS10`） |
| `output_to` | string | instant | last | 成品去向（例: `WAREHOUSE`） |
| `serial_number` | string | instant | last | 成品序列号（唯一标识，当日流水每日重置）（例: `SEAT-20260811-000001`） |
| `part_number` | string | instant | last | 零件号（例: `SEAT-ASSY-001`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `laser_power_percent` | float | % | instant | mean | 激光打码功率百分比（例: μ=70%, σ=3） |
| `marking_time_s` | float | s | instant | mean | 打码耗时（秒）（例: μ=5, σ=0.5） |
| `marking_quality_ok` | int | bool | instant | last | 打码质量合格（例: `0`(不合格0.5%) / `1`(合格99.5%)） |
| `barcode_readable` | int | bool | instant | last | 条码可读性（例: `0`(不可读) / `1`(可读)） |
| `cycle_time_s` | float | s | instant | mean | 工位节拍（秒）（例: μ≈158s（152×1.04）） |
| `output_count` | int | 件 | cumulative | last | 全局合格下线累计（例: 递增整数） |
| `total_output_today` | int | 件 | per_day | last | 当日合格下线数（生产日界 08:00 重置）（例: 1~280，非全局累计） |
| `production_date` | string | - | instant | last | 生产日期（A 班开班日期）（例: `20260811`） |

## A01 — 滑轨预装辅线

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 区域编号（例: `A01`） |
| `station_name` | string | instant | last | 区域名称（例: `滑轨预装辅线`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(98%) / `WAITING`(2%)） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出物料（例: `M06_滑轨组件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `output_to` | string | instant | last | 供给目标（例: `FS06`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `slide_rail_assy_count` | int | 件 | cumulative | last | 滑轨组件累计组装计数（例: 等于 sequence） |
| `cycle_time_s` | float | s | instant | mean | 预装周期耗时（秒）（例: μ=58.5s） |
| `grease_amount_g` | float | g | instant | mean | 润滑脂涂抹量（克）（例: μ=3.5g, σ=0.2） |
| `slide_force_n` | float | N | instant | mean | 滑轨滑动阻力（牛）（例: μ=15N, σ=2） |
| `left_rail_ok` | int | bool | instant | last | 左滑轨合格（例: `0`(1%不良) / `1`(99%合格)） |
| `right_rail_ok` | int | bool | instant | last | 右滑轨合格（例: `0`(1%不良) / `1`(99%合格)） |
| `buffer_count` | int | 件 | instant | last | 线边缓存数量（例: 2~6 件） |

## A02 — 返修隔离区

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 区域编号（例: `A02`） |
| `station_name` | string | instant | last | 区域名称（例: `返修隔离区`） |
| `status` | string | instant | last | 运行状态（例: `ACTIVE`） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `input_from` | string | instant | last | 不良品来源工位列表（JSON）（例: `["FS03","FS09","FS10"]`） |
| `output_to` | string | instant | last | 返修回流目标（例: `FS07`） |
| `defect_type` | string | instant | last | 缺陷大类（例: `ERR01_焊接不良件`, `ERR02_尺寸超差件`, `ERR03_装配缺陷件`） |
| `received_from_station` | string | instant | last | 不良品来源工位（例: `FS03`, `FS09`, `FS10`） |
| `rework_status` | string | instant | last | 返修状态（例: `待返修`, `返修中`, `已返修合格`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `rework_time_min` | float | min | instant | mean | 单件返修耗时（分钟）（例: μ=25, σ=8（非返修件为 0）） |
| `rework_pass` | int | bool | instant | last | 返修是否通过（例: `0`(10%未通过) / `1`(90%通过)） |
| `scrap_flag` | int | bool | instant | last | 是否直接报废（例: `0`(98%) / `1`(2%报废)） |
| `pending_rework_count` | int | 件 | cumulative | last | 待返修库存数量（例: 0~8 件） |
| `completed_rework_count` | int | 件 | cumulative | last | 累计完成返修数量（例: 递增） |
| `scrap_count` | int | 件 | cumulative | last | 累计报废数量（例: seq × 2%） |

## A03 — 原料料架仓储区

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 区域编号（例: `A03`） |
| `station_name` | string | instant | last | 区域名称（例: `原料料架仓储区`） |
| `status` | string | instant | last | 库存状态（例: `NORMAL`(95%) / `LOW_STOCK_WARNING`(5%)） |
| `equipment_id` | string | instant | last | - |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_line/FS02/welding`） |
| `supply_to` | string | instant | last | 供给目标工位列表（JSON）（例: `["FS01","FS04","FS06"]`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `M01_坐垫散件_stock` | int | 件 | instant | last | M01 坐垫散件库存（例: 80~200 件） |
| `M02_靠背散件_stock` | int | 件 | instant | last | M02 靠背散件库存（例: 80~200 件） |
| `M03_调角器组件_stock` | int | 件 | instant | last | M03 调角器组件库存（例: 150~400 件） |
| `M04_标准紧固件_stock` | int | 件 | instant | last | M04 螺栓等标准件库存（例: 2000~5000 件） |
| `M05_焊接辅料_stock` | int | 件 | instant | last | M05 焊丝/气体等辅料库存（例: 50~200 件） |
| `M06_滑轨组件_stock` | int | 件 | instant | last | M06 滑轨组件库存（例: 100~300 件） |
| `low_stock_alarm` | int | 0/1 | instant | last | 低位库存预警（例: `0`(正常) / `1`(预警)） |
| `last_replenishment_time` | string | - | instant | last | 最近补货时间（ISO8601）（例: `2026-07-31T10:00:00+00:00`） |

## 字段语义约定（field_semantics）

| 字段 | storage_class | semantics | aggregation | 单位 | 备注 |
|---|---|---|---|---|---|
| `output_count` | field | cumulative | last | 件 | - |
| `load_count` | field | cumulative | last | 件 | - |
| `ok_count` | field | cumulative | last | 件 | - |
| `ng_count` | field | cumulative | last | 件 | - |
| `sequence` | field | cumulative | last | 件 | - |
| `total_output_today` | field | per_day | last | 件 | 当日合格下线数, 生产日界(08:00)重置 |
| `slide_rail_assy_count` | field | cumulative | last | 件 | - |
| `completed_rework_count` | field | cumulative | last | 件 | - |
| `pending_rework_count` | field | cumulative | last | 件 | - |
| `scrap_count` | field | cumulative | last | 件 | - |
| `rework_input_count` | field | cumulative | last | 件 | - |
| `attached_count` | field | per_cycle | last | 件/周期 | 单周期装配件数，非累计计数 |
| `spot_count` | field | per_cycle | last | 点/周期 | - |
| `supplement_spot_count` | field | per_cycle | last | 点/周期 | - |
| `capture_count` | field | per_cycle | last | 次/周期 | - |
| `scan_points_count` | field | per_cycle | last | 点/周期 | - |
| `defect_bbox_count` | field | per_cycle | last | 个/周期 | - |
| `cycle_time_s` | field | instant | mean | s | - |
| `weld_current_a` | field | instant | mean | A | - |
| `weld_voltage_v` | field | instant | mean | V | - |
| `wire_feed_speed_mm_s` | field | instant | mean | mm/s | - |
| `shield_gas_flow_l_min` | field | instant | mean | L/min | - |
| `weld_time_s` | field | instant | mean | s | - |
| `robot_joint_temp_c` | field | instant | mean | ℃ | - |
| `robot_power_kw` | field | instant | mean | kW | - |
| `robot_speed_percent` | field | instant | mean | % | - |
| `press_force_kn` | field | instant | mean | kN | - |
| `press_displacement_mm` | field | instant | mean | mm | - |
| `press_speed_mm_s` | field | instant | mean | mm/s | - |
| `recliner_torque_nm` | field | instant | mean | N·m | - |
| `screw_torque_nm` | field | instant | mean | N·m | - |
| `max_deviation_mm` | field | instant | max | mm | - |
| `scan_time_s` | field | instant | mean | s | - |
| `laser_power_percent` | field | instant | mean | % | - |
| `marking_time_s` | field | instant | mean | s | - |
| `ai_score` | field | instant | mean | 分 | - |
| `confidence` | field | instant | mean | % | - |
| `inference_time_ms` | field | instant | mean | ms | - |
| `camera_exposure_us` | field | instant | mean | µs | - |
| `grease_amount_g` | field | instant | mean | g | - |
| `slide_force_n` | field | instant | mean | N | - |
| `buffer_count` | field | instant | last | 件 | - |
| `rework_time_min` | field | instant | mean | min | - |
| `M01_坐垫散件_stock` | field | instant | last | 件 | - |
| `M02_靠背散件_stock` | field | instant | last | 件 | - |
| `M03_调角器组件_stock` | field | instant | last | 件 | - |
| `M04_标准紧固件_stock` | field | instant | last | 件 | - |
| `M05_焊接辅料_stock` | field | instant | last | 件 | - |
| `M06_滑轨组件_stock` | field | instant | last | 件 | - |
| `low_stock_alarm` | field | instant | last | 0/1 | - |
| `alignment_ok` | field | instant | last | bool | - |
| `clip_engage_ok` | field | instant | last | bool | - |
| `marking_quality_ok` | field | instant | last | bool | - |
| `barcode_readable` | field | instant | last | bool | - |
| `rework_pass` | field | instant | last | bool | - |
| `scrap_flag` | field | instant | last | bool | - |
| `part_present_left` | field | instant | last | bool | - |
| `part_present_right` | field | instant | last | bool | - |
| `part_present` | field | instant | last | bool | - |
| `fixture_clamped` | field | instant | last | bool | - |
| `safety_door_closed` | field | instant | last | bool | - |
| `cushion_present` | field | instant | last | bool | - |
| `backrest_present` | field | instant | last | bool | - |
| `recliner_left_present` | field | instant | last | bool | - |
| `recliner_right_present` | field | instant | last | bool | - |
| `slide_rail_left_present` | field | instant | last | bool | - |
| `slide_rail_right_present` | field | instant | last | bool | - |
| `left_rail_ok` | field | instant | last | bool | - |
| `right_rail_ok` | field | instant | last | bool | - |
| `status` | tag | instant | last | enum | - |
| `alarm_code` | tag | instant | last | code | - |
| `station_id` | tag | instant | last | string | - |
| `station_name` | tag | instant | last | string | - |
| `equipment_id` | tag | instant | last | string | - |
| `input_from` | tag | instant | last | string | - |
| `output_to` | tag | instant | last | string | - |
| `product` | tag | instant | last | string | - |
| `mqtt_topic` | tag | instant | last | string | - |
| `operator_id` | tag | instant | last | string | - |
| `shift` | tag | instant | last | string | - |
| `result` | tag | instant | last | string | - |
