---
name: jac-release-eval
description: 江淮尊界 S800 POC 的交付验收核验。对 poc_acceptance_metric 的 12 条验收指标做独立数值判定并检验 pass_flag 是否与目标/实测一致（已确认 AC-11 矛盾）、对 poc_ground_truth 的 5 条真值做记录枚举解析与回表核实、对 poc_test_case 的 15 条用例做表引用解析与技能覆盖评估、把真值与验收口径翻译成可执行断言做回归。当问题涉及"POC 验收过没过""哪些验收指标站得住""AC-11 为什么是 87.5% 却写达标""真值里的记录能不能对上""这套系统能跑几条 POC 用例""哪些指标其实没法自证""做一次交付回归"时使用。本技能只核验不重算业务口径，具体指标计算走各领域技能。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_poc_mes.poc_acceptance_metric / poc_ground_truth / poc_test_case，核实用 mes_tightening_result / mes_material_bom / mes_rectify_order / mes_equipment_health）；不用 InfluxDB，也不用 Neo4j
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.0"
  owner: jac-poc
---

# jac-release-eval

POC 交付前的**独立核验方**。它的立场是：表里写的 `pass_flag` 是**被审对象**，
不是结论。

## 一、三条验收基线

| 表 | 条数 | 本技能做什么 |
|---|---|---|
| `poc_acceptance_metric` | **12**（AC-01~AC-12） | 自己比一遍目标与实测，再和 `pass_flag` 对账 |
| `poc_ground_truth` | **5**（GT-01~GT-05） | 解析记录枚举，回 `mes_tightening_result` 核实 |
| `poc_test_case` | **15**（TC-01~TC-15） | 解表引用编号，评估技能覆盖 |

## 二、核心发现（**说结论时必须带上**）

### 1. AC-11 的 `pass_flag` 是错的

`target=≥95%`、`actual=87.5%`、`pass_flag=达标`。

本技能独立复算：`mes_rectify_order` 8 单、闭环 7 单（`status='已闭环'` 且
`actual_finish` 非空）→ **87.5%**，与表里填的 `actual_value` 完全一致。
**测出来的数没错，错的是 `pass_flag`。**

正确说法：「工单闭环率 87.5%（7/8），**未达** ≥95% 的目标，缺口来自唯一在办的
RW007（预测维护，计划 11-13 完成，按计划推进、非逾期）。」

### 2. 12 条里只有 5 条能自证

| 能独立复算 | 依赖外部条件，库内无法自证 |
|---|---|
| AC-01、AC-02、AC-03、AC-07、AC-11 | AC-04、AC-05、AC-06、AC-08、AC-09、AC-10、AC-12 |

后 7 条要么依赖运行压测（AC-10 响应时间、AC-12 写入吞吐），要么依赖人工基准
（AC-04 手工复算 Cpk、AC-05 判异标注集），要么是分析产物（AC-06 根因命中率）。
**汇报时不能说成「12 条全部验收通过」。**

### 3. AC-07 的「24 台」和批次的 26 个 VIN 不是一个口径

`AC-07.remark` 写「LOT-2610-B 24 台」。实测 `bolt_lot='LOT-2610-B'` 覆盖
**26 个 distinct VIN、1,456 条**拧紧记录。

两个数都对：
- **24 台** = 11-03 受影响的台数（S1 故事线：24 台 × 3 点 = 72 条）；
- **26 台** = 该批次的全部装车量（含正常装配）。

引用时必须讲清是哪一个，否则会被追问「到底召回几台」。

### 4. 真值的记录清单是截断的

| 真值 | 显式 ID | 声称总数 | 枚举性质 |
|---|---|---|---|
| GT-01 | 12 | `等72条` → **72** | approx |
| GT-02 | 8 | 无「等」 → **8** | exact |
| GT-03 | 8 | `等208条` → **208** | approx |
| GT-04 | 10 | 无「等」 → **10** | exact |
| GT-05 | 0 | `TS: TQ-026 P-TMP 全窗口` | time_series |

`等N条` 的 N 是**总数**，不是「再加 N 条」。把 `等72条` 读成 12+72 会直接
算错分母。GT-02 / GT-04 是唯一两条能逐条核到记录的真值，也因此最适合做回归。

### 5. `rel_tables` 是未公开的数字编号

`poc_test_case.rel_tables` 存的是 `06/09/16/13` 这类**两位数字**（或 `图谱`），
而 `generate_data.py` / `README` / DDL 里**都没有编号对照表**。

本技能给出的映射是**推定**的（16 个编号恰好覆盖 16 张物理表，高置信项由用例
语义唯一确定），每条都带 `mapping_confidence`。**其中编号 08 明确存疑**：
TC-03「时序连续性校验」和 TC-11「TQ-026 温度趋势」的语义都指向时序数据，
但剩下的候选只有 `mes_vehicle`，语义对不上。

**引用 `rel_tables` 推出的表名时，必须同时给出置信度。**

## 三、子命令

| 子命令 | 作用 |
|---|---|
| `acceptance` | 12 条指标逐条：解析 → 比较 → 与 `pass_flag` 对账 → 独立实测 |
| `gt` | 5 条真值：枚举解析 + 回表核实 + 声称条数核对 |
| `cases` | 15 条用例：表引用解析 + 技能覆盖（ready / partial / pending） |
| `regression` | 16 条可执行断言，跑真值与验收口径 |
| `check` | 口径自检（条数、矛盾项、映射完整性、回归状态） |

全部支持 `--json`。`acceptance` 的 `verdict_measured` 与 `pass_flag_consistent`
是本技能最重要的两个字段。

## 四、`regression` 的 16 条断言

| id | 断言 | 说明 |
|---|---|---|
| `GT-01-count` | LH-09/10/11 当日 E-LOW = 72 | S1：24 台 × 3 点 |
| `GT-01-lot` | 上述 72 条全部挂在 LOT-2610-B | 根因是来料，批次必须一致 |
| `GT-02-count` | 全窗口 E-SLIP = 8 | |
| `GT-02-tool` | 8 条 E-SLIP 全部来自 TQ-014 | 套筒磨损，工具唯一 |
| `GT-03-count` | LH-01~04 + TQ-011 当日 = 208 | 含 OK 记录 |
| `GT-03-nok` | 其中 NOK = 53 | 标定漂移只推过一部分 |
| `GT-04-count` | LR-12/13 当日 E-LOW = 10 | 5 台 × 2 点 |
| `GT-04-operator` | 只来自 1 个操作工 | 新员工 OP-1026 |
| `GT-05-trend` | TQ-026 首快照 = 38℃ | |
| `GT-05-cross` | 末值 > 45℃ 阈值 | |
| `GT-05-span` | 快照 79 个生产日 | |
| `AC-11-value` | 实测闭环率 = 87.5 | |
| `AC-11-flag` | `pass_flag` 应为「未达标」 | **这条本来就该 fail** |
| `AC-02-value` | 8 个核心字段零缺失 = 100 | |
| `AC-03-value` | BOM 无断链 = 100 | |
| `AC-07-scope` | LOT-2610-B 覆盖 26 个 VIN | 对照 remark 的 24 |

`regression.status` 只看**非预期**失败。`AC-11-flag` 在 `expected_failures` 里，
它失败才是对的——**看到它 fail 不要「修」它**。

## 五、口径铁律

1. **`pass_flag` 不是证据，是被审对象。** 永远自己比一遍。
2. **「能自证」与「标了达标」是两件事。** 12 条里只有 5 条能独立复算。
3. **`等N条` 的 N 是总数。**
4. **`rel_tables` 编号是推定映射，引用必须带置信度。**
5. **批次的 VIN 数 ≠ 某次异常的受影响台数。**
6. **回归里的 `expected_failures` 不是 bug。** 它记录的是已知缺陷。

## 六、与其他技能的分工

| 问题 | 技能 |
|---|---|
| 验收表 / 真值 / 用例 / 回归 | **jac-release-eval**（本技能） |
| 闭环率口径细节、周期、复发 | `jac-capa-closure` |
| 产出率、DPHU、缺陷可解释率 | `jac-yield-defect` |
| 数据接入完整率、字段质量 | `jac-data-quality` |
| 具体的 Cpk / 判异结果 | `jac-spc` |

**本技能不重算业务指标**——需要 Cpk 就调 `jac-spc`，需要闭环率细节就调
`jac-capa-closure`，本技能只负责「表里写的和你算的，一致吗」。

## 七、禁止事项

- **不许**把 `pass_flag=达标` 当结论（AC-11 已知错误）。
- **不许**说「12 条全部通过」——只有 5 条能自证。
- **不许**把 `等72条` 当成分母 12 或 12+72。
- **不许**把 `AC-11-flag` 的 fail 当成回归失败去「修」。
- **不许**把推定的表名当成源数据的既定事实。
