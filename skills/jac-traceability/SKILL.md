---
name: jac-traceability
description: 江淮尊界 S800 POC 的全链路追溯。以车辆 VIN 为起点正向查出批次、料号、供应商、BOM 祖先链、缺陷与拧紧明细，或以批次/料号为起点反向召回受影响的 VIN 集合、点位数、工位、工具、班次与错误码分布，并可用 Neo4j 的 CHILD_OF 关系把 BOM 树上溯到下钻打通。当问题涉及"这台车用了哪个批次""LOT-2610-B 影响了多少台车""这个料号的父件是什么""反查一下哪些车受影响""从批次能不能找到供应商""BOM 树有几层""追溯叙述里怎么写的""同批次其他车有没有问题"时使用。本技能只做链路与影响面，根因判定走 jac-rca，供应商分级走 jac-supplier-quality。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（mes_vehicle / mes_tightening_result / mes_defect_event / mes_material_bom / mes_process_route / mes_trace_link）与 Neo4j 5（Vehicle / Batch / Material / Supplier / Defect / Point / Equipment / Station 八类节点）；不用 InfluxDB
allowed-tools: mes_sql graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql+neo4j
  version: "1.0"
  owner: jac-poc
---

# jac-traceability

正反向追溯。核心立场：**同一事实的两个投影必须给出相同的数，否则就是导入只写了一半**。

## 一、六个必须知道的事实

### 1. 图与 MySQL 的批次-VIN 映射完全一致，可以互校

| 批次 | 图上 `ASSEMBLED_WITH` | MySQL `bolt_lot` | 拧紧行数 |
|---|---|---|---|
| LOT-2608-A | 1300 | 1300 | 72,800 |
| LOT-2609-A | 1716 | 1716 | 96,096 |
| LOT-2610-A | 624 | 624 | 34,944 |
| **LOT-2610-B** | **26** | **26** | **1,456** |
| LOT-2610-C | 442 | 442 | 24,752 |
| 合计 | **4,108** | **4,108** | **230,048** |

`ASSEMBLED_WITH` 4108 条 = 全部整车，**不是"只有受影响的车"**。
230,048 与 InfluxDB 的 `tightening_result` 也相等（`jac-data-quality` 已钉住），
**三者是同一事实的三个投影，永不求和。**

### 2. `CHILD_OF` 52 条是唯一没被其它技能遍历过的关系

BOM 树三层，每层都只有一个根：

```
BOM-LF-000 左前车门总成   ← 根（parent_no IS NULL，共 4 个根：LF/LR/RF/RR）
  └ BOM-LF-003 门锁模块
      └ BOM-LF-203 左前车门锁体螺栓M6   ← usage_per_car = 3
          └ BOM-LF-301 达克罗涂覆        ← usage_per_car = 3
```

`bom --material BOM-LF-203` 会同时跑 MySQL 的 `parent_no` 上溯和 Neo4j 的
`CHILD_OF*0..4` 上溯，两者必须给出同一条链。**孤儿料号 = 0**。

### 3. 5 个批次在图上全挂同一个料号 —— 别用它判方位

`Batch-[:OF_MATERIAL]->Material` 只有 5 条，且**5 个批次全是 `BOM-LF-203`**
（左前车门锁体螺栓M6）。**这是造数产物。**

不能说"LOT-2610-B 是左前门锁体的批次"，只能说"所有批次在图上共用同一个锁体料号"。
真要定位方位，得从 `mes_tightening_result` 的 `point_id` 前缀（LH/LR/RH/RR）走。

### 4. `LOT-2610-B` 的受影响面有 72 与 73 两个口径

```
批次 26 台 / 1,456 条拧紧记录 / 77 条 NOK / 全部发生在 2026-11-03 / A 班
```

| 口径 | 数值 | 含义 |
|---|---|---|
| 锁体 NOK 涉及车 | **24 台** | 从 `part_name LIKE '锁体%'` 分组得到 |
| S1 影响面（GT-01） | **72 条** | 24 台 × LH-09/10/11 三个点 |
| 实际锁体 NOK 行数 | **73 条** | 其中 1 台车（`LJ1S800A26M003652`）多了第 4 个点 `LH-13` |
| 全批次 NOK | **77 条** | 加上 5 条零星越界（LH-13 / LR-04 / LR-12 / RH-02 / RR-09 各 1 条） |
| 有 NOK 的车 | **25 台** | 26 台里 1 台完全合格 |

**说影响台数就说 24 台；说记录数要区分 72（三点口径）与 73（全锁体口径）。**

### 5. 拧紧 NOK 与缺陷事件在本数据里**完全不相交**

- `mes_defect_event` 190 行，日期 2026-08-13 ~ 2026-11-11；
- `LOT-2610-B` 的 26 台车里，**有缺陷事件的是 0 台**；
- 2026-11-03 当天缺陷事件也是 **0 条**。

**不能用缺陷事件去证明批次影响面。** 两条链路是分别造的数据。
说"批次导致 190 起缺陷"是彻底错的。

### 6. `mes_trace_link.conclusion` 是人工答案，默认不返回

`mes_trace_link` 5 条（TR001~TR005），`direction` 分正向/反向，`conclusion` 里写着
"批次表面处理膜厚偏高导致摩擦系数上升…"这类**结论**。

**默认输出必须隐藏 `conclusion`**，否则 `jac-rca` 拿到的是答案而不是推理。
需要时显式 `--with-conclusion`。

另外：该表的供应商名**带前导空格**（`' 上海表面处理（模拟）'`），跨表比对必须 `.strip()`。
（注：BOM / 设备 / 供应商主表里的名称**没有内部空格**，终端看到的空格是 CJK 显示假象。）

## 二、五个追溯叙述记录

| id | 方向 | 起点 | 料号批次 | 设备 | 关联异常 |
|---|---|---|---|---|---|
| TR001 | 反向 | 锁体扭矩偏低（11-03） | LOT-2610-B / 门锁总成 | TQ-014 | 摩擦系数 0.161 超上限 0.14 |
| TR002 | 正向 | LJ1S800A26M003641 | LOT-2610-B / 门锁总成 | TQ-014 | 扭矩偏低 |
| TR003 | 反向 | 拧紧滑牙（11-05） | LOT-2610-C / 锁体螺栓M6 | TQ-014 | 峰值扭矩骤降+角度突增 |
| TR004 | 反向 | 铰链扭矩偏高（11-07） | LOT-2610-C / 铰链总成 | TQ-011 | 工具标定偏移 2.1% |
| TR005 | 正向 | LR 升降器扭矩偏低（11-09） | LOT-2610-C / 玻璃升降器总成 | TQ-022 | 操作顺序不符 |

全部 `status='已确认'`。**这 5 条是"人写的复盘"，不是原始事实**——原始事实在
`mes_tightening_result` / `mes_defect_event` / `mes_health` 里。

## 三、Neo4j 拓扑（9 类节点 / 9 类关系）

| 关系 | 端点 | 条数 |
|---|---|---|
| `OCCURRED_ON` | Defect → Vehicle | **190** |
| `ASSEMBLED_WITH` | Vehicle → Batch | **4108** |
| `PRODUCED_BY` | Batch → Supplier | **5** |
| `OF_MATERIAL` | Batch → Material | **5** |
| `SUPPLIED_BY` | Material → Supplier | **56** |
| `CHILD_OF` | Material → Material | **52** |
| `TIGHTENED_BY` | Point → Equipment | **56** |
| `INSTALLED_AT` | Equipment → Station | **24** |
| `AFFECTS` | FailureMode → Equipment | **12** |

节点：Vehicle 4108 / Defect 190 / Material 56 / Point 56 / Supplier 14 /
Equipment 26 / Station 11 / FailureMode 12 / Batch 5。

**26 台设备里只有 24 台挂了工位** —— 缺 `INSTALLED_AT` 的是两台环境传感器
`ENV-01` / `ENV-02`（传感器本来就不装在工位上，属合理缺失，不是脏数据）。

节点主键属性各不相同，写 Cypher 时别猜：

| 节点 | 主键属性 | 其它可用属性 |
|---|---|---|
| Vehicle | `vin` | model / config / color / produce_date |
| Batch | **`lot`** | material_no / supplier_code / quality_flag |
| Material | **`no`** | name / level |
| Supplier | **`code`** | name / level |
| Equipment | **`code`** | type / line / name |
| Station | **`code`** | line |
| Point | **`id`** | part / target_torque / criticality |
| Defect | **`code`** | id / desc / severity |
| FailureMode | `fm_id` | — |

（**没有 `id` 属性的节点是 Equipment / Station / Material / Supplier**，
写 `{id: ...}` 会静默返回空集。）

## 四、子命令

| 子命令 | 作用 |
|---|---|
| `vin` | 正向：VIN → 批次/料号/供应商/BOM 链/缺陷/拧紧明细/关联缺陷事件；`--vin` |
| `lot` | 反向：批次 → VIN 集合/供应商/料号/BOM 子件/NOK 分布/受影响 VIN 列表；`--lot` |
| `bom` | 料号 BOM 树上溯 + 下钻（MySQL + Neo4j 双跑）；`--material` |
| `impact` | 批次影响面：VIN/点位/工位/工具/班次/错误码/缺陷事件；`--lot` `--day` |
| `narrative` | 追溯叙述（**默认隐藏 `conclusion`**）；`--trace-id` `--with-conclusion` |
| `check` | 8 条口径断言（TRC-01 ~ TRC-08） |

## 五、`check` 的 8 条断言

| id | 断言 |
|---|---|
| TRC-01 | MySQL 与图的 VIN 数都 = 4108；`ASSEMBLED_WITH` = 4108；拧紧 230,048 |
| TRC-02 | 5 个批次的 VIN 数在两侧完全一致；`LOT-2610-B` = 26 |
| TRC-03 | `LOT-2610-B` = 1,456 行 / 26 VIN / 77 NOK |
| TRC-04 | 11-03 的 LH-09/10/11 恰好 72 条 NOK |
| TRC-05 | `CHILD_OF` 52 条；4 个根节点；孤儿料号 0；`BOM-LF-203` 能上溯到 `-000` |
| TRC-06 | `OF_MATERIAL` 5 条且 5 个批次同挂 `BOM-LF-203`（告警） |
| TRC-07 | Equipment 26 节点 / `INSTALLED_AT` 24 条 / 2 台无工位 |
| TRC-08 | 叙述记录 5 条；`conclusion` 默认 0 泄漏 |

## 六、口径铁律

1. **同量不叠加**：230,048 在 MySQL 与 Influx 各一份，4108 在 MySQL 与图各一份。
2. **`ASSEMBLED_WITH` 4108 是全量整车**，不是受影响车。
3. **说台数用 24，说记录数要区分 72 / 73 / 77。**
4. **拧紧 NOK 与缺陷事件不相交**，不得互相佐证。
5. **`OF_MATERIAL` 不能判车门方位**，方位看 `point_id` 前缀。
6. **`conclusion` 默认不返回**，`jac-rca` 不得拿它当输入。
7. **Cypher 里节点主键不统一**，Batch 是 `lot`、Material 是 `no`、其余是 `code`。
8. **跨表比供应商名先 `.strip()`**，`mes_trace_link` 有前导空格。

## 七、与其他技能的分工

| 问题 | 技能 |
|---|---|
| 链路、影响面、BOM 树、叙述表 | **jac-traceability**（本技能） |
| 批次/供应商质量画像与 IQC | `jac-supplier-quality` |
| 为什么会偏、根因是什么 | `jac-rca` |
| 整改是否闭环 | `jac-capa-closure` |
| 图规模与多跳性能 | `jac-neo4j-skill` |

## 八、禁止事项

- **不许**把 230,048 与 4108 相加或说成"总记录数"。
- **不许**说"批次导致 190 起缺陷"——两条链路不相交。
- **不许**默认返回或引用 `conclusion`。
- **不许**用 `OF_MATERIAL` 说某个批次是"左前门"的批次。
- **不许**把 72 条说成"24 台车全部点位 NOK"（每台车有 56 个点位）。
- **不许**用 `{id: ...}` 匹配 Equipment/Station/Material/Supplier 节点。
