---
name: metric-threshold-monitor
description: >
  设备指标阈值告警监控技能。用户可手动为某个设备（工位 FS01-FS11/辅助区
  A01-A03/设备 EQ01-EQ05）的某个时序指标字段设置告警阈值（range 上下限
  或 target 目标值双向偏离），调度器周期轮询 InfluxDB 实测值，按偏离
  10%/20%/30%（可配）分档为 warning/major/severe，经统一通知服务推送
  短信/邮件/Webhook。未设置阈值的指标波动一律不理会。提供 REST API
  (/api/thresholds) 与 CLI 双入口管理规则、干跑评估与事件查询。
license: MIT
argument-hint: '[操作 list|set|delete|check + 设备/字段/阈值参数, 如 "set FS02 weld_current_a upper 150"]'
user-invocable: true
disable-model-invocation: false
---

# 设备指标阈值告警技能

## 技能概述

**可配置的指标哨兵**：针对产线设备的时序指标（焊接电流、电压、送丝速度、
节拍时间等）设置个性化告警阈值。只有用户显式配置了阈值的「设备+指标」才
纳入监控，未配置的一律忽略波动。越界超 10%/20%/30% 时按 warning/major/
severe 分级推送告警，支持连续命中去抖、节流与等级升级去重。

分层定位：**L3 技能层**，编排取数（L1 `device_alarm/metric_reader` +
`seat_device_query`）、引擎（L2 `engine_metric_threshold`）、存储
（L1 `device_alarm/threshold_repo`）、通知（`tools/notify_service`）、
调度（`tools/metric_threshold_scheduler`）。

## 分档标准

偏离百分比 = 越界量 ÷ 基准 × 100%（基准 = deviation_base，缺省取越界侧
阈值/目标值绝对值）

| 等级 | 偏离 | 含义 |
|------|------|------|
| normal | ＜pct_warning | 正常波动，不告警 |
| warning | ≥pct_warning（默认 10%） | 预警：关注趋势、安排点检 |
| major | ≥pct_major（默认 20%） | 较重：介入处理，限时复核 |
| severe | ≥pct_severe（默认 30%） | 严重：立即处置，升级通知 |

阈值模式：
- **range**：设置 upper_limit/lower_limit（至少一个），越界判定方向；
- **target**：设置 target_value，按 |实测-目标| 双向偏离判定。

## 输入参数（CLI）

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| op | string | 是 | list/set/delete/check | `set` |
| device-id | string | 是 | 设备/工位 ID | `FS02` |
| metric-field | string | set/check 必填 | 指标字段名 | `weld_current_a` |
| mode | string | set 可选 | range（默认）/target | `range` |
| upper/lower | float | set 可选 | range 上下限 | `150` / `120` |
| target | float | set 可选 | target 目标值 | `135` |
| pct-warning/major/severe | float | set 可选 | 分档百分比 | `10/20/30` |
| force | flag | 可选 | 跳过指标字段白名单校验 | |

## 数据来源

| 来源 | 用途 |
|------|------|
| `device_metric_thresholds` (MySQL) | 用户配置的规则（enabled=1 才监控） |
| `device_metric_threshold_state` (MySQL) | 运行态：等级/连续命中/错误计数 |
| `device_metric_alarm_events` (MySQL) | 告警事件历史 |
| InfluxDB `seat_line_data` | 设备时序实测值（SeatDeviceQuery） |
| `seat_line_topology.json` | 设备合法性 + key_fields 字段白名单 |

## 工作流程

### CLI 管理规则

```bash
# 列表
python skills/metric-threshold-monitor/scripts/cli_threshold.py --op list --device-id FS02
# 设置（range 上下限）
python skills/metric-threshold-monitor/scripts/cli_threshold.py --op set \
  --device-id FS02 --metric-field weld_current_a --upper 150 --lower 120
# 设置（target 目标值）
python skills/metric-threshold-monitor/scripts/cli_threshold.py --op set \
  --device-id FS02 --metric-field weld_current_a --mode target --target 135
# 删除 / 干跑检查
python skills/metric-threshold-monitor/scripts/cli_threshold.py --op delete --rule-id 1
python skills/metric-threshold-monitor/scripts/cli_threshold.py --op check --device-id FS02 --metric-field weld_current_a
```

### REST API

`/api/thresholds` 全套增删查改 + 干跑评估 + 事件历史（详见
`routes/threshold_routes.py`），规则 ID 由 list/create 返回。

### 自动轮询

由 `tools/metric_threshold_scheduler.py` 内嵌在 server.py 中以 APScheduler
每 60s（`METRIC_THRESHOLD_INTERVAL_SEC` 可调）调度，环境变量
`METRIC_THRESHOLD_MONITOR_ENABLED=1` 启用。按 (设备, 聚合函数, 窗口) 分组
合并查询 InfluxDB，线程池并发（默认 8），等级升级或首次达到去抖阈值才通知，
同等级持续越界去重。

## 产物契约

- 规则/事件均持久化在 MySQL 三表，无文件产物；
- 告警通知经 `tools/notify_service.send_alert` 推送（短信/邮件/Webhook），
  规则可覆盖渠道、分组与节流窗口；
- 事件历史可通过 `GET /api/thresholds/events` 或 CLI `--op list --events` 查询。

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_metric_threshold.py` | L2 纯算法：evaluate / should_notify / LEVEL_ORDER（可 import，无 IO） |
| `cli_threshold.py` | L3 编排入口（`run_check()` 可被调度器/外部直接调用） |
