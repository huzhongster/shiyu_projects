---
name: jac-spc
description: 江淮涂装车间 56 个涂装工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的 SPC 与能力分析（Cpk/Ppk、I-MR 与 Xbar-R 控制图、Nelson R1–R8 判异、趋势、分布）。当问题涉及膜厚/色差ΔE/PMT/施工黏度是否稳定、涂料批次或涂装设备 uid 之间是否漂移、Cpk 够不够、有没有失控点、波动是否变大，或要给出控制限与判异结论时使用。覆盖 5 条故事线 S1-S5；规格限只认 conf/jac_spec_limits.json，禁止 ±3σ 反推，SKIP 不等于正常。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0(jac_paint_mes.mes_paint_param_result) + conf/jac_spec_limits.json（origin mes_paint_process_spec）+ dict/point_dictionary.json
allowed-tools: mes_sql ts_query run_skill
metadata:
  domain: jac-paint-shop
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-spc

涂装工艺参数统计过程控制。**数据只有一份真源**：MySQL
`mes_paint_param_result`（230,048 条），没有第二份拷贝，不存在"两边相加"的坑。

## 一、数据事实（已核实）

| 项 | 值 |
|---|---|
| 记录总数 | 230,048 = 4,108 台车 × 56 点 |
| 时间跨度 | 2026-08-13 06:30 → 2026-11-12 18:09（**79 个生产日**） |
| 每点每日 | 52 条（A 班 26 + B 班 26），无周日、无空转样本 |
| 全局合格率 | OK 228,969 / NOK 1,079（99.531% / 0.469%） |
| 异常码分布 | `E-HIGH` 428 · `E-LOW` 333 · `E-DEV` 318（本数据集无 `E-MISS`） |
| 规格限 | 56 点全部来自 `conf/jac_spec_limits.json`，`limits_valid` 全 true |

> 不要把 TDengine 的设备时序拉进来"补充样本"：那是 100 台涂装设备/风机的
> 分钟级测点（温度/振动/电流），与参数点不是同一物理量，也没有 VIN 和点号；
> 它只能当同期工况背景。

## 二、七条硬口径

1. **规格限只来自 `conf/jac_spec_limits.json`**（origin `mes_paint_process_spec`）。
   **严禁**用"均值 ±3σ"倒推出规格再算 Cpk——那是拿工序自己的波动当客户要求。
2. **Cpk（组内 σ）与 Ppk（整体 σ）必须成对报。** 两者差 >0.3 说明组间存在
   系统性偏移（班次/批次/设备）。实测 `MQ-03` 近 30 天 Cpk **1.668** /
   Ppk **1.184**，差 **0.484**——单看 Cpk 会得出"充足"。
3. **SKIP ≠ 正常。** 样本不足时 `jac_stats.spc_rules` 返回
   `status="insufficient"`，此时**不能**说"过程受控"，只能说"数据不足，不判定"。
4. **`observed.cpk`（目录快照）是 Ppk 口径。** 全历史 MQ-03 = 1.485，
   与本技能 `capability` 输出的 `ppk` 同一口径、与 `cpk` 不一致。
5. **控制限 ≠ 规格限。** 控制限描述"过程自己怎么波动"，规格限描述"工艺要求"。
   `chart` 两者都输出，**不要**把 LCL/UCL 当规格去算超差率。
6. **`n_events` 会被滑动窗口虚胀，R1 才是主判据。** R5–R8 每滑动一步就可能再记一次
   事件；唯一能直接和正态期望比的是 R1（无滑动窗口，双侧 α=0.27%）。
   技能已把比较算好放在 `r1_check`，`verdict` 只看它。
7. **NOK 数 ≠ 超规格数。** `status_code='NOK'` 里含 `E-DEV`（偏离目标）但未越限的
   记录；两个口径都要报，技能用 `nok_vs_beyond_spec` 显式标出差额。

## 三、子命令

```bash
cd skills/jac-spc/scripts
P=/root/anaconda3/bin/python

# 单点能力（Cpk/Ppk 成对 + 分级 + 组间差距诊断）
$P main.py capability --point-id MQ-03 --json
$P main.py point ZT-08 --json                              # 单点快捷入口
$P main.py capability --point-id MQ-03 --days 30 --shift A --json
$P main.py capability --point-id ZT-08 --by batch --json    # 按批次拆，找组间偏移源
$P main.py capability --json                                # 全 56 点能力看板

# 控制图：默认 I-MR（单值），--subgroup 5 切换 Xbar-R
$P main.py chart --point-id MQ-03 --json
$P main.py chart --point-id ZT-08 --subgroup 5 --json

# 判异：不给点号 = 全厂扫一遍并按 R1 超额排序
$P main.py rules --json
$P main.py rules --point-id MQ-03 --json

# 趋势（按生产日/班次聚合后拟合）
$P main.py trend --point-id ZT-08 --days 30 --json
$P main.py trend --point-id MQ-03 --bucket shift --json

# 分布形态 + 相对规格限的位置
$P main.py histogram --point-id MQ-03 --bins 12 --json

# 自检
$P main.py check --json
```

> `--days` 默认 30，由各子命令 `set_defaults` 设定；`--days 0` = 不限时间
> （拿全历史 4,108 点，用于能力基准值）。

## 四、返回信封要点（实测，`point MQ-03 --days 30`）

```json
{"ok": true, "data": {
  "point_id": "MQ-03", "label": "MQ-03 色差ΔE", "window_days": 30,
  "capability": {
    "n": 1352, "mean": 0.822,
    "limits": {"target": 0.8, "lsl": 0.0, "usl": 1.5, "tolerance": 1.5},
    "cpk": 1.668, "ppk": 1.184, "grade": "adequate",
    "cpk_minus_ppk": 0.484,
    "between_group_diagnosis": "组间偏移明显：班次/批次/设备之间存在系统性差异",
    "spec_source": "conf/jac_spec_limits.json (origin: mes_paint_process_spec)"
  }
}}
```

`chart` 额外给 `beyond_spec`（超规格）、`status_code`、`rules`、`r1_check` 与
`verdict`。`verdict` 取值：`in_control` · `signals_present` · `out_of_control` ·
`insufficient`（**不要把 insufficient 说成受控**）。判定：

| verdict | 条件 |
|---|---|
| `insufficient` | `rules.status != "ok"`（n<8 或无法估波动） |
| `out_of_control` | R1 点数 ≥3 且超额比 > 2 倍正态期望 |
| `signals_present` | 有判异事件，但 R1 没超额 |
| `in_control` | 零事件 |

## 五、实测基准

| 查询 | 结果 |
|---|---|
| `point MQ-03 --days 30` | n=1352，Cpk 1.668 / Ppk 1.184，grade adequate |
| `chart --point-id ZT-08 --days 30` | n=1352，超规格 16（低 3 / 高 13），pct 1.18% |
| `check --json` | 230,048 行 / 56 点 / 79 日 / 每点每日 52 条，problems 0 |
| `check` 的库内限值核对 | 56 点的 target/lower/upper 与 conf 完全一致 |

## 六、拿到结果后的写法

- 报能力必须**成对**：`Cpk 1.668 / Ppk 1.184`，并解释差距来源（班次/批次/设备）。
- 报判异必须给**规则号与含义**（R1 超 3σ / R2 连续 9 点同侧 …），并优先引
  `r1_check` 的超额倍数；只数 `n_events` 或只说"有异常点"都是错的。
- 说"过程稳定"前先确认 `rules.status == "ok"`，且 `nok_vs_beyond_spec` 的差额已解释。
- 趋势类结论里 `R² < 0.3` 一律只能说"看不出趋势"，不能说"平稳"。
- 涉及 `MQ-03`、`ZT-08` 这类 A 类关键点，结论里要带关键度与所属故事线。

## 近期补充：统一生产日历

- 生产日过滤已接入统一生产日历（`jac_prep` 优先读取手动生产日历覆盖，默认按工作日规则（周一至周五生产、周六周日非生产）；`source=mes` 时才读取 MES 排产日历）；`--days` 窗口内的有效样本数/生产日分母以实际日历结果为准，默认种子基线为 66 个生产日。
- 样本过滤同时考虑区域静默/设备非生产窗口；输出 caveat 会注明日历来源与可能的非生产排除。
