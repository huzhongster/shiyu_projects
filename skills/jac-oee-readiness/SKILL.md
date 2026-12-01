---
name: jac-oee-readiness
description: 江淮尊界 S800 POC 的 OEE 可算性体检。回答"这套数据能不能算 OEE""可用性/性能/良品率三项里哪项能算、哪项只能代理、哪项根本没有数据"，并给出工单计划量与整车产出的对账、用设备健康快照折算的可用性代理、车级与点级两套良品率口径，以及补齐 OEE 所需的最小加字段清单。当问题涉及 OEE、设备综合效率、产能利用率、设备可用率、良品率、一次通过率、工单达成率、计划与产出对账、产线效率、能不能算效率、缺哪些数据才能算 OEE 时使用。本技能永不输出 OEE 整值：性能要素在数据里完全不存在，任何 OEE 数字都是编造的。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（mes_work_order / mes_vehicle / mes_tightening_result / mes_defect_event / mes_equipment_health / mes_process_route）；不用 InfluxDB、不用 Neo4j
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.0"
  owner: jac-poc
---

# jac-oee-readiness

**本技能的第一条规则：不报 OEE。**

`readiness` 的输出里恒有 `oee_computable = false`、`oee_value = null`，
`check` 会主动断言 `readiness.oee_value` 为空。这不是偷懒，是数据事实。

## 一、三项要素的真实状态

| 要素 | 公式 | status | 代理值 | 为什么 |
|---|---|---|---|---|
| 可用性 Availability | 运行时间 / 计划时间 | `proxy` | **92.88%** | 只有 16 台拧紧工具的健康快照，没有停机事件表，管不到产线 |
| 性能 Performance | 理论节拍 × 实际产出 / 运行时间 | **`none`** | **无** | **全库没有任何节拍/标准工时/设计产能字段** |
| 良品率 Quality | 合格产出 / 总产出 | `full` | 76.12% 或 95.64% | 两套口径并存，差 19.5 个百分点 |

**1 full + 1 proxy + 1 none → OEE 不可得。** 性能缺失是硬缺口，不是口径问题。

### 性能为什么一分都算不出来

`mes_process_route` 的全部 15 个字段：
`id, point_id, part_name, station_code, bolt_spec, property_class, strategy,
target_torque, lower_torque, upper_torque, target_angle, angle_tolerance,
tool_id, criticality, remark` —— **一个 cycle_time 都没有**。

`mes_tightening_result` 有 `ts`，能算出**实际**节拍（每台车 56 个点，08-13 的
样例耗时约 7 分 20 秒），但**没有理论基线**，所以只有分子没有分母。

## 二、可用性只能代理，而且代理得很勉强

`mes_equipment_health` = 16 台 TQ 工具 × 79 个生产日 = **1,264 设备日**。

| failure_window 形态 | 条数 | 计入停机 |
|---|---|---|
| `暂不预警` | 1,168 | 否 |
| `2026-11-06 ~ 11-10`（TQ-014） | 73 | **是** |
| `2026-11-13 ~ 11-19`（TQ-026） | 17 | **是** |
| `已处置（11-05 换套筒）`（TQ-014） | 6 | 否（修好了） |

90 / 1264 → 代理可用性 **92.88%**。

**四个必须说清的局限：**

1. **16 台里只有 2 台有过窗口**（`TQ-014` 与 `TQ-026`），样本极端不均。
2. 单台工具停机 ≠ 整线停机。产线有并行工位，一台工具坏了大概率只降速不停线。
3. `TQ-014` 的 73 天窗口覆盖 08-13 到 11-05，**占了全部 79 个生产日的 92%**，
   如果按"设备级不可用 = 整线不可用"去算，会得出"可用性 7.59%"的荒谬结论。
4. 真实停机原因（换型、待料、缺人、计划检修）在数据里**一个字都没有**。

## 三、良品率的两套口径必须分开报

| 口径 | 定义 | 数值 | 归属 |
|---|---|---|---|
| **strict** | 一台车 **56 个点位全部 OK** 才算合格 | **76.12%**（3,127 / 4,108） | 本技能 |
| **loose** | 只有登记了 `mes_defect_event` 才算不良 | **95.64%**（4,010 / 4,108，98 台有缺陷） | `jac-yield-defect` 的 FTT |
| **point_level** | 合格拧紧记录 / 总记录 | **99.4866%**（228,867 / 230,048） | 参考，**不能当良品率** |

差 **19.5 个百分点**的原因是：**拧紧 NOK 与缺陷事件在本数据里几乎不相交**。
1,181 条 NOK 拧紧记录摊在 981 台车上，但这 981 台里绝大多数没有登记缺陷事件；
反过来 98 台有缺陷事件的车也不都是拧紧 NOK 车。

**报数时说"良品率 95.64%"必须注明是缺陷事件口径**；说 76.12% 要说清是"零 NOK 车占比"。
把 point_level 的 99.49% 说成良品率是最常见的错误——分母是 56 倍。

## 四、工单对账：计划就是实际，达成率恒 100%

```
mes_work_order：158 行 = 79 个生产日 × 2 班（A / B）
plan_qty     ：每班恒为 26 台，min = max = 26
SUM(plan_qty)：26 × 158 = 4,108 = mes_vehicle 行数
status       ：全为「已完成」
line_name    ：恒为「总装-车门线」
```

**没有 `actual_qty` 列。** 计划量在造数时就直接等于整车行数，
所以`达成率`永远是 100%，`reconciliation.n_mismatch_days = 0`。

结论：**工单表只能证明"排了多少"，不能证明"做了多少"**。
`plan_vs_actual` 的 `achievement_rate` 恒返回 `null` 并在 `achievement_note` 里说明原因。

## 五、补齐 OEE 的最小加字段清单

| 缺口 | 需要加 | 阻塞 |
|---|---|---|
| 性能 | `cycle_time` / `standard_time` 加到 `mes_process_route` | **是** |
| 可用性 | `stop_event(line, start, end, reason_code)` 表 | **是** |
| 产出 | `actual_qty` + 工单起止时间 + 在制数量 | **是** |
| 范围 | 焊装 / 涂装 / 总装主线数据 | **是** |
| 良品率 | 件级口径约定 + 返修复判规则 | 否 |
| 日历 | 班次时刻表（计划日历） | 否 |

6 个缺口里 **4 个阻塞、2 个靠口径约定**。补上 `cycle_time` 之前，任何 OEE 都别写进报告。

## 六、子命令

| 子命令 | 作用 |
|---|---|
| `readiness` | 三要素分级表（`full`/`proxy`/`none`）+ 拒绝理由，**永不输出 oee_value** |
| `plan_vs_actual` | 工单 158 行 / 4,108 台 / 逐日对账 |
| `availability_proxy` | 16 台工具 × 79 设备日的可用性代理 + 逐台明细 |
| `quality_proxy` | strict / loose / point_level 三套良品率并列 |
| `gaps` | 6 个数据缺口 + 最小加字段清单 |
| `check` | 6 条口径断言（OEE-01 ~ OEE-06） |

## 七、`check` 的 6 条断言

| id | 断言 |
|---|---|
| OEE-01 | 工单 158 行 / `plan_qty` 合计 4,108 / 79 生产日 |
| OEE-02 | 整车 4,108；`plan_qty` 合计 = 整车数；工单表**无** `actual_qty` |
| OEE-03 | `mes_process_route` **不存在**任何 cycle/standard/uph/jph/speed 字段 |
| OEE-04 | 健康快照 1,264 行 = 16 工具 × 79 日 |
| OEE-05 | 预警设备日 90（不含 6 条已处置）/ 预警工具 2 台 / 代理可用性 92.88% |
| OEE-06 | strict 0.7612 / loose 0.9564 / point_level 0.994866 / 零 NOK 车 3,127 / NOK 1,181 |

`check` 会主动检查 `readiness` 的输出里 `oee` / `oee_value` / `oee_pct` /
`oee_percent` / `oee_total` 五个键是否被填了真值——填了就 fail。

## 八、口径铁律

1. **永不输出 OEE 整值**，任何"综合效率 xx%"都是编的。
2. **性能要素不存在**，不要说"性能偏低"，要说"性能无法计算"。
3. **可用性 92.88% 是设备级代理**，不是产线可用性；不要单看 TQ-014 的 7.59%。
4. **良品率必须标口径**：76.12%（零 NOK 车）/ 95.64%（缺陷 FTT）/ 99.49%（点级，不是良品率）。
5. **工单达成率恒 100%，无信息量**，不要拿它做结论。
6. **`plan_qty` 每班 26 台是造数设定的上限**，不是产能瓶颈的证据。
7. **只有 1 条产线**，不存在线间对比、也不存在整车厂级 OEE。

## 九、与其他技能的分工

| 问题 | 技能 |
|---|---|
| 能不能算 OEE、缺什么 | **jac-oee-readiness**（本技能） |
| FTT / DPHU / 缺陷帕累托 / 追溯可解释率 | `jac-yield-defect` |
| 设备健康度衰减、预测性维护、标定到期 | `jac-predictive-maintenance` |
| 单点能力指数 Cp/Cpk、规格越界 | `jac-point-catalog`、`jac-spc` |

## 十、禁止事项

- **不许**给出任何形式的 OEE / OEE% / 设备综合效率数值。
- **不许**说"性能偏低/性能有下降趋势"——性能根本没有基线。
- **不许**拿点级合格率 99.49% 当良品率。
- **不许**把 `TQ-014` 的 73 天预警窗口直接折算成整线可用性 7.59%。
- **不许**说"工单达成率 100%，产能利用充分"。
- **不许**说"计划 26 台/班是产能上限"——那是造数常数。
