<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# seat_rail 产线 InfluxDB 数据字典

- **Bucket**: `seat_rail_line_data`　**保留期**: 90 天　
- **别名**: seatrail, 滑轨线, 骨架线
- **说明**: 座椅滑轨/骨架装配产线：ST00~ST90 装配检测工位 + RA01 返修区
- **measurement 建模**: measurement = 工位/设备 ID（拓扑节点 normalize 后直通）

## 通用字段（全 measurement 共有）

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `timestamp` | float | - | instant | last | Unix 秒级时间戳（主时间索引）（例: `1753935000.123`） |
| `datetime` | string | - | instant | last | ISO 8601 UTC 时间字符串（例: `2026-08-06T12:30:00.123456+00:00`） |
| `sequence` | int | 件 | cumulative | last | 全局生产序列号（ST00~ST80 同步递增；ST90 为合格下线序号，仅合格品）（例: `1, 2, 3, ...`） |
| `cycle_time_s` | float | s | instant | mean | 工位实际节拍（围绕名义节拍 ×1.04 均值正态分布）（例: `226.7`） |


## measurement 一览

| measurement | 名称 | 类型 | MQTT topic |
|---|---|---|---|
| `ST00` | 滑轨装配 | loading | `seat_rail_line/ST00/rail_assembly` |
| `ST10` | 滑轨座盆装配 | assembly | `seat_rail_line/ST10/seat_pan_assy` |
| `ST20` | 靠背骨架装配 | assembly | `seat_rail_line/ST20/frame_assy` |
| `ST30` | 拧紧线装配 | assembly | `seat_rail_line/ST30/tightening` |
| `ST40` | 线束装配 | assembly | `seat_rail_line/ST40/harness_assy` |
| `ST50` | 滑轨力检测 | inspection | `seat_rail_line/ST50/rail_force_test` |
| `ST60` | 40%靠背骨架性能测试 | inspection | `seat_rail_line/ST60/perf_test_40` |
| `ST70` | 60%靠背骨架性能测试 | inspection | `seat_rail_line/ST70/perf_test_60` |
| `ST80` | 终检质量墙 | inspection | `seat_rail_line/ST80/final_quality` |
| `ST90` | 卸装 | offline | `seat_rail_line/ST90/unload` |
| `RA01` | 返修隔离区 | auxiliary | `seat_rail_line/RA01/rework` |

## ST00 — 滑轨装配

下游: ST10

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST00`） |
| `station_name` | string | instant | last | 工位名称（例: `滑轨装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `WAITING`(~9.5%)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R10` ~ `EQ-R90`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1001`(缺料), `1002`(直线度超差)） |
| `operator_id` | string | instant | last | 操作员编号（例: `OP01` ~ `OP04`） |
| `product` | string | instant | last | 产出物料（例: `M_滑轨组件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | 上游来源（例: `WAREHOUSE`） |
| `output_to` | string | instant | last | 下游工位（例: `ST10`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `load_count` | int | 件 | cumulative | last | 累计上料计数（例: = sequence） |
| `rail_length_mm` | float | mm | instant | mean | 滑轨长度（例: ~520.0mm） |
| `rail_straightness_mm_m` | float | mm/m | instant | max | 滑轨直线度（例: ~0.3 mm/m） |
| `slider_position_ok` | int | bool | instant | last | 滑块位置状态（例: 0/1） |
| `left_rail_present` | int | bool | instant | last | 左滑轨在位（例: 0/1） |
| `right_rail_present` | int | bool | instant | last | 右滑轨在位（例: 0/1） |
| `fixture_clamped` | int | bool | instant | last | 夹具夹紧（例: 0/1） |
| `safety_door_closed` | int | bool | instant | last | 安全门闭合（例: 0/1） |

## ST10 — 滑轨座盆装配

上游: ST00　下游: ST20

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`） |
| `station_name` | string | instant | last | 工位名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `ALARM`(~9.5%)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R10`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1010`(扭矩不足), `1011`(定位销未到位)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出件（例: `P10_座盆滑轨合装件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to` | string | instant | last | - |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `bolt_torque_nm` | float | N·m | instant | mean | 座盆螺栓扭矩（例: ~28 Nm） |
| `seat_pan_gap_mm` | float | mm | instant | mean | 座盆与滑轨间隙（例: ~0.5mm） |
| `press_force_kn` | float | kN | instant | mean | 压装力（例: ~18 kN） |
| `bolt_count` | float | 件/周期 | per_cycle | last | - |
| `bolt_ok_count` | float | 件/周期 | per_cycle | last | - |
| `seat_pan_present` | int | bool | instant | last | 座盆在位（例: 0/1） |
| `rail_present` | int | bool | instant | last | 滑轨在位（例: 0/1） |
| `locator_pin_engaged` | int | bool | instant | last | 定位销到位（例: 0/1） |
| `output_count` | int | 件 | cumulative | last | 累计产出（例: = sequence） |

## ST20 — 靠背骨架装配

上游: ST10　下游: ST30

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `ALARM`(~9.5%)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R20`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1020`(焊接异常), `1021`(铆接不良), `1022`(骨架歪斜)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出件（例: `P20_靠背骨架半成品`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to` | string | instant | last | - |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `weld_current_a` | float | A | instant | mean | 焊接电流（例: ~285A） |
| `weld_voltage_v` | float | V | instant | mean | 焊接电压（例: ~24.5V） |
| `rivet_force_kn` | float | kN | instant | mean | 铆接力（例: ~32 kN） |
| `frame_alignment_mm` | float | mm | instant | mean | 骨架对齐度（例: ~0.4mm） |
| `spot_count` | int | 点/周期 | per_cycle | last | 焊点数量（例: 30~40） |
| `backrest_frame_present` | int | bool | instant | last | 骨架在位（例: 0/1） |
| `hinge_left_present` | bool | bool | instant | last | - |
| `hinge_right_present` | bool | bool | instant | last | - |
| `output_count` | int | 件 | cumulative | last | 累计产出（例: = sequence） |
| `hinge_left/right_present` | int | - | instant | last | 左右铰链在位（例: 0/1） |

## ST30 — 拧紧线装配

上游: ST20　下游: ST40

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `ALARM`(~9.5%)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R30`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1030`(扭矩超差), `1031`(轴卡死)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出件（例: `P30_拧紧完成件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to` | string | instant | last | - |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `spindle_count` | int | 轴/周期 | per_cycle | last | 拧紧轴数（例: 6） |
| `axis_torque_nm` | string | N·m | instant | mean | 各轴扭矩（JSON 数组）（例: `[35.1, 34.8, ...]`） |
| `tighten_angle_deg` | float | ° | instant | mean | 拧紧角度（例: ~90°） |
| `retighten_count` | int | 次/周期 | per_cycle | last | 复拧次数（例: 0~2） |
| `ok_tighten_count` | int | 点/周期 | per_cycle | last | 合格拧紧数（例: 6（正常）） |
| `ng_tighten_count` | int | 点/周期 | per_cycle | last | 不合格数（例: 0（正常）） |
| `output_count` | int | 件 | cumulative | last | 累计产出（例: = sequence） |

## ST40 — 线束装配

上游: ST30　下游: ST50

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `ALARM`(~9.5%)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R40`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1040`(连接器未插到位), `1041`(导通异常)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 产出件（例: `P40_线束装配件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to` | string | instant | last | - |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `clip_count` | int | 件/周期 | per_cycle | last | 线束卡扣数量（例: 10~14） |
| `connector_count` | int | 件/周期 | per_cycle | last | 连接器数量（例: 6） |
| `connector_insert_force_n` | float | N | instant | mean | 连接器插拔力（例: ~25N） |
| `routing_check_ok` | int | bool | instant | last | 布线路径检测（例: 0/1） |
| `continuity_test_ok` | int | bool | instant | last | 导通测试（例: 0/1） |
| `short_circuit_check_ok` | int | bool | instant | last | 短路检测（例: 0/1） |
| `output_count` | int | 件 | cumulative | last | 累计产出（例: = sequence） |

## ST50 — 滑轨力检测

上游: ST40　下游: ST60

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `WAITING`(判NG) / `ALARM`(停机)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R50`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1050`(滑轨阻力超差), `1051`(推入力不足)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 检测件（例: `P50_滑轨力检测件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | 上游（例: `ST40`） |
| `output_to_ok` | string | instant | last | - |
| `output_to_ng` | string | instant | last | - |
| `inspection_result` | string | instant | last | 判定结果（例: `OK`(~89.4%) / `NG`(~1.2%) / `N/A`(~9.5% 停机)） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `slide_resistance_n` | float | N | instant | mean | 滑动阻力（例: ~22N（NG ~45N）） |
| `push_force_n` | float | N | instant | mean | 推入力（例: ~60N（NG ~110N）） |
| `return_force_n` | float | N | instant | mean | 回程力（例: ~55N） |
| `friction_coeff` | float | 系数 | instant | mean | 摩擦系数（例: ~0.28（NG ~0.55）） |
| `test_speed_mm_s` | float | mm/s | instant | mean | 测试速度（例: 100） |
| `travel_mm` | float | mm | instant | mean | 行程（例: ~480mm） |
| `max_force_n` | float | N | instant | max | 最大力（例: ~75N） |
| `tolerance_n` | float | N | instant | last | 允许上限（例: 80N） |
| `ok_count` | float | 件 | cumulative | last | - |
| `ng_count` | float | 件 | cumulative | last | - |

## ST60 — 40%靠背骨架性能测试

上游: ST50　下游: ST70

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `WAITING`(判NG) / `ALARM`(停机)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R60`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1060`(位移超限), `1061`(铰链滑移)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 测试件（例: `P60_40%性能测试件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to_ok` | string | instant | last | - |
| `output_to_ng` | string | instant | last | - |
| `inspection_result` | string | instant | last | 判定结果（例: `OK`(~89.5%) / `NG`(~1.0%) / `N/A`(~9.5% 停机)） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `load_percent` | int | % | instant | last | 载荷比例（例: 40） |
| `applied_load_n` | float | N | instant | mean | 施加载荷（例: 400N） |
| `max_displacement_mm` | float | mm | instant | max | 最大位移（例: ~18mm（NG ~30mm）） |
| `permanent_deformation_mm` | float | mm | instant | max | 残余变形（例: ~2.0mm） |
| `hinge_slip_ok` | int | bool | instant | last | 铰链滑移检测（例: 0/1） |
| `load_hold_time_s` | float | s | instant | mean | 保载时间（例: 10s） |
| `displacement_limit_mm` | float | mm | instant | last | 位移限值（例: 25mm） |
| `ok_count` | float | 件 | cumulative | last | - |
| `ng_count` | float | 件 | cumulative | last | - |

## ST70 — 60%靠背骨架性能测试

上游: ST60　下游: ST80

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `WAITING`(判NG) / `ALARM`(停机)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R70`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1070`(位移超限), `1071`(调角器锁止失败)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 测试件（例: `P70_60%性能测试件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to_ok` | string | instant | last | - |
| `output_to_ng` | string | instant | last | - |
| `inspection_result` | string | instant | last | 判定结果（例: `OK`(~89.3%) / `NG`(~1.2%) / `N/A`(~9.5% 停机)） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `load_percent` | int | % | instant | last | 载荷比例（例: 60） |
| `applied_load_n` | float | N | instant | mean | 施加载荷（例: 600N） |
| `max_displacement_mm` | float | mm | instant | max | 最大位移（例: ~22mm（NG ~36mm）） |
| `permanent_deformation_mm` | float | mm | instant | max | 残余变形（例: ~2.5mm） |
| `recliner_lock_ok` | int | bool | instant | last | 调角器锁止检测（例: 0/1） |
| `recliner_torque_nm` | float | N·m | instant | mean | 调角器扭矩（例: ~50 Nm） |
| `load_hold_time_s` | float | s | instant | mean | 保载时间（例: 10s） |
| `displacement_limit_mm` | float | mm | instant | last | 位移限值（例: 30mm） |
| `ok_count` | float | 件 | cumulative | last | - |
| `ng_count` | float | 件 | cumulative | last | - |

## ST80 — 终检质量墙

上游: ST70　下游: ST90

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(~90.5%) / `WAITING`(判NG) / `ALARM`(停机)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R80`） |
| `alarm_code` | string | instant | last | 报警代码（例: `0`, `1080`(外观/尺寸超差), `1081`(扭矩复测超差)） |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 检测件（例: `P80_终检合格件`） |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to_ok` | string | instant | last | - |
| `output_to_ng` | string | instant | last | - |
| `inspection_result` | string | instant | last | 判定结果（例: `OK`(~89.0%) / `NG`(~1.5%) / `N/A`(~9.5% 停机)） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `appearance_ok` | int | bool | instant | last | 外观检查（例: 0/1） |
| `dimension_ok` | int | bool | instant | last | 尺寸检查（例: 0/1） |
| `function_ok` | int | bool | instant | last | 功能检查（例: 0/1） |
| `torque_recheck_ok` | int | bool | instant | last | 扭矩复测（例: 0/1） |
| `quality_score` | float | 分 | instant | mean | 综合得分（例: ~95（NG ~68）） |
| `check_point_count` | int | 点/周期 | per_cycle | last | 检查点数（例: 48） |
| `fail_point_count` | int | 点/周期 | per_cycle | last | 不合格点数（例: 0~1） |
| `pass_threshold` | float | 分 | instant | last | 合格阈值（例: 85） |
| `ok_count` | float | 件 | cumulative | last | - |
| `ng_count` | float | 件 | cumulative | last | - |

## ST90 — 卸装

上游: ST80　

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 运行状态（例: `RUNNING`(仅合格品下线)） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R90`） |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | 成品（例: `P90_座椅骨架总成成品`） |
| `shift` | string | instant | last | 班次（12h）（例: `A`(08:00-20:00) / `B`(20:00-次日08:00)） |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |
| `input_from` | string | instant | last | - |
| `output_to` | string | instant | last | - |
| `serial_number` | string | instant | last | 产品序列号（当日第 N 台合格品，每日从 000001 起）（例: `RAIL-20260806-000001`） |
| `part_number` | string | instant | last | 零件号（例: `RAIL-ASSY-2ND-ROW`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `production_date` | string | string | instant | last | 生产日期（A 班开班日；00:00-06:15 的 B 班记录归属前一个生产日）（例: `20260806`） |
| `label_printed` | bool | bool | instant | last | 标签打印（例: true） |
| `barcode_readable` | bool | bool | instant | last | 条码可读（例: true） |
| `unload_time_s` | float | s | instant | mean | 卸装耗时（例: ~20s） |
| `output_count` | int | 件 | cumulative | last | 全局累计合格下线（跨日不重置，= ST90 sequence）（例: 单调递增） |
| `total_output_today` | int | 件 | per_day | last | 当日下线数（每个生产日重置，非全局累计）（例: ≤ 324） |

## RA01 — 返修隔离区

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|
| `station_id` | string | instant | last | 工位编号（例: `ST10`, `ST50`） |
| `station_name` | string | instant | last | 工位中文名称（例: `滑轨座盆装配`） |
| `status` | string | instant | last | 当前运行状态（例: `RUNNING`, `WAITING`, `ALARM`） |
| `equipment_id` | string | instant | last | 设备编号（例: `EQ-R10` ~ `EQ-R90`） |
| `alarm_code` | string | instant | last | - |
| `operator_id` | string | instant | last | - |
| `product` | string | instant | last | - |
| `shift` | string | instant | last | - |
| `mqtt_topic` | string | instant | last | 消息来源 MQTT 主题（例: `seat_rail_line/ST50/rail_force_test`） |

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `pending_rework_count` | float | 件 | cumulative | last | - |
| `completed_rework_count` | float | 件 | cumulative | last | - |
| `scrap_count` | float | 件 | cumulative | last | - |

## 字段语义约定（field_semantics）

| 字段 | storage_class | semantics | aggregation | 单位 | 备注 |
|---|---|---|---|---|---|
| `output_count` | field | cumulative | last | 件 | - |
| `load_count` | field | cumulative | last | 件 | - |
| `ok_count` | field | cumulative | last | 件 | - |
| `ng_count` | field | cumulative | last | 件 | - |
| `total_output_today` | field | per_day | last | 件 | - |
| `sequence` | field | cumulative | last | 件 | - |
| `spot_count` | field | per_cycle | last | 点/周期 | - |
| `spindle_count` | field | per_cycle | last | 轴/周期 | - |
| `bolt_count` | field | per_cycle | last | 件/周期 | - |
| `bolt_ok_count` | field | per_cycle | last | 件/周期 | - |
| `ok_tighten_count` | field | per_cycle | last | 点/周期 | - |
| `ng_tighten_count` | field | per_cycle | last | 点/周期 | - |
| `retighten_count` | field | per_cycle | last | 次/周期 | - |
| `clip_count` | field | per_cycle | last | 件/周期 | - |
| `connector_count` | field | per_cycle | last | 件/周期 | - |
| `check_point_count` | field | per_cycle | last | 点/周期 | - |
| `fail_point_count` | field | per_cycle | last | 点/周期 | - |
| `cycle_time_s` | field | instant | mean | s | - |
| `rail_length_mm` | field | instant | mean | mm | - |
| `rail_straightness_mm_m` | field | instant | max | mm/m | - |
| `bolt_torque_nm` | field | instant | mean | N·m | - |
| `seat_pan_gap_mm` | field | instant | mean | mm | - |
| `press_force_kn` | field | instant | mean | kN | - |
| `weld_current_a` | field | instant | mean | A | - |
| `weld_voltage_v` | field | instant | mean | V | - |
| `rivet_force_kn` | field | instant | mean | kN | - |
| `frame_alignment_mm` | field | instant | mean | mm | - |
| `axis_torque_nm` | field | instant | mean | N·m | - |
| `tighten_angle_deg` | field | instant | mean | ° | - |
| `connector_insert_force_n` | field | instant | mean | N | - |
| `slide_resistance_n` | field | instant | mean | N | - |
| `push_force_n` | field | instant | mean | N | - |
| `return_force_n` | field | instant | mean | N | - |
| `friction_coeff` | field | instant | mean | 系数 | - |
| `test_speed_mm_s` | field | instant | mean | mm/s | - |
| `travel_mm` | field | instant | mean | mm | - |
| `max_force_n` | field | instant | max | N | - |
| `tolerance_n` | field | instant | last | N | - |
| `load_percent` | field | instant | last | % | - |
| `applied_load_n` | field | instant | mean | N | - |
| `max_displacement_mm` | field | instant | max | mm | - |
| `permanent_deformation_mm` | field | instant | max | mm | - |
| `load_hold_time_s` | field | instant | mean | s | - |
| `displacement_limit_mm` | field | instant | last | mm | - |
| `recliner_torque_nm` | field | instant | mean | N·m | - |
| `quality_score` | field | instant | mean | 分 | - |
| `pass_threshold` | field | instant | last | 分 | - |
| `unload_time_s` | field | instant | mean | s | - |
| `pending_rework_count` | field | cumulative | last | 件 | - |
| `completed_rework_count` | field | cumulative | last | 件 | - |
| `scrap_count` | field | cumulative | last | 件 | - |
| `slider_position_ok` | field | instant | last | bool | - |
| `left_rail_present` | field | instant | last | bool | - |
| `right_rail_present` | field | instant | last | bool | - |
| `fixture_clamped` | field | instant | last | bool | - |
| `safety_door_closed` | field | instant | last | bool | - |
| `seat_pan_present` | field | instant | last | bool | - |
| `rail_present` | field | instant | last | bool | - |
| `locator_pin_engaged` | field | instant | last | bool | - |
| `backrest_frame_present` | field | instant | last | bool | - |
| `hinge_left_present` | field | instant | last | bool | - |
| `hinge_right_present` | field | instant | last | bool | - |
| `routing_check_ok` | field | instant | last | bool | - |
| `continuity_test_ok` | field | instant | last | bool | - |
| `short_circuit_check_ok` | field | instant | last | bool | - |
| `hinge_slip_ok` | field | instant | last | bool | - |
| `recliner_lock_ok` | field | instant | last | bool | - |
| `appearance_ok` | field | instant | last | bool | - |
| `dimension_ok` | field | instant | last | bool | - |
| `function_ok` | field | instant | last | bool | - |
| `torque_recheck_ok` | field | instant | last | bool | - |
| `label_printed` | field | instant | last | bool | - |
| `barcode_readable` | field | instant | last | bool | - |
| `serial_number` | tag | instant | last | string | - |
| `part_number` | tag | instant | last | string | - |
| `production_date` | tag | instant | last | string | - |
| `status` | tag | instant | last | enum | - |
| `alarm_code` | tag | instant | last | code | - |
| `station_id` | tag | instant | last | string | - |
| `station_name` | tag | instant | last | string | - |
| `equipment_id` | tag | instant | last | string | - |
| `input_from` | tag | instant | last | string | - |
| `output_to` | tag | instant | last | string | - |
| `output_to_ok` | tag | instant | last | string | - |
| `output_to_ng` | tag | instant | last | string | - |
| `product` | tag | instant | last | string | - |
| `inspection_result` | tag | instant | last | string | - |
| `shift` | tag | instant | last | string | - |
| `mqtt_topic` | tag | instant | last | string | - |
