---
name: jac-point-catalog
description: 江淮尊界 S800 POC 的 56 个拧紧点目录（4 樘车门 × 14 点）。任何分析在提到某个 point_id 之前先用它取权威元数据：部位、工位、工具、螺栓规格、性能等级、装夹策略、关键度、规格上下限与实测快照。也用于把「左前门锁体」这类口语描述定位到具体点号，以及在做 Cpk / 超差 / 追溯之前确认该点的限值是否合法。规格限只认工艺路线，禁止反推。
license: internal-poc
compatibility: 只读。依赖 dict/point_dictionary.json + conf/jac_spec_limits.json；check 子命令额外需要 MySQL 8.0(jac_poc_mes) 与 Neo4j 5 做三方一致性交叉验证
allowed-tools: mes_sql graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: dictionary
  version: "1.0"
  owner: jac-poc
---

# jac-point-catalog

点位主数据目录。**先查目录，再谈分析**——点号的部位、工位、规格限全在这里，
不要从对话里猜，也不要从 `mes_tightening_result` 反推。

## 一、目录规模（已核实）

| 维度 | 值 |
|---|---|
| 点总数 | **56** = 4 樘门 × 14 点 |
| 门 | 左前门 `LH-*` · 右前门 `RH-*` · 左后门 `LR-*` · 右后门 `RR-*`（各 14 点，seq 1–14） |
| 工位 | 8 个：`{门}-MOUNT-01`（铰链/车身侧）+ `{门}-SUB-02`（门内装配） |
| 工具 | 16 把：`TQ-011` ~ `TQ-026`（**一把工具服务多个点**） |
| 关键度 | A 36 / B 16 / C 4 |
| 装夹策略 | `TC` 20 · `TC+TA` 36 |
| 实测快照 | 每点 4,108 条（56 × 4,108 = 230,048） |

## 二、六条硬口径

1. **`LR` 是左后门，不是左前门。** 前缀映射 `LH`=左前 · `RH`=右前 · `LR`=左后 ·
   `RR`=右后，记混会让"左前门良率"结论整体错位。要中文名就用 `door` 字段。
2. **规格限唯一来源是 `mes_process_route`**（经 `conf/jac_spec_limits.json` 暴露）。
   **严禁**用样本均值 ±3σ 反推——那会把工序自身波动当成客户规格。
3. **角度公差有两个口径，别混用**：
   - `mes_process_route.angle_tolerance` = **半宽**（±8°），
   - `spec.angle.tolerance` = **全宽**（16°）。
   混用会让角度超差率直接差一倍。本技能统一输出 `angle_half_width` 并标注单位。
4. **`observed.cpk` 是 Ppk 口径。** 目录里存的快照 `cpk` 用**整体标准差**算
   （LH-09 = 1.647），而 `jac_specs.capability()` 的 `cpk` 用**组内标准差**
   （LH-09 = 2.441，同点同数据）。跨技能引用时必须说明用哪一个，否则
   "能力充足"和"能力不足"会同时成立。
5. **一把工具服务多个点。** 工具级时序异常（`TQ-014` 温度漂移）会同时影响它服务的
   所有点；定位问题时用 `search --query TQ-014` 拿到受影响点清单，别只看一个点。
6. **`remark` 全部是"模拟值，待客户工艺文件确认"。** 任何对外材料不得把这里的
   限值说成"客户已确认的工艺规范"。

## 三、子命令

```bash
cd skills/jac-point-catalog/scripts
P=/root/anaconda3/envs/shiyu/bin/python

# 全量目录（可按门/关键度/策略/工位/工具筛）
$P main.py list --json
$P main.py list --door 左前门 --json
$P main.py list --criticality A --json
$P main.py list --tool-id TQ-014 --json

# 单点详情：工艺参数 + 规格限 + 实测快照 + 派生结论
$P main.py show --point-id LH-09 --json

# 4 樘门 × 14 点矩阵（一眼看出哪门缺点）
$P main.py doors --json

# 只列规格限（含半宽/全宽换算与合法性）
$P main.py specs --json
$P main.py specs --point-id LH-09 --json
$P main.py specs --metric angle --json

# 模糊搜索：点号 / 部位 / 工位 / 工具 / 螺栓 / 关键度 / 策略
$P main.py search --query 锁体 --json
$P main.py search --query TQ-014 --json

# 自检：56=4×14、限值合法且与路线表一致、三方点表一致
$P main.py check --json
```

## 四、`show` 返回什么

```json
{"ok": true, "data": {
  "point": {"point_id": "LH-09", "door": "左前门", "seq": 9,
            "part_name": "锁体-1号", "station_code": "LH-SUB-02",
            "bolt_spec": "M6×20", "property_class": "8.8",
            "strategy": "TC+TA", "criticality": "A", "tool_id": "TQ-014",
            "target_torque": 8.0, "lower_torque": 7.2, "upper_torque": 8.8},
  "spec": {"torque": {"target": 8.0, "lsl": 7.2, "usl": 8.8,
                      "tolerance": 1.6, "half_width": 0.8},
           "angle": {"target": 45.0, "lsl": 37.0, "usl": 53.0,
                     "tolerance": 16.0, "half_width": 8.0},
           "limits_valid": true},
  "observed": {"n": 4108, "n_ok": 4057, "n_nok": 51, "nok_rate": 0.0124,
               "torque_mean": 7.995, "torque_sigma": 0.161,
               "cpk": 1.647, "cpk_grade": "adequate",
               "nok_by_error": {"E-LOW": 32, "E-HIGH": 10, "E-ANGLE": 7, "E-SLIP": 2}},
  "cross_check": {"route_limits_match": true, "in_db_route": true},
  "label": "LH-09 锁体-1号",
  "caveats": ["observed.cpk 用整体标准差（Ppk 口径）...", "remark 为模拟值..."]
}}
```

## 五、拿到结果后的写法

- 提到点号时**同时给中文部位**（`LH-09 锁体-1号`），否则客户听不懂 `LH-09`。
- 说"某门良率"前，先 `list --door <门>` 确认点位数量是 14；缺点的门不能比。
- 报 Cpk 时写明口径（组内 Cpk / 整体 Ppk），并给出限值的出处。
- `check` 不通过（任一点限值非法或三方点表不一致）时，**不要**继续用该点做能力分析。
