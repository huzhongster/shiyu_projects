---
name: downtime-monitor
description: >
  产线停线风险实时监控技能。基于「停机时长 ÷ 生产节拍」的制造业通用分档
  标准 (30%/100%/200% 单次; 5%/10% 班次累计)，评估 MySQL/InfluxDB 中的
  停机事件风险等级，生成告警产物与 Markdown 日报，并可经统一通知服务
  推送短信/邮件/Webhook。检出重大停机时给出人工触发动态重排的指引，
  实现「现场异常 → 排产计划反馈」的监控入口。
license: MIT
argument-hint: '[客户标识/关键词 + 可选窗口, 如 "理想 最近5分钟"]'
user-invocable: true
disable-model-invocation: false
---

# 产线停线风险监控技能

## 技能概述

APS 智能排产闭环的**监控哨兵**：以每分钟一次的 cron 式频率 (或按需手动)
检测产线停机事件，按停线占比分档评估风险，将客户现场异常实时反馈到
排产体系。检出重大停机 (≥100% 节拍) 时产出告警报告，由人工确认后触发
`dynamic-reschedule` 更新日/周计划。

分层定位：**L3 技能层**，编排取数 (L1 `aps_data_access`)、
引擎 (L2 `engine_downtime_risk`)、契约写产物 (L4 `aps_contract`)、
通知 (`tools/notify_service`)。

## 风险分档标准

停线占比 = 停机时长 ÷ 产线节拍 × 100%

| 等级 | 单次停机占比 | 含义与处置 |
|------|-------------|-----------|
| normal | ＜30% | 短停/瞬时故障，缓冲可消化，不告警 |
| warning | 30%～＜100% | 预警点检：记录根因、统计频次；同工位窗口内 ≥2 次自动升级 |
| major | 100%～＜200% | 重大停机，损失 ≥1 件产能，触发 8D/快速改善，评估人工重排 |
| severe | ≥200% | 严重失控，产出断层，立即升级 + 人工重排更新计划 |

| 等级 | 班次累计占比 | 含义 |
|------|-------------|------|
| normal | ＜5% | 正常 |
| warning | 5%～＜10% | 预警 |
| critical | ≥10% | 严重风险，OEE 大幅下滑 |

进行中停机 (`end_time` 为空) 按 `now - start_time` 实时折算。

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| customer | string | 是 | 客户标识或中文关键词 | `理想` |
| window-min | int | 否 | 观察窗口分钟数，默认 5 | `5` |
| machine | string | 否 | 仅监控指定设备/产线 | `CNC-02` |
| notify | flag | 否 | 检出告警时发送短信/邮件/Webhook | |
| no-influx | flag | 否 | 跳过 InfluxDB 仅用 MySQL | |

## 数据来源

| 来源 | 用途 |
|------|------|
| `aps_line_resources` (L1) | 节拍 takt_time_sec = 日开机时间×3600÷设计产能 |
| `oee_downtime_events` (MySQL) | 停机事件 (含进行中) + 班次累计 |
| InfluxDB (MQTT 实时链路) | 秒级实时停机事件，不可用时自动降级 |
| `APS_REGISTRY[customer].monitor` | machine_id↔line_id 映射、班次理论生产时间 |

## 工作流程

### 手动/按需运行

```bash
python skills/downtime-monitor/scripts/cli_monitor.py \
  --customer 理想 --window-min 5 --notify
```

是否检出告警以 stdout 的 `[ALERT]` 行与产物 JSON 为准。

### 每分钟自动监控

由 `tools/downtime_monitor_scheduler.py` 内嵌在 server.py 中以 APScheduler
每 60s 调度一次，环境变量 `DOWNTIME_MONITOR_ENABLED=1` 启用。
告警按「同客户同等级」去重节流，等级升级时才重发。

### 反馈到排产计划 (人工闭环)

检出 major/severe 后，告警日报中附现成重排命令，人工确认后执行：

```bash
python skills/dynamic-reschedule/scripts/cli_reschedule.py \
  --customer <客户> --start <YYYY-MM-DD> --end <YYYY-MM-DD>
```

## 产物契约

- 阶段码：`downtime_risk`
- 路径：`log/output/aps/downtime_risk_{customer}_{YYYYMMDD}.json`
- 结构：`payload:{alerts[], shift_alerts[], skipped[], summary}`
- Markdown 日报：`log/output/monitor/downtime_alerts_{YYYYMMDD}.md` (当日追加)

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_downtime_risk.py` | L2 纯算法：单次/累计分档 + 升级规则 (可 import) |
| `cli_monitor.py` | L3 编排入口 (`run_monitor()` 可被调度器直接调用) |
