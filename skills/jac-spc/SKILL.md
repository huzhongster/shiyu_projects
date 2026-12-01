---
name: jac-spc
description: 江淮尊界 S800 拧紧过程 SPC 与能力分析（Cpk/Ppk、I-MR 与 Xbar-R 控制图、Nelson R1–R8 判异、趋势、分布）。当问题涉及"这道工序稳不稳""能力够不够""有没有失控点""波动是不是变大了"，或需要给出 Cpk 数值、控制限、判异结论时使用。规格限只认工艺路线，禁止 ±3σ 反推；SKIP 不等于正常。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0(jac_poc_mes.mes_tightening_result) + conf/jac_spec_limits.json（来源 mes_process_route）+ dict/point_dictionary.json
allowed-tools: mes_sql ts_query run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.0"
  owner: jac-poc
---

# jac-spc

拧紧过程统计过程控制。**数据只有一份真源**：MySQL `mes_tightening_result`
（230,048 条），Influx 里那份是同一事实的时序投影，**不许相加**。

## 一、数据事实（已核实）

| 项 | 值 |
|---|---|
| 记录总数 | 230,048 = 56 点 × 4,108 |
| 时间跨度 | 2026-08-13 06:30 → 2026-11-12 17:08（**79 个生产日**） |
| 每点每日 | 52 条（A 班 26 + B 班 26），**无周日、无空转样本** |
| 全局合格率 | OK 228,867 / NOK 1,181（99.487% / 0.513%） |
| 失效分布 | `E-ANGLE` 419 · `E-LOW` 387 · `E-HIGH` 367 · `E-SLIP` 8 |

> ⚠ 与 Influx 的关键差异：**MySQL 拧紧表里没有空转样本**（每条都落在两个班次
> 窗口内）；Influx 的全量采集才有 45% 空转。所以在 MySQL 上做 SPC 不需要剔除
> 空转，但仍要剔除周日（本数据集本来就没有）。不要为了"公平"给两边套同一套
> 过滤逻辑——那会把 Influx 的口径错误搬到 MySQL 上。

## 二、七条硬口径（顺序就是易错程度）

1. **规格限只来自 `conf/jac_spec_limits.json`**（origin `mes_process_route`）。
   **严禁**用"均值 ±3σ"倒推出规格再算 Cpk——那是拿工序自己的波动当客户要求，
   会永远得到"能力充足"。
2. **Cpk（组内 σ）与 Ppk（整体 σ）必须成对报。** 两者差 >0.3 说明组间存在
   系统性偏移（班次/批次/工具），此时"过程受控"是假象。
   实测样本：`LH-09` 扭矩 Cpk **2.446** / Ppk **1.647**，差 **0.80** ——
   单看 Cpk 会得出"优秀"，客户实际感受接近 Ppk。
3. **SKIP ≠ 正常。** 样本不足时 `jac_stats.spc_rules` 返回
   `status="insufficient"`，此时**不能**说"过程受控"，只能说"数据不足，不判定"。
4. **`observed.cpk`（目录快照）是 Ppk 口径。** `jac_dict.point()['observed']['cpk']`
   = LH-09 的 1.647，与本技能 `capability` 输出的 `ppk` 一致、与 `cpk` 不一致。
   引用时必须说明取的是哪一个。
5. **控制限 ≠ 规格限。** 控制限描述"过程自己怎么波动"，规格限描述"客户要求"。
   `chart` 两者都输出，**不要**把 LCL/UCL 当规格去算超差率。
6. **`n_events` 会被滑动窗口虚胀，R1 才是主判据。** R5–R8 每滑动一步就可能再记一次
   事件；在 4,108 个单值上实测 R7 21 次、R8 18 次，与随机波动同一量级，**不能当
   异常证据**。唯一能直接和正态期望比的是 R1（无滑动窗口，双侧 α=0.27%）：
   `LH-09` 全历史 4,108 点里 49 点超 3σ，期望 11.09，**超额 4.42 倍**→ 真异常。
   技能已把这个比较算好放在 `r1_check`，`verdict` 只看它。
7. **NOK 数 ≠ 扭矩超差数。** `status_code='NOK'` 的 51 条里，只有 46 条真的超出
   [7.2, 8.8]（31 低 + 15 高），另 5 条是角度/滑移等其他原因但 `error_code`
   只记首个主导原因。两个口径都要报，技能用 `nok_vs_beyond_spec` 显式标出差额。
8. **TC 策略点的角度不是控制特性。** 56 点里 20 个是 `TC`（只控扭矩），它们的
   角度规格存在但仅作参考（如 `LH-07` 角度 Cpk 1.156 / grade `marginal`，不能
   据此判该点能力不足），用角度能力下结论前必须说明策略。

## 三、子命令

```bash
cd skills/jac-spc/scripts
P=/root/anaconda3/envs/shiyu/bin/python

# 单点能力（Cpk/Ppk 成对 + 分级 + 组间差距诊断）
$P main.py capability --point-id LH-09 --json
$P main.py capability --point-id LH-09 --days 30 --shift A --json
$P main.py capability --point-id LH-09 --by shift --json     # 按班次拆，找组间偏移源
$P main.py capability --json                                 # 全 56 点能力看板

# 控制图：默认 I-MR（单值），--subgroup 5 切换 Xbar-R
$P main.py chart --point-id LH-09 --json
$P main.py chart --point-id LH-09 --subgroup 5 --json

# 判异：不给点号 = 全厂扫一遍并按 R1 超额排序
$P main.py rules --json
$P main.py rules --point-id LH-09 --json

# 趋势（按生产日/班次聚合后拟合）
$P main.py trend --point-id LH-09 --days 30 --json
$P main.py trend --point-id LH-09 --bucket shift --json

# 分布形态 + 相对规格限的位置
$P main.py histogram --point-id LH-09 --bins 12 --json

# 自检
$P main.py check --json
```

> `--days` 默认 30，由各子命令各自 `set_defaults` 设定；`--days 0` = 不限时间
> （拿全历史 4,108 点，用于能力基准值）。

## 四、返回信封要点（实测，`chart --point-id LH-09 --days 0`）

```json
{"ok": true, "data": {
  "chart_type": "I-MR",
  "n": 4108,
  "cl": 7.9948, "ucl": 8.3197, "lcl": 7.6699,
  "sigma_used": 0.1083, "sigma_semantics": "组内(移动极差)",
  "spec": {"lsl": 7.2, "usl": 8.8, "target": 8.0,
           "source": "conf/jac_spec_limits.json (origin: mes_process_route)"},
  "beyond_spec": {"n": 4108, "n_beyond": 46, "n_below_lsl": 31,
                  "n_above_usl": 15, "pct_beyond": 1.12},
  "status_code": {"OK": 4057, "NOK": 51},
  "nok_vs_beyond_spec": {"nok": 51, "beyond_spec": 46, "diff": 5, "why": "..."},
  "r1_check": {"n_points": 49, "expected_by_chance": 11.09, "excess_ratio": 4.42,
               "note": "超 3σ 点数 49 是正态期望 11.09 的 4.42 倍 ..."},
  "rules": {"n_events": 121, "n_points_involved": 569,
            "by_rule": {"R1": {"count": 1, "n_points": 49},
                        "R5": {"count": 32, "n_points": 96}}},
  "verdict": "out_of_control",
  "reading_guide": ["R1 无滑动窗口 ...", "R2–R8 滑动窗口不能比基准 ..."],
  "caveats": ["规格限来源 ...", "Cpk 用组内 σ ..."]
}}
```

> ⚠ `beyond_spec` 的 `n` 是**样本总数**，超差数在 `n_beyond`
> （`jac_specs.beyond_limits` 的命名陷阱，已踩过）；R1 把所有超限点合并成
> 一个 violation，所以它的 `count` 恒为 1，幅度看 `n_points`。

`verdict` 取值：`in_control` · `signals_present` · `out_of_control` ·
`insufficient`（**不要把 insufficient 说成受控**）。判定逻辑：

| verdict | 条件 |
|---|---|
| `insufficient` | `rules.status != "ok"`（n<8 或无法估波动） |
| `out_of_control` | R1 点数 ≥3 且**超额比 > 2 倍**正态期望 |
| `signals_present` | 有判异事件，但 R1 没超额 |
| `in_control` | 零事件 |

## 五、实测结果（可直接当基准值）

| 查询 | 结果 |
|---|---|
| `capability --json`（30 天，56 点） | cpk_min 2.254 / median 2.548 / max 2.713，**0 个点低于 1.33** |
| `capability --point-id LH-09`（30 天） | n=1352，Cpk 2.292 / Ppk 1.247，差 1.045 → 组间偏移明显 |
| `--by shift` | A 班 Ppk **0.995** vs B 班 **1.837** → 偏移源在 A 班 |
| `--by lot` | `LOT-2610-B` n=26 **Cpk −0.303**（整批偏移），其余批次 2.32~2.43 |
| `rules --json`（全厂扫描） | **23/56 点** R1 超额判失控；最差 `LH-02` 58 点、超额 15.89 倍 |
| `trend --point-id LH-09 --days 30` | slope −0.002/日、R² 0.023 → **无趋势**（不是"平稳"） |
| `histogram --point-id LH-09` | 均值 7.981 ≈ 中位数 8.0，基本对称；超差 32/1352 = 2.37% |
| `check --json` | 230,048 行 / 56 点 / 79 日 / **每点每日 52 条**，problems 0 |

## 六、拿到结果后的写法

- 报能力必须**成对**：`Cpk 2.446 / Ppk 1.647`，并解释差距来源（本题的源是 A 班）。
- 报判异必须给**规则号与含义**（R1 超 3σ / R2 连续 9 点同侧 …），并优先引
  `r1_check` 的超额倍数；只数 `n_events` 或只说"有异常点"都是错的。
- 说"过程稳定"前先确认 `rules.status == "ok"`，且 `nok_vs_beyond_spec` 的差额已解释。
- 趋势类结论里 `R² < 0.3` 一律只能说"看不出趋势"，不能说"平稳"。
- 涉及 `LH-09` 这类 A 类关键点，结论里要带上关键度，客户会按 A/B/C 分优先级。
