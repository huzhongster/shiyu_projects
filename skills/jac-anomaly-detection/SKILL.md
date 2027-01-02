---
name: jac-anomaly-detection
description: 江淮涂装车间 56 个工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的异常检测（z 分数 / MAD 稳健 z / IQR 围栏 / 控制限四法投票、异常片段聚类、水平漂移分段、设备健康退化扫描、NOK 原始记录盘点）。当问题涉及膜厚/色差ΔE/PMT/施工黏度哪里有异常、哪个涂料批次或涂装设备 uid 在漂移、从哪天开始变的、有没有一段时间的偏移时使用。覆盖 5 条故事线 S1-S5；异常点不等于缺陷件，检测不等于根因，根因归因走 jac-rca。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_paint_mes.mes_paint_param_result / mes_spc_event / mes_equipment_health / mes_equipment）+ conf/jac_spec_limits.json + dict/point_dictionary.json
allowed-tools: mes_sql ts_query run_skill
metadata:
  domain: jac-paint-shop
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-anomaly-detection

在涂装参数里找**离散异常点**和**持续偏移片段**。与 `jac-spc` 的分工：
`jac-spc` 回答"这道工序的能力和控制状态如何"，本技能回答"哪几条记录、哪一段时间不对劲"。

## 一、数据事实（已核实）

| 项 | 值 |
|---|---|
| `mes_paint_param_result` | 230,048 = 56 点 × 4,108 台；每点每日 52 条；79 个生产日 |
| `MQ-03` 全历史分布 | n=4108，均值 **0.8074**，σ_overall **0.1555**，σ_within **0.133**，中位 0.799，**MAD 0.087**，Q1 0.717 / Q3 0.889，IQR 0.172 |
| 四法命中数（MQ-03 全历史，各法独立） | `z>3` → **43**，稳健 `z>3.5` → **44**，`IQR 1.5` → **66**，`control_limit 3σ_within` → **49** |
| `mes_spc_event` | 30 条，2026-08-15 → 2026-11-07；**2026-11-03 一天 15 条**（12 红灯 + 3 判异） |
| `mes_equipment_health` | 7,900 行 / **100 台设备** / 79 个快照日，去重因子 1.0（表本身无唯一键） |
| 最新快照最差 | `EAU102` health **60.8**（轴承温度 **78.0 ℃ > 阈值 75.0**）；`EAU103` health 80.9（叶轮积漆，曾有 73 个预警设备日） |

> ⚠ **`mes_spc_event` 的 `lcl/cl/ucl` 记的是规格限，不是控制限。**
> 别把它当控制线去复算判异；本技能的控制限用组内 σ 现算。`check` 会标出这个陷阱。

> ⚠ **涂料批次按生产日轮换**：一个生产日通常只用一批料，所以任何短时段里
> `batch_no` 占比可能恒为 1.0。窗口内批次分布：
> `LOT-ED-2608-A` 31.6% / `LOT-ZT-2609-A` 41.8% / `LOT-MQ-2610-A` 15.2% /
> `LOT-MQ-2610-C` 10.8% / `LOT-MQ-2610-B` **0.58%**。因此"段内 100% 是某批次"
> 通常不含信息，只有**稀有批次**出现在事件里才算发现（`LOT-MQ-2610-B` lift 很高）。

## 二、七条硬口径

1. **检测 ≠ 判定 ≠ 根因。** 本技能只给"哪条记录偏离、哪段偏离"，不给原因。
   根因与置信度是 `jac-rca` 的事；越界就是越权。
2. **异常点 ≠ 缺陷件。** 超控制限（统计口径）与超规格限（质量口径）是两回事；
   `NOK` 里还含 `E-DEV`。三个数都报，别互相替代。
3. **样本不足不判异。** `n < 30` 返回 `status="insufficient"`，
   **不能说"没有异常"**（那等于把 SKIP 当正常）。
4. **MAD = 0 时该方法弃权。** 常数序列会让稳健 z 除零；此时该法不计票，
   并把 `degenerate_methods` 报出来。
5. **多法一致不代表更可信。** 本数据近正态带重尾，`z` / 稳健 `z` / `IQR` 命中数
   接近——投票的价值在**边缘情形**（偏态、混批），不要包装成多个独立证据。
6. **日内偏移要按生产序列看。** 周日无数据（79 生产日 / 92 日历日），漂移分段必须
   在过滤后的生产样本上做，否则周一永远"突变"。
7. **归类看 lift（同点基线倍数），不看段内占比；小样本还要再卡两道。**
   - 分母必须是**本段涉及的那几个点**的分布，不是全厂。
   - `lift = 段内占比 ÷ 同点基线占比`；`share ≥ 0.5` 且 `lift > 3.0` 才算候选。
   - 批次另有附加条件：同点基线占比 ≤ 10% 才给"批次型"标签。
   - **段内条数 < 20 不归类**；再用二项 `z ≥ 4.0` 卡一道（多重比较）。
   - 结果：多数片段会老老实实标"散点型"。

## 三、子命令

```bash
cd skills/jac-anomaly-detection/scripts
P=/root/anaconda3/bin/python

# 单点异常扫描（四法投票 + 规格限）
$P main.py scan --point MQ-03 --json              # 默认 30 天
$P main.py scan --point MQ-03 --days 0 --json     # 0 = 不限窗口（全历史）
$P main.py scan --point ZT-08 --min-votes 3 --json # 只留 ≥3 法命中

# NOK 原始记录盘点（业务口径，不等于统计离群）
$P main.py nok --days 30 --json
$P main.py nok --days 30 --point MQ-03 --json
$P main.py nok --days 30 --error-code E-HIGH --json

# 异常片段聚类：把散点合成"事件"（省略 --point 则全厂扫）
$P main.py episodes --days 30 --json
$P main.py episodes --days 30 --gap-minutes 30 --top 20 --json

# 水平漂移分段（滚动均值 vs 3σ/√k）
$P main.py shift --point ZT-08 --json              # 默认 90 天，k=13
$P main.py shift --point MQ-03 --k 26 --days 0 --json

# 单条异常的解释性上下文（只给事实，不给原因）
$P main.py explain --point MQ-03 --ts "2026-11-03 08:49:44" --json

# 设备健康退化扫描（健康分下滑 + 阈值越界）
$P main.py equipment --json
$P main.py equipment --equipment-id "SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1" --json

# 口径自检
$P main.py check --json
```

`--limit`（默认 50）控制 `scan.anomalies`、`nok.records` 与 `shift.segments`
的返回条数；被截断时信封里会多一个 `truncated`。

## 四、返回信封要点（实测）

`scan --point MQ-03 --days 30`（节选）：

```json
{"ok": true, "data": {
  "point_id": "MQ-03", "label": "MQ-03 色差ΔE", "criticality": "A",
  "window_days": 30, "n": 1352,
  "baseline": {"n": 1352, "mean": 0.822, "sigma_overall": 0.1908,
               "sigma_within": 0.1355, "median": 0.8, "mad": 0.087,
               "q1": 0.721, "q3": 0.895, "iqr": 0.174},
  "method_counts": {"z": 33, "robust_z": 35, "iqr": 41, "control_limit": 36},
  "n_flagged": 41, "n_strong": 35, "n_beyond_spec": 27, "n_nok": 33,
  "verdict": "quality_issue"
}}
```

`method_counts` 只统计**投票的四法**；超规格单独在 `n_beyond_spec`（业务口径，不投票）。

`verdict` 判定：超规格占比 >1% → `quality_issue`；命中率 >2% → `many_outliers`；
有命中 → `few_outliers`；无 → `clean`；样本不足 → `status="insufficient"`。

`episodes` 每段给：`start/end/minutes/n_records/n_points/point_ids/n_votes/
n_beyond_spec/n_nok/mean_z/direction/mean_value(+comparable)/dominant/label`。
`dominant` 每个维度带 `{value, share, same_point_baseline_share, lift, z_binom,
qualifies, top3}`。`mean_value` 只在**单点**片段里可比；跨点用 `mean_z`。

`explain` 给 `matched`（含 `lag_seconds`、`vin`、`error_code`）、`neighbors`（±5 条）、
`dimension_context`（批次/设备/人员/班次各自的 n、均值偏移、超差数、NOK 率）、
`same_window_other_records`。

`shift` 每段给 `start/end/n/mean/delta/delta_sigma/direction/n_nok/n_beyond_spec`；
`delta_sigma` 用 `delta ÷ (阈值/3)`，因此 **>3 就是超阈值**，按它排序。

## 五、实测基准（可用来判断"跑出来了没跑错"）

| 命令 | 实测结果 |
|---|---|
| `check` | `status="ok"`，problems=[]，MQ-03 限值等于规格，11-03 事件 15 条，健康快照 7,900 / 去重 1.0 |
| `nok --days 30` | 459 条 NOK；`MQ-03 E-HIGH` 32 条最多；`MQ-10 E-LOW` 8 条对应 S2 |
| `scan --point MQ-03 --days 0` | 命中 66（IQR）/ strong 44 / 超规格 33 / NOK 40 |
| `equipment --equipment-id EAU102` | 全 uid 可定位；健康分 60.8，轴承温度 78.0 > 75，设备磨损 |
| `equipment --json` | 100 台；`n_breached` 至少 1（EAU102） |
| `scan --point XX-99` | `ok=false, kind="bad_input"`，附 `valid_point_ids` |

## 六、结果怎么写

- 先报**窗口与样本量**（`n=1352`，30 个生产日），再报异常条数与占比。
- 报异常必须带**方法名与阈值**（"稳健 z = 0.6745(x−中位)/MAD > 3.5"），并声明四法同源。
- 片段类结论给**起止时间 + 涉及点号 + 主导维度 + lift**，例如
  "2026-11-03 A 班，MQ-01/MQ-03/MQ-06 共 72 条超限，全程为稀有批
   `LOT-MQ-2610-B`（全表基线 0.58%，lift 很高）"。
- 说"某台设备劣化"必须同时给 `health_score` 轨迹、`degrade_metric` 当前值/阈值、
  趋势斜率与 R²，以及它服务的参数点；单一快照不算趋势。
- **不要**在结论里写原因归属（"因为轴承磨损所以…"）——那是 `jac-rca` 的活。

## 近期补充：统一生产日历

- 生产日/样本过滤已改用 `jac_prep` 统一生产日历（手动覆盖优先，默认按工作日规则：周一至周五生产、周六周日非生产；`source=mes` 时才读取 MES 排产日历）；默认种子基线 66 个生产日，存在手动覆盖时以实际口径为准。
- 设备健康 `equipment` 子命令仍读 MES 历史快照；掩码/非生产/平台预警工单查询请用 `jac-predictive-maintenance` 的 `mask/calendar/nonprod` 或 `jac-warning-ops`。
