---
name: jac-traceability
description: 江淮涂装质量的全链路追溯。以 VIN 为起点正向查 56 个工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）、涂料批次、物料 BOM、T1/T2/T3 供应商、涂装设备 uid 与缺陷；或以涂料批次为起点反向召回受影响 VIN 集合、膜厚/色差ΔE/PMT/施工黏度异常、设备、班次与缺陷分布，并可用 Neo4j Paint* 的 CHILD_OF/PAINTED_WITH 关系交叉校验。覆盖 5 个涂料批次与 5 条故事线 S1-S5。只做链路与影响面，根因判定走 jac-rca。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0（jac_paint_mes.mes_vehicle / mes_paint_param_result / mes_defect_event / mes_material_bom / mes_paint_process_spec / mes_trace_link）+ Neo4j 5（Paint* 标签，可选交叉校验）+ conf/jac_spec_limits.json
allowed-tools: mes_sql graph_trace graph_overview run_skill
metadata:
  domain: jac-paint-shop
  store: mysql+neo4j
  version: "2.0"
  owner: jac-poc
---

# jac-traceability

正反向追溯。核心立场：**同一事实的两个投影必须给出相同的数，否则就是导入只写了一半**。
MySQL 是唯一业务事实库；Neo4j `Paint*` 只做交叉校验。

## 一、六个必须知道的事实

### 1. 五个涂料批次与 VIN 分布（MySQL 权威）

| 批次 | VIN 数 | 参数记录 | NOK |
|---|---:|---:|---:|
| LOT-ED-2608-A | 1,300 | 72,800 | 268 |
| LOT-ZT-2609-A | 1,716 | 96,096 | 403 |
| LOT-MQ-2610-A | 626 | 35,056 | 160 |
| **LOT-MQ-2610-B** | **24** | **1,344** | **78** |
| LOT-MQ-2610-C | 442 | 24,752 | 170 |
| 合计 | **4,108** | **230,048** | **1,079** |

**说台数用 4,108，说记录数用 230,048，永不求和。**
批次号唯一权威来源是 `mes_paint_param_result.batch_no`。

### 2. LOT-MQ-2610-B 的 S1 影响面

```
批次 24 台 / 1,344 条参数记录 / 78 条 NOK / 全部发生在 2026-11-03 A 班
S1 三点口径：MQ-01 + MQ-03 + MQ-06 = 72 条 NOK / 24 台
```

`impact --lot LOT-MQ-2610-B --day 2026-11-03` 会把这个影响面拆到点位/设备/班次。

### 3. 缺陷事件与参数 NOK 是两条链路，但本数据有交集

`mes_defect_event` 190 条 / 118 台车；其中批次 `LOT-MQ-2610-B` 的 24 台车
关联 72 条缺陷事件（`D-COL/D-SAG/D-ADH` 为主）。两条链路可以同日对齐，
但**不是逐条一一对应**；说"批次导致 N 起缺陷"前先看 `impact` 的日期过滤。

### 4. BOM 树是三层的，根只有一个

`mes_material_bom` 56 个料号、1 个根 `BOM-PAINT-000 涂装材料总成`、
孤儿料号 0。`BOM-MQ-001 色漆` 的下层是 T2 树脂/色浆/助剂/溶剂，
其中 `BOM-MQ1-103 色漆溶剂` 的供应商是 `SUP-T2-002 苏州颜料化工`。

`bom --material BOM-MQ-001` 同时跑 MySQL `parent_no` 上溯与 Neo4j
`PaintMaterial -CHILD_OF-> PaintMaterial`，两者应给出同一条链。

### 5. 图谱的批次-VIN 映射是粗粒度，MySQL 才是权威

Neo4j `PaintVehicle -PAINTED_WITH-> PaintBatch` 共 4,108 条，但
`LOT-MQ-2610-B` 在图上按生产日粗分到 **26 台**，MySQL `batch_no` 是 **24 台**
（11-03 A 班前 24 台；另外 2 台落在 `LOT-MQ-2610-A`）。
**批次级 VIN 清单以 MySQL 为准**；`consistency.vin_match=false` 是已知口径差异，
不是导入失败。

### 6. `mes_trace_link.conclusion` 是人工答案，默认不返回

`mes_trace_link` 5 条（TR001~TR005），`direction` 分正向/反向，`conclusion` 里写着
"色浆溶剂配比偏高导致施工黏度上升…"这类**结论**。

**默认输出必须隐藏 `conclusion`**，否则 `jac-rca` 拿到的是答案而不是推理。
需要时显式 `--with-conclusion`。另外：该表的供应商名**带前导空格**，
跨表比对必须 `.strip()`。

## 二、五个追溯叙述记录

| id | 方向 | 起点 | 批次 | 关联设备 | 关联异常 |
|---|---|---|---|---|---|
| TR001 | 反向 | 面漆膜厚/色差超限（11-03） | LOT-MQ-2610-B | ARU626 | 施工黏度 58s 超上限 55s |
| TR002 | 正向 | LJ1S800P26M003641 | LOT-MQ-2610-B | ARU626 | 膜厚/色差超限 |
| TR003 | 反向 | 面漆桔皮（11-05） | LOT-MQ-2610-C | EAU103 | 断面风速下降至 0.20 m/s |
| TR004 | 反向 | 中涂 PMT 波动/附着力不足（11-07） | LOT-ZT-2609-A | EW101 | 轴承温度上升、炉温均匀性超差 |
| TR005 | 正向 | 光泽/色差异常（11-09） | LOT-MQ-2610-C | ARU626 | 闪干时间不足、换色清线不彻底 |

全部 `status='已确认'`。**这 5 条是"人写的复盘"，不是原始事实**——原始事实在
`mes_paint_param_result` / `mes_defect_event` / `mes_equipment_health` 里。

## 三、Neo4j Paint* 拓扑（12 类节点 / 13 类关系）

| 关系 | 端点 | 条数 |
|---|---|---|
| `PAINTED_WITH` | PaintVehicle → PaintBatch | 4,108 |
| `PRODUCED_BY` | PaintBatch → PaintSupplier | 5 |
| `OF_MATERIAL` | PaintBatch → PaintMaterial | 5 |
| `SUPPLIED_BY` | PaintMaterial → PaintSupplier | 56 |
| `CHILD_OF` | PaintMaterial → PaintMaterial | 55 |
| `MONITORED_BY` | PaintPoint → PaintEquipment | 49 |
| `MEASURED_AT` | PaintPoint → PaintStation | 56 |
| `HAS_SYSTEM` | PaintArea → PaintSystem | 40 |
| `HAS_EQUIPMENT` | PaintSystem → PaintEquipment | 100 |
| `SUPPORTS_PROCESS` | PaintEquipment → PaintProcess | 100 |
| `HAS_STATION` | PaintProcess → PaintStation | 13 |
| `AFFECTS` | PaintFailureMode → PaintEquipment | 12 |
| `OCCURRED_ON` | PaintDefect → PaintVehicle | 190 |

节点：Supplier 14 / Batch 5 / Material 56 / FailureMode 12 / Area 17 /
System 40 / Equipment 100 / Station 13 / Process 10 / Point 56 /
Vehicle 4,108 / Defect 190。

**设备主键是 `PaintEquipment.uid = 区域/系统/设备`**，不是 `device_code`。

## 四、子命令

| 子命令 | 作用 | 关键参数 |
|---|---|---|
| `vin` | 正向：VIN → 批次/物料/供应商/参数点/缺陷 | `--vin` 或位置参数 |
| `lot` | 反向：批次 → VIN 集合/参数点/设备/缺陷 | `--lot` 或位置参数 |
| `bom` | 料号 BOM 树上溯 + 下钻（MySQL + Neo4j 双跑） | `--material` |
| `impact` | 批次影响面：VIN/点位/设备/班次/异常码/缺陷 | `--lot` `--day` |
| `narrative` | 追溯叙述（**默认隐藏 conclusion**） | `--trace-id` `--with-conclusion` |
| `check` | 口径断言与图谱交叉校验 | 无 |

```bash
cd skills/jac-traceability/scripts
P=/root/anaconda3/bin/python

$P main.py vin LJ1S800P26M003641 --json
$P main.py lot LOT-MQ-2610-B --json
$P main.py bom --material BOM-MQ-001 --json
$P main.py impact --lot LOT-MQ-2610-B --day 2026-11-03 --json
$P main.py narrative --trace-id TR001 --json
$P main.py narrative --trace-id TR001 --with-conclusion --json
$P main.py check --json
```

## 五、`check` 的断言

| id | 断言 |
|---|---|
| 规模 | 整车 4,108；参数记录 230,048；56 点；79 生产日 |
| 批次 | 5 个批次；`LOT-MQ-2610-B` = 24 VIN / 1,344 行 / 78 NOK |
| S1 | 11-03 MQ-01/MQ-03/MQ-06 恰好 72 条 NOK |
| BOM | 56 个料号；1 个根；孤儿 0 |
| 叙述 | 5 条；`conclusion` 默认 0 泄漏 |
| 缺陷 | 190 条缺陷事件 |
| 图谱 | PaintVehicle 4,108 / PaintBatch 5 / PaintDefect 190（不可用时降级为 warning） |

## 六、口径铁律

1. **同量不叠加**：230,048 只存在 MySQL 一处；4,108 在 MySQL 与图各一份。
2. **批次→VIN 以 MySQL `batch_no` 为准**；图谱粗粒度映射的 26 vs 24 是已知差异。
3. **说台数用 24，说记录数用 1,344 / 78 / 72 时分清口径。**
4. **缺陷事件与参数 NOK 不是逐条对应**，不得互相替代。
5. **默认不返回 `conclusion`**，`jac-rca` 不得拿它当输入。
6. **Cypher 只查 `Paint*` 标签**，不查旧域节点/关系。
7. **跨表比供应商名先 `.strip()`**，`mes_trace_link` 有前导空格。

## 七、与其他技能的分工

| 问题 | 技能 |
|---|---|
| 链路、影响面、BOM 树、叙述表 | **jac-traceability**（本技能） |
| 哪条记录/哪段时间异常 | `jac-anomaly-detection` |
| 为什么会偏、根因是什么 | `jac-rca` |
| 整改是否闭环 | `jac-capa-closure` |
| 图规模与多跳性能 | `jac-neo4j-skill` |

## 八、禁止事项

- **不许**把 230,048 与 4,108 相加或说成"总记录数"。
- **不许**说"批次导致 190 起缺陷"——要按批次/日期过滤后再报。
- **不许**默认返回或引用 `conclusion`。
- **不许**用图上粗粒度的批次映射否定 MySQL 的 24 台。
- **不许**用 `{id: ...}` 匹配 PaintEquipment/PaintStation/PaintMaterial 节点
  （它们的键分别是 `uid` / `code` / `no`）。
