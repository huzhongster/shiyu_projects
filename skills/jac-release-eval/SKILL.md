---
name: jac-release-eval
description: 江淮涂装车间 POC 的交付验收核验。对 poc_acceptance_metric 的 12 条验收指标（AC-01~AC-12）做独立数值判定并检验 pass_flag 是否与目标/实测一致，对 poc_ground_truth 的 5 条涂装真值（GT-01~GT-05：S1 批次施工黏度、S2 EAU103 叶轮积漆、S3 EW101 轴承磨损、S4 OP-1026 闪干清线、S5 EAU102 轴承温度）做记录枚举解析与回表核实，对 poc_test_case 的 15 条用例做表引用解析与技能覆盖评估，并把真值与验收口径翻译成可执行断言做回归。当问题涉及"涂装 POC 验收过没过""哪些验收指标站得住""AC-11 的 87.5% 为什么和库内 82.35% 不一致""GT-01 的 72 条能不能对上""这套系统能跑几条 POC 用例""哪些指标其实没法自证""做一次涂装交付回归"时使用。本技能只核验不重算业务口径，具体指标计算走各领域技能。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 MySQL 8.0 的 jac_paint_mes（poc_acceptance_metric / poc_ground_truth / poc_test_case，核实用 mes_paint_param_result / mes_material_bom / mes_rectify_order / mes_equipment_health）；不查 TDengine paint_ts、不查 Neo4j Paint*；Python 3.12
allowed-tools: mes_sql run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-release-eval

涂装 POC 交付前的**独立核验方**。它的立场是：表里写的 `pass_flag` 是**被审对象**，
不是结论；表里写的 `actual_value` 也可能过期，必须回库复算。

## 一、三条验收基线

| 表 | 条数 | 本技能做什么 |
|---|---|---|
| `poc_acceptance_metric` | **12**（AC-01~AC-12） | 自己比一遍目标与实测，再和 `pass_flag` 对账 |
| `poc_ground_truth` | **5**（GT-01~GT-05） | 解析记录枚举，回 `mes_paint_param_result` 核实 |
| `poc_test_case` | **15**（TC-01~TC-15） | 解表引用编号，评估技能覆盖 |

## 二、核心发现（**说结论时必须带上**）

### 1. AC-11 的 pass_flag 方向正确，但 actual_value 是旧分母

`target=≥95%`、`actual=87.5%`、`pass_flag=未达标`。

本技能独立复算：当前 `mes_rectify_order` **17 单、闭环 14 单**
（`status='已闭环'` 且 `actual_finish` 非空）→ **82.35%**。

- 表内 `pass_flag=未达标` 与"低于 95%"方向一致，**不是矛盾项**；
- 但表内 `actual_value=87.5%` 是旧的 7/8 分母，**与当前库 14/17=82.35% 不一致**。

正确说法：「工单闭环率 82.35%（14/17），未达 ≥95% 目标；
`poc_acceptance_metric` 里仍写着 87.5%（7/8 旧口径），引用时必须说明口径。」

### 2. 12 条里只有 5 条能自证

| 能独立复算 | 依赖外部条件，库内无法自证 |
|---|---|
| AC-01、AC-02、AC-03、AC-07、AC-11 | AC-04、AC-05、AC-06、AC-08、AC-09、AC-10、AC-12 |

后 7 条要么依赖运行压测（AC-10 响应时间、AC-12 写入吞吐），要么依赖人工基准
（AC-04 手工复算 Cpk、AC-05 判异标注集），要么是分析产物（AC-06 根因命中率）。
**汇报时不能说成「12 条全部验收通过」。**

### 3. AC-07 的「24 台」与批次覆盖一致

`AC-07.remark` 写「LOT-MQ-2610-B 24 台」。实测该批次在
`mes_paint_param_result` 覆盖 **24 个 distinct VIN、1,344 条**记录
（24 台 × 56 点）。

- **24 台** = 11-03 受影响的台数（S1 故事线：24 台 × MQ-01/03/06 = 72 条 NOK）；
- 该批次全量装车量也是 24 台，两个口径在本批数据里恰好相同。

引用时仍要讲清是"受影响台数"还是"批次装车量"。

### 4. 真值的记录清单是截断的

| 真值 | 显式 ID | 声称总数 | 枚举性质 |
|---|---:|---|---|
| GT-01 | 12 | `等72条` → **72** | approx |
| GT-02 | 8 | 无「等」 → **8** | exact |
| GT-03 | 8 | `等208条` → **208** | approx |
| GT-04 | 10 | 无「等」 → **10** | exact |
| GT-05 | 0 | `TS: EAU102 轴承温度` | time_series |

`等N条` 的 N 是**总数**，不是「再加 N 条」。把 `等72条` 读成 12+72 会直接
算错分母。GT-02 / GT-04 是能逐条核到记录的真值，最适合做回归。

### 5. `rel_tables` 是未公开的数字编号

`poc_test_case.rel_tables` 存的是 `06/09/16/13` 这类**两位数字**（或 `图谱`），
而 `generate_data.py` / `README` / DDL 里**都没有编号对照表**。

本技能给出的映射是**推定**的（16 个编号覆盖 16 张核心表，高置信项由用例
语义唯一确定），每条都带 `mapping_confidence`。**其中编号 08 明确存疑**：
TC-03「时序连续性校验」和 TC-11「EAU102 轴承温度趋势」的语义都指向 TDengine
时序数据，但编号候选只有 `mes_vehicle`，语义对不上。

**引用 `rel_tables` 推出的表名时，必须同时给出置信度。**

## 三、子命令

| 子命令 | 作用 |
|---|---|
| `acceptance` | 12 条指标逐条：解析 → 比较 → 与 `pass_flag` 对账 → 独立实测 |
| `gt` | 5 条真值：枚举解析 + 回表核实 + 声称条数核对 |
| `cases` | 15 条用例：表引用解析 + 技能覆盖（ready / partial / pending） |
| `regression` | 可执行断言，跑真值与验收口径 |
| `check` | 口径自检（条数、矛盾项、映射完整性、回归状态） |

全部支持 `--json`。`acceptance` 的 `verdict_measured`、
`pass_flag_consistent`、`declared_vs_measured` 是本技能最重要的三个字段。

## 四、`regression` 的关键断言

| id | 断言 | 说明 |
|---|---|---|
| `GT-01-count` | MQ-01/03/06 当日 E-HIGH = 72 | S1：24 台 × 3 点 |
| `GT-01-lot` | 上述 72 条全部挂在 LOT-MQ-2610-B | 根因是色漆批次施工黏度 |
| `GT-02-count` | MQ-10 断面风速 E-LOW = 8 | S2 |
| `GT-02-point` | 8 条全部落在 MQ-10 | EAU103 叶轮积漆 |
| `GT-03-count` | ZT-08/09 + QC-04/01 当日 = 208 | 含 OK 记录 |
| `GT-03-nok` | 其中 NOK = 53 | EW101 轴承磨损只推过一部分 |
| `GT-04-count` | MQ-03/04 当日 NOK = 10 | S4：5 台 × 2 点 |
| `GT-04-operator` | 只来自 1 个操作工 | OP-1026 |
| `GT-05-trend` | EAU102 首快照 = 62℃ | |
| `GT-05-last` | 末值 = 78℃ | |
| `GT-05-cross` | 末值 > 75℃ 阈值 | |
| `GT-05-span` | 快照 79 个生产日 | |
| `AC-11-measured` | 当前库闭环率 = 82.35% | 14/17 |
| `AC-11-declared-stale` | 表内 87.5% 与库内 82.35% 不一致 | 旧 7/8 分母 |
| `AC-02-value` | 8 个核心字段零缺失 = 100 | |
| `AC-03-value` | BOM 无断链 = 100 | |
| `AC-07-scope` | LOT-MQ-2610-B 覆盖 24 个 VIN | 与 remark 一致 |

`regression.status` 只看非预期失败；当前全部通过。

## 五、口径铁律

1. **`pass_flag` 不是证据，是被审对象。** 永远自己比一遍。
2. **`actual_value` 也可能过期。** AC-11 必须同时报 87.5%（表内）与 82.35%（现库）。
3. **「能自证」与「标了达标」是两件事。** 12 条里只有 5 条能独立复算。
4. **`等N条` 的 N 是总数。**
5. **`rel_tables` 编号是推定映射，引用必须带置信度。**
6. **批次的 VIN 数 ≠ 某次异常的受影响台数**（本数据恰好都是 24，仍要讲清口径）。
7. **回归里的 `expected_failures` 不是 bug。** 它记录的是已知发现。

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

- **不许**把 `pass_flag=达标` 当结论。
- **不许**说「12 条全部通过」——只有 5 条能自证。
- **不许**把 `等72条` 当成分母 12 或 12+72。
- **不许**把表内 AC-11 的 87.5% 当成当前值（现库是 82.35%）。
- **不许**把推定的表名当成源数据的既定事实。

## 近期补充：AC-11 历史口径边界

- POC AC-11 仍只核对 MES `mes_rectify_order` 核心 8 单（RW001~RW008）历史口径；平台运行期新增/派生整改单（`jac_rectify_ticket`，含 `RW-WT-*`）与分域预警工单不进入该历史分母。
- 如需要看平台运行期整改闭环，请用 `jac-capa-closure --source all` 或 `jac-warning-ops`，不要改变 POC 验收历史基线。
