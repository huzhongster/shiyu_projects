---
name: jac-yield-defect
description: 江淮涂装车间的产出率与缺陷分析。车级 FTT、56 个工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的参数合格率、DPHU、缺陷帕累托（代码/工位/部位/严重度/检出方式/周）、分桶趋势、单车追溯（缺陷→工位→参数点→异常码）、缺陷码与膜厚/色差ΔE/PMT/施工黏度异常的可解释率。当问题涉及一次通过率、DPHU、哪个缺陷最多、哪个工位最差、这台车为什么返修、缺陷能不能追到涂料批次或涂装设备 uid 异常时使用。覆盖 5 条故事线 S1-S5；只做产出与缺陷统计，不做异常检测也不做根因归因。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_paint_mes.mes_defect_event / mes_vehicle / mes_paint_param_result / mes_paint_process_spec）+ conf/jac_spec_limits.json + dict/point_dictionary.json；本技能不用 TDengine，也不用 Neo4j
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-paint-shop
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-yield-defect

回答两个问题——**这批车一次做对了吗**（车级）、**没做对的是哪些**（缺陷侧）。

与相邻技能的分工：

| 问题 | 技能 |
|---|---|
| 率是多少、缺陷长什么样、能不能追到参数异常 | **jac-yield-defect**（本技能） |
| 哪几条记录、哪一段时间不对劲 | `jac-anomaly-detection` |
| 为什么会这样、该找谁 | `jac-rca` |
| 这个点这个参数该在什么范围 | `jac-point-catalog` / `jac-spc` |

## 一、数据事实（已核实，不要重新猜）

**mes_defect_event** —— 190 条涂装缺陷事件，涉及 **118 台车**，
时间范围 `2026-08-13 07:37` ~ `2026-11-11 16:00`。

| defect_code | 含义 | 条数 | 占比 |
|---|---|---:|---:|
| D-SAG | 流挂 | 85 | 44.74% |
| D-COL | 色差 | 29 | 15.26% |
| D-ADH | 附着力不足 | 27 | 14.21% |
| D-PRT | 颗粒 | 13 | 6.84% |
| D-ORO | 桔皮 | 10 | 5.26% |
| D-BLM | 发花 | 6 | 3.16% |
| D-PIN | 针孔 | 6 | 3.16% |
| D-SEAL | 密封不良 | 5 | 2.63% |
| D-GLS | 光泽不足 | 5 | 2.63% |
| D-CRA | 缩孔 | 4 | 2.11% |

- `severity`：一般 93 / 严重 56 / 轻微 41。
- `detect_method`：在线检测 160 / 下线评审 30。
- `disposition` 全"返修"，`status` 全"已关闭"——这两列是常量，没有分析价值。
- 工位分布：`MQ-BOOTH-01` 110 · `QC-STATION-01` 30 · `ZT-OVEN-01` 23 ·
  `ZT-BOOTH-01` 13 · `RW-BOOTH-01` 6 · 其余 5 个工位各 1~2 条。

**mes_vehicle** —— **4,108 台 / 79 个生产日 / 92 个日历日**
（2026-08-13 ~ 2026-11-12）。A/B 班各 2,054 台；
4 种颜色、3 种配置；`vehicle_status` 全"已下线"。

**mes_paint_param_result** —— **230,048 条 = 4,108 台 × 56 点**；
OK 228,969 / NOK 1,079（点级合格率 **99.531%**）。

**mes_paint_process_spec** —— 56 个参数点，分布在 10 个工序、13 个工位；
每个工位对应 1~9 个参数点，用于缺陷→参数点映射。

### 关键口径

- **车级 FTT = (4,108 − 118) / 4,108 = 97.13%**。
- **DPHU = 190 / 4,108 × 1,000 = 46.25 件/千台**（事件口径，不是台数）。
- **缺陷高度集中**：2026-11-02 那一周 **137/190 = 72.1%**，
  对应 S1（11-03 面漆膜厚/色差）、S3（11-07 中涂 PMT）、S4（11-09 光泽/色差）。
  不要把"前几周低"误读成改善全过程。

## 二、九条硬口径

1. **分母是台车，不是记录数。** 4,108 台 × 56 点 = 230,048 条参数记录；
   拿记录当分母会把车级指标讲小 56 倍。
2. **生产日 = 真正排产的日期（79 天）**，不是"日历天数减周日"。
3. **点级合格率 99.531% 不是良品率。** 车级 FTT 是 97.13%，
   零参数 NOK 车占比是 78.09%（见 `jac-oee-readiness`）。
4. **缺陷事件与参数 NOK 不是逐条一一对应。** `correlate` 的
   `explainable_rate` 只说明可关联性，不是因果。
5. **`severity` 与 `defect_code` 高度相关**，按严重度聚合和按代码聚合
   结论接近，不要包装成两个独立发现。
6. **缺陷→参数点必须按语义映射**（`D-COL→MQ-03/QC-02`、
   `D-ORO→MQ-05/MQ-10`、`D-ADH→QC-04/ZT-08` 等），
   直接 join 工位会把 190 条放大成上千行。
7. **缺陷分布极不均：72.1% 集中在 11-02 那一周。** 讲趋势必须先说这件事。
8. **缺陷率与参数 NOK 率不同源，可以背离。** 某周缺陷多不代表参数 NOK 多。
9. **单车结论只描述那台车**，不要外推到批次或班组；归因走 `jac-rca`。

## 三、子命令

| 子命令 | 作用 | 关键参数 |
|---|---|---|
| `summary` | 口径总览：FTT / 点级合格率 / DPHU / 分母交叉校验 | `--days` `--start` `--end` |
| `pareto` | 缺陷帕累托 + 累计占比 + 集中度判定 | `--by code\|station\|part\|severity\|method\|week` `--top` |
| `trend` | 缺陷率与参数 NOK 率分桶趋势 + 首尾对比 | `--bucket week\|day` |
| `trace` | 单车追溯：缺陷 → 工位 → 参数点 → 异常码 | `--vin`（必填） |
| `correlate` | 缺陷码 × 参数异常码矩阵 + 可解释率 | `--days` `--start` `--end` |
| `check` | 口径自检 | 无 |

窗口参数统一：`--days 0`（默认）= 全窗口；`--days 30` 从**数据最后生产日**
往前推 30 天；也可直接给 `--start/--end`。

```bash
cd skills/jac-yield-defect/scripts
P=/root/anaconda3/bin/python

$P main.py summary --json
$P main.py pareto --by code --top 8 --json
$P main.py pareto --by station --top 8 --json
$P main.py trend --bucket week --json
$P main.py trace --vin LJ1S800P26M003641 --json
$P main.py correlate --json
$P main.py check --json
```

## 四、返回信封要点

`summary`
- `yield.first_time_through` —— 车级一次通过率（(4,108 − 118) / 4,108 = 0.9713）。
- `yield.point_pass_rate` —— 点级合格率，分母是 230,048 条记录。
- `yield.dphu` —— 每千台缺陷**事件**数（一台车两条事件算 2）。
- `cross_check` —— 生产班次分组 158 组 × 26 台 = 4,108 台。

`pareto`
- `top3_share` + `concentrated`（≥ 0.60 才算集中）。
  本数据按代码 top3 = **0.7421**（D-SAG/D-COL/D-ADH），按工位不集中。
- `by=station` 时每项带 `process_code`、`has_param_points`、`n_param_points`。

`trend`
- 每桶同时给 `n_defect / n_vehicles / defect_rate / dphu / n_param /
  n_nok / param_nok_rate`。
- 实测峰值：`2026-11-02` 周，137 条 / 312 台，defect_rate **0.4391**；
  `head_vs_tail.improved=false`（缺陷集中在后段故事日，不是改善趋势）。

`trace`
- 每条缺陷给 `judge` ∈ `unlinkable / code_matched / station_matched_only /
  no_nok_on_vin`，附 `route_points`、`expected_error_codes` 与 `why`。
- `LJ1S800P26M003641` 实测：3 条缺陷全部 `code_matched`
  （D-COL→MQ-03、D-SAG→MQ-01/MQ-06）。

`correlate`
- `explainable_rate` = `code_matched / n_linkable`，**分母剔除 unlinkable**。
- 实测：190 条 / linkable 190 / unlinkable 0 / code_matched 132 /
  station_matched_only 28 / no_nok_on_vin 30 → explainable_rate **0.6947**。
- `station_matched_only` 表示同工序有 NOK 但点位/异常码对不上——**不算已解释**。

`check`
- `status` 只有 `ok` / `drift`；`problems` 为空列表才算口径没坏。
- 覆盖：整车 4,108、生产日 79、参数 230,048、56 点、190 条缺陷、
  10 个缺陷码、158 班次组 × 26 台。

## 五、实测基准（全窗口）

```text
summary    vehicles 4108  prod_days 79  calendar_days 92
           FTT 0.9713 (97.13%)   点级 0.9953 (228,969/230,048)
           DPHU 46.25            2.41 条/生产日
           缺陷 190 条 / 118 台车
pareto     --by code     top3 0.7421  concentrated true（D-SAG 85）
           --by station  top1 MQ-BOOTH-01 110 / 190
           --by week     peak 2026-11-02 = 137 条（72.1%）
trend      week 14 桶；peak 2026-11-02（137 条，rate 0.4391）
           head_avg 0.0336 → tail_avg 0.1294，improved false
correlate  n_events 190 / linkable 190 / unlinkable 0
           code_matched 132 → explainable_rate 0.6947
           station_matched_only 28 / no_nok_on_vin 30
trace      LJ1S800P26M003641 → 3 条缺陷全部 code_matched
           该车 56 条参数记录，3 条 NOK（MQ-01/MQ-03/MQ-06）
check      status ok   problems []
```

## 六、结果怎么写

- 讲率就带上**分母**：「FTT 97.13%（4,108 台中 118 台有缺陷事件）」。
- 讲 DPHU 说清是**事件**口径：「46.25 件/千台（190 条事件 / 4,108 台）」。
- 讲帕累托先看 `concentrated`：按代码集中（74.2% 集中在 3 个码），按工位不集中，
  别硬套"前三个工位就是主因"。
- 讲趋势必须点明"72.1% 的缺陷集中在 11-02 那一周"，再说其他周低。
- 讲可追溯必须区分**结构不可追**（本数据的 10 个缺陷码都有映射，unlinkable=0）
  与**真的对不上**（`station_matched_only` 28 条）。
- 单车结论只描述那台车，不要外推到批次或班组；需要归因请转 `jac-rca`。
