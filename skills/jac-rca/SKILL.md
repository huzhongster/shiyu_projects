---
name: jac-rca
description: 江淮涂装车间 56 个工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的四维根因归因（参数层/硬件层/运维层/工况层）。把一批症状记录（点号+时间窗+异常码+涂料批次）长成候选实体，用 IQC 来料检验/供应商过程样本、设备健康轨迹、集中度 lift、FMEA 机理四类可复算证据打分，六因子归一化加权给出 A~D 可信度。覆盖膜厚/色差ΔE/PMT/施工黏度、涂料批次、涂装设备 uid 与 5 条故事线 S1-S5。只归因不检测；找异常点走 jac-anomaly-detection。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_paint_mes.mes_paint_param_result / mes_iqc_inspection / mes_supplier_process_sample / mes_supplier_profile / mes_equipment_health / mes_fmea_failure_mode / mes_trace_link）+ conf/jac_spec_limits.json + dict/point_dictionary.json
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-paint-shop
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-rca

给一组"不对劲的记录"，排出**四维嫌疑**并给可信度。与 `jac-anomaly-detection`
的分工：那个技能回答"哪几条、哪一段不对劲"，本技能回答"为什么会这样、该找谁"。

四个维度就是 `mes_fmea_failure_mode.dim_category` 的取值：

| 维度 | 含义 | 典型实体 |
|---|---|---|
| 参数层 | 来料/批次特性、工艺参数、设备标定、程序目标值 | 涂料批次、供应商 |
| 硬件层 | 设备本体磨损、轴承/风机/泵劣化、健康分下滑 | 涂装设备 uid |
| 运维层 | 操作员动作、闪干/清线、班次交接 | 操作员、班次 |
| 工况层 | 喷房温湿度、断面风速、环境边界条件 | 环境参数点 |

## 一、数据事实（已核实）

| 项 | 值 |
|---|---|
| `mes_paint_param_result` | 230,048 = 56 点 × 4,108；79 个生产日；全表 `NOK` 率 **0.47%** |
| 异常码分布 | `E-HIGH` 428 / `E-LOW` 333 / `E-DEV` 318 |
| `mes_fmea_failure_mode` | **12 条**：参数层 4 / 硬件层 4 / 运维层 2 / 工况层 2 |
| `mes_iqc_inspection` | **3,081 行** / 14 家供应商；`judge_result` 只有 `合格` / `不合格` |
| `mes_supplier_process_sample` | 6 个关键特性 × 5 点/生产日；S1 批次 `LOT-MQ-2610-B` 有 5 条施工黏度样本 |
| `mes_equipment_health` | 7,900 行 / 100 台 / 79 个快照日；`root_cause_cat` 含设备磨损/叶轮积漆/计划保养 |
| `mes_trace_link` | 5 条（TR001~TR005）；`rel_abnormal` 可作现象证据 |
| 批次轮换 | 一个生产日通常只用一批料，短时段内批次占比常为 100% |

> ⚠ **`mes_trace_link.conclusion` 里已经写好了人工判定结论。**
> 本技能**一行都不读**。`check` 返回 `isolation.trace_link_conclusion_used=false`
> 自证：五条真值全部只用 IQC / 供应商过程样本 / 设备健康 / 集中度 / FMEA
> 四类可复算证据推出。谁把 `conclusion` 当证据，等于拿答案当推导。

> ⚠ **FMEA 的 `equipment_id` 不可全信。** 例如 `FM-001` 记的是排风机
> `EAU103`，但面漆参数记录里的 `equipment_id` 是送风机组 `ARU626`；机理匹配
> 按**工序/参数语义 + 设备 uid 双通道**做，不能只按记录里的设备等值。

## 二、九条硬口径

1. **归因 ≠ 定罪。** 输出是"嫌疑排序 + 可信度"，`grade` 是**证据强度**不是概率。
   `C` 级只能当线索，`D` 级视为已排除，`A/B` 才可进日报。
2. **集中度基线必须用全表分布，不用同点分布。** 设备固定绑定点位时，同点基线
   本就是 100%，lift 恒等于 1，真正的差异被抹平。`base_scope="全表"`。
3. **判"集中"要同时过多道闸。** `share ≥ 0.50`、`lift > 3.0`、二项 `z ≥ 4.0`、
   全表基线 `n ≥ 20`、症状总数 `≥ 5`。批次另加：全表基线占比 `≤ 10%` 才算稀有批次。
4. **证据要分极性。** 每条信号打 `support` / `against` / `neutral`：
   - IQC **全合格**是 `against`，有不合格才是 `support`；
   - 设备健康未劣化（drop<3、未越阈）是 `against`；
   - 同窗口还有别人也出症状（`cross_person_contrast`）对**操作员**是 `against`；
   - 批次**未**判为集中，对"批次型"结论是 `against`。
   惩罚公式 `penalty = max(0.40, 1 − 0.30 × n_against)`。
5. **维度由命中的 FMEA 机理反推。** 若最佳机理得分 `≥ 0.5`，`dim = 该条 FMEA 的
   `dim_category`；否则保持候选类型先验。
6. **历史频次用率比，不用绝对条数。** `rate_ratio = 该实体 NOK 率 ÷ 全表 0.47%`。
   用绝对条数会让所有高频实体都拿满分。
7. **健康轨迹不许看未来。** `_health_for(equip, until=窗口终点)` 只取
   `snapshot_date ≤ end` 的快照。否则 11-05 清叶轮之后的恢复会被算到 11-03 头上。
8. **工况层只有旁证地位。** 喷房温湿度已作为参数点（ZT-01/02、MQ-07/08 等）
   存于参数结果表，`env` 子命令只做描述，不与缺陷做逐日相关 → 强制低权重。
9. **等级有封顶。** 支撑记录少、数据覆盖低、FMEA 无对应机理都会压低证据分；
   `factors` 里能直接看出是哪一项把分数拉下来的。

## 三、子命令

```bash
cd skills/jac-rca/scripts
P=/root/anaconda3/bin/python

# 主入口：给症状，排四维嫌疑
$P main.py diagnose --point MQ-03 --date 2026-11-03 --json
$P main.py diagnose --point MQ-03 --start "2026-11-03 06:31:00" --end "2026-11-03 09:03:00" --json
$P main.py diagnose --point ZT-08 --date 2026-11-07 --json
$P main.py diagnose --error-code E-LOW --start "2026-11-05 06:00:00" --end "2026-11-05 18:00:00" --json
$P main.py run --point ZT-08 --json                 # diagnose 的快捷别名

# 单维专查
$P main.py batch --lot LOT-MQ-2610-B --json          # IQC + 供应商画像 + 过程样本
$P main.py batch --days 30 --json                    # 近 30 天批次盘点
$P main.py equipment --equipment-id "HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1" --json
$P main.py operator --operator-id OP-1026 --date 2026-11-09 --json
$P main.py env --point-id ZT-01 --days 7 --json      # 喷房温湿度（参数点口径）

# 离线词库
$P main.py fmea --json
$P main.py fmea --dim 硬件层 --json
$P main.py fmea --keyword 轴承 --json

# 五条故事线回归 + 口径自检
$P main.py check --json
```

`--start/--end` 只接受纯时间串（`YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM[:SS]`），
带了别的东西会 `bad_input` 直接拒掉。`--date D` 等价
`--start D 00:00:00 --end D 23:59:59`。不给窗口时默认最近 30 天。

## 四、返回信封要点（实测）

`diagnose --point MQ-03 --date 2026-11-03`（节选）：

```json
{"ok": true, "data": {
  "symptom": {"basis": "status_code=NOK", "n_records": 24, "n_vin": 24,
              "points": ["MQ-03"], "part_names": ["色差ΔE"],
              "processes": ["面漆"], "error_codes": [["E-HIGH", 24]]},
  "weights": {"evidence_sufficiency": 0.30, "mechanism_fit": 0.25,
              "historical_frequency": 0.20, "temporal_alignment": 0.15,
              "exclusivity": 0.10, "data_coverage": 0.20},
  "weight_sum": 1.2,
  "verdict": {"top_dim": "参数层", "top_entity": "LOT-MQ-2610-B",
              "top_grade": "A", "top_score": 0.8418,
              "top1_hypothesis": "参数层：LOT-MQ-2610-B —— 涂料批次黏度/固体分异常"},
  "dim_ranking": [{"dim": "参数层", "entity": "LOT-MQ-2610-B", "score": 0.8418, "grade": "A"},
                  {"dim": "硬件层", "entity": "…/ARU626FAN061_MA1", "score": 0.7332, "grade": "B"}],
  "grades": {"A": 1, "B": 5, "C": 0, "D": 0}
}}
```

**六因子权重之和是 1.20，不是 1.0。** 脚本按可用权重归一化到 0–1；
`score` 只用于排序和分档（`≥0.80 → A`，`≥0.50 → B`，`≥0.30 → C`，否则 `D`）。

| 因子 | 权重 | 怎么算 |
|---|---|---|
| `evidence_sufficiency` | 0.30 | 样本量分档 × 集中度强度 × against 惩罚 |
| `mechanism_fit` | 0.25 | FMEA 设备 uid / 工序 / 参数关键词 / 失败模式语义 |
| `historical_frequency` | 0.20 | 该实体窗口外 NOK 率 ÷ 全表 0.47% |
| `temporal_alignment` | 0.15 | 证据时间早于窗口且滞后短 → 高 |
| `exclusivity` | 0.10 | 与第二名分差；唯一候选记 0.5 |
| `data_coverage` | 0.20 | 该维度应有数据源中被实际命中的比例 |

## 五、五条故事线真值与实测

| 编号 | 日期 | 现象 | 真值根因 |
|---|---|---|---|
| S1 | 11-03 A | MQ-01/MQ-03/MQ-06 膜厚/色差超限 | `LOT-MQ-2610-B` 施工黏度 58s 超上限 55s（参数层 / T2 苏州颜料） |
| S2 | 11-05 | MQ-10 断面风速下降、MQ-05 桔皮 8 起 | `EAU103` 叶轮积漆（硬件层 / 本厂） |
| S3 | 11-07 | ZT-08 PMT 波动、QC-04 附着力不足 | `EW101` 轴承磨损（硬件层 / 本厂） |
| S4 | 11-09 B | MQ-03/MQ-04 色差/光泽异常 | `OP-1026` 闪干与换线清线不当（运维层 / 本厂） |
| S5 | 全窗口 | `EAU102` 轴承温度 62→78℃ | 轴承磨损（硬件层 / 本厂） |

`check` 当前结果：`status="ok"`、`story_top1_hits=5/5`、`problems=[]`、
`isolation.trace_link_conclusion_used=false`。

| 故事 | 提交查询 | 实测 Top1 | 等级 | 分数 |
|---|---|---|---|---|
| S1 | `diagnose --point MQ-03 --date 2026-11-03` | `LOT-MQ-2610-B` | B | 0.7883 |
| S2 | `diagnose --point MQ-10 --date 2026-11-05` | `…/EAU103FAN061_MA1` | B | 0.5672 |
| S3 | `diagnose --point ZT-08 --date 2026-11-07` | `…/EW101FAN001_MA1` | B | 0.6956 |
| S4 | `diagnose --point MQ-03 --date 2026-11-09` | `OP-1026` | B | 0.5534 |
| S5 | 设备健康快照核对 | `…/EAU102FAN061_MA1` 78.0 > 75.0 | 硬件层 | — |

单条命令基准：

| 命令 | 实测结果 |
|---|---|
| `batch --lot LOT-MQ-2610-B` | 1,344 条 / 24 VIN / 78 NOK；T1 芜湖雅涂 + T2 苏州颜料；`rel_abnormal=施工黏度 58s 超上限 55s` |
| `equipment --equipment-id "HFZ01/…/EW101FAN001_MA1"` | 服务 OV-01~04 / ZT-08 / ZT-09；健康分 81.2，叶轮/轴承机理 FM-004 |
| `operator --operator-id OP-1026 --date 2026-11-09` | 230 条记录 / 10 条 NOK，全部落在 MQ-03/MQ-04、B 班 |
| `env --point-id ZT-01 --days 7` | n=312，均值 22.99℃，超规格 0 |
| `fmea` | 12 条：参数层 4 / 硬件层 4 / 运维层 2 / 工况层 2 |
| `diagnose --point XX-99` | `ok=false, kind="bad_input"`，附 `valid_point_ids` |

## 六、结果怎么写

- 先报**症状口径**：窗口、记录数、`basis`（`status_code=NOK` 还是 `error_code=E-xxx`）、
  涉及点号。症状少于 5 条时集中度不判，只能靠单维专查。
- 报结论必须带**维度 + 实体 + 等级 + 三条以内最强证据**，例如
  "参数层：批次 `LOT-MQ-2610-B`（B 级）—— 段内占比 100%（全表基线 0.58%，
  lift 很高）、关联异常施工黏度 58s 超上限 55s、FMEA FM-007 涂料批次黏度/固体分异常"。
- **等级的含义固定**：`A` 证据完备可写日报；`B` 证据较强可作整改依据；
  `C` 只作线索，必须补验证；`D` 视为已排除。
- `C` 级结论**不许**写成定论。
- 提到设备时必须说清是**参数层还是硬件层**：标定/来料（可复检）和轴承/叶轮
  （要换件）是两种处置，维度写错等于处置写错。
- 提到"人"要同时报 `cross_person_contrast`：同窗口还有别人也出症状时，
  人员维度必须降级。
- **不要**把 `mes_trace_link.conclusion` 的现成结论当自己的输出。

## 近期补充：平台预警闭环与健康掩码边界

- 本技能的四维归因基于 MES 历史快照与参数证据；平台运行期预警工单、误报/非生产闭环结论、通知记录请用 `jac-warning-ops` 只读查询，避免把平台误报样本当成硬件劣化证据。
- 健康快照可能带 `breakdown.mask`（`productionStatus/maskReason/calendarSource/manualOverride`）与非生产窗口；评估设备健康证据时需排除被非生产掩码的样本，不能把停机/非生产日当成真实退化。
