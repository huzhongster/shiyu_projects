---
name: jac-data-quality
description: 江淮尊界 S800 POC 数据质量闸门。在开始任何 SPC、异常判定、根因分析、良率统计、预测维护之前，先用它做跨存储一致性体检（MySQL / InfluxDB / Neo4j / 元数据字典共 14 项），逐项给出 pass / warn / fail 与影响面；出现 fail 时下游分析必须拒绝执行，不得带病出数。
license: internal-poc
compatibility: 需要 MySQL 8.0(jac_poc_mes) + InfluxDB 2.1(poc_ts) + Neo4j 5 + dict/ 与 conf/ 字典文件齐全
allowed-tools: mes_sql ts_query graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: cross-store
  version: "1.0"
  owner: jac-poc
---

# jac-data-quality

数据质量闸门。**先跑闸门，再出数**——这个 POC 里有几处"看起来对其实错"的数据陷阱，
每一处都已经变成可执行的断言。

## 一、闸门怎么用

```bash
# 完整体检（FAIL 时退出码 1，便于 CI/脚本串联）
python scripts/main.py gate --json

# 只告警不阻断（探索期用）
python scripts/main.py gate --no-strict --json

# 看检查项清单与阻断等级
python scripts/main.py list --json

# 只看某一项
python scripts/main.py gate --only dual_projection --json
```

返回信封（**两种形状，别搞混**）：

```json
// ① 放行：ok=true，报告在 data 里
{"ok": true, "data": {
  "status": "pass|warn",
  "downstream_allowed": true,
  "n_pass": 12, "n_warn": 2, "n_fail": 0,
  "checks": [{"id": "...", "name": "...", "status": "pass",
              "blocking": true, "detail": {...}, "impact": "..."}],
  "blocking_failures": [],
  "remedy": []
}}

// ② 拦截：ok=false，报告在 report 里（不在 data 里！），退出码 1
{"ok": false, "kind": "gate_failed",
 "error": "数据质量闸门未通过：1 个阻断项失败 [...]",
 "hint": "先按 report.remedy 修复数据，再重跑 gate...",
 "report": {"status": "fail", "downstream_allowed": false, "checks": [...],
            "blocking_failures": [...], "remedy": ["dual_projection: ..."]}}
```

> **`downstream_allowed == false` 时，任何分析类技能必须停下来。**
> 不允许"先出个大概数，回头再修数据"。

`status` 与 `downstream_allowed` 的口径：只有**阻断项**（★）失败才 `status=fail`；
非阻断项失败或告警降级为 `warn`，此时 `downstream_allowed` 仍为 `true`。
健康 POC 的基线是 **12 pass / 2 warn / 0 fail**（`snapshot_duplication` 与
`curve_feature_bias` 永远 warn —— 它们是"已知局限"，不是故障）。

## 二、14 项检查（★ = 阻断项）

| id | 检查 | 口径 |
|---|---|---|
| ★ `mysql_tables` | 19 张业务表齐全 | `information_schema` |
| ★ `tightening_count` | 拧紧记录 230,048 条 | MySQL 单表 |
| ★ `dual_projection` | Influx 时序投影与 MySQL **数量相等** | 相等，**不是相加** |
| `influx_param_placement` | 11 个 `param_code` 各自住在哪个 measurement | `P-TMT` 只在 `mes_env_metric` |
| `graph_scale` | 9 标签 / 4478 节点 / 4508 关系 | 与基线比对 |
| ★ `graph_semantics` | `PRODUCED_BY` = Batch→Supplier；`SUPPLIED_BY` = Material→Supplier | 方向必须对 |
| ★ `point_catalog` | 字典 56 点 = `mes_process_route` 56 点 = 图谱 `Point` 56 点 | 三方**集合相等** |
| ★ `spec_limits_integrity` | 每点 `lsl < target < usl`，且与 `mes_process_route` 完全一致 | 规格限唯一来源 |
| `snapshot_duplication` | `mes_equipment_health` 1264/16 = 79 快照；`mes_supplier_profile` 42/14 = 3 | 无唯一键，必须去重 |
| `curve_feature_bias` | `mes_curve_feature` 只保留 ~20% 的 OK 曲线、100% 的 NOK 曲线 | 不能算"曲线合格率" |
| ★ `defect_code_domain` | 缺陷码 ⊆ 字典 6 个值（无 `D-SLIP`） | 手敲 IN 列表会漏 |
| `tightening_enum_domain` | `status_code` / `error_code` ⊆ 字典 | 只允许 OK/NOK |
| ★ `vin_referential` | 拧紧记录里的 VIN 全部能在 `mes_vehicle` 找到 | 0 孤儿 |
| `dictionary_fingerprint` | 6 个字典的 sha256 与 `.sha256` 文件一致 | 手工改动会 drift |

## 三、这 14 项背后的真实陷阱

1. **双投影**：`tightening_result` 在 MySQL 与 Influx 各有一份 230,048 条。
   相加得 460,096 是**本项目最容易犯的错**，闸门直接断言"相等"。
2. **快照重复**：`mes_equipment_health` 与 `mes_supplier_profile` 没有唯一键，
   同一实体有 79 / 3 份快照。直接 `AVG(health_score)` 会被重复计数污染。
3. **OK 曲线抽样**：`mes_curve_feature` 对 OK 记录只保留 20.085%，
   对 NOK 记录 100% 保留。用它算"曲线合格率"必然得到 ~20% 的假结论。
4. **缺陷码域**：库里只有 6 个码（`D-ANG / D-HIGH / D-LOW / D-PT / D-SEAL / D-WD`），
   **没有 `D-SLIP`**。手敲字符串会写出永假的过滤条件。
5. **规格限来源**：必须来自 `mes_process_route`（→ `conf/jac_spec_limits.json`），
   **严禁**用样本均值 ±3σ 反推——那会把工序自身波动当成规格。
6. **`P-TMT` 同名两义**：`mes_tool_metric` 里是拧紧扭矩，`mes_env_metric` 里是环境温度。

## 四、拿到结果后的写法

- 必须把 `status` 与 `downstream_allowed` 一起报出来，不能只说"数据没问题"。
- 有 `warn` 时，在结论里带上**影响面**（例如"良率分母需按 79 个生产日计算"）。
- 有 `fail` 时，明确指出"哪些结论不能给"，而不是给一个带风险的数。
