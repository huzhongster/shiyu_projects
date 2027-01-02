---
name: jac-oee-readiness
description: 江淮涂装线 POC 的 OEE 可算性体检。回答这套数据能不能算 OEE、56 个工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的可用性/性能/良品率三项里哪项能算、哪项只能代理、哪项根本没有数据，并给出班次计划与整车产出的对账、100 台涂装设备 uid 健康快照折算的可用性代理、膜厚/色差ΔE/PMT/施工黏度的车级与点级良品率口径，以及补齐 OEE 所需的最小加字段清单。覆盖涂料批次与 5 条故事线 S1-S5。本技能永不输出 OEE 整值。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_paint_mes.mes_vehicle / mes_paint_param_result / mes_defect_event / mes_equipment_health / mes_paint_process_spec）+ conf/jac_spec_limits.json；不用 TDengine、不用 Neo4j
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-paint-shop
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-oee-readiness

**本技能的第一条规则：不报 OEE。**

`readiness` 的输出里恒有 `oee_computable = false`、`oee_value = null`，
`check` 会主动断言 `readiness` 的五类 OEE 键没有被填真值。这不是偷懒，是数据事实。

## 一、三项要素的真实状态

| 要素 | 公式 | status | 代理值 | 为什么 |
|---|---|---|---|---|
| 可用性 Availability | 运行时间 / 计划时间 | `proxy` | **98.89%** | 只有 100 台涂装设备/风机的健康快照，没有停机事件表，管不到整线 |
| 性能 Performance | 理论节拍 × 实际产出 / 运行时间 | **`none`** | **无** | 全库没有任何节拍/标准工时/设计产能字段 |
| 良品率 Quality | 合格产出 / 总产出 | `full` | 78.09% 或 97.10% | 两套口径并存，差 19.0 个百分点 |

**1 full + 1 proxy + 1 none → OEE 不可得。** 性能缺失是硬缺口，不是口径问题。

### 性能为什么一分都算不出来

`mes_paint_process_spec` 只有 `point_id / process_code / param_name / unit /
target_value / lower_limit / upper_limit / criticality / nature / standard_ref /
equipment_id / remark` 等字段——**一个 cycle_time 都没有**。

`mes_paint_param_result` 有 `ts`，能算出**实际**节拍（每台车 56 个点），
但**没有理论基线**，所以只有分子没有分母。

## 二、可用性只能代理，而且代理得很勉强

`mes_equipment_health` = **7,900 行 = 100 台设备 × 79 个快照日**。

| failure_window 形态 | 条数 | 计入停机 |
|---|---:|---|
| `暂不预警` | 7,806 | 否 |
| `2026-11-05 ~ 11-10`（EAU103） | 73 | **是** |
| `2026-11-13 ~ 11-19`（EAU102） | 15 | **是** |
| `已处置（11-05 清叶轮）`（EAU103） | 6 | 否（修好了） |

88 / 7,900 → 代理可用性 **98.89%**。

**四个必须说清的局限：**

1. **100 台里只有 2 台有过预警窗口**（EAU102 与 EAU103），样本极端不均。
2. 单台设备停机 ≠ 整线停机。涂装线有并行工位，一台风机坏了大概率只降速不停线。
3. EAU103 的 73 天窗口占 79 个生产日的 92%，如果按"设备级不可用 = 整线不可用"
   去算，会得出荒谬的低可用性。
4. 真实停机原因（换型、待料、缺人、计划检修）在数据里**一个字都没有**。

## 三、良品率的三套口径必须分开报

| 口径 | 定义 | 数值 | 归属 |
|---|---|---|---|
| **strict** | 一台车 **56 个参数点全部 OK** 才算合格 | **78.09%**（3,208 / 4,108） | 本技能 |
| **loose** | 只有登记了 `mes_defect_event` 才算不良 | **97.10%**（3,989 / 4,108，119 台有缺陷） | `jac-yield-defect` 的 FTT |
| **point_level** | 合格参数记录 / 总记录 | **99.531%**（228,969 / 230,048） | 参考，**不能当良品率** |

差 **19.0 个百分点**的原因是：**参数 NOK 与缺陷事件不是逐条对应**。
1,079 条 NOK 参数记录摊在 900 台车上，但大多数没有登记缺陷事件；
反过来 119 台有缺陷事件的车也不都是参数 NOK 车。

**报数时说"良品率 97.10%"必须注明是缺陷事件口径**；说 78.09% 要说清是
"零参数 NOK 车占比"。把 point_level 的 99.531% 说成良品率是最常见的错误。

## 四、班次对账：计划就是实际，达成率恒 null

```
mes_vehicle：4,108 台 = 79 个生产日 × 2 班 × 26 台
(produce_date, shift) 分组：158 组，每组恒 26 台
```

**`mes_vehicle` 没有 `actual_qty` 与 `plan_qty` 两列**，产出与计划同源，
所以 `achievement_rate` 恒返回 `null`，并附 `achievement_note` 说明原因。

结论：**车辆表只能证明"排了多少"，不能证明"做了多少"**。

## 五、补齐 OEE 的最小加字段清单

| 缺口 | 需要加 | 阻塞 |
|---|---|---|
| 性能 | `cycle_time` / `standard_time` 加到 `mes_paint_process_spec` | **是** |
| 可用性 | `stop_event(line, start, end, reason_code)` 表 | **是** |
| 产出 | `actual_qty` + 工单起止时间 + 在制数量 | **是** |
| 范围 | 前处理/电泳/中涂/面漆/套色/返修各线体的节拍与停线数据 | **是** |
| 良品率 | 件级口径约定 + 返修复判规则 | 否 |
| 日历 | 班次时刻表（计划日历） | 否 |

6 个缺口里 **4 个阻塞、2 个靠口径约定**。补上 `cycle_time` 之前，任何 OEE 都别写进报告。

## 六、子命令

| 子命令 | 作用 |
|---|---|
| `readiness` | 三要素分级表（`full`/`proxy`/`none`）+ 拒绝理由，**永不输出 oee_value** |
| `plan_vs_actual` | 158 班次组 / 4,108 台 / 逐日对账 |
| `availability_proxy` | 100 台设备 × 79 设备日的可用性代理 + 逐台明细 |
| `quality_proxy` | strict / loose / point_level 三套良品率并列 |
| `gaps` | 6 个数据缺口 + 最小加字段清单 |
| `check` | 6 条口径断言（OEE-01 ~ OEE-06） |

```bash
cd skills/jac-oee-readiness/scripts
P=/root/anaconda3/bin/python

$P main.py readiness --json
$P main.py plan_vs_actual --json
$P main.py availability_proxy --json
$P main.py availability_proxy --top 5 --json
$P main.py quality_proxy --json
$P main.py gaps --json
$P main.py check --json
```

## 七、`check` 的 6 条断言

| id | 断言 |
|---|---|
| OEE-01 | 158 班次组 / 4,108 台 / 79 生产日 |
| OEE-02 | `mes_vehicle` **无** `actual_qty`；计划量与整车数一致 |
| OEE-03 | `mes_paint_process_spec` **不存在** cycle/standard/UPH/JPH/speed 字段 |
| OEE-04 | 健康快照 7,900 行 = 100 台 × 79 天 |
| OEE-05 | 预警设备日 88（不含 6 条已处置）/ 预警设备 2 台 / 代理可用性 98.89% |
| OEE-06 | strict 78.09% / loose 97.10% / point_level 99.531% / 零 NOK 车 3,208 / NOK 1,079 |

`check` 会主动检查 `readiness` 的 `oee_value` / `oee_pct` / `oee_percent` /
`oee_total` 是否被填了真值——填了就 fail。

## 八、口径铁律

1. **永不输出 OEE 整值**，任何"综合效率 xx%"都是编的。
2. **性能要素不存在**，不要说"性能偏低"，要说"性能无法计算"。
3. **可用性 98.89% 是设备级代理**，不是产线可用性。
4. **良品率必须标口径**：78.09%（零 NOK 车）/ 97.10%（缺陷 FTT）/
   99.531%（点级，不是良品率）。
5. **班次达成率恒 null，无信息量**，不要拿它做结论。
6. **每组 26 台是造数设定**，不是产能瓶颈的证据。
7. **涂装车间只有 3 条工艺线体**，不存在线间对比、也不存在整车厂级 OEE。

## 九、与其他技能的分工

| 问题 | 技能 |
|---|---|
| 能不能算 OEE、缺什么 | **jac-oee-readiness**（本技能） |
| FTT / DPHU / 缺陷帕累托 / 追溯可解释率 | `jac-yield-defect` |
| 设备健康度衰减、预测性维护 | `jac-anomaly-detection` / `jac-predictive-maintenance` |
| 单点能力指数 Cp/Cpk、规格越界 | `jac-point-catalog`、`jac-spc` |

## 十、禁止事项

- **不许**给出任何形式的 OEE / OEE% / 设备综合效率数值。
- **不许**说"性能偏低/性能有下降趋势"——性能根本没有基线。
- **不许**拿点级合格率 99.531% 当良品率。
- **不许**把 EAU103 的 73 天预警窗口直接折算成整线可用性。
- **不许**说"达成率 100%，产能利用充分"。
- **不许**说"计划 26 台/班是产能上限"——那是造数常数。

## 近期补充：统一生产日历与动态基线

- 生产日/样本相关检查通过 `jac_prep` 统一生产日历；存在手动生产日/非生产日覆盖时，`check` 会报告日历来源与动态基线 warning，不再把 79 天当作唯一真相（默认种子数据仍核对 79 天/7,900 行）。
- OEE 的 MES 排产分母与设备健康快照口径需分别说明，不能把手动健康掩码日历直接混入 MES 计划分母。
