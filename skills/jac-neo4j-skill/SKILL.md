---
name: jac-neo4j-skill
description: 江淮车门拧紧知识图谱（Neo4j，8 类 Tightening* 标签）的只读查询技能。用于按拧紧枪序列号、PFMEA 失效模式、工序编码追溯关联的拧紧点、程序、工位、控制措施；包含图谱规模统计、结构自检与只读 Cypher 直查。涂装 Paint* 与旧无前缀业务域图谱已清理下线，本技能不再查询涂装节点。
license: internal-poc
compatibility: 只读 Neo4j 5+（只查 Tightening* 标签）+ skills/_shared/jac_graph.py；不查 MySQL/TDengine；Python 3.12
allowed-tools: graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: neo4j
  version: "3.0"
  owner: jac-poc
---

# jac-neo4j-skill

## 一、当前图谱口径

Neo4j 仅保留车门拧紧图谱，8 类节点：

| 标签 | 含义 |
|---|---|
| `TighteningProcess` | 工序（`DT-P1` ~ `DT-P6`） |
| `TighteningStation` | 工位（`DS-01` ~ `DS-06`） |
| `TighteningPoint` | 拧紧点 |
| `TighteningTool` | 拧紧枪（`serial` = 序列号，如 `A6830172`） |
| `TighteningProgram` | 拧紧程序 |
| `TighteningParameter` | 工艺参数 |
| `TighteningFailureMode` | PFMEA 失效模式（`id` = `FM-001` 等） |
| `TighteningControl` | 控制措施 |

关系类型固定为：`HAS_STATION`、`OWNS_PROGRAM`、`CONTROLS_PARAM`、`HAS_POINT`、`USES_TOOL`、`USES_PROGRAM`、`EQUIPPED_WITH`、`AFFECTS`、`OCCURS_IN`、`MITIGATED_BY`。关系无属性。

涂装 `Paint*` 与 `Vehicle/Batch/...` 旧无前缀标签已清理，**不要再查询**。

## 二、常用命令

```bash
# 规模与标签/关系计数
python skills/jac-neo4j-skill/scripts/main.py stats --json

# 结构自检（仅 Tightening 标签、无 Paint/旧域、与当前 PFMEA 数量对齐）
python skills/jac-neo4j-skill/scripts/main.py check --json

# 按拧紧枪追溯
python skills/jac-neo4j-skill/scripts/main.py trace --tool-serial A6830172 --json

# 按失效模式追溯
python skills/jac-neo4j-skill/scripts/main.py trace --failure-mode FM-001 --json

# 按工序查看工位与失效模式
python skills/jac-neo4j-skill/scripts/main.py trace --process-code DT-P1 --json

# 只读 Cypher（必须显式使用 Tightening* 标签）
python skills/jac-neo4j-skill/scripts/main.py cypher \
  "MATCH (fm:TighteningFailureMode)-[:AFFECTS]->(t:TighteningTool) RETURN fm.id, t.serial" --json
```

旧命令 `trace --vin`、`lot`、`point`、`equipment`、`stations`、`defects` 仅保留兼容提示，会返回 `deprecated`，不再查询旧涂装图。

## 三、约束

- 只读：`CREATE/MERGE/DELETE/DETACH/SET/REMOVE/DROP/LOAD CSV` 会被拒绝。
- 路径必须限定跳数上界（如 `[*1..3]`），禁止 `[*]`、`[*1..]` 和超过 5 跳。
- 只允许 `Tightening*` 标签与上述 10 类关系；`cypher` 子命令会拒绝其他标识。
- `TighteningFailureMode.id` 与 `jac_pfmea_record.fm_id` 对齐；`TighteningTool.serial` 与 PFMEA `equipment_id` 对齐。
- 页面 `/knowledge/graph` 仍读取 `conf/door_tightening_graph.json` + PFMEA；本技能用于核对 Neo4j 投影与页面逻辑图谱是否一致。
