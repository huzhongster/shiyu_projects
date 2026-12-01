---
name: jac-anomaly-detection
description: 江淮尊界 S800 拧紧过程异常检测（z 分数 / MAD 稳健 z / IQR 围栏 / 控制限四法投票、异常片段聚类、水平漂移分段、设备健康退化扫描）。当问题涉及"哪里有异常""这批为什么低""从哪天开始变的""有没有一段时间的偏移""哪台设备在劣化"时使用。异常点不等于缺陷件，检测不等于根因；根因归因走 jac-rca。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_poc_mes.mes_tightening_result / mes_spc_event / mes_equipment_health）+ conf/jac_spec_limits.json + dict/point_dictionary.json
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.1"
  owner: jac-poc
---

# jac-anomaly-detection

在拧紧过程里找**离散异常点**和**持续偏移片段**。与 `jac-spc` 的分工：
`jac-spc` 回答"这道工序的能力和控制状态如何"，本技能回答"哪几条记录、哪一段时间不对劲"。

## 一、数据事实（已核实）

| 项 | 值 |
|---|---|
| `mes_tightening_result` | 230,048 = 56 点 × 4,108；每点每日 52 条；79 个生产日 |
| `LH-09` 扭矩全历史分布 | n=4108，均值 **7.9948**，σ_overall **0.1609**，σ_within **0.1083**，中位 8.0，**MAD 0.0700**，Q1 7.93 / Q3 8.06，IQR 0.130，min 6.5 / max 9.64 |
| 四法命中数（全历史，各法独立） | `z>3` → **47**，稳健 `z>3.5` → **47**，`IQR 1.5` → **74**，`control_limit 3σ_within` → **49**；超规格 → **46**，`NOK` → **51** |
| 投票分布（全历史） | ≥3 票 **47** / 2 票 **2** / 1 票 **25**，合计 74 条命中 |
| `mes_spc_event` | 30 条，2026-08-19 → 2026-11-07；**2026-11-03 一天 15 条**（12 条"单点超下限"红灯 + 3 条"连续7点同侧"） |
| `mes_equipment_health` | 1,264 行 / 16 台 / 79 个快照日，去重因子 **1.0**（无重复，但表本身无唯一键）；`root_cause_cat` 只有 `计划保养`(1106) 与 `设备磨损`(158) |
| 最新快照最差 | `TQ-026` health **61.5**（轴端温度 **47.0 ℃ > 阈值 45.0**，slope −0.398/快照，R² 0.99）；`TQ-014` **81.4**（6σ 扭矩散布 1.02 < 1.20） |

> ⚠ **`mes_spc_event` 的 `lcl/cl/ucl` 记的是 7.200 / 8.000 / 8.800，也就是规格限，不是控制限。**
> 别把它当控制线去复算判异；本技能的控制限用组内 σ 现算。`check` 会把这个陷阱标出来。

> ⚠ **批次（`bolt_lot`）按班次轮换**：一个班次只用一批料，所以任何半小时段里
> `bolt_lot` 占比恒为 1.0。窗口内批次占比：`LOT-2610-A` 46.2%、`LOT-2610-C` 32.7%、
> `LOT-2609-A` 19.2%、`LOT-2610-B` **1.9%**。因此"段内 100% 是某批次"几乎不含信息，
> 只有**稀有批次**出现在事件里才算发现（`LOT-2610-B` lift 52×，而 `LOT-2610-A` 的
> lift 2.17× 只是轮换地板值 1/0.462）。

## 二、七条硬口径

1. **检测 ≠ 判定 ≠ 根因。** 本技能只给"哪条记录偏离、哪段偏离"，不给原因。
   根因与置信度是 `jac-rca` 的事；越界就是越权。
2. **异常点 ≠ 缺陷件。** 超控制限（统计口径）与超规格限（质量口径）是两回事：
   全历史超 3σ 有 47 条、超规格 46 条、`NOK` 51 条——三个数都报，别互相替代。
   `NOK` 里还含角度/滑移原因。
3. **样本不足不判异。** `n < 30` 返回 `status="insufficient"`，
   **不能说"没有异常"**（那等于把 SKIP 当正常）。
4. **MAD = 0 时该方法弃权。** 常数序列会让稳健 z 除零；此时该法不计票，
   并把 `degenerate_methods` 报出来。
5. **多法一致不代表更可信。** 本数据近正态带重尾，`z` / `稳健 z` / `IQR3.0` 命中数
   完全一致（47/47/47）——投票的价值在**边缘情形**（偏态、混批），不在这里。
   报结论要写"四法同源"，别把 4 票包装成 4 个独立证据。
6. **日内偏移要按生产序列看。** 周日无数据（79 生产日 / 92 日历日），漂移分段必须
   在过滤后的生产样本上做，否则周一永远"突变"。
7. **归类看 lift（同点基线倍数），不看段内占比；小样本还要再卡两道。**
   - 分母必须是**本段涉及的那几个点**的分布，不是全厂——一个工具固定服务某几点，
     按全厂比它永远"过度代表"，纯属错觉（`TQ-014` 在 LH-09 上占 100%，全厂仅 10.7%）。
   - `lift = 段内占比 ÷ 同点基线占比`；`share ≥ 0.5` 且 `lift > 3.0` 才算候选。
   - 批次另有附加条件：同点基线占比 ≤ 10% 才给"批次型"标签（见上方轮换陷阱）。
   - **段内条数 < 20 不归类**：12 条里 6 条同一个人，在 10 个操作工里 lift≈5，纯属随机。
   - **二项 z ≥ 4.0**（每段要试 ~4 批次 / 16 工具 / 10 人员 / 2 班次，按多重比较抬高门槛）。
   - 结果：52 个片段里只有 **6 个**拿到标签（2 工具型、3 人员型、1 批次型），
     其余 46 个老老实实标"散点型"。

## 三、子命令

```bash
cd skills/jac-anomaly-detection/scripts
P=/root/anaconda3/envs/shiyu/bin/python

# 单点异常扫描（四法投票 + 规格限）
$P main.py scan --point-id LH-09 --json              # 默认 30 天
$P main.py scan --point-id LH-09 --days 0 --json     # 0 = 不限窗口（全历史）
$P main.py scan --point-id LH-09 --metric angle --json
$P main.py scan --point-id LH-09 --min-votes 3 --json # 只留 ≥3 法命中

# 异常片段聚类：把散点合成"事件"（省略 --point-id 则全厂扫）
$P main.py episodes --days 30 --json
$P main.py episodes --days 30 --gap-minutes 30 --top 20 --json

# 水平漂移分段（滚动均值 vs 3σ/√k）
$P main.py shift --point-id LH-09 --json              # 默认 90 天，k=13
$P main.py shift --point-id LH-09 --k 26 --days 0 --json

# 单条异常的解释性上下文（只给事实，不给原因）
$P main.py explain --point-id LH-09 --ts "2026-11-03 08:49:44" --json

# 设备健康退化扫描（健康分下滑 + 阈值越界）
$P main.py equipment --json
$P main.py equipment --equipment-id TQ-026 --json

# 口径自检
$P main.py check --json
```

`--limit`（默认 50）控制 `scan.anomalies` 与 `shift.segments` 的返回条数；
被截断时信封里会多一个 `truncated{shown,total,tip}`。

## 四、返回信封要点（实测）

`scan --point-id LH-09 --days 0`（节选，数字即实测输出）：

```json
{"ok": true, "data": {
  "point_id": "LH-09", "label": "LH-09 锁体-1号", "criticality": "A",
  "window_days": "all", "n": 4108,
  "baseline": {"n": 4108, "mean": 7.9948, "sigma_overall": 0.1609,
               "sigma_within": 0.1083, "median": 8.0, "mad": 0.07,
               "q1": 7.93, "q3": 8.06, "iqr": 0.13, "min": 6.5, "max": 9.64},
  "method_counts": {"z": 47, "robust_z": 47, "iqr": 74, "control_limit": 49},
  "degenerate_methods": [],
  "n_flagged": 74, "n_strong": 47, "n_moderate": 2,
  "n_beyond_spec": 46, "n_nok": 51, "rate_flagged": 0.01801,
  "verdict": "quality_issue",
  "anomalies": [{"ts": "2026-08-15 15:13:08", "value": 7.73, "votes": 1,
                 "consensus": "single", "methods": ["iqr"],
                 "beyond_spec": false, "status_code": "OK"}],
  "truncated": {"shown": 50, "total": 74, "tip": "用 --limit 放大，或先跑 episodes 看片段"},
  "caveats": ["..."]
}}
```

`method_counts` 只统计**投票的四法**；超规格单独在 `n_beyond_spec`（业务口径，不投票）。

`verdict` 判定：超规格占比 >1% → `quality_issue`；命中率 >2% → `many_outliers`；
有命中 → `few_outliers`；无 → `clean`；样本不足 → `status="insufficient"`。

`episodes` 每段给：`start/end/minutes/n_records/n_points/point_ids/n_votes/
n_beyond_spec/n_nok/mean_z/direction/mean_value(+comparable)/dominant/label`。
`dominant` 每个维度带 `{value, share, same_point_baseline_share, lift, z_binom, qualifies, top3}`。
`mean_value` 只在**单点**片段里可比（`mean_value_comparable=true`）；跨点用 `mean_z`
（已按各点自身 σ 归一）。

`explain` 给 `matched`（含 `lag_seconds`、`vin`、`error_code`）、`neighbors`（±5 条）、
`dimension_context`（批次/工具/人员/班次各自的 n、均值偏移、超差数、NOK 率）、
`same_window_other_records`。请求时刻前后 15 分钟无数据时给 `warning`（班次间隔）。

`shift` 每段给 `start/end/n/mean/delta/delta_sigma/direction/n_nok/n_beyond_spec`；
`delta_sigma` 用 `delta ÷ (阈值/3)`，因此 **>3 就是超阈值**，按它排序。

## 五、实测基准（可用来判断"跑出来了没跑错"）

| 命令 | 实测结果 |
|---|---|
| `check` | `status="ok"`，`problems=[]`，`lh09_limits_equal_spec=true`，11-03 事件 15 条，去重因子 1.0 |
| `scan --point-id LH-09 --days 0` | 74 命中 / 47 strong / 2 moderate / 超规格 46 / NOK 51 / `quality_issue` |
| `scan --point-id LH-09 --days 0 --min-votes 3` | **47** 命中，全部 strong，超规格 46 |
| `scan --point-id LH-09 --metric angle` | 30 天 7 命中、超规格 1、`few_outliers`（附 TC 策略提示） |
| `episodes --days 30` | 56 点 / **1,068 命中** / 52 段；2 工具型 + 3 人员型 + 1 批次型 + 46 散点型 |
| `episodes --days 30` 头两段 | 11-07 14:30（122 条）与 11-07 06:30（119 条）均为 `工具/工位型事件（TQ-011，4.06× / 4.62×）` |
| `episodes --days 30` 的 11-03 段 | **11-03 06:31→09:02，82 条 / 13 点 / mean_z −5.11 / 超规格 74 / NOK 77 → `批次型事件（LOT-2610-B，lift 52×）`** |
| `shift --point-id LH-09`（90 天, k=13） | 4,004 点 / 29 段；最强段 **11-02 16:01 → 11-03 15:19，n=46，mean 7.436，−18.5σ，超规格 23 / NOK 24**；次强仅 3.71σ |
| `shift --point-id LH-09 --k 26 --days 0` | 4,108 点 / 22 段；最强段 mean 7.6324，17.06σ 偏低 |
| `explain --ts "2026-11-03 08:49:44"` | `value 6.65 / votes 4 / 四法全中 / NOK / E-LOW / LOT-2610-B`；`dimension_context` 里 **批次 n=26 均值 6.9915（−0.99）NOK 率 92.3%**，而工具/人员/班次偏移均 ≈0 |
| `equipment` | 16 台，`n_breached=1`；`TQ-026` critical（61.5，47.0>45.0，服务 RR-09~14），`TQ-014` warning |
| `scan --point-id XX-99` | `ok=false, kind="bad_input"`，附 `valid_point_ids` |

## 六、结果怎么写

- 先报**窗口与样本量**（`n=4108`，79 个生产日），再报异常条数与占比。
- 报异常必须带**方法名与阈值**（"稳健 z = 0.6745(x−中位)/MAD > 3.5"），并声明四法同源。
- 片段类结论给**起止时间 + 涉及点号 + 主导维度 + lift**，例如
  "2026-11-03 A 班 06:31–09:02，13 个点 82 条，mean_z −5.11，74 条超差，
   全程为稀有批 `LOT-2610-B`（同点基线 1.9%，lift 52×）"。
- 说"某台设备劣化"必须同时给 `health_score` 轨迹、`degrade_metric` 当前值/阈值、
  趋势斜率与 R²，以及它服务的点号；单一快照不算趋势。
- 报"人员/班次"类结论前先看 lift 与二项 z：本数据里人员 lift 4.8~5.5 常见，
  但只有段内 ≥20 条、二项 z ≥4 的段落才被归类，别把统计集中度写成"某人操作有问题"。
- **不要**在结论里写原因归属（"因为刀具磨损所以…"）——那是 `jac-rca` 的活。
