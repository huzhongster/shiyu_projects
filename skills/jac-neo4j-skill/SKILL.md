---
name: jac-neo4j-skill
description: 江淮涂装车间知识图谱（Neo4j，12 类 Paint* 标签 / 4,621 节点 / 4,789 关系）的追溯查询技能。当问题涉及 VIN 全链路追溯、涂料批次与 T1/T2/T3 供应商归属、56 个涂装参数点（膜厚/色差ΔE/PMT/施工黏度）用了哪台设备/工位、100 台涂装设备六测点（UNB/VIB/BRG/TMP/CUR/SPD）的可能失效模式（FMEA）、缺陷-车身关联、工位-设备挂载关系时使用；内含 PRODUCED_BY 与 SUPPLIED_BY 的语义区别、PaintEquipment.uid 才是设备主键、禁止查询旧域标签与无上限变长路径等硬口径。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 Neo4j 5+（bolt://127.0.0.1:7687，库内并存旧域图谱但本技能只查 Paint* 标签）+ skills/_shared/jac_graph.py；不查 MySQL jac_paint_mes、不查 TDengine paint_ts；Python 3.12
allowed-tools: graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: neo4j
  version: "2.0"
  owner: jac-poc
---

# jac-neo4j-skill

图谱是**关系视图**，不是事实源：数量必须回到 MySQL `jac_paint_mes` 核对，
图谱只回答"谁和谁连着"。同一个 Neo4j 库里还留着旧域图谱，本技能**只查
`Paint*` 标签**，`stats` 也只统计两端都是 `Paint*` 的关系。

## 一、涂装图谱规模（实测，`stats` 可复核）

| 标签 | 节点数 | 关系类型 | 关系数 |
|---|---:|---|---:|
| `PaintVehicle` | 4,108 | `PAINTED_WITH` Vehicle→Batch | 4,108 |
| `PaintDefect` | 190 | `OCCURRED_ON` Defect→Vehicle | 190 |
| `PaintMaterial` | 56 | `SUPPLIED_BY` **Material→Supplier** | 56 |
| `PaintPoint` | 56 | `MONITORED_BY` Point→Equipment | 49 |
| `PaintEquipment` | 100 | `MEASURED_AT` Point→Station | 56 |
| `PaintSupplier` | 14 | `CHILD_OF` Material→Material | 55 |
| `PaintFailureMode` | 12 | `AFFECTS` FailureMode→Equipment | 12 |
| `PaintStation` | 13 | `HAS_SYSTEM` Area→System | 40 |
| `PaintSystem` | 40 | `HAS_EQUIPMENT` System→Equipment | 100 |
| `PaintArea` | 17 | `SUPPORTS_PROCESS` Equipment→Process | 100 |
| `PaintProcess` | 10 | `HAS_STATION` Process→Station | 13 |
| `PaintBatch` | 5 | `PRODUCED_BY` **Batch→Supplier** | 5 |
| | | `OF_MATERIAL` Batch→Material | 5 |

合计 **4,621 节点 / 4,789 关系 / 12 类节点 / 13 类关系**（关系上**没有属性**）。

## 二、四条硬口径

1. **批次→供应商是 `PRODUCED_BY`，不是 `SUPPLIED_BY`**。
   把 `SUPPLIED_BY` 当"批次→供应商"会**静默返回 0 行**（它是
   PaintMaterial→PaintSupplier，56 条）。只有 5 条 `PRODUCED_BY`。
2. **设备主键是 `PaintEquipment.uid = 区域/系统/设备`**，例如
   `SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1`。`device_code` 有 15 个
   跨区域复用，拿它查会命中多台设备，**不能当唯一键**。
3. **禁止无上限变长路径** `[*]` / `[*2..]`（4,621 个节点会指数展开）。
   技能强制跳数上界 ≤ 5，且 `trace` 用**显式关系类型**而不是通配路径。
4. **禁止查旧域标签**：`Vehicle` / `Point` / `Equipment` / `TIGHTENED_BY` 等
   不属于涂装图谱；`cypher` 子命令会拒绝任何非 `Paint*` 标签与非涂装关系。

## 三、子命令

```bash
# 规模摘要（12 类 Paint* 标签 / 13 类关系）
python scripts/main.py stats --json

# VIN 全链路追溯（hops=1 仅批次；2 加供应商/物料；3 再加物料供应商）
python scripts/main.py trace --vin LJ1S800P26M003641 --hops 2 --json

# 涂料批次 → 供应商（PRODUCED_BY）与物料（OF_MATERIAL）
python scripts/main.py lot --lot LOT-MQ-2610-B --json

# 参数点 → 责任设备 → 工位（点号如 MQ-03 / ZT-08）
python scripts/main.py point --point-id MQ-03 --json

# 设备 → FMEA 失效模式（用 uid，不用 device_code）
python scripts/main.py equipment --uid SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1 --json

# 工位清单与挂载点数
python scripts/main.py stations --json

# 缺陷最多的 VIN（图谱口径，用于与 MySQL 交叉核对）
python scripts/main.py defects --limit 20 --json

# 只读 Cypher 直查（必须显式使用 Paint* 标签）
python scripts/main.py cypher "MATCH (b:PaintBatch)-[:PRODUCED_BY]->(s:PaintSupplier) RETURN b.lot, s.code" --json

# 口径自检：规模、关系方向、旧域守卫、工位键名、56 点
python scripts/main.py check --json
```

## 四、常用查询口径

- **VIN 追溯**：`PaintVehicle -PAINTED_WITH-> PaintBatch -PRODUCED_BY-> PaintSupplier`
  以及 `PaintBatch -OF_MATERIAL-> PaintMaterial -SUPPLIED_BY-> PaintSupplier`。
- **点-设备-工位**：`PaintPoint -MONITORED_BY-> PaintEquipment`、
  `PaintPoint -MEASURED_AT-> PaintStation`。`MONITORED_BY` 只有 49 条，
  7 个点没有责任设备，属正常（如工位级检测点）。
- **区域-系统-设备**：`PaintArea -HAS_SYSTEM-> PaintSystem -HAS_EQUIPMENT-> PaintEquipment`。
- **FMEA**：`PaintFailureMode -AFFECTS-> PaintEquipment` 只有 12 条，
  覆盖不到全部 100 台设备；查不到不等于没有风险。

## 五、拿到结果后的写法

- 图谱返回的节点数/关系数只用于"结构是否存在"，业务数量以 MySQL 为准。
- 报批次召回时写清"该批次覆盖多少 VIN、其中多少台受影响"，不要混用。
- 查不到就直说，并给出 `candidates` 或改用 MySQL 核对，不要用旧域标签兜底。

## 六、环境与连接（测试 / 生产）

`jac_graph.driver()` / `session()` 的连接参数全部来自
`skills/_shared/jac_datasource.py` 的 `neo4j` 段（历史缺陷：只读环境变量、默认
`bolt://127.0.0.1:7687`，生产漏注入时会静默连上测试库）：

| 优先级 | 来源 |
| --- | --- |
| 1 | `JAC_NEO4J_URI/USER/PASSWORD/DATABASE/POOL_SIZE` 环境变量 |
| 2 | `config/env/{JAC_ENV}/db_config.json` 的 `neo4j` 段 |
| 3 | `config/db_config.json` 的 `neo4j` 段（测试默认值） |
| 4 | 内置默认（`bolt://127.0.0.1:7687`） |

- **不要在技能脚本里 `GraphDatabase.driver("bolt://...")`**，请用 `jac_graph.driver()`。
- `JAC_ENV=prod` 解析到回环地址立刻 `ConfigError`；切换 URI 时旧的 driver 会自动关闭重建。
- 排查：`python skills/_shared/selftest.py --datasources --probe`（Neo4j 探活用 `RETURN 1`，不会打印口令）。
