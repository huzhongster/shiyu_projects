---
name: jac-predictive-maintenance
description: 江淮涂装车间设备预测性维护核验。对 100 台涂装设备 × 79 个生产日的 7,900 条健康度快照做退化趋势、故障窗口与告警判定，核算 100 个有标定周期资源的到期时间，并严格区分"预测型告警"与"已发生/计划窗口"给出 AC-09 预警提前量。核心故事：S5 EAU102 轴承温度由 62℃ 缓升至 78℃（阈值 75℃）、S2 EAU103 叶轮积漆导致振动 4.98→3.11 mm/s；六测点口径为 UNB/VIB/BRG/TMP/CUR/SPD。当问题涉及"哪台涂装设备要坏了""EAU102 什么时候开始升温""健康度 60 分算不算异常""什么设备已经告警""下次标定什么时候到期""有没有设备超期未标定""温度提前几天就预警了""清了叶轮之后振动恢复了吗"时使用。本技能只看设备侧健康与标定，供应商风险走 jac-supplier-quality，参数超限根因走 jac-rca。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 MySQL 8.0 的 jac_paint_mes（mes_equipment_health / mes_equipment / mes_fmea_failure_mode）；drift 的 --metric 背景对比可选依赖 TDengine paint_ts.st_equip_metric；不查 Neo4j Paint*，不查旧域表；Python 3.12
allowed-tools: mes_sql ts_query run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-predictive-maintenance

涂装设备侧健康度与标定。核心立场：**报警看 `failure_window` 的语义，
但本批数据里越阈与报警一致；代码仍不按数值反推。**

## 一、六个必须知道的事实

### 1. 健康度覆盖 100 台涂装设备，不含 13 个工位

`mes_equipment_health` 7,900 行 = **100 台设备 × 79 个生产日**
（2026-08-13 ~ 2026-11-12）。

`mes_equipment` 有 113 个资源 = 100 台设备 + 13 个工艺工位，但**只有 100 台
设备有健康度快照**，工位（`MQ-BOOTH-01`、`QC-STATION-01` 等）没有。

| 资源类型 | 数量 | 有健康度 |
|---|---:|---|
| 设备（EAU/ASU/ARU/EW/PE/…） | 100 | ✅ **全部** |
| 工艺工位 | 13 | ❌ |

**"没有记录"不等于"健康"。** 别把 113 个资源都说成已监控。

### 2. 越阈与报警在这批数据里一致（0 行越阈未报警）

99 台设备的退化指标是 `振动 mm/s`（阈值 4.5），EAU102 是 `轴承温度 ℃`
（阈值 75）。全表 **0 行** `current_value > threshold_value` 且
`failure_window='暂不预警'`。

所以本数据不会出现"越阈但没报警"的误报；但**判据仍必须读 `failure_window`**，
不能用数值比较替代，否则换一批数据就会错。
`in_alert = (failure_window 形如 "YYYY-MM-DD ~ MM-DD")`。

### 3. `failure_window` / `maintain_window` 是自由文本，共 4 种形态

| 文本 | 行数 | 语义 |
|---|---:|---|
| `暂不预警` | **7,806** | 无告警 |
| `2026-11-05 ~ 11-10` | **73** | EAU103 叶轮积漆窗口（已发生） |
| `2026-11-13 ~ 11-19` | **15** | EAU102 的**预测型**故障窗口 |
| `已处置（11-05 清叶轮）` | **6** | EAU103 已检修关闭 |
| `计划保养` / `2026-11-13 夜班` / `2026-11-05 已完成` | — | `maintain_window` 侧文本 |

合计 7,806 + 73 + 15 + 6 = **7,900** ✔

### 4. 提前量只对 EAU102 有意义，EAU103 算出来是负值/计划窗口

| 设备 | 退化指标 | 首次进入告警 | 窗口起点 | 提前量 | 可用 |
|---|---|---|---|---|---|
| **EAU102** | 轴承温度 ℃ | **2026-10-27** | 2026-11-13 | **17 天** | ✅ 预测型 |
| EAU103 | 振动 mm/s | 2026-08-13 | 2026-11-05 | 负值 | ❌ 已发生 |

EAU103 的 `failure_window` **从第一个生产日就存在**——它描述的是已发生的
叶轮积漆事件及计划清理窗口，不是"在这个日期预测出会坏"。
判据：**`window_start > 当前快照日` 才是预测型**（`predictive=true`）。

AC-09 目标 **≥2 天**，`poc_acceptance_metric` 里填的是 **3 天**，
按 EAU102 实测 **17 天** → 达标。

### 5. EAU103 是唯一有"处置前后对比"的设备

```
2026-08-13 ~ 2026-11-05  振动 4.98 → 越 4.5 阈值  failure_window 持续告警  73 天
2026-11-06 ~ 2026-11-12  振动 3.11（已达标）        failure_window 已处置（11-05 清叶轮）  6 天
```

`maintain_window` 从 `2026-11-05 白班` 变为 `2026-11-05 已完成`。
这是涂装 POC 里唯一一条**从告警到闭环的完整证据链**。

### 6. 截至 2026-11-12 没有任何设备超期未标定

100 台设备都有 `calib_cycle_days = 180` 天，最近一次标定 `2026-10-28`，
**统一到期 2027-04-26**；13 个工位没有周期，不参与统计。

**0 台超期、0 台 30 天内到期。**

表里**没有 `next_calib_date` 字段**，到期日必须
`last_calib_date + calib_cycle_days` 现算。`mes_equipment` 的主键列是
**`equipment_id`**（区域/系统/设备），不是 `device_code`。

## 二、两条核心设备轨迹

| 设备 | 退化指标 | 阈值 | 取值轨迹 | 预测/事件窗口 | 维护窗口 | 根因 | 置信度 |
|---|---|---|---:|---|---|---|---|
| **EAU102** | 轴承温度 ℃ | 75.0 | 62.0 → **78.0** 单调上升 | 2026-11-13 ~ 11-19 | 2026-11-13 夜班 | 设备磨损 | 0.82 |
| **EAU103** | 振动 mm/s | 4.5 | 4.98 → 3.11（清叶轮后） | 2026-11-05 ~ 11-10 | 2026-11-05 已完成 | 叶轮积漆 | 0.78 |
| 其余 98 台 | 振动 mm/s | 4.5 | 2.46 ~ 5.04，组内平稳 | 暂不预警 | 计划保养 | 计划保养 | — |

EAU102 的线性斜率约 **+0.205 ℃/生产日**，第 65 个生产日（2026-10-27）越过 75℃，
至 11-12 达 78.0℃；窗口起点 11-13，提前量 17 天。

## 三、与 FMEA 的关联

`mes_fmea_failure_mode` 12 行，`rpn = S×O×D` 范围 96~280，
最高 **FM-001 = 280**（排风机叶轮积漆 / EAU103 / 硬件层 / S7·O8·D5）。

涉及 8 台设备：EAU103、EW101、ARU626、EAU107、PE201PP101/102、EAU101、ASU642。
**92 台设备没有 FMEA 记录**，查不到不等于没有风险。

`mes_supplier_profile.rpn_avg`（2.0~4.8，1~5 分制）与这里的 `rpn`（96~280，乘积）
**同名不同义，永不比较**。

## 四、子命令

| 子命令 | 作用 |
|---|---|
| `health` | 每台设备最新快照、分数区间、越阈情况；`--alerting` `--equipment` |
| `failed` | `failure_window` 分布、在告警设备、越阈未报警的行 |
| `calibration` | 标定到期复核；`--asof` `--overdue-only` |
| `leadtime` | AC-09 提前量（只对预测型窗口生效）；`--asof` |
| `drift` | 单台设备趋势：斜率 / 首次越阈 / 检修前后对比；`--equipment` `--metric` |
| `check` | 8 条口径断言（PM-01 ~ PM-08） |

`drift --metric vib_mm_s` 会额外返回 `ts_cross_check`：TDengine 里该设备
子表的日粒度均值（`INTERVAL(1d)`）。TDengine 可用窗口由实际数据覆盖决定，
通常只产生少量背景点，不能替代 79 天的健康度趋势。

## 五、`check` 的 8 条断言

| id | 断言 |
|---|---|
| PM-01 | 7,900 行 / 100 台设备 / 79 个生产日 |
| PM-02 | `failure_window` 分布 = 7,806 / 88 / 6，且分类覆盖全部行 |
| PM-03 | EAU102 首次告警 2026-10-27、窗口起点 2026-11-13、**提前量 17 天**、62→78℃ |
| PM-04 | EAU103 窗口行 73 + 已处置 6，处置日 2026-11-06、4.98→3.11 mm/s |
| PM-05 | 100 个有周期资源、**0 台超期**、最早到期 2027-04-26 |
| PM-06 | 越阈未报警恰好 0 行 |
| PM-07 | 健康度不含任何工位编码 |
| PM-08 | FMEA 12 行、最大 RPN 280 且落在 EAU103、每行 `RPN = S×O×D` |

## 六、口径铁律

1. **报警判据是 `failure_window` 的语义，不是 `current_value > threshold_value`。**
2. **健康度只覆盖 100 台设备**；13 个工位无快照，不得算入"已监控"。
3. **快照只在生产日生成**，周日没有记录，所以是 79 天而不是 92 天。
4. **提前量只对 `predictive=true`（窗口起点晚于快照）的设备有效。**
5. **到期日现算**：`last_calib_date + calib_cycle_days`；表里没有 `next_calib_date`。
6. **`mes_equipment` 主键是 `equipment_id`**；`device_code` 有 15 个跨区域复用，
   不能当唯一键。
7. **`rpn_avg` 与 FMEA `rpn` 不是一个量纲。**
8. **斜率是生产日序号上的线性斜率**，不处理缺失日，不能外推成"每天必涨 0.205℃"。

## 七、与其他技能的分工

| 问题 | 技能 |
|---|---|
| 设备健康度、故障窗口、标定到期、提前量 | **jac-predictive-maintenance**（本技能） |
| 参数超限的工艺根因 | `jac-rca` |
| 整改工单是否闭环 | `jac-capa-closure` |
| 涂料/化工供应商侧风险与 IQC | `jac-supplier-quality` |
| 六测点原始分布与双语义温度 | `jac-tdengine-skill` / `jac-process-param` |

## 八、禁止事项

- **不许**用 `current_value > threshold_value` 判报警（会绕过 `failure_window` 语义）。
- **不许**给 EAU103 报提前量（窗口从第一个生产日就存在，是已发生事件）。
- **不许**说"113 个资源都在健康度监控下"。
- **不许**说"设备有超期未标定"——当前是 0 台。
- **不许**把 EAU102 的 78℃ 说成"已经故障"，它是**预测** 11-13~11-19 会故障。
- **不许**把 `rpn_avg`（2~4.8）与 FMEA `rpn`（96~280）比较或相加。

## 九、近期扩展（生产掩码 / 手动日历 / 平台工单）

- **健康快照掩码**：`jac_health_score_snapshot.breakdown.mask` 记录 `productionStatus/maskReason/maskSource/calendarSource/manualOverride/activeSamples/excludedSamples/maskVersion/evaluationVersion`；`health` 的每台设备含最新 `mask`，`mask` 子命令按设备/日期查明细，旧快照可能无该字段。
- **统一生产日历**：`calendar` 子命令与 `jac_prep` 统一口径——优先级 `区域静默/设备窗口 > 手动覆盖(设备>区域>产线>全厂) > 工作日规则（默认：周一至周五生产、周六周日非生产） > MES 排产日历（仅 source=mes）`；手动覆盖/非生产重算后快照日数会变化，`check` 改用动态日历核对；工作日规则下默认种子基线为 66 个生产日（固定 79 天为旧 MES 口径）。
- **平台预警工单与 `failure_window` 不同口径**：`failure_window` 是 MES 历史健康快照里的窗口文本；平台运行期预警工单在 `jac_warning_ticket`（`kind=equipment`）及分域工单表，查询请用 `jac-warning-ops`，不要把两者混为同一个告警数。
- **drift 的 TDengine 背景**：仅取 `run_state=1` 日均，未再叠加区域静默/生产日历掩码，只能做短期背景参考。
