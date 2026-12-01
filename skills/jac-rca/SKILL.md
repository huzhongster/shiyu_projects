---
name: jac-rca
description: 江淮尊界 S800 拧紧异常的四维根因归因（参数层/硬件层/运维层/工况层）。把一批症状记录（点号+时间窗+错误码）长成候选实体，用 IQC 来料检验、设备健康轨迹、集中度 lift、FMEA 机理四类可复算证据打分，六因子加权给出 A~D 可信度。当问题涉及"为什么这批扭矩低""是不是工具的问题""谁的责任""根因是什么""这条真值对得上吗"时使用。只归因不检测；找异常点走 jac-anomaly-detection。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_poc_mes.mes_tightening_result / mes_iqc_inspection / mes_supplier_profile / mes_equipment_health / mes_fmea_failure_mode）+ conf/jac_spec_limits.json + dict/point_dictionary.json；env 子命令额外需要 InfluxDB 2.x（bucket poc_ts, measurement mes_env_metric）
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.0"
  owner: jac-poc
---

# jac-rca

给一组"不对劲的记录"，排出**四维嫌疑**并给可信度。与 `jac-anomaly-detection`
的分工：那个技能回答"哪几条、哪一段不对劲"，本技能回答"为什么会这样、该找谁"。

四个维度不是随便分的，它们就是 `mes_fmea_failure_mode.dim_category` 的取值：

| 维度 | 含义 | 典型实体 |
|---|---|---|
| 参数层 | 来料/批次特性、工艺参数、工具标定、程序目标值 | 批次号、工具（标定类） |
| 硬件层 | 工具与设备本体磨损、轴承/套筒劣化、健康分下滑 | 工具号 |
| 运维层 | 操作员动作、漏工序、混批清线、班次交接 | 操作员、班次 |
| 工况层 | 环境温湿度、尺寸链与装配间隙等边界条件 | 环境参数（P-HMT/P-TMT） |

## 一、数据事实（已核实）

| 项 | 值 |
|---|---|
| `mes_tightening_result` | 230,048 = 56 点 × 4,108；79 个生产日；全表 `NOK` 率 **0.51%** |
| 错误码分布 | `E-ANGLE` 419 / `E-LOW` 387 / `E-HIGH` 367 / **`E-SLIP` 8**（极稀有，几乎一出现就是硬件问题） |
| `mes_fmea_failure_mode` | **12 条**，四个维度各 3 条（参数层 3 / 硬件层 3 / 运维层 3 / 工况层 3） |
| `mes_iqc_inspection` | **60 行**；`judge_result` 只有 `合格`(56) / `不合格`(4) 两种取值，**没有**带空格变体（归一化去空格纯属防御，不要当成数据事实去猜变体） |
| `mes_supplier_profile` | 42 行 = **14 家** × 3 期周快照（10-26 / 11-02 / 11-09）；**无唯一键**，同一家有多期，取当周最新 |
| `mes_equipment_health` | 1,264 行 / 16 台 / 79 个快照日；`root_cause_cat` 只有 `计划保养`(1106) / `设备磨损`(158) |
| 批次轮换 | 一个班次只用一批料 → 任何半小时段里 `bolt_lot` 段内占比恒为 1.0 |
| 全表 `bolt_lot` 基线 | `LOT-2610-A` 46.2% / `LOT-2610-C` 10.8% / `LOT-2609-A` 19.2% / **`LOT-2610-B` 0.63%** |
| 全表 `tool_id` 基线 | `TQ-014` 10.71% / `TQ-011` 7.14% / `TQ-012` …（工具固定绑点，不能按点内比） |

> ⚠ **`mes_trace_link.conclusion` 里已经写好了人工判定结论。**
> 本技能**一行都不读**。`check` 返回 `isolation.trace_link_used=false` 自证：
> 五条真值全部只用 IQC / equipment_health / 集中度 / FMEA 四类可复算证据推出。
> 谁要是把 `conclusion` 当证据，等于拿答案当推导。

> ⚠ **FMEA 的 `equipment_id` 不可全信。** `FM-001`（锁体扭矩不足）记的是
> `TQ-014`，但成因是"螺栓摩擦系数偏高"——那是**来料**问题，不是工具问题；
> `FM-005`（升降器扭矩偏低）记 `TQ-018`，而实际升降器点用的是 `TQ-022`。
> 所以机理匹配按**部位语义 + 成因指向的实体类型**做，不按 `equipment_id` 等值。

> ⚠ **`tighten_seq` 全表恒为 1。** "未按对角顺序拧紧"这类操作类机理
> **无法从数据验证**，只能给 C 级并附"需现场复拧验证"。

## 二、九条硬口径

1. **归因 ≠ 定罪。** 输出是"嫌疑排序 + 可信度"，`grade` 是**证据强度**不是概率。
   `C` 级只能当线索，`D` 级视为已排除，`A/B` 才可进日报。
2. **集中度基线必须用全表分布，不用同点分布。** 工具固定绑点，同点基线本就是
   100%，lift 恒等于 1，真正的差异被抹平。所以 `base_scope="全表"`，同点占比
   只作参考字段报出。
3. **判"集中"要同时过五道闸。** `share ≥ 0.50`、`lift > 3.0`、二项 `z ≥ 4.0`、
   全表基线 `n ≥ 20`、症状总数 `≥ 5`（`MIN_SYMPTOM_FOR_CONC`，太少不判）。
   批次另加一条：全表基线占比 `≤ 10%` 才算"稀有批次"，否则只是班次轮换的地板。
4. **证据要分极性。** 每条信号打 `support` / `against` / `neutral`：
   - IQC **全合格**是 `against`（不是"支持"），IQC 有不合格才是 `support`；
   - `equipment_health` 未劣化（`drop<5` 且未越界且 `slope>-0.2`）是 `against`；
   - 同窗口还有别人也出症状（`cross_person_contrast`）对**操作员**是 `against`；
   - 批次**未**判为集中，对"批次型"结论是 `against`。
   惩罚公式 `penalty = max(0.40, 1 − 0.30 × n_against)`，直接乘进证据分。
5. **维度由命中的 FMEA 机理反推，不由候选类型预设。** 同一个工具既可能是硬件层
   （`FM-002` 套筒磨损）也可能是参数层（`FM-003` 标定漂移）。判定：若最佳机理
   得分 `≥ 0.5`，`cand.dim = 该条 FMEA 的 dim_category`，并在 `dim_from` 写明
   `fmea:FM-xxx`；否则保持类型先验 `kind:<kind>`。
6. **历史频次必须用率比，不用绝对条数。** `rate_ratio = 该实体窗口外 NOK 率 ÷
   全表 0.51%`，`≥ 1.5` 才算支持；否则记 `neutral`（"与全表持平，无异常富集"）。
   用绝对条数会让所有高频实体都拿满分。
7. **健康轨迹不许看未来。** `_health_for(equip, until=窗口终点)` 只取
   `snapshot_date ≤ end` 的快照。否则 11-05 换套筒之后的劣化会被算到 11-03 头上。
8. **工况层只有旁证地位。** 环境数据只有车门线，且只有 P-HMT（湿度）/P-TMT 的
   均值，没和扭矩做逐日相关 → 强制封顶 `C`，`_evidence` 上限 0.20。它永远不该
   拿第一名。
9. **等级有封顶。** 支撑记录 `<20` → 封顶 `B`；数据覆盖 `<50%` → 封顶 `C`；
   FMEA 无对应机理词条 → 封顶 `C`。`capped` 字段会写明被哪条压住的。

## 三、子命令

```bash
cd skills/jac-rca/scripts
P=/root/anaconda3/envs/shiyu/bin/python

# 主入口：给症状，排四维嫌疑
$P main.py diagnose --point-id LH-09 --start "2026-11-03 06:31:00" --end "2026-11-03 09:03:00" --json
$P main.py diagnose --error-code E-SLIP --start "2026-11-05 06:00:00" --end "2026-11-05 18:00:00" --json
$P main.py diagnose --date 2026-11-03 --point-id LH-09 --metric peak --json

# 单维专查
$P main.py batch  --lot LOT-2610-B --json          # IQC + 供应商画像 + 用量
$P main.py batch  --days 30 --json                 # 近 30 天全部批次盘点
$P main.py tool   --equipment-id TQ-026 --json     # 健康轨迹 + 标定偏移 + FMEA
$P main.py operator --operator-id OP-1026 --start "2026-11-09 15:00:00" --end "2026-11-09 17:00:00" --json
$P main.py env    --point-id LH-09 --days 7 --json # 环境温湿度（仅车门线）

# 离线词库
$P main.py fmea --json
$P main.py fmea --dim 硬件层 --json
$P main.py fmea --keyword 套筒 --json

# 五条真值回归 + 口径自检
$P main.py check --json
```

`--start/--end` 只接受纯时间串（`YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM[:SS]`），
带了别的东西会 `bad_input` 直接拒掉——MySQL 对
`'2026-11-07 17:00:00 --error-code E-HIGH'` 会静默截断成合法时间，异常就悄悄
算到别的窗口上了。`--date D` 等价 `--start D 00:00:00 --end D 23:59:59`。

## 四、返回信封要点（实测）

`diagnose --point-id LH-09 --start "2026-11-03 06:31:00" --end "2026-11-03 09:03:00"`
（节选，数字即实测输出）：

```json
{"ok": true, "data": {
  "symptom": {"basis": "status_code=NOK", "n_records": 24, "metric": "final_torque",
              "part_names": ["锁体-1号"], "error_codes": [["E-LOW", 24]]},
  "weights": {"evidence_sufficiency": 0.30, "mechanism_fit": 0.25,
              "historical_frequency": 0.20, "temporal_alignment": 0.15,
              "exclusivity": 0.10, "data_coverage": 0.20},
  "weight_sum": 1.20,
  "verdict": {"top_dim": "参数层", "top_entity": "LOT-2610-B", "top_grade": "B",
              "top_score": 0.7329,
              "top1_hypothesis": "参数层：批次 LOT-2610-B 来料特性偏移——机理词条「螺栓摩擦系数偏高，同扭矩下预紧力不足」"},
  "dim_ranking": [{"dim": "参数层", "entity": "LOT-2610-B", "score": 0.7329, "grade": "B"},
                  {"dim": "硬件层", "entity": "TQ-014",    "score": 0.6978, "grade": "B"},
                  {"dim": "运维层", "entity": "A",          "score": 0.4360, "grade": "C"},
                  {"dim": "工况层", "entity": "P-HMT+P-TMT","score": 0.2583, "grade": "D"}],
  "grades": {"A": 0, "B": 2, "C": 4, "D": 1},
  "candidates": [{"kind": "batch", "entity": "LOT-2610-B", "dim": "参数层",
                  "dim_from": "fmea:FM-001", "grade": "B", "score": 0.7329,
                  "support_n": 24, "share": 1.0,
                  "factors": {"evidence_sufficiency": 0.90, "mechanism_fit": 0.65,
                              "historical_frequency": 0.41, "temporal_alignment": 1.00,
                              "exclusivity": 0.15, "data_coverage": 1.00},
                  "signals": [{"source": "iqc", "polarity": "support",
                               "detail": "IQC 来料检验 12 项，其中 4 项不合格"},
                              {"source": "iqc_reject", "polarity": "support",
                               "detail": "摩擦系数 实测 0.161 超出 [0.1, 0.14]"},
                              {"source": "supplier_risk", "polarity": "support",
                               "detail": "宁波紧固件（模拟） 风险等级 高（SUP-T2-001）"},
                              {"source": "concentration", "polarity": "support",
                               "detail": "段内占比 100%（全表基线 0.63%，lift 158.0×，二项 z 61.38）"},
                              {"source": "fmea", "polarity": "neutral",
                               "detail": "FM-001 锁体扭矩不足 / 参数层：螺栓摩擦系数偏高，同扭矩下预紧力不足"}],
                  "mechanism": {"score": 0.65,
                    "hits": [{"fm_id": "FM-001", "dim": "参数层",
                              "cause_targets": ["batch"], "hit_on": ["cause_target", "failure_mode"],
                              "score": 0.65}]},
                  "coverage": {"expected": ["iqc","concentration","fmea","supplier"],
                               "available": ["iqc","concentration","fmea","supplier"],
                               "missing": []}}]
}}
```

**六因子权重之和是 1.20，不是 1.0。** 别拿 `score` 当概率念；它的用途只有排序
和分档（`≥0.80 → A`，`≥0.50 → B`，`≥0.30 → C`，否则 `D`）。

`factors` 六个键固定：

| 因子 | 权重 | 怎么算 |
|---|---|---|
| `evidence_sufficiency` | 0.30 | `n` 分档 × 旁证条数相关性，再乘 against 惩罚 |
| `mechanism_fit` | 0.25 | FMEA 成因指向的实体类型 0.45 + `equipment_id` 相等 0.25 + 失效模式症状词 0.20 |
| `historical_frequency` | 0.20 | 0.7 × `min(1, 率比/3)` + 0.3 × FMEA 频次分 |
| `temporal_alignment` | 0.15 | 证据时间早于窗口且滞后 ≤3 天 → 1.0，≤7 天 0.85，≤14 天 0.65，否则 0.40 |
| `exclusivity` | 0.10 | 与第二名分差；唯一候选记 0.5 |
| `data_coverage` | 0.20 | 该维度应有数据源中被实际命中的比例 |

`batch` 候选另带 `iqc{...}`、`tool` 候选另带 `health{...}` / `offset{...}`；
`operator` 候选带 `action_order_checkable=false`（`tighten_seq≡1` 的诚实交代）。

## 五、实测基准（可用来判断"跑出来了没跑错"）

`check` 当前结果：`status="ok"`、`top1_hits=5/5`、`top3_hits=5/5`、
`top3_accuracy=1.0`、`problems=[]`、`isolation.trace_link_used=false`。

| 真值 | 实测提交 | Top1 | 等级 | 分数 | 判到的维度 | Top3 |
|---|---|---|---|---|---|---|
| GT-01 锁体扭矩低 12~17% | `batch LOT-2610-B` | ✅ | B | 0.7329 | 参数层 | LOT-2610-B / TQ-014 / shift A |
| GT-02 滑牙峰值骤降 | `tool TQ-014` | ✅ | C | 0.5874 | 硬件层 | TQ-014 / LOT-2610-C / shift B |
| GT-03 铰链扭矩高 4~13% | `tool TQ-011` | ✅ | B | 0.7490 | 参数层 | TQ-011 / LOT-2610-C / TQ-012 |
| GT-04 升降器扭矩低 15% | `operator OP-1026` | ✅ | B | 0.6196 | 运维层 | OP-1026 / TQ-022 / LOT-2610-C |
| GT-05 轴端温度 38→47℃ | `tool TQ-026` | ✅ | A | — | 硬件层 | TQ-026 |

单条命令基准：

| 命令 | 实测结果 |
|---|---|
| `diagnose --point-id LH-09`（11-03 06:31→09:03） | 24 条 NOK 全在 LH-09；7 个候选，`B`×2 `C`×4 `D`×1；TQ-014 仅差 0.035 |
| `diagnose --error-code E-SLIP`（11-05 06:00→18:00） | 8 条，跨 4 个操作员 / 2 个班次 / 同批 → 人和料都被 `against` 压住，只剩工具 |
| `diagnose --error-code E-HIGH`（11-07 06:00→17:00） | 54 条，TQ-011 占 53 条；`FMEA FM-003` 把工具拽到**参数层**（不是硬件层） |
| `diagnose --point-id LR-12`（11-09 15:00→17:00） | 5 条 E-LOW，OP-1026 单人单班；`cross_person_contrast` 未触发 |
| `batch --lot LOT-2610-B` | IQC 12 项 4 不合格，摩擦系数 **0.161 > [0.10, 0.14]**，供应商 `SUP-T2-001` 风险「高」 |
| `tool --equipment-id TQ-026` | 温度 **47.0 > 45.0**，健康分 **90.9→61.5**，`slope −0.34/天`，R² 0.99，`设备磨损` |
| `tool --equipment-id TQ-011`（11-07） | 标定偏移 `consistent`，53/54 条 E-HIGH |
| `env --point-id LH-09`（11-03 全天） | 只有 P-HMT（~48%）/ P-TMT，维度恒为工况层，等级封顶 C |
| `fmea` | 12 条，参数层 3 / 硬件层 3 / 运维层 3 / 工况层 3 |
| `diagnose --point-id XX-99` | `ok=false, kind="bad_input"`，附 `valid_point_ids` |
| `diagnose --end "2026-11-07 17:00:00 --error-code E-HIGH"` | `ok=false, kind="bad_input"`（时间串不纯） |

## 六、结果怎么写

- 先报**症状口径**：窗口、记录数、`basis`（`status_code=NOK` 还是 `error_code=E-xxx`）、
  涉及点号。症状少于 5 条时集中度不判，只能靠单维专查。
- 报结论必须带**维度 + 实体 + 等级 + 三条以内最强证据**，例如
  "参数层：批次 `LOT-2610-B`（B 级，0.7329）—— IQC 摩擦系数 0.161 超上限
   [0.10, 0.14] 共 4 项不合格、供应商风险「高」、段内占比 100%（全表基线 0.63%，
  lift 158×，二项 z 61.4）"。
- **等级的含义固定**：`A` 证据完备可写日报；`B` 证据较强可作整改依据；
  `C` 只作线索，必须补验证（现场复拧、拆检、离线标定）；`D` 视为已排除。
- `C` 级结论**不许**写成定论。GT-02 的 `tool TQ-014` 就是 C 级（只有 8 条症状，
  二项检出力不够），正确写法是"硬件层嫌疑最大，但样本仅 8 条，建议拆检套筒"。
- 提到"工具"时必须说清是**参数层还是硬件层**：标定漂移（可离线复校）和套筒磨损
  （要换件）是两种处置，维度写错等于处置写错。
- 提到"人"要同时报 `cross_person_contrast` 结果：同窗口还有别人也出症状时，
  人员维度必须降级。
- **不要**把 `mes_trace_link.conclusion` 的现成结论当自己的输出；也**不要**在
  工况层没做逐日相关的情况下把它写成原因。
