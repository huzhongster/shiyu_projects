---
name: paint-anomaly-scan
description: 江淮涂装车间设备时序异常检测（越限 / 抖动 / 异常抖动 / 野值 / 漂移 / 卡滞）。用户问“这台设备最近有没有异常”“哪些测点在抖”“振动/温度/电流/转速有没有越限”“这个时间段有没有野值”“帮我扫一下涂装设备测点”时使用。只读 TDengine，不写告警池、不改阈值；告警落库由周期巡检 ts_limit/ts_anomaly 负责。
license: internal-poc
compatibility: 只读。需要 TDengine `paint_ts`（100 子表 / 60 s 采样，数据窗口以实时查询为准）与 skills/_shared/jac_ts.py；指标阈值见 conf/ts_anomaly_rules.json（手册第 14 章建议值）。
allowed-tools: ts_query ts_profile run_skill
metadata:
  domain: jac-paint-shop
  store: tdengine
  version: "1.0"
  owner: jac-poc
---

# paint-anomaly-scan

设备时序异常检测。**只做检测与出清单，不做根因归因、不写工单**——归因交给
`paint-diagnose` 子 Agent。

## 何时用

- “EAU103 最近 2 小时振动是不是在抖？”
- “当前数据窗口内这台风机有没有越限/野值？”
- “把当前窗口所有设备扫一遍，给我异常清单。”
- 需要区分 **抖动 JIT / 异常抖动 AJIT / 野值 OUT / 越限 OOL / 漂移 CHR**。

## 何时不用

- 需要根因判断、责任归属、整改建议 → `paint-diagnose`。
- 需要把结果写进告警池 → 用巡检计划 `INS-TS-LIMIT-5M` / `INS-TS-ANOMALY-15M`。
- 需要改阈值/改表结构 → 人工评审。

## 数据口径（硬约束）

1. TDengine 宽表：`entity` 是**子表名**（如 `d_spmt02_eau103fan061_ma1`），`param` 是**列名**
   （`temp_c` / `current_a` / `speed_rpm` / `vib_mm_s` / `unbalance_um` / `bearing_temp_c`）。
2. 检测默认 `run_state=1`；停机段 `speed_rpm=0`、`vib≈0.15` 不参与检测。
3. **不要按 `quality=0` 过滤**：当前 `quality=2` 只表示 bearing_index 语义待确认，不是坏数据。
4. `temp_c` 是双语义列：OVEN 约 145℃、PRETREAT 约 38℃、风机电机约 62℃；
   阈值按 `system_kind` 分组，禁止全库均值。
5. `bearing_temp_c` 是本项目补充的轴承温度列；`bearing_index` 是无量纲指标，
   不能套 70/80/90℃ 轴承温度阈值。
6. 抖动/异常抖动/野值只用**原始读数**；窗口 > 7 天或原始点 > 20000 时系统改小时聚合，
   此时只做越限/漂移/卡滞，不报抖动/野值。
7. 阈值性质是【建议】，未标定前不得直接作为停机判据。

## 命令

```bash
# 单系列：任意时间区间
python skills/paint-anomaly-scan/scripts/main.py scan \
  --entity d_spmt02_eau103fan061_ma1 --param vib_mm_s \
  --start "2026-01-01 09:00:00" --end "2026-01-01 13:00:00" --json

# 单设备：全部可用六测点
python skills/paint-anomaly-scan/scripts/main.py device \
  --code d_spmt02_eau103fan061_ma1 --days 1 --json

# 口径自检（数据窗口/样本量/是否可判定）
python skills/paint-anomaly-scan/scripts/main.py check \
  --entity d_spmt02_eau103fan061_ma1 --param temp_c --start "2026-01-01" --end "2026-01-01" --json
```

## 输出契约

```json
{
  "ok": true,
  "data": {
    "entity": "...", "param": "vib_mm_s", "label": "振动", "unit": "mm/s",
    "window": {...}, "baselineWindow": {...}, "dataWindow": {...},
    "summary": {"n": 240, "effectiveN": 240, "counts": {...}, "verdict": "warning|abnormal|normal|insufficient"},
    "points": [{"tsMs":..., "time":"...", "value":..., "type":"limit_high|limit_low|outlier", "level":"...", "ruleCode":"TS-..."}],
    "segments": [{"type":"jitter|abnormal_jitter|drift|stuck|missing|shift|limit_high|limit_low", "start":"...", "end":"...", "minutes":..., "level":"...", "ruleCode":"TS-...", "detail":"..."}],
    "notes": ["..."]
  }
}
```

`summary.verdict` 为 `insufficient` 时必须回答“数据不足，未判定”，不能当成正常。

## 近期扩展：非生产掩码与运行期告警边界

- 本技能的底层 `services.ts_anomaly` 在检测前会应用统一生产上下文：读取归档库 `jac_area_silence`、`jac_equipment_nonprod_window`、`jac_production_calendar_override` 与默认工作日规则（周一至周五生产、周六周日非生产；`source=mes` 时才读取 MES 排产日历）；返回中可能包含 `mask` 统计（`maskVersion/mode/skippedNonProduction/maskedSamples/wouldExcludeSamples/seriesMasked/manualOverrides`），回答样本量/结论时必须一并说明被掩码跳过或排除的样本。
- “只读 TDengine”指本技能不写告警池、不改阈值；非生产规则/手动日历来自归档库，不在 TDengine 内。
- TDengine 的 `paint_ts.st_alarm_event` 为空不代表平台没有运行期告警；运行期告警/工单在归档库 `jac_alarm_event`/`jac_warning_ticket`，查询用 `jac-warning-ops`。
