---
name: jac-point-catalog
description: 江淮涂装车间 56 个涂装工艺参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）的主数据目录。任何分析在提到某个 point_id 之前先用它取权威元数据：工序、工位、涂装设备 uid、参数名称、单位、关键度、指标性质、规格上下限与实测快照。也用于把膜厚/色差ΔE/PMT/施工黏度这类口语描述定位到具体点号，把涂料批次与缺陷/异常关联起来，以及在做 Cpk / 超差 / 追溯 / 5 条故事线 S1-S5 分析之前确认该点限值是否合法。规格限只认 conf/jac_spec_limits.json，禁止反推。
license: internal-poc
compatibility: 只读。依赖 dict/point_dictionary.json + conf/jac_spec_limits.json；check 子命令额外需要 MySQL 8.0(jac_paint_mes) 做字典与 mes_paint_process_spec 的一致性校验
allowed-tools: mes_sql list_points describe_point run_skill
metadata:
  domain: jac-paint-shop
  store: dictionary
  version: "2.0"
  owner: jac-poc
---

# jac-point-catalog

涂装工艺参数点主数据目录。**先查目录，再谈分析**——点号的工序、工位、责任设备、
规格限全在这里，不要从对话里猜，也不要从 `mes_paint_param_result` 反推规格限。

## 一、目录规模（已核实）

| 维度 | 值 |
|---|---|
| 点总数 | **56** = 10 个工序 |
| 工序 | 前处理 PT 8 · 电泳 ED 8 · 电泳烘干 OV 4 · 中涂 ZT 9 · 面漆 MQ 10 |
|  | 套色 TS 4 · 返修 RW 3 · 质检 QC 6 · 输调漆 SJ 3 · 输送 SS 1 |
| 工位 | 13 个（`PT-LINE-01`、`MQ-BOOTH-01`、`ZT-OVEN-01` …） |
| 责任设备 | 100 台旋转设备/风机 + 13 个工位，主键是 `区域/系统/设备` uid |
| 关键度 | A 34 / B 21 / C 1 |
| 指标性质 | 设计 28 · 实测 27 · 建议 1 |
| 实测快照 | 每点 4,108 条（56 × 4,108 = 230,048） |
| 涂料批次 | 5 个：`LOT-ED-2608-A`、`LOT-ZT-2609-A`、`LOT-MQ-2610-A/B/C` |

## 二、六条硬口径

1. **点号前缀就是工序代码。** `MQ-03` 是面漆色差ΔE，`ZT-08` 是中涂 PMT，
   `PT-07` 是磷化总酸；不要拿点号前缀去猜别的维度。
2. **规格限唯一来源是 `conf/jac_spec_limits.json`**（原始出处
   `mes_paint_process_spec`，手册 JH-PNT-STD-002 第 9 章）。
   **严禁**用样本均值 ±3σ 反推——那会把工序自身波动当成客户规格。
3. **设备主键是 `区域/系统/设备` uid，不是 `device_code`。** 设备码会跨区域复用；
   同一台送风机组可能服务多个参数点，定位问题时要看整组点。
4. **`observed.cpk` 是 Ppk 口径。** 字典快照用整体标准差算（MQ-03 = 1.485），
   与 `jac_specs.capability()` 的组内 Cpk 不可混用。跨技能引用必须说明口径。
5. **`nature=建议` 的限值未经标定**（本数据集仅 `RW-03 抛光转速`），
   不得直接作停机判据，只能作参考。
6. **`remark` 全部是"模拟值，待客户工艺文件确认"。** 任何对外材料不得把这里的
   限值说成"客户已确认的工艺规范"。

## 三、子命令

```bash
cd skills/jac-point-catalog/scripts
P=/root/anaconda3/bin/python

# 全量目录（可按工序/关键度/性质/工位/设备筛）
$P main.py list --json
$P main.py list --process-code MQ --json
$P main.py list --process-code MQ --criticality A --json
$P main.py list --equipment-id "SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1" --json

# 单点详情：工艺参数 + 规格限 + 实测快照 + 与活库交叉校验
$P main.py show --point-id MQ-03 --json
$P main.py show --point-id ZT-08 --json

# 10 个工序 × 参数点矩阵
$P main.py processes --json

# 只列规格限（target/lsl/usl/公差/合法性）
$P main.py specs --json
$P main.py specs --point-id ZT-08 --json
$P main.py specs --process-code PT --json

# 模糊搜索：点号 / 参数名 / 工序 / 工位 / 设备 uid / 关键度
$P main.py search --query 施工黏度 --json
$P main.py search --query EAU102 --json

# 自检：56=10 工序、限值合法且与活库一致、设备在台账内
$P main.py check --json
```

## 四、`show` 返回什么

```json
{"ok": true, "data": {
  "point": {"point_id": "MQ-03", "process_code": "MQ", "process_name": "面漆",
            "param_name": "色差ΔE", "station_code": "MQ-BOOTH-01",
            "equipment_id": "SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1",
            "unit": "-", "criticality": "A", "nature": "实测",
            "target_value": 0.8, "lower_limit": 0.0, "upper_limit": 1.5},
  "spec": {"target": 0.8, "lsl": 0.0, "usl": 1.5, "tolerance": 1.5,
           "half_width": 0.75, "limits_valid": true,
           "source": "conf/jac_spec_limits.json (origin: mes_paint_process_spec)"},
  "observed": {"n": 4108, "n_ok": 4068, "n_nok": 40, "nok_rate": 0.00974,
               "value_mean": 0.807, "value_sigma": 0.155,
               "cpk": 1.485, "cpk_grade": "adequate",
               "cpk_semantics": "整体标准差口径（≈Ppk），不是组内 Cpk",
               "nok_by_error": {"E-LOW": 2, "E-HIGH": 38}},
  "cross_check": {"in_db_spec": true, "limits_match_conf": true,
                  "db_equipment_id": "SPMT01/…/ARU626FAN061_MA1"},
  "label": "MQ-03 色差ΔE"
}}
```

## 五、拿到结果后的写法

- 提到点号时**同时给中文参数**（`MQ-03 色差ΔE`），否则客户听不懂 `MQ-03`。
- 说"某工序有几个点"前，先 `processes` 确认数量（PT 8 / ED 8 / OV 4 / ZT 9 /
  MQ 10 / TS 4 / RW 3 / QC 6 / SJ 3 / SS 1）。
- 报 Cpk 时写明口径（组内 Cpk / 整体 Ppk），并给出限值出处。
- `check` 不通过（任一点限值非法或与活库不一致）时，**不要**继续用该点做能力分析。
- 涉及 S1-S5 故事线时，用点号 + 涂料批次 + 设备 uid 三者对齐，不要只报点号。
