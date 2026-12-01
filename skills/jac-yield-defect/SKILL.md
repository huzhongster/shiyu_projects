---
name: jac-yield-defect
description: 江淮尊界 S800 总装线的产出率与缺陷分析。车级 FTT、点级拧紧合格率、DPHU、缺陷帕累托（代码/工位/部位/严重度/发现方式/周）、分桶趋势、单车追溯（缺陷→工位→拧紧点→曲线）、缺陷码与拧紧错误码的可解释率。当问题涉及"一次通过率多少""DPHU 多少""哪个缺陷最多""哪个工位最差""缺陷为何集中在头几周""这台车为什么返修""缺陷能不能追到拧紧异常"时使用。只做产出与缺陷统计，不做异常检测（走 jac-anomaly-detection）也不做根因归因（走 jac-rca）。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_poc_mes.mes_defect_event / mes_vehicle / mes_tightening_result / mes_curve_feature / mes_process_route / mes_work_order）+ dict/point_dictionary.json；本技能不用 InfluxDB，也不用 Neo4j
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.0"
  owner: jac-poc
---

# jac-yield-defect

回答两个问题——**这批车一次做对了吗**（车级）、**没做对的是哪些**（缺陷侧）。

与相邻技能的分工：

| 问题 | 技能 |
|---|---|
| 率是多少、缺陷长什么样、能不能追到拧紧 | **jac-yield-defect**（本技能） |
| 哪几条记录、哪一段时间不对劲 | `jac-anomaly-detection` |
| 为什么会这样、该找谁 | `jac-rca` |
| 这个点这个参数该在什么范围 | `jac-point-catalog` / `jac-spc` |

## 一、数据事实（已核实，不要重新猜）

**mes_defect_event** —— 190 条缺陷事件，涉及 **179 台车**（11 台车各有 2 条），
时间范围 `2026-08-13 07:53` ~ `2026-11-11 16:00`。

| defect_code | 含义 | 条数 | 占比 |
|---|---|---|---|
| D-HIGH | 扭矩偏高 | 103 | 54.21% |
| D-LOW | 扭矩偏低 | 41 | 21.58% |
| D-PT | 漆膜缺陷 | 18 | 9.47% |
| D-ANG | 角度超差 | 16 | 8.42% |
| D-WD | 焊点不良 | 8 | 4.21% |
| D-SEAL | 密封条不良 | 4 | 2.11% |

**只有这 6 个码，没有 D-SLIP**（滑牙只出现在 `mes_tightening_result.error_code`）。

- `severity`：一般 144 / 轻微 30 / 严重 16。**它由 `defect_code` 唯一决定**——
  D-ANG 全"严重"，D-HIGH/D-LOW 全"一般"，D-PT/D-SEAL/D-WD 全"轻微"。
  所以"按严重度聚合"和"按代码聚合"是同一件事。
- `detect_method`：在线拧紧 144 / 下线评审 46。D-HIGH、D-LOW **全部**来自
  "在线拧紧"，其余四码**全部**来自"下线评审"——这不是巧合，是两条独立的发现通道。
- `defect_part` ≡ `defect_particle`（完全同值，17 类），最多的是"面漆"18 条。
- `station_code` 11 类：LH-SUB-02 30、RH-MOUNT-01 23、LR-SUB-02 21、RR-SUB-02 21、
  RR-MOUNT-01 19、RH-SUB-02 19、P-PAIN-01 18、LH-MOUNT-01 16、LR-MOUNT-01 15、
  W-BODY-02 4、W-BODY-01 4。
- `disposition` 全"返修"，`status` 全"已关闭"——这两列是常量，没有分析价值。

**mes_vehicle** —— **4,108 台 / 79 个生产日 / 92 个日历日**（2026-08-13 ~ 2026-11-12）。
A/B 班各 2,054 台；4 种颜色（旭日曜金 1049 / 极夜黑 1039 / 星云白 1020 / 远山青黛 1000）；
3 种配置各约 1,370 台；`vehicle_status` 全"已下线"。

**mes_work_order** —— 158 单（= 79 生产日 × 2 班），**`SUM(plan_qty) = 4,108`**，
与车辆档案逐台对齐，可以直接当分母的独立校验。

**mes_process_route** —— 56 个点，分布在 **8 个工位**（各 6 或 8 个点）。
**P-PAIN-01（面漆）、W-BODY-01、W-BODY-02（主焊）没有任何拧紧点。**

**mes_curve_feature** —— 47,149 行，`record_id` 与拧紧记录一一对应、无孤儿。
其中 `judge_result = 正常` 45,968 行、异常 1,181 行；`yield_flag` 全 N、`sample_rate` 全 100。
OK 留存率 = 45,968 / 228,867 ≈ **20.09%**，异常 1,181 条 = 拧紧表 NOK 1,181 条（异常全留）。

**关键错位**：`judge_result` 与 `error_code` **不是一一对应**。

| judge_result | error_code | 条数 |
|---|---|---|
| 正常 | NULL | 45,968 |
| 异常-扭矩偏低 | E-LOW | 387 |
| 异常-扭矩偏高 | E-HIGH | 367 |
| 异常-扭矩偏高 | **E-ANGLE** | **298** |
| 异常-角度超差 | E-ANGLE | 121 |
| 滑牙 | E-SLIP | 8 |

## 二、硬口径（九条，写错就全错）

1. **分母是台车，不是记录数。** 4,108 台 × 56 点 = 230,048 条拧紧记录；
   拿记录当分母会把车级指标讲小 56 倍。车级用 `COUNT(DISTINCT vin)`，日率用生产日数，
   记录数只用于**过程**合格率。
2. **生产日 = 真正排产的日期，不是"日历天数减周日"。** 数据里 `mes_vehicle` 有 79 个
   不同 `produce_date`、`mes_tightening_result` 也有 79 个不同 `DATE(ts)`，两者必须相等，
   且**一天周日都没有**（`DAYOFWEEK(ts)=1` 计数为 0）。窗口默认取数据真实边界
   `2026-08-13 ~ 2026-11-12`，**不要**退回"今年 1 月 1 日"，否则空月会把日率稀释掉。
3. **`mes_curve_feature` 不能算产出率。** 它只留了 20% 的 OK 曲线、100% 的异常曲线。
   `47149 / 230048 ≈ 20.5%` 是采样率，不是合格率。合格率要用 `mes_tightening_result.status_code`。
4. **`judge_result` ≠ `error_code`。** 298 条曲线判"扭矩偏高"但拧紧记录归到 `E-ANGLE`；
   两列互相替代就会把可解释率算错。要错误码就用 `error_code`，要曲线形态就用 `judge_result`。
5. **`severity` 由 `defect_code` 唯一决定**，聚合维度换汤不换药。别把
   "严重缺陷 16 条" 讲成独立发现——它就是 D-ANG 的 16 条。
6. **面漆与主焊的三个工位永久 unlinkable。** P-PAIN-01 / W-BODY-01 / W-BODY-02 在
   `mes_process_route` 里没有拧紧点，26 条缺陷（18 + 4 + 4，占 13.7%）**结构上**追不到
   拧紧异常。算"可解释率"时它们只能进分母外，不能算"无法解释"。
7. **缺陷 join 工艺路线必须 `COUNT(DISTINCT event_id)`。** 一个工位对应 6~8 个点，
   直接 join 会把 190 条放大成上千行。
8. **缺陷分布极不均：前 4 周（2026-08-13 ~ 09-06）占 161/190 = 84.7%。**
   之后每周 0~3 条。讲趋势必须先说这件事，否则"最近周只有 2 条"会被误读成改善全过程。
9. **缺陷率与拧紧 NOK 率不同源，可以背离。** 2026-11-02 那一周缺陷 0 条、NOK 率反而
   最高的 1.31%——过程判定和最终质量事件不是一条链。

## 三、子命令

| 子命令 | 作用 | 关键参数 |
|---|---|---|
| `summary` | 口径总览：FTT / 点级合格率 / DPHU / 分母交叉校验 | `--days` `--start` `--end` |
| `pareto` | 缺陷帕累托 + 累计占比 + 集中度判定 | `--by code\|station\|part\|severity\|method\|week` `--top` |
| `trend` | 缺陷率与 NOK 率分桶趋势 + 首尾对比 | `--bucket week\|day` |
| `trace` | 单车追溯：缺陷 → 工位 → 拧紧点 → 曲线 | `--vin`（必填） |
| `correlate` | 缺陷码 × 错误码矩阵 + 可解释率 | `--days` `--start` `--end` |
| `check` | 口径自检（10 项断言） | 无 |

窗口参数统一：`--days 0`（默认）= 全窗口；`--days 30` 从**数据最后生产日**往前推 30 天；
也可直接给 `--start/--end`（`YYYY-MM-DD`，终点早于起点会报 `bad_input`）。

```bash
python main.py summary --json
python main.py pareto --by station --top 8 --json
python main.py trend --bucket week --json
python main.py trace --vin LJ1S800A26M000014 --json
python main.py correlate --json
python main.py check --json
```

## 四、返回信封要点

`summary`
- `yield.first_time_through`——车级一次通过率（(4,108 − 179) / 4,108）。
- `yield.tightening_pass_rate`——点级合格率，分母是 230,048 条记录。
- `yield.dphu`——每千台缺陷**事件**数（不是台数，一台车两条事件算 2）。
- `cross_check`——`plan_qty` vs `vehicles`、`curve_ok_ratio` vs `0.20` 两组自证。
- `empty_window` 为 `true` 时所有车级比率返回 `null`（不是 0，0 会被读成"零缺陷"）。

`pareto`
- `top3_share` + `concentrated`（≥ 0.60 才算集中）。**按工位和按部位都不集中**
  （0.39 / 0.26），只有按代码（0.85）和按周（0.74）集中。
- `by=station` 时每项带 `has_tightening_points`，`false` 就是第 6 条口径里的三个工位。

`trend`
- 每桶同时给 `n_defect / n_vehicles / defect_rate / dphu / nok_rate`。
- `head_vs_tail.improved` 的判据是 `tail_avg < head_avg / 2`，只是启发式，不是假设检验。
- 分母是**当期台车数**：某周只产 156 台时 20 条缺陷就是 12.8%，别跟满产周的 312 台直接比条数。

`trace`
- 每条缺陷给 `judge` ∈ `unlinkable / code_matched / station_matched_only /
  no_nok_on_station`，附 `route_points` 与 `why` 人话解释。
- `nok_records[].curve` 为 `null` 表示该记录**没留下曲线**，不是"曲线正常"。

`correlate`
- `explainable_rate` = `code_matched / n_linkable`，**分母剔除 unlinkable**。
- `station_matched_only` 表示同工位有 NOK 但错误码对不上——**不算已解释**。
- `matrix` 按记录数计，`outcomes` 按事件数计，两者分母不同。

`check`
- `status` 只有 `ok` / `drift`；`problems` 为空列表才算口径没坏。
- 覆盖：计划台数=档案台数、生产日一致、无周日、曲线 20% 且异常全留、
  severity 单值、无 D-SLIP、无拧紧点工位集合、vin 孤儿、帕累托守恒、日期边界。

## 五、实测基准（2026-11-12 全窗口，改动后必须能复现）

```text
summary    vehicles 4108  prod_days 79  calendar_days 92
           FTT 0.9564 (95.64%)   点级 0.994866 (228,867/230,048)
           DPHU 46.25            2.405 条/生产日
           缺陷 190 条 / 179 台车（11 台 2 条）
curve_ok_ratio 0.2009 (curve_rows 47,149 / bad 1,181)
check      status ok   problems []
pareto     --by code     top3 0.8526  concentrated true
           --by station  top3 0.3895 false（LH-SUB-02 30 最多）
           --by part     top3 0.2579 false（面漆 18 最多）
           --by week     2026-08-17 52 / 2026-08-24 52 / 2026-08-31 37
trend      week 14 桶；peak 2026-08-17（52 条，rate 0.1667）
           head_avg 0.1450 → tail_avg 0.0056，improved true
           day 79 桶
correlate  n_events 190 / linkable 164 / unlinkable 26
           code_matched 107 → explainable_rate 0.6524
           station_matched_only 53 / no_nok_at_all 3 / vin_nok_elsewhere 1
           不可追溯 P-PAIN-01 18 · W-BODY-02 4 · W-BODY-01 4
           分码匹配率 D-LOW 1.00 / D-ANG 1.00 / D-HIGH 0.4854 / D-SEAL 0.00
trace      LJ1S800A26M000014 → QE0001 D-HIGH @LR-SUB-02 code_matched，
           该车 56 条拧紧记录 55 OK 1 NOK(LR-07 / E-HIGH / 13.67 N·m)
```

## 六、结果怎么写

- 讲率就带上**分母**：「FTT 95.64%（4,108 台中 179 台返修）」。
- 讲 DPHU 说清是**事件**口径：「46.25 件/千台（190 条事件 / 4,108 台）」。
- 讲帕累托先看 `concentrated`：按代码集中（85.3% 集中在 3 个码），按工位不集中（38.9%），
  别硬套"前三个工位就是主因"。
- 讲趋势必须点明"84.7% 的缺陷集中在投产头 4 周"，再说最近几周低。
- 讲可追溯必须区分**结构不可追**（面漆/焊装 26 条）与**真的对不上**
  （`station_matched_only` 53 条，全部来自 D-HIGH：其中 52 条对手方错误码是纯
  E-ANGLE，1 条是 E-ANGLE + E-LOW，**没有一条是 E-HIGH**）。
- 单车结论只描述那台车，不要外推到批次或班组——本技能不做根因，需要归因请转 `jac-rca`。
