---
name: jac-capa-closure
description: 江淮涂装车间的整改闭环（CAPA）分析。统计 17 张整改工单的闭环率、来源与责任部门分布、整改周期（计划工期/实际周期/提前延后）、工单声称问题的数据佐证（SPC 判异/膜厚/色差ΔE/PMT/施工黏度参数 NOK/IQC/涂装设备 uid 健康）、问题族复发判定、知识库回流缺口，并把核心 8 单的闭环率与 POC 验收 AC-11 口径对齐。覆盖 56 个工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）、涂料批次与 5 条故事线 S1-S5。只做整改工单侧分析。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_paint_mes.mes_rectify_order 为主，佐证用 mes_spc_event / mes_paint_param_result / mes_defect_event / mes_equipment_health / mes_iqc_inspection）+ conf/jac_spec_limits.json；不用 TDengine，也不用 Neo4j
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-paint-shop
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-capa-closure

回答一个问题——**问题整改到位了吗，还是只是把工单关掉了**。

与相邻技能的分工：

| 问题 | 技能 |
|---|---|
| 工单闭环率、整改周期、复发、知识回流 | **jac-capa-closure**（本技能） |
| 哪条规则在哪一刻判异了 | `jac-spc` |
| 为什么会出现这个问题、责任在谁 | `jac-rca` |
| 供应商侧的风险与 IQC 表现 | `jac-supplier-quality` |
| 这单整改对产出率有没有影响 | `jac-yield-defect` |

## 一、数据事实（已核实，不要重新猜）

**mes_rectify_order** —— **17 条**：核心 8 单 `RW001~RW008` +
供应商 9 单 `RW101~RW109`。

| rw_no | source | resp_dept | status | plan | actual | kb |
|---|---|---|---|---|---|---|
| RW001 | SPC判异 | 质量部 | 已闭环 | 11-04 | 11-04 | 是 |
| RW002 | SPC判异 | 质量部 | 已闭环 | 11-04 | 11-04 | 是 |
| RW003 | 缺陷 | 生产部 | 已闭环 | 11-04 | 11-04 | 是 |
| RW004 | SPC判异 | 设备部 | 已闭环 | 11-08 | 11-08 | 是 |
| RW005 | 缺陷 | 设备部 | 已闭环 | 11-05 | 11-05 | 是 |
| RW006 | 缺陷 | 生产部 | 已闭环 | 11-12 | 11-11 | 是 |
| RW007 | 预测维护 | 设备部 | **进行中** | 11-13 | — | 否 |
| RW008 | SPC判异 | 采购部 | 已闭环 | 11-08 | 11-07 | 是 |
| RW101 | 供应商 | 采购部 | **进行中** | 10-18 | — | 否 |
| RW102 | 供应商 | 采购部 | **进行中** | 11-04 | — | 否 |
| RW103~RW109 | 供应商 | 采购部 | 已闭环 | — | — | 是 |

- **闭环 = `status='已闭环'` 且 `actual_finish` 非空**，两个条件缺一不可。
- 全表：**14/17 = 82.35%**；在办 3 单：`RW007`、`RW101`、`RW102`。
- `source` 4 类：供应商 9 / SPC判异 4 / 缺陷 3 / 预测维护 1。
- `resp_dept` 4 类：采购部 10 / 设备部 3 / 质量部 2 / 生产部 2。
- `feedback_kb`：是 14 / 否 3（否的正是 3 张在办单）。

### 闭环率与 AC-11 口径

| 指标 | 分母 | 值 |
|---|---|---|
| 核心 8 单闭环率（AC-11） | RW001~RW008 共 8 | **7/8 = 87.5%** |
| 全表闭环率 | 全部 17 单 | **14/17 = 82.35%** |
| KB 回流率（占全部） | 全部 17 单 | 14/17 = 82.35% |
| KB 回流率（占已闭环） | 已闭环 14 单 | 14/14 = 100% |

AC-11 目标 `≥95%`，实测 `87.5%` → **未达标**。缺口来自 `RW007`
（预测维护，计划 11-13 完成，属于按计划推进而非逾期）。
**两个 82.35% 数值相同纯属巧合**（一个是"关掉了"，一个是"沉淀了"），
报回流率时必须写明分母。

### 数据里真实存在的脏点

- **`RW002.verify_result = '合并'`** —— 两个字的验收结论，不可采信；
  它的 `measure` 是"与 RW001 合并处理"。
- **`RW003.source='缺陷'`，但描述里没有点号/批次号**，自动佐证返回 `unparsed`；
  不能按 `source` 猜表名，也不能因为解析不到就判"工单造假"。
- `mes_iqc_inspection.supplier_name` / `inspect_item` 可能带多余空格，
  比较前必须去空格。

### 自由文本里的对象

`problem_desc` 是自由文本，只能靠正则提取：

| 形态 | 例子 |
|---|---|
| 点位 | `MQ-03` / `ZT-08` / `MQ-01` |
| 工位 | `MQ-BOOTH-01` / `ZT-OVEN-01` |
| 设备 uid | `HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1` |
| 设备短码 | `EAU102` / `EAU103` / `EW101` |
| 批次 | `LOT-MQ-2610-B` |
| 操作员 | `OP-1026` |

拿 `MQ-BOOTH` 去匹配点位**永远 0 命中**——工位与点位是两套编码。

## 二、子命令

| 子命令 | 作用 |
|---|---|
| `summary` | 闭环率 / KB 回流双分母 / 周期 / AC-11 核对（**默认入口**） |
| `list` | 工单明细，可按 `--status` / `--dept` / `--source` 过滤 |
| `source` | 来源 × 责任部门交叉分布，含各来源闭环率 |
| `cycle` | 计划工期 / 实际周期 / 提前延后，逐单 |
| `evidence` | 每单声称的问题有没有 SPC / 参数 NOK / IQC / 设备健康佐证 |
| `recurrence` | 问题族聚合，区分"同一事件多单"与"真复发" |
| `kb` | 已闭环但未回流知识库的缺口 |
| `check` | 口径自检 + AC-11 核对 |

全部支持 `--json`、`--start`、`--end`、`--days`、`--limit`。

```bash
cd skills/jac-capa-closure/scripts
P=/root/anaconda3/bin/python

$P main.py summary --json
$P main.py list --status 进行中 --json
$P main.py source --json
$P main.py cycle --json
$P main.py evidence --rw RW001 --json
$P main.py evidence --rw RW004 --json
$P main.py recurrence --json
$P main.py kb --json
$P main.py check --json
```

## 三、口径铁律

1. **闭环率分母是全部工单（17）**，不是已闭环数。分子要求 `status` 与
   `actual_finish` 同时成立。
2. **AC-11 只看核心 8 单**；全表 17 单是另一个分母，两个数都要报。
3. **KB 回流率有两个分母**，报数必须注明是哪一个。
4. **整改周期用日历天**（跨周日也计）。产出率的"生产日"是另一套口径。
5. **在办工单不参与 `actual_days` / `deviation` 统计**；用 0 填充会把均值算短。
6. **工单数 ≠ 问题数**。RW001/RW002/RW003 三单在 30 分钟内开出，是同一事件
   （LOT-MQ-2610-B 色差/膜厚）的三个视角；`recurrence` 会聚成一个 incident。
7. **工单里的"N 台"和参数表的 distinct VIN 不是同一口径。**
   RW001 写"24 台车超限"，参数表当日 MQ-01/03/06 共 72 条 NOK；
   判异面 ≠ 影响面，不相等不代表某一方错。
8. **没有证据 ≠ 没有问题。** `evidence` 返回 `unparsed` 时，先看描述里是不是
   根本没有编号，不要直接下"工单造假"的结论。

## 四、典型问法与预期输出

| 问法 | 子命令 | 关键返回值 |
|---|---|---|
| 整改闭环率多少 / AC-11 达标吗 | `summary` | `closure_rate=0.8235`、`core8.closure_rate=0.875`、`pass_flag=未达标` |
| 17 张工单是 17 个问题吗 | `recurrence` | `n_orders=17` vs `est_distinct_incidents=14` |
| 工单声称的问题有数据支撑吗 | `evidence` | 逐单 `verdict` + `counts` |
| 哪些部门在整改上拖了后腿 | `source` / `cycle` | `by_source` + `avg_actual_days` |
| 哪些结论没沉淀 | `kb` | `gaps`（已闭环单实测为空） |
| 知识回流率是多少 | `kb` | **必须同时给出两个分母** |

## 五、实测基准

```text
summary    n_orders 17  n_closed 14  n_open 3
           closure_rate 0.8235
           core8 7/8 = 0.875  target 95%  pass_flag 未达标
           kb_rate_all 0.8235  kb_rate_closed 1.0
           avg_calendar_days 8.29  max 17  min 0
source     供应商 9 / SPC判异 4 / 缺陷 3 / 预测维护 1
dept       采购部 10 / 设备部 3 / 质量部 2 / 生产部 2
cycle      early/on_time/late/open 见 orders；在办 3 单不参与 actual_days
recurrence 17 单 → 估 14 个独立事件
evidence   14 supported / 3 unparsed（RW003 / RW006 / RW104 描述里没有编号）
           RW001 supported（15 条 SPC 判异 + 80 条参数 NOK）
           RW004 supported（ZT-08 判异 + 10 条参数 NOK + EW101 健康）
           RW005 supported（EAU103 健康快照，叶轮积漆窗口）
           RW008 supported（78 条参数 NOK + 284 项 IQC）
check      status ok  problems []
```

## 六、禁止事项

- **口径优先于文案**：`pass_flag` 与实测值不一致时以数据为准。
- **不许**用 `verify_result` 判断闭环，它可能只是"合并"两个字。
- **不许**把 `source` 直接映射成表名（`缺陷` 的证据可能在参数结果表）。
- **不许**用 `mes_defect_event` 的条数代表"问题数"。
- **不许**在本技能里算产能、Cpk、OEE，那些是别的技能的职责。

## 近期扩展：平台运行期整改单（非 AC-11 历史口径）

- `summary --source mes`（默认）仍是 MES `mes_rectify_order` 17 单与 AC-11 核心 8 单口径，历史结果不变。
- `summary --source platform` 查询归档库 `jac_rectify_ticket`（平台运行期新增/派生整改单，如预警派单产生 `RW-WT-*`）；`--source all` 同时给出 `platform_runtime` 区块。
- `list --scope platform` 查看平台运行期整改单明细；平台新单**不进入 AC-11 历史 17 单/核心 8 单分母**，回答时必须分开报数。
- 只读查询，不创建/派单/关闭整改单；平台整改单与预警工单/通知的关联可联合 `jac-warning-ops` 查询。
