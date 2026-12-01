---
name: jac-process-param
description: 江淮尊界 S800 POC 的过程参数台账与 InfluxDB 时序口径。回答"哪些工艺参数有数据""每个参数挂在哪些设备上""温度/湿度/力值/流量/电流/速度的量程与均值是多少""报警码有哪些、出现在哪个参数上""班次和采集窗口怎么划""为什么 P-TMP 的全局均值不能用"，并给出参数×设备矩阵、报警码归集、本地/UTC 班次换算、双语义参数识别与负值造数缺陷。当问题涉及工艺参数、时序数据、采样点、量程、均值极值、温度、湿度、电流、转速、压装力、涂胶流量、高压、循环时间、报警码、A-TMP-H、A-SPK、设备覆盖、班次、生产时段、UTC 时区、双语义参数时使用。本技能永不直接报 P-TMP 的全局均值——它是两种物理量的混合伪值。
license: internal-poc
compatibility: 只读。需要 InfluxDB 2.x bucket `poc_ts`（mes_tool_metric / mes_env_metric / tightening_result）；`check` 额外读 MySQL mes_tightening_result 做时区比对
allowed-tools: ts_query ts_profile list_points describe_point run_skill mes_sql
metadata:
  domain: jac-zunjie-s800
  store: influxdb
  version: "1.0"
  owner: jac-poc
---

# jac-process-param

**本技能的两条铁律：**

1. **`_time` 是 UTC，MySQL 的 `ts` 是本地时间（UTC+8），两者相差正好 8 小时。**
2. **`P-TMP` 是双语义参数**，`TQ-*` 上是轴端温度、`PT-*` 上是烘箱温度，
   不带设备前缀直接聚合出来的 58.5℃ 是**伪值**。

## 一、三个 measurement 的真实结构

| measurement | TAGS | FIELDS | 用途 |
|---|---|---|---|
| `mes_tool_metric` | `equipment, line, param_code, param_name, station` | `value, status, alarm_code` | 工具/设备工艺参数 |
| `mes_env_metric` | 同上 | `value, status` | 车间环境（温湿度） |
| `tightening_result` | `line, point_id, shift, station, tool_id` | `final_torque, final_angle, peak_torque, ok, vin` | 拧紧结果投影（与 MySQL 同源） |

**维度 tag 是 snake_case**（`param_code` / `value`），不是 Flux 教程里的 `paramCode` / `paramValue`。

点数分配（`_field == "value"`）：

```
mes_tool_metric   1,194,796
mes_env_metric       73,232
tightening_result   230,048
─────────────────────────
合计              1,498,076
```

## 二、参数台账：登记 11 个，有数据 11 个，但只有 9 个在 tool_metric

| param_code | 含义 | measurement | 点位数 | 设备数 | 均值 | min | max |
|---|---|---|---|---|---|---|---|
| `P-CUR` | 主轴电流 A | tool | 251,536 | 16 TQ | 3.293 | 0.17 | 3.70 |
| `P-SPD` | 转速 r/min | tool | 251,536 | 16 TQ | 313.746 | 4.37 | 357.09 |
| `P-TMP` | 温度 ℃（**双语义**） | tool | 314,420 | 16 TQ + 4 PT | **58.515（伪值）** | 22.27 | 156.88 |
| `P-CURW` | 电流波形峰值 A | tool | 62,884 | 4 WD | 9.169 | **-0.08** | 10.24 |
| `P-CYC` | 循环时间 s | tool | 62,884 | 4 WD | 11.999 | 10.85 | 13.42 |
| `P-FORC` | 压装力 kN | tool | 62,884 | 4 WD | 3.091 | **-0.07** | 3.47 |
| `P-FLOW` | 涂胶流量 ml/min | tool | 62,884 | 4 PT | 366.819 | 4.55 | 413.86 |
| `P-HUM` | 工具湿度 %RH | tool | 62,884 | 4 PT | 54.643 | 40.76 | 59.89 |
| `P-HV` | 高压 kV | tool | 62,884 | 4 PT | 82.363 | **9.06** | 92.17 |
| `P-HMT` | 环境湿度 %RH | env | 36,616 | 2 ENV | 50.901 | 46.52 | 53.88 |
| `P-TMT` | 环境温度 ℃ | env | 36,616 | 2 ENV | 22.901 | 18.96 | 26.09 |

- **`P-HMT` / `P-TMT` 只在 `mes_env_metric`**，不在 tool_metric。按 tool_metric 找环境参数会一无所获。
- 剩下 9 个都在 `mes_tool_metric`（`P-HMT` / `P-TMT` 除外）。
- **`P-HV` 的 9.06 kV 是个例**，均值 82.36，量程跨度 83 kV —— 说明存在单点掉压事件，不是量程宽。

## 三、设备覆盖：26 台，四个前缀，参数各管一摊

| 前缀 | 台数 | 挂的参数 | 物理含义 |
|---|---|---|---|
| `TQ-011..026` | 16 | `P-CUR` / `P-SPD` / `P-TMP` | 拧紧工具（电流/转速/轴端温度） |
| `WD-011..014` | 4 | `P-CURW` / `P-CYC` / `P-FORC` | 焊枪（电流波形/循环时间/压装力） |
| `PT-011..014` | 4 | `P-FLOW` / `P-HUM` / `P-HV` / `P-TMP` | 喷涂机器人（流量/湿度/高压/烘箱温度） |
| `ENV-01..02` | 2 | `P-HMT` / `P-TMT` | 环境传感器 |

`P-TMP` 覆盖 20 台 = 16 TQ + 4 PT，是唯一**横跨两个设备族**的参数。

## 四、`P-TMP` 双语义：本技能存在的首要理由

| 设备前缀 | 语义 | 组均值 | 量级 |
|---|---|---|---|
| `TQ-*`（16 台） | 拧紧工具轴端温度 | **37.818 ℃** | 22 – 42 ℃ |
| `PT-*`（4 台） | 喷涂烘箱温度 | **141.303 ℃** | 130 – 157 ℃ |
| 混合 | — | **58.515 ℃** | 无物理意义 |

**组间比值 3.736 倍。** 混合均值 58.515℃ 既不是轴端温度也不是烘箱温度，
任何"平均温度"结论都不许这么报。

### 唯一离群设备：`TQ-026`

同前缀组均值 37.818℃，`TQ-026` 均值 **41.982℃**，偏离 **+11.01%**。
全部 20 台设备里**只有这 1 台**越过 10% 离群线。这与 `jac-predictive-maintenance`
里 TQ-026 提前 20 天预警、`jac-oee-readiness` 里 TQ-026 可用性掉到 0.7848 是同一件事的
三个视角。

## 五、报警码：只有两种，合计 5,759 条，占 0.48%

| alarm_code | 含义 | 条数 | 出现范围 |
|---|---|---|---|
| `A-TMP-H` | 温度越上限 | **3,402** | **只在 `P-TMP`** |
| `A-SPK` | 转速/电流越界 | **2,357** | 散布全部 9 个工具参数 |

`A-SPK` 按参数拆：

| 参数 | 条数 | 参数 | 条数 |
|---|---|---|---|
| `P-TMP` | 618 | `P-CUR` | 483 |
| `P-SPD` | 523 | `P-CURW` | 138 |
| `P-FLOW` | 136 | `P-HUM` | 126 |
| `P-FORC` | 116 | `P-CYC` | 110 |
| `P-HV` | 107 | — | — |

`status` 字段：`0 → 1,189,037` / `1 → 5,759`。

**3,402 + 2,357 = 5,759 = status=1 的总数** —— 报警记录与 `status=1` **严格一一对应**，
"异常样本"就是用 `alarm_code` 标记出来的，没有第二种异常定义。

### 聚合报警码的两个坑

1. `alarm_code` 是 **field 不是 tag**，`|> count()` 前必须 `filter(fn:(r)=>r._field=="alarm_code")`，
   否则 `count: column "_value" does not exist`。
2. **不能 `group(columns:["_value"])`** —— 会撞 group key 报
   `cannot aggregate columns that are part of the group key`。
   正确写法：`|> duplicate(column:"_value", as:"code") |> group(columns:["code"]) |> count()`。

## 六、班次口径：本地 06:00–22:30，不是 UTC

用 `P-CYC` 做基准序列，按**本地小时**归集（`local_hour = (utc_hour + 8) % 24`）：

| 时段（本地） | 归属 | 样本数 | 占比 |
|---|---|---|---|
| 06:00 – 14:00 | A 班 | 30,336 | 48.24% |
| 14:00 – 14:30 | break（按小时粒度无法切开） | 3,792 | 6.03% |
| 14:30 – 22:30 | B 班 | 28,756 | 45.73% |
| 22:30 – 06:00 | off | **0** | 0% |
| 合计 | | 62,884 | 100% |

- 数据采集窗口就是本地 **06:00–22:30**，所以 **UTC 15:00–21:59 完全没有样本**。
- 按小时粒度切不出 14:00–14:30 的停线间隔（本地 14 点整点桶里 3,792 个样本，密度与生产时段相同），
  所以 `break` 这一栏是**口径产物不是停线证据**。
- **不许用 `hour(t: v.time)` 直接判班次**：那是 UTC 小时，UTC 06–14 对应本地 14–22，
  是 **B 班不是 A 班**，会把两个班次整体错位 8 小时。
- **不许按 UTC 日期分组算"日"**：一个生产日会被劈成两半（本地 06:00–08:00 落在前一个 UTC 日期）。
- `aggregateWindow` 的 `timeSrc` 默认是 `_stop`，桶标签会比真实小时**大 1**，必须显式写 `timeSrc:"_start"`。

### 时区实证（`check` 的 PARA-06）

| 库 | 首条记录 | 类型 |
|---|---|---|
| MySQL `mes_tightening_result.ts` | `2026-08-13 06:30:38` | 本地 naive datetime |
| InfluxDB `tightening_result._time` | `2026-08-12 22:30:38+00:00` | UTC aware datetime |

差 **8.000 小时**，两库各 230,048 条。跨库按时间对齐必须先换算。

## 七、造数缺陷：两个参数有负值

| 参数 | min | 物理含义 | 结论 |
|---|---|---|---|
| `P-CURW` | **-0.08** A | 电流波形峰值不可能为负 | 造数缺陷 |
| `P-FORC` | **-0.07** kN | 压装力不可能为负 | 造数缺陷 |

做极值/CPK/异常检测时必须先决定：**保留（承认缺陷）还是按 0 截断（人为美化）**。
默认保留并在报告里注明，不许静默截断。

## 八、六个子命令

| 子命令 | 作用 | 关键输出 |
|---|---|---|
| `profile` | 参数清单 | 11 个参数的 `n_points / n_equipment / 前缀 / mean / min / max` |
| `coverage` | 参数 × 设备矩阵 | `matrix`（参数→设备→点数）+ `equipment_groups`（TQ 16 / WD 4 / PT 4 / ENV 2） |
| `alarm` | 报警码与 status | `alarm_codes` / `by_param` / `status` / `alarm_rate` |
| `window` | 班次口径 | `by_hour`（UTC+本地小时双列）+ `by_shift` + `idle_total` |
| `link` | 双语义与离群 | `cross_prefix`（P-TMP）+ `outliers`（TQ-026）+ `negatives` |
| `check` | 7 条口径断言 | `status / problems / warnings / facts` |

## 九、`check` 的 7 条断言（PARA-01 ~ PARA-07）

| id | 断言 | 期望值 |
|---|---|---|
| PARA-01 | measurement 数 | 3（env / tool / tightening） |
| PARA-02 | 工具参数 9 / 环境参数 2；tool 1,194,796 / env 73,232 / 合计 1,498,076 | 全等 |
| PARA-03 | `P-TMP` 20 台 / 314,420 点；`PT` 均值 ≈141.3、`TQ` 均值 ≈37.8 | ±2℃ |
| PARA-04 | `A-TMP-H` 3402 / `A-SPK` 2357 / 只有 2 种码 / `A-TMP-H` 只挂 `P-TMP` / 报警数 = status=1 | 全等 |
| PARA-05 | UTC 15–21 点样本数 = 0；`off` 时段 = 0 | 必须为 0 |
| PARA-06 | MySQL(本地) 与 Influx(UTC) 相差 8.000 小时；Influx 230,048 条 | ±0.05h |
| PARA-07 | 11 参数 / 26 台设备 / TQ16 WD4 PT4 ENV2；负值参数 = `P-CURW` + `P-FORC` | 全等 |

当前实测：`status = ok`，`problems = []`，`warnings = []`。

## 十、口径铁律

1. **`_time` 是 UTC，MySQL `ts` 是本地（UTC+8）**，跨库对时间先减/加 8 小时。
2. **`P-TMP` 必须带设备前缀**（`TQ-` / `PT-`）或 `equipment` 过滤，绝不报全局均值。
3. **`P-HMT` / `P-TMT` 只在 `mes_env_metric`**，别去 tool_metric 找。
4. **`alarm_code` 是 field**，计数前 `filter(_field=="alarm_code")`；按值分组要 `duplicate`。
5. **班次用本地小时**，`hour(t: v.time)` 是 UTC，直接判班次会整体错位 8 小时。
6. **`aggregateWindow` 必须写 `timeSrc:"_start"`**，默认 `_stop` 会让桶标签 +1 小时。
7. **`tightening_result` 与 MySQL `mes_tightening_result` 同源**（各 230,048），永不求和。
8. **负值参数（`P-CURW` / `P-FORC`）不许静默截断**，要在报告里注明造数缺陷。

## 十一、分工边界

| 问题 | 该找谁 |
|---|---|
| 参数能不能过 CPK / 过程能力 | `jac-point-catalog`、`jac-spc` |
| 参数异常了，是漂移还是突变 | `jac-anomaly-detection`（本技能只给台账和量程） |
| 设备健康、提前多少天预警 | `jac-predictive-maintenance` |
| 参数变化对良率/缺陷的影响 | `jac-yield-defect`、`jac-rca` |
| 参数挂在哪个工位、属哪条线 | `jac-mysql-skill`、`jac-neo4j-skill` |
| 单点参数的时间序列原始值 | `jac-influxdb-skill`（本技能做的是参数级汇总） |

## 十二、禁止事项

1. **禁止**报 `P-TMP` 的全局均值/全局极值（58.515℃ / 22.27–156.88℃ 都是混合伪值）。
2. **禁止**用 `hour(t: v.time)` 判班次或算"日"——那是 UTC。
3. **禁止**把 `mes_env_metric` 的参数混进 tool 参数统计（环量 ≠ 设备量）。
4. **禁止**把 `tightening_result` 的点数与 MySQL 相加。
5. **禁止**在未说明的情况下把负值截断成 0。
6. **禁止**用 `count()` 直接统计 `alarm_code`（必须先 filter `_field`，否则报错）。
7. **禁止**把 `A-SPK` 说成"只出现在某一台设备"——它散布在 9 个参数上。
