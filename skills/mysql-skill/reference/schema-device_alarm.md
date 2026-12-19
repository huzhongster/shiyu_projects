<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `device_alarm` 域表结构

- **引擎**: mysql　**表数**: 3
- **说明**: 设备指标阈值/阈值状态/报警事件（metrics 阈值监控体系）

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`device_metric_thresholds`](#device_metric_thresholds) | 设备指标告警阈值规则表 | 26 | 3 | ✅ |
| [`device_metric_threshold_state`](#device_metric_threshold_state) | 设备指标阈值规则运行态表 | 10 | 0 | ✅ |
| [`device_metric_alarm_events`](#device_metric_alarm_events) | 设备指标告警事件历史表 | 15 | 3 | ✅ |

## device_metric_thresholds

> 设备指标告警阈值规则表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 规则ID |
| `tenant_id` | VARCHAR(64) | ✗ |  | 'default' | - | 租户ID（预留隔离） |
| `created_by` | INT | ✓ |  | NULL | - | 创建人用户ID（预留） |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID（标准化后，如 FS02） |
| `measurement` | VARCHAR(64) | ✓ |  | NULL | - | InfluxDB measurement，留空则按设备推导 |
| `bucket` | VARCHAR(64) | ✗ |  | 'seat_line_data' | - | InfluxDB bucket（seat_line_data=座椅焊装线, seat_rail_line_data=第二排骨架线） |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名（如 weld_current_a） |
| `metric_label` | VARCHAR(128) | ✓ |  | NULL | - | 指标中文名（告警文案用） |
| `mode` | ENUM('range','target') | ✗ |  | 'range' | - | 阈值模式：range=上下限 target=目标值双向偏离 |
| `upper_limit` | DOUBLE | ✓ |  | NULL | - | 上限（range模式） |
| `lower_limit` | DOUBLE | ✓ |  | NULL | - | 下限（range模式） |
| `target_value` | DOUBLE | ✓ |  | NULL | - | 目标值（target模式） |
| `deviation_base` | DOUBLE | ✓ |  | NULL | - | 偏离百分比分母覆盖值（阈值接近0时必填） |
| `pct_warning` | DOUBLE | ✗ |  | 10 | - | warning 偏离百分比 |
| `pct_major` | DOUBLE | ✗ |  | 20 | - | major 偏离百分比 |
| `pct_severe` | DOUBLE | ✗ |  | 30 | - | severe 偏离百分比 |
| `agg_fn` | ENUM('last','mean','max','min') | ✗ |  | 'last' | - | 取数聚合函数 |
| `window_sec` | INT | ✗ |  | 300 | - | 取数回溯窗口（秒） |
| `consecutive_required` | INT | ✗ |  | 1 | - | 连续命中次数才告警（去抖） |
| `throttle_sec` | INT | ✓ |  | NULL | - | 覆盖全局节流窗口（秒），NULL=用 notify_config |
| `notify_channels` | JSON | ✓ |  | NULL | - | 覆盖渠道列表，NULL=按级别路由 |
| `notify_groups` | JSON | ✓ |  | NULL | - | 覆盖收件人分组，NULL=按级别路由 |
| `enabled` | TINYINT(1) | ✗ |  | 1 | - | 是否启用 |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_rule`: UNIQUE (tenant_id, device_id, metric_field, bucket)
- 索引 `idx_enabled`: (enabled)
- 索引 `idx_device`: (device_id)

## device_metric_threshold_state

> 设备指标阈值规则运行态表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `rule_id` | BIGINT | ✓ | 🔴PRI | - | - | 规则ID（关联 device_metric_thresholds.id） |
| `last_level` | VARCHAR(16) | ✗ |  | 'normal' | - | 最近一次等级（升级去重依据） |
| `breach_streak` | INT | ✗ |  | 0 | - | 连续越界次数 |
| `last_eval_value` | DOUBLE | ✓ |  | NULL | - | 最近一次评估值 |
| `last_deviation_pct` | DOUBLE | ✓ |  | NULL | - | 最近一次偏离百分比 |
| `last_eval_at` | DATETIME | ✓ |  | NULL | - | 最近评估时间 |
| `last_notified_at` | DATETIME | ✓ |  | NULL | - | 最近通知时间 |
| `error_count` | INT | ✗ |  | 0 | - | 连续取数失败次数 |
| `last_error` | VARCHAR(255) | ✓ |  | NULL | - | 最近错误信息 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |


## device_metric_alarm_events

> 设备指标告警事件历史表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 事件ID |
| `rule_id` | BIGINT | ✗ |  | - | - | 规则ID |
| `device_id` | VARCHAR(32) | ✗ |  | - | - | 设备/工位ID |
| `metric_field` | VARCHAR(64) | ✗ |  | - | - | 指标字段名 |
| `level` | VARCHAR(16) | ✗ |  | - | - | 告警等级 warning/major/severe |
| `prev_level` | VARCHAR(16) | ✗ |  | 'normal' | - | 上一等级 |
| `actual_value` | DOUBLE | ✗ |  | - | - | 实际值 |
| `limit_value` | DOUBLE | ✓ |  | NULL | - | 越界侧阈值/目标值 |
| `breach_side` | ENUM('above','below') | ✓ |  | NULL | - | 越界方向 |
| `deviation_pct` | DOUBLE | ✗ |  | - | - | 偏离百分比 |
| `title` | VARCHAR(255) | ✓ |  | NULL | - | 告警标题 |
| `message` | TEXT | ✓ |  | NULL | - | 告警正文 |
| `notified` | TINYINT(1) | ✗ |  | 0 | - | 是否已通知 |
| `notify_result` | JSON | ✓ |  | NULL | - | 通知结果 |
| `event_time` | DATETIME | ✗ |  | - | - | 事件时间 |

- 索引 `idx_rule_time`: (rule_id, event_time)
- 索引 `idx_device_time`: (device_id, event_time)
- 索引 `idx_level`: (level)
