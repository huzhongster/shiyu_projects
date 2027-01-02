---
name: jac-process-param
description: 江淮涂装车间过程参数台账（TDengine 宽表口径）。覆盖 100 台涂装设备的六测点 UNB/VIB/BRG/TMP/CUR/SPD（unbalance_um / vib_mm_s / bearing_index / temp_c / current_a / speed_rpm）与 bearing_temp_c、voltage_v 两个恒空列，并关联 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）的工艺语义。回答"哪些测点有数据""每个测点挂在多少台设备上""量程与均值是多少""停机样本怎么影响统计""班次怎么划""为什么 temp_c 的全局均值不能用""告警表为什么是空的"，并给出测点×设备矩阵、区域/设备类型归集、本地小时直方图、按 system_kind 分组的双语义解释与恒空列清单。当问题涉及工艺参数、测点、时序数据、量程、均值极值、变异系数、温度、转速、振动、电流、不平衡量、设备覆盖、区域分布、班次、停机、run_state、quality、双语义参数时使用。本技能永不直接报 temp_c 的全局均值——它是 6 种物理量的混合伪值。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 TDengine 3.4.x（REST 6041），库 `paint_ts` / `paint_ts_hourly` / `paint_ts_daily`，主表 `paint_ts.st_equip_metric`（100 子表 × 1440 分钟/日，当前实测 144,000 行/天；数据覆盖范围以实时查询为准）；不查 MySQL jac_paint_mes、不查 Neo4j Paint*
allowed-tools: ts_query ts_profile list_points describe_point run_skill mes_sql
metadata:
  domain: jac-zunjie-s800
  store: tdengine
  version: "3.0"
  owner: jac-poc
---

# jac-process-param

**本技能的三条铁律：**

1. **一个测点是一列，不是一个 `param_code`。** TDengine 存的是宽表
   （一行 = 一台设备一分钟），所以"参数台账"就是 8 个列名。
2. **`temp_c` 是 6 种物理量共用一个列名**（烘房炉温 144℃ / 前处理槽液 37℃ /
   电机绕组 61℃ …），组间差 3.89 倍。全局均值 82.8℃ 是**混合伪值**。
3. **`ts` 是本地墙钟**（自然日 00:00 就是本地 00:00），没有 UTC 偏移，
   不需要任何时区换算。

## 一、宽表的真实结构

`paint_ts.st_equip_metric` 是**超级表**，100 张子表（每台设备一张）：

| 类别 | 列 | 说明 |
|---|---|---|
| 时间戳 | `ts` | 本地墙钟，1 分钟一拍 |
| 六测点 | `unbalance_um`（UNB）/ `vib_mm_s`（VIB）/ `bearing_index`（BRG）/ `temp_c`（TMP）/ `current_a`（CUR）/ `speed_rpm`（SPD） | 全是 FLOAT，可以是 NULL |
| 辅助测点 | `bearing_temp_c` / `voltage_v` | `bearing_temp_c` 为 FAN/PUMP 合成补充（100 台有值）；`voltage_v` 全 NULL |
| 状态（2 个） | `run_state` `quality` | TINYINT，见下 |
| 标签（9 个） | `area_code` `area_name` `system_code` `system_kind` `device_code` `device_name` `device_type` `device_class` `src_level` | TAG，子表级常量 |

规模（当前实测，按实际查询为准）：**100 子表 × 1440 分钟 = 144,000 行**，
8 个测点列合计 **873,600 条非空读数**、**637 条有效系列**（均为单日口径）。

- `run_state`：`1` = 运行（96,000 行）/ `0` = 停机（48,000 行，33.3%）。
- `quality`：**数据语义标记，不是质量判定**。`2` = 该设备有 `bearing_index`
  （语义待确认，133,920 行）/ `0` = 没有这一列（10,080 行 = 7 台设备）。

## 二、测点台账：6 列有数据，2 列恒 NULL

`profile` 的实测输出（当日全样本 / 只算 `run_state=1`）：

| 列 | 含义 | 单位 | 设备数 | 非空读数 | 全样本均值 | 生产样本均值 | 生产 cv |
|---|---|---|---|---|---|---|---|
| `temp_c` | 温度（**双语义**） | ℃ | 87 | 125,280 | **82.814（伪值）** | 88.299 | 0.4523 |
| `bearing_index` | 轴承指标（语义待确认） | — | 93 | 133,920 | 1.362 | 1.893 | 0.0665 |
| `bearing_temp_c` | 轴承温度 | ℃ | **0** | **0** | — | — | — |
| `speed_rpm` | 转速 | rpm | 89 | 128,160 | 660.687 | 991.031 | **0.0106** |
| `vib_mm_s` | 振动速度 | mm/s | 91 | 131,040 | 2.237 | 3.281 | 0.0959 |
| `unbalance_um` | 不平衡量 | μm | 91 | 87,360 | 13.228 | 13.228 | 0.0953 |
| `current_a` | 电流 | A | 86 | 123,840 | 12.803 | 19.005 | 0.0553 |
| `voltage_v` | 电压 | V | **0** | **0** | — | — | — |

三件事必须一起说清楚：

1. **`bearing_temp_c` / `voltage_v` 是造数时就留空的**，不是采集故障、不是库坏了。
   `profile` 的 `empty_columns` 会把它们单独列出来。
2. **`unbalance_um` 只有 87,360 条 = 91 台 × 960 分钟**：停机时转速为 0，
   测不出不平衡量，所以停机样本是 NULL（不是 0）。它的全样本均值 == 生产样本均值。
3. **停机样本会把 cv 放大一个数量级**：`speed_rpm` 全样本 cv 0.71、生产样本 cv 0.011。
   报"转速波动 71%"是把停机当成波动，属于口径错误。

## 三、设备覆盖：100 台，17 个区域，2 种设备类型

- 设备主键是**子表名**（`d_hfmqs01_oe101fan001_ma1`、`p_91f063a8`），不是业务编码。
  业务名称在 `device_name` / `device_code` 两个 TAG 上。
- **`device_code` 只有 73 个不同值**：有编码被多台设备复用，按它聚合会合并设备。
- `device_type`：`FAN` 92 台 / `PUMP` 8 台。
- `area_name` 17 个，其中 `' 中涂烘房'` **带前导空格**，按区域 join 前必须 trim。

设备挂几个测点并不一致：PUMP（如前处理电泳的 `d_ed01_pe201pp10x`）挂 6 个，
部分 FAN 挂 5 个（没有 `current_a`），所以"每台设备都有 8 个测点"是错的。

## 四、`temp_c` 双语义：本技能存在的首要理由

同一列名在 6 类系统上是 6 种物理量（`link` 按 `system_kind` 分组）：

| `system_kind` | 物理含义 | 组均值 | 量程 |
|---|---|---|---|
| `OVEN` | 烘房/固化炉炉温 | **144.33 ℃** | 129.14 – 168.26 |
| `PRETREAT` | 前处理槽液 | **37.13 ℃** | 22.41 – 51.15 |
| `TREAT` | 废气处理/换热 | 66.68 ℃ | 52.35 – 84.81 |
| `PAINT` | 喷房 | 61.71 ℃ | 46.58 – 76.01 |
| `SUPPLY` | 送风 | 60.97 ℃ | 46.09 – 77.91 |
| `EXHAUST` | 排风 | 60.66 ℃ | 46.05 – 79.58 |

**最高组 / 最低组 = 3.887 倍。** 混合均值 82.8℃ 既不是炉温也不是槽液温度，
任何"平均温度"结论都不许这么报。

### 离群设备

按 `system_kind` 分组后，**没有任何一台设备偏离组均值 >10%**
（`link` 的 `outliers` 为空是正常的）。因为演示数据由同一生成器产出，组内本身很同质。
要判断"哪台设备异常"要靠时间维度（见 `jac-anomaly-detection` /
`jac-predictive-maintenance`），不能靠横截面离群。

## 五、告警表是空的：这是事实，不是故障

| 表 | 行数 | 结论 |
|---|---|---|
| `paint_ts.st_alarm_event` | **0** | 演示数据没造告警事件 |
| `paint_ts.st_env_metric` | **0** | 演示数据没造环境测点 |
| `paint_ts_hourly.st_equip_hourly` | **0** | 预聚合物化未启用 |
| `paint_ts_daily.st_equip_daily` | **0** | 预聚合物化未启用 |

所以**"报警码有哪些、出现在哪个参数上、报警率多少"在 TDengine 里没有答案**。
被问到这类问题必须直说"时序侧没有告警事件数据"，涂装参数超限事件应去
MySQL `mes_spc_event` / `mes_paint_param_result` 查，**不许凭空编造编码**。

设备侧唯一的状态信息是：

- `run_state`：运行 / 停机，**不是**产品合格与否；
- `quality`：语义标记，**不是**质量判定。

## 六、班次口径：本地墙钟，24 小时都有样本

`window` 用 30 分钟桶（`INTERVAL(1800s)`）算样本数与运行比例：

| 时段（本地） | 归属 | 样本数 | 占比 |
|---|---|---|---|
| 06:00 – 14:00 | A 班 | 48,000 | 33.33% |
| 14:00 – 14:30 | break | 3,000 | 2.08% |
| 14:30 – 22:30 | B 班 | 48,000 | 33.33% |
| 22:30 – 06:00 | off | 45,000 | 31.25% |
| 合计 | | 144,000 | 100% |

**关键口径：**

- 演示数据 **24 小时都在采集**，`off` 时段不是 0 条，而是 `run_state=0`。
  判班次要看 `run_ratio`，不能只看行数。
- 实测停机窗口是**本地 06:30–14:00（7.5 小时）+ 22:00–22:30（0.5 小时）= 8 小时**，
  与"06:00–14:00 / 14:30–22:30"的口径表**差 8 小时** —— 因为生成器的
  `TD_SHIFTS` 用的是 epoch 小时（等价 UTC 小时）。这是**造数侧偏差**，
  `check` 用"停机折算小时数 = 8"来断言，不做小时级硬编码，换数据也不会误报。
- 30 分钟桶是必需的：1 小时桶切不开 14:00–14:30 的停线间隔。

## 七、`ts` 没有时区问题（PARA-06）

| 项 | 值 |
|---|---|
| `MIN(ts)` | 当日的 `00:00:00`（本地） |
| `MAX(ts)` | 当日的 `23:59:00`（本地） |
| 与本地日界偏移 | **0.000 小时** |
| 时间跨度 | 1,440 分钟 |

TDengine 的 `ts` 在写入时就是本地墙钟，不存在"UTC 与本地差 8 小时"的问题。
但 REST 接口会把时间渲染成 UTC 并带 `Z` 后缀（本地 00:00 会显示为前一日 `16:00:00.000Z`），
**别被那个 `Z` 骗了以为是 UTC** —— 用 `jac_ts.td_parse_ts()` 解析后就是本地时间。

## 八、六个子命令

| 子命令 | 作用 | 关键输出 |
|---|---|---|
| `profile` | 测点台账 | `params`（8 列的 `n_series / n_points / mean / min / max / cv`）+ `empty_columns`；`--running-only` 剔停机 |
| `coverage` | 测点 × 设备矩阵 | `matrix` + `per_equipment` + `by_area`（17 个）+ `by_device_type`（FAN/PUMP） |
| `alarm` | 告警与状态 | `n_alarm_records`(0) / `n_env_records`(0) / `run_state` / `quality` |
| `window` | 班次口径 | `by_hour`（24 桶 + `run_ratio`）+ `by_shift` + `idle_hours` |
| `link` | 双语义与离群 | `dual_semantics`（temp_c 6 组 + ratio 3.887）+ `spread` + `outliers` + `negative_columns` |
| `check` | 7 条口径断言 | `status / problems / warnings / facts` |

所有子命令都接受 `--day`（缺省取数据最新一天；数据覆盖范围以实时查询为准）。

## 九、`check` 的 7 条断言（PARA-01 ~ PARA-07）

| id | 断言 | 期望值 |
|---|---|---|
| PARA-01 | 超级表 5 张 / 3 个库 / `st_equip_metric` 子表 100 | 全等 |
| PARA-02 | 单日行数 144,000 / 测点列 8 / 有效系列 637 / 非空读数 873,600 | 全等 |
| PARA-03 | 每列覆盖台数（87/93/100/89/91/91/86/0）；恒空列 = `voltage_v` | 全等 |
| PARA-04 | 告警 0 行 / 环境 0 行；`run_state` 0=48,000 1=96,000；`quality` 0=10,080 2=133,920 | 全等 |
| PARA-05 | 30 分钟桶合计 144,000；24 个小时桶；**停机折算 = 8.00 小时** | ±0.01 h |
| PARA-06 | 首行 = 本地当日 00:00:00；跨度 1,440 分钟 | 全等 |
| PARA-07 | 设备 100 台 / 区域 17 个 / 类型 FAN+PUMP；`temp_c` 组数 ≥2 且比值 ≈3.89 | ±0.5 |

当前实测：`status = ok`，`problems = []`，`warnings = []`。

## 十、口径铁律

1. **报 `temp_c` 必须带 `system_kind` 或 `area_name` 过滤**，绝不报全局均值。
2. **算量程/波动前先决定要不要剔停机**（`run_state = 1`）。剔与不剔，`speed_rpm`
   的 cv 差 67 倍。
3. **`bearing_temp_c` / `voltage_v` 恒 NULL**，报"0 条数据"要说明是造数留空，
   不是采集故障。
4. **`unbalance_um` 停机时是 NULL 不是 0**，不要当成"不平衡量为零"。
5. **`run_state` / `quality` 都不是 OK/NOK**；`quality=2` 是"该设备有
   `bearing_index`，语义待确认"。
6. **`COUNT(DISTINCT tbname)` 在 TDengine 上会算错**（实测 1445 而非 100），
   数设备必须 `GROUP BY tbname` 再数行。
7. **`st_alarm_event` 是空表**，不许编造报警码。
8. **设备键是子表名**，`device_code` 有复用，不能当主键。

## 十一、分工边界

| 问题 | 该找谁 |
|---|---|
| 参数能不能过 CPK / 过程能力 | `jac-point-catalog`、`jac-spc` |
| 参数异常了，是漂移还是突变 | `jac-anomaly-detection`（本技能只给台账和量程） |
| 原始时间序列逐点取值 / 降采样 / 跨表 SQL | `jac-tdengine-skill` |
| 设备健康、提前多少天预警 | `jac-predictive-maintenance` |
| 参数变化对良率/缺陷的影响 | `jac-yield-defect`、`jac-rca` |
| 参数挂在哪个工位、属哪条产线 | `jac-mysql-skill`、`jac-neo4j-skill` |
| 数据质量与恒空列治理 | `jac-data-quality` |

## 十二、禁止事项

1. **禁止**报 `temp_c` 的全局均值/全局极值（82.8℃ / 22.41–168.26℃ 都是混合伪值）。
2. **禁止**把停机样本当生产样本算波动（`speed_rpm` cv 0.71 是假的）。
3. **禁止**编造告警码 —— `st_alarm_event` 是空的。
4. **禁止**把 `quality` 解读成"质量不合格率"。
5. **禁止**用 `COUNT(DISTINCT tbname)` 数设备。
6. **禁止**用 `device_code` 当设备主键聚合。
7. **禁止**把 `bearing_temp_c` / `voltage_v` 的空数据说成"采集失败"。

## 近期补充：TDengine 空告警表 vs 平台运行期告警

- `paint_ts.st_alarm_event` 为空只说明 **TDengine 内没有告警事件流**，不能回答成“平台没有任何告警/预警工单”。
- 平台运行期告警在归档库 `jac_alarm_event`（巡检实例），预警工单/通知/静默在 `jac_warning_ticket`、分域 warning 表与 `jac_notify_outbox`；查询请使用 `jac-warning-ops` 或 Web 报警中心。
