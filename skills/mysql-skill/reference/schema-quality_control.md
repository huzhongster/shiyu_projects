<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `quality_control` 域表结构

- **引擎**: mysql　**表数**: 7
- **说明**: SPC 控制限/过程能力/参数规格/报警事件/设备状态与计算日志

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`device_parameter_specifications`](#device_parameter_specifications) | 设备参数规格限配置表（USL/LSL，供 CPK/CMK 计算） | 18 | 3 | ✅ |
| [`spc_control_limits`](#spc_control_limits) | SPC 控制限计算结果表（CL/UCL/LCL，按时间窗口保留历史） | 14 | 2 | ✅ |
| [`spc_xbar_r_limits`](#spc_xbar_r_limits) | Xbar-R 子组控制限计算结果表（A2/D3/D4 系数，按时间窗口保留历史） | 18 | 2 | ✅ |
| [`process_capability_index`](#process_capability_index) | 过程能力指数结果表（CPK/CMK，index_type+phase 区分场景） | 20 | 3 | ✅ |
| [`spc_alarm_events`](#spc_alarm_events) | SPC 判异告警事件表（西部电气 8 判异准则） | 14 | 3 | ✅ |
| [`device_status_log`](#device_status_log) | 设备状态变更日志表（验收/大修/新设备标记，自动触发 CMK） | 8 | 2 | ✅ |
| [`quality_calculation_log`](#quality_calculation_log) | 质量指标计算任务执行日志表 | 9 | 2 | ✅ |

## device_parameter_specifications

> 设备参数规格限配置表（USL/LSL，供 CPK/CMK 计算）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 规格配置ID |
| `tenant_id` | VARCHAR(64) | ✗ |  | 'default' | - | 租户ID（预留隔离） |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID（标准化后，如 FS02 / ST50） |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名（如 weld_current_a） |
| `metric_label` | VARCHAR(128) | ✓ |  | NULL | - | 指标中文名（如 焊接电流） |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket（seat_line_data=焊装线, seat_rail_line_data=装配线） |
| `usl` | DOUBLE | ✓ |  | NULL | - | 规格上限 USL（大于等于 LSL） |
| `lsl` | DOUBLE | ✓ |  | NULL | - | 规格下限 LSL |
| `target_value` | DOUBLE | ✓ |  | NULL | - | 目标值（居中目标，用于 Cp 判定偏移） |
| `unit` | VARCHAR(32) | ✓ |  | NULL | - | 计量单位（A/V/mm/kN/N） |
| `source_type` | ENUM('manual','spec_doc','historical_derived','industry_standard') | ✗ |  | 'manual' | - | 规格来源：manual=人工录入 spec_doc=工艺文档 historical_derived=历史3σ推导 industry_standard=行业标准 |
| `requires_review` | TINYINT(1) | ✗ |  | 0 | - | 是否需人工复核（历史推导/行业标准=1） |
| `derived_from_window` | VARCHAR(64) | ✓ |  | NULL | - | 推导来源时间窗口（如 -30d，仅 historical_derived 有值） |
| `enabled` | TINYINT(1) | ✗ |  | 1 | - | 是否启用（参与计算） |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_by` | INT | ✓ |  | NULL | - | 创建人用户ID（预留） |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_spec`: UNIQUE (tenant_id, device_id, metric_field, bucket)
- 索引 `idx_enabled`: (enabled)
- 索引 `idx_device`: (device_id, bucket)

## spc_control_limits

> SPC 控制限计算结果表（CL/UCL/LCL，按时间窗口保留历史）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 记录ID |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名 |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket |
| `cl` | DOUBLE | ✗ |  | - | - | 中心线 CL（样本均值 μ） |
| `ucl` | DOUBLE | ✗ |  | - | - | 上控制限 UCL（μ + 3σ） |
| `lcl` | DOUBLE | ✗ |  | - | - | 下控制限 LCL（μ - 3σ） |
| `sigma` | DOUBLE | ✓ |  | NULL | - | 过程标准差 σ |
| `sample_size` | INT | ✗ |  | - | - | 样本量 |
| `sample_window` | VARCHAR(32) | ✓ |  | NULL | - | 计算窗口描述（如 -30d） |
| `window_start` | DATETIME | ✓ |  | NULL | - | 窗口起始时间 |
| `window_end` | DATETIME | ✓ |  | NULL | - | 窗口结束时间 |
| `calculated_at` | DATETIME | ✗ |  | - | - | 计算时间 |
| `source` | VARCHAR(32) | ✗ |  | 'scheduler' | - | 来源：scheduler=定时任务 manual=手动触发 |

- 索引 `idx_device_field`: (device_id, metric_field, bucket, calculated_at)
- 索引 `idx_calc_time`: (calculated_at)

## spc_xbar_r_limits

> Xbar-R 子组控制限计算结果表（A2/D3/D4 系数，按时间窗口保留历史）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 记录ID |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名 |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket |
| `subgroup_size` | INT | ✗ |  | - | - | 子组大小 n（默认 5） |
| `subgroup_count` | INT | ✗ |  | - | - | 子组数量 k |
| `xbar_cl` | DOUBLE | ✗ |  | - | - | Xbar 中心线（子组均值均值 x̄̄） |
| `xbar_ucl` | DOUBLE | ✗ |  | - | - | Xbar 上控制限（x̄̄ + A2·R̄） |
| `xbar_lcl` | DOUBLE | ✗ |  | - | - | Xbar 下控制限（x̄̄ - A2·R̄） |
| `r_cl` | DOUBLE | ✗ |  | - | - | R 图中心线（平均极差 R̄） |
| `r_ucl` | DOUBLE | ✗ |  | - | - | R 图控制上限（D4·R̄） |
| `r_lcl` | DOUBLE | ✗ |  | - | - | R 图控制下限（D3·R̄） |
| `sigma_est` | DOUBLE | ✓ |  | NULL | - | 过程标准差估计 σ̂ = R̄/d2 |
| `sample_window` | VARCHAR(32) | ✓ |  | NULL | - | 计算窗口描述（如 -30d） |
| `window_start` | DATETIME | ✓ |  | NULL | - | 窗口起始时间 |
| `window_end` | DATETIME | ✓ |  | NULL | - | 窗口结束时间 |
| `calculated_at` | DATETIME | ✗ |  | - | - | 计算时间 |
| `source` | VARCHAR(32) | ✗ |  | 'scheduler' | - | 来源：scheduler=定时任务 manual=手动触发 |

- 索引 `idx_device_field`: (device_id, metric_field, bucket, calculated_at)
- 索引 `idx_calc_time`: (calculated_at)

## process_capability_index

> 过程能力指数结果表（CPK/CMK，index_type+phase 区分场景）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 记录ID |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名 |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket |
| `index_type` | ENUM('CPK','CMK') | ✗ |  | - | - | 指数类型：CPK=量产过程能力 CMK=设备能力 |
| `phase` | ENUM('commissioning','production') | ✗ |  | 'production' | - | 阶段：commissioning=验收期 production=量产期 |
| `cpk_value` | DOUBLE | ✓ |  | NULL | - | Cpk 值 |
| `cp_value` | DOUBLE | ✓ |  | NULL | - | Cp 值 |
| `mean` | DOUBLE | ✓ |  | NULL | - | 样本均值 μ |
| `sigma` | DOUBLE | ✓ |  | NULL | - | 样本标准差 σ |
| `usl` | DOUBLE | ✓ |  | NULL | - | 计算所用规格上限 |
| `lsl` | DOUBLE | ✓ |  | NULL | - | 计算所用规格下限 |
| `sample_size` | INT | ✗ |  | - | - | 样本量 |
| `capability_level` | VARCHAR(16) | ✗ |  | 'unknown' | - | 能力等级：excellent(≥1.67) qualified(1.33-1.67) unqualified(<1.33) unknown(未计算) |
| `material_batch` | VARCHAR(64) | ✓ |  | NULL | - | 物料批次号（CMK 验收记录用） |
| `operator_id` | VARCHAR(32) | ✓ |  | NULL | - | 操作员ID（CMK 验收记录用） |
| `window_start` | DATETIME | ✓ |  | NULL | - | 样本窗口起始时间 |
| `window_end` | DATETIME | ✓ |  | NULL | - | 样本窗口结束时间 |
| `calculated_at` | DATETIME | ✗ |  | - | - | 计算时间 |
| `source` | VARCHAR(32) | ✗ |  | 'scheduler' | - | 来源：scheduler=定时任务 manual=手动触发 |

- 索引 `idx_device_type`: (device_id, metric_field, index_type, bucket, calculated_at)
- 索引 `idx_calc_time`: (calculated_at)
- 索引 `idx_level`: (capability_level)

## spc_alarm_events

> SPC 判异告警事件表（西部电气 8 判异准则）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 事件ID |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名 |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket |
| `alarm_type` | VARCHAR(32) | ✗ |  | - | - | 判异类型：beyond_ucl/beyond_lcl/run_9/trend_6/alternating_14/zone_a_2of3/zone_b_4of5/beyond_2sigma_3/beyond_1sigma_8 |
| `rule_index` | INT | ✗ |  | 0 | - | 西部电气规则编号 1-8 |
| `actual_value` | DOUBLE | ✓ |  | NULL | - | 触发判异时的实际值 |
| `limit_value` | DOUBLE | ✓ |  | NULL | - | 触发判异时的控制限/边界值 |
| `severity` | VARCHAR(16) | ✗ |  | 'warning' | - | 严重度：warning/major/severe（越3σ=severe，规则2-8=warning/major） |
| `detail` | VARCHAR(255) | ✓ |  | NULL | - | 判异描述（如 连续9点位于中心线同侧） |
| `event_time` | DATETIME | ✗ |  | - | - | 事件时间 |
| `acknowledged` | TINYINT(1) | ✗ |  | 0 | - | 是否已确认 |
| `ack_by` | VARCHAR(32) | ✓ |  | NULL | - | 确认人 |
| `ack_at` | DATETIME | ✓ |  | NULL | - | 确认时间 |

- 索引 `idx_device_time`: (device_id, event_time)
- 索引 `idx_type_time`: (alarm_type, event_time)
- 索引 `idx_severity`: (severity, event_time)

## device_status_log

> 设备状态变更日志表（验收/大修/新设备标记，自动触发 CMK）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 记录ID |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket |
| `status_from` | VARCHAR(32) | ✓ |  | NULL | - | 变更前状态 |
| `status_to` | VARCHAR(32) | ✗ |  | - | - | 变更后状态（commissioning=验收/调试） |
| `change_reason` | VARCHAR(255) | ✓ |  | NULL | - | 变更原因（含 验收/大修/新设备 关键词触发 CMK） |
| `operator_id` | VARCHAR(32) | ✓ |  | NULL | - | 操作员ID |
| `changed_at` | DATETIME | ✗ |  | - | - | 变更时间 |

- 索引 `idx_device_time`: (device_id, changed_at)
- 索引 `idx_status_to`: (status_to)

## quality_calculation_log

> 质量指标计算任务执行日志表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 日志ID |
| `task_type` | VARCHAR(32) | ✗ |  | - | - | 任务类型：spc_control_limit/cpk/cmk |
| `device_id` | VARCHAR(32) | ✓ |  | NULL | - | 设备/工位ID（批量任务可为空） |
| `metric_field` | VARCHAR(64) | ✓ |  | NULL | - | 指标字段名 |
| `status` | VARCHAR(16) | ✗ |  | - | - | 执行状态：success/partial/failed |
| `duration_ms` | INT | ✓ |  | NULL | - | 执行耗时（毫秒） |
| `item_count` | INT | ✓ |  | NULL | - | 处理条目数 |
| `error_msg` | VARCHAR(1000) | ✓ |  | NULL | - | 错误信息 |
| `executed_at` | DATETIME | ✗ |  | - | - | 执行时间 |

- 索引 `idx_task_time`: (task_type, executed_at)
- 索引 `idx_status`: (status)
