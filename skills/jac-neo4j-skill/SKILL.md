---
name: jac-neo4j-skill
description: 江淮尊界 S800 工厂全链路图谱（Neo4j，9 标签 / 4478 节点 / 4508 关系）的追溯查询技能。当问题涉及 VIN 全链路追溯、物料批次与供应商归属、拧紧点用了哪台设备/工位、设备可能失效模式（FMEA）、缺陷-车辆关联、工位-设备挂载关系时使用；内含 PRODUCED_BY 与 SUPPLIED_BY 的语义区别、Station.code 与 MySQL resource_code 不可混用、禁止无上限变长路径等硬口径。
license: internal-poc
compatibility: 需要 Neo4j 5+（bolt://127.0.0.1:7687）与 skills/_shared/jac_graph.py；Python 3.12
allowed-tools: graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: neo4j
  version: "1.0"
  owner: jac-poc
---

# jac-neo4j-skill

图谱是**关系视图**，不是事实源：数量必须回到 MySQL 核对，图谱只回答"谁和谁连着"。

## 图谱规模（实测，`stats` 可复核）

| 标签 | 节点数 | | 关系类型 | 关系数 |
|---|---|---|---|---|
| `Vehicle` | 4108 | | `ASSEMBLED_WITH` Vehicle→Batch | 4108 |
| `Defect` | 190 | | `OCCURRED_ON` Defect→Vehicle | 190 |
| `Material` | 56 | | `SUPPLIED_BY` **Material→Supplier** | 56 |
| `Point` | 56 | | `TIGHTENED_BY` Point→Equipment | 56 |
| `Equipment` | 26 | | `CHILD_OF` Material→Material | 52 |
| `Supplier` | 14 | | `INSTALLED_AT` Equipment→Station | 24 |
| `FailureMode` | 12 | | `AFFECTS` FailureMode→Equipment | 12 |
| `Station` | 11 | | `PRODUCED_BY` **Batch→Supplier** | 5 |
| `Batch` | 5 | | `OF_MATERIAL` Batch→Material | 5 |

合计 **4478 节点 / 4508 关系 / 9 种关系**（关系上**没有属性**，全部存在节点属性里）。

## 一、四条硬口径

1. **批次→供应商是 `PRODUCED_BY`，不是 `SUPPLIED_BY`**。
   把 `SUPPLIED_BY` 当"批次→供应商"会**静默返回 0 行**（它是 Material→Supplier，56 条）。
   只有 5 条 `PRODUCED_BY`，对应 5 个关键件批次。
2. **工位键名陷阱**：MySQL `mes_equipment.resource_code` 形如 `ST-LH-01`，图谱里
   **不存在**这个值；图的 `Station.code` 是 `LH-MOUNT-01`，等于 MySQL 的
   `station_code` 列。拿 `ST-LH-01` 查图必然 0 命中。
3. **禁止无上限变长路径** `[*]` / `[*2..]`（4478 节点会指数展开）。
   技能强制跳数上界 ≤ 5，且 `trace` 用**显式关系类型**而不是通配路径——
   `Vehicle` 有 4108 个节点共用 5 个批次，2 跳通配会把同批次几百台车全拉出来。
4. **26 vs 37 不是缺数据**：MySQL 37 个资源 = 11 工位 + 16 工具 + 10 设备；
   图谱 `Equipment` 26 个 = 16 工具 + 10 设备，11 个工位在 `Station` 标签下。
   `INSTALLED_AT` 只有 24 条（26 台设备里 2 台未挂工位），属正常。

## 二、子命令

```bash
# 规模摘要（label / relationship 计数）
python scripts/main.py stats --json

# VIN 全链路追溯（hops=1 仅批次；2 加供应商/物料；3 再加物料供应商）
python scripts/main.py trace --vin LJ1S800A26M000014 --hops 2 --json

# 批次 → 供应商（PRODUCED_BY）与物料（OF_MATERIAL）
python scripts/main.py lot --lot LOT-2610-B --json

# 拧紧点 → 设备 → 工位
python scripts/main.py point --point-id LH-09 --json

# 设备 → 可能失效模式（FMEA，按 RPN 降序）
python scripts/main.py equipment --code TQ-014 --json

# 工位清单与挂载设备数（含键名映射说明）
python scripts/main.py stations --json

# 缺陷最多的 VIN（图谱侧口径，用于与 MySQL 交叉验证）
python scripts/main.py defects --limit 20 --json

# 只读 Cypher 直查（拒绝写操作与无上限路径）
python scripts/main.py cypher "MATCH (s:Supplier) RETURN s.code AS code, s.level AS level LIMIT 5" --json

# 口径自检
python scripts/main.py check --json
```

## 三、拿到结果后的写法

- 先说清是**图谱口径**还是 **MySQL 口径**，两者不可混算（如缺陷 190 vs 190 条事件）。
- 追溯结论要写出**命中了几跳、用了哪几种关系**，避免"图上查不到"被误读成"没发生"。
- 图谱 `Defect.id` 与 MySQL `mes_defect_event.event_id` 一一对应；VIN 对不上时
  先用 `mes_vehicle` 核对拼写，再说"不在图谱中"。
