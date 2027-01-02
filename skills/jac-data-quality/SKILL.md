---
name: jac-data-quality
description: 江淮涂装车间 POC 数据质量闸门。在开始任何 SPC、异常判定、根因分析、良率统计、预测维护之前，先用它做跨存储一致性体检（MySQL jac_paint_mes 24 张表 / TDengine paint_ts 宽表 / Neo4j Tightening* 图谱 / 元数据字典共 15 项），核对 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、230,048 条参数记录、8 个核心字段完整率、100 台设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 10 种缺陷码枚举域；逐项给出 pass / warn / fail 与影响面，出现阻断项 fail 时下游分析必须拒绝执行，不得带病出数。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 MySQL 8.0(jac_paint_mes) + TDengine 3.4(paint_ts / paint_ts_hourly / paint_ts_daily，REST 6041) + Neo4j 5 的 Tightening* 标签（涂装 Paint* 已清理下线）+ dict/ 与 conf/ 字典文件齐全；不查旧域表；Python 3.12
allowed-tools: mes_sql ts_query graph_trace graph_overview run_skill
metadata:
  domain: jac-zunjie-s800
  store: cross-store
  version: "3.0"
  owner: jac-poc
---

# jac-data-quality

数据质量闸门。**先跑闸门，再出数**——涂装数据里有几处"看起来对其实错"的陷阱，
每一处都已经变成可执行的断言。

> 时序存储**只有 TDengine**（`paint_ts.st_equip_metric`，宽表）。
> 项目里不存在第二套时序库；本闸门的核心陷阱是**"行数"和"读数"**（见第三节第 1 条）。

## 一、闸门怎么用

```bash
# 完整体检（FAIL 时退出码 1，便于 CI/脚本串联）
python scripts/main.py gate --json

# 只告警不阻断（探索期用）
python scripts/main.py gate --no-strict --json

# 看检查项清单与阻断等级
python scripts/main.py list --json

# 只看某一项
python scripts/main.py gate --only ts_row_scale --json
```

返回信封（**两种形状，别搞混**）：

```json
// ① 放行：ok=true，报告在 data 里
{"ok": true, "data": {
  "status": "pass|warn",
  "downstream_allowed": true,
  "n_pass": 13, "n_warn": 2, "n_fail": 0,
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
            "blocking_failures": [...], "remedy": ["ts_row_scale: ..."]}}
```

> **`downstream_allowed == false` 时，任何分析类技能必须停下来。**
> 不允许"先出个大概数，回头再修数据"。

`status` 与 `downstream_allowed` 的口径：只有**阻断项**（★）失败才 `status=fail`；
非阻断项失败或告警降级为 `warn`，此时 `downstream_allowed` 仍为 `true`。

当前涂装演示库的实测基线是 **13 pass / 2 warn / 0 fail**，两个 warn 都是"已知局限"：

| warn | 为什么是 warn |
|---|---|
| `snapshot_duplication` | `mes_equipment_health` / `mes_supplier_profile` 天生无唯一键（79 / 3 份快照） |
| `curve_feature_bias` | `mes_paint_curve_feature` 只保留约 20% 的 OK 曲线 |

## 二、15 项检查（★ = 阻断项）

| id | 检查 | 口径 |
|---|---|---|
| ★ `mysql_tables` | 24 张涂装表齐全，且无旧域表 | `information_schema` |
| ★ `param_count` | 涂装参数记录 230,048 条 | MySQL 单表 |
| ★ `core_field_completeness` | 8 个核心字段完整率 ≥99.5% | `record_id/vin/point_id/equipment_id/ts/measure_value/status_code/batch_no` |
| ★ `ts_row_scale` | TDengine 宽表当前基线 100 子表 × 10,080 分钟 = 1,008,000 行（以实时查询为准） | **行数 ≠ 读数，不能相加** |
| `ts_column_coverage` | 8 个测点列的覆盖台数、2 个恒空列仍为空 | 87/93/0/89/91/91/86/0 台 |
| `graph_scale` | Neo4j 只存在 8 类 `Tightening*` 标签，规模与当前 PFMEA/逻辑图谱一致 | 发现 Paint*/旧域残留即 fail |
| ★ `graph_semantics` | 失效模式 `AFFECTS` 拧紧枪、`MITIGATED_BY` 控制措施；工序 `HAS_STATION` 工位 | 核心关系必须存在 |
| ★ `point_catalog` | 字典 56 点 = `mes_paint_process_spec` 56 点 | 涂装 PaintPoint 图谱已下线，只比较两方 |
| ★ `spec_limits_integrity` | 每点 `lsl < target < usl`，且与 `mes_paint_process_spec` 完全一致 | 规格限唯一来源 |
| `snapshot_duplication` | `mes_equipment_health` 7,900/100 = 79 快照；`mes_supplier_profile` 42/14 = 3 | 无唯一键，必须去重 |
| `curve_feature_bias` | `mes_paint_curve_feature` 只保留 ~20% OK 曲线、100% NOK 曲线 | 不能算"曲线合格率" |
| ★ `defect_code_domain` | 缺陷码 ⊆ 字典 10 个值（无 `D-SLIP`） | 手敲 IN 列表会漏 |
| `param_enum_domain` | `status_code` / `error_code` ⊆ 字典 | 只允许 OK/NOK 与 E-LOW/E-HIGH/E-DEV |
| ★ `vin_referential` | 涂装参数记录里的 VIN 全部能在 `mes_vehicle` 找到 | 0 孤儿 |
| `dictionary_fingerprint` | 6 个字典的 sha256 与 `.sha256` 文件一致 | 手工改动会 drift |

## 三、这 15 项背后的真实陷阱

1. **行数 vs 读数（最容易犯的错）**：`paint_ts.st_equip_metric` 是宽表，
   当前实测 1,008,000 行 × 8 个测点列，非空读数合计 **6,115,200**（以实时查询为准）。
   行数是"分钟数×设备数"，读数是"有值的格子数"——**两者不是可相加的量**，
   相加得 873,600 毫无意义。闸门把行数（`ts_row_scale`）和读数（`ts_column_coverage`）
   分成两项各自断言。
2. **恒空列**：`voltage_v` 在造数时就留空（0 台设备有值）；`bearing_temp_c` 是 FAN/PUMP 的合成补充列（100 台有值）。
   一旦它们突然有数据，所有"该列不可用"的结论都要重写，所以闸门盯着它们必须是 0。
3. **停机样本不是 NULL**：`run_state = 0` 的行里 `speed_rpm = 0`、
   `vib_mm_s ≈ 0.15`、`current_a ≈ 0.40`、`temp_c ≈ 35℃`，
   **只有 `unbalance_um` 为 NULL**（转速 0 测不出不平衡量）。
   把"停机行"当缺失值丢掉，会把 33.3% 的样本静默删除。
   闸门的判法是"**有这一列的设备**，运行时非空个数必须等于运行分钟数"。
4. **快照重复**：`mes_equipment_health` 与 `mes_supplier_profile` 没有唯一键，
   同一实体有 79 / 3 份快照。直接 `AVG(health_score)` 会被重复计数污染。
5. **OK 曲线抽样**：`mes_paint_curve_feature` 对 OK 记录只保留约 20%，
   对 NOK 记录 100% 保留。用它算"曲线合格率"必然得到 ~20% 的假结论。
6. **缺陷码域**：库里只有 10 个码（`D-SAG / D-COL / D-ADH / D-PRT / D-ORO /
   D-BLM / D-PIN / D-GLS / D-SEAL / D-CRA`），**没有 `D-SLIP`**。
7. **规格限来源**：必须来自 `mes_paint_process_spec`（→
   `conf/jac_spec_limits.json`），**严禁**用样本均值 ±3σ 反推。
8. **`temp_c` 同名多义**：在 TDengine 里随 `system_kind` 变化
   （烘房炉温 ~144℃ / 前处理槽液 ~37℃ / 风机绕组 ~61℃），
   全局均值是混合伪值；这与 MySQL 的涂装参数 `measure_value` 不是一回事。
9. **时间戳是 UTC 渲染**：TDengine REST 返回带 `Z` 的 UTC 字符串（本地 23:59 显示为 `15:59Z`），
   必须用 `jac_ts.td_local()/td_parse_ts()` 转换，别切字符串。
   数据覆盖范围以实时查询为准，查询窗口超出实际范围才返回空。

## 四、TDengine 侧怎么查（闸门内部用的就是这些）

```sql
-- 行数（= 100 × 1440）
SELECT COUNT(*) FROM paint_ts.st_equip_metric;

-- 每台设备多少行（缺分钟 = 采集中断）
SELECT tbname, COUNT(*) AS n FROM paint_ts.st_equip_metric GROUP BY tbname;

-- 某列覆盖多少台设备（注意：不要用 COUNT(DISTINCT tbname)）
SELECT tbname, COUNT(temp_c) AS n FROM paint_ts.st_equip_metric
 WHERE temp_c IS NOT NULL GROUP BY tbname;
```

> `COUNT(DISTINCT tbname)` 在 TDengine 里会返回**总行数**（而不是子表数），
> 不是设备数——必须 `GROUP BY tbname` 再数行。

## 五、拿到结果后的写法

- 必须把 `status` 与 `downstream_allowed` 一起报出来，不能只说"数据没问题"。
- 有 `warn` 时，在结论里带上**影响面**（例如"良率分母需按 79 个生产日计算"）。
- 有 `fail` 时，明确指出"哪些结论不能给"，而不是给一个带风险的数。
- 报点数/记录数时写清口径：56 点、230,048 条参数记录、实时查得的时序行数、
  6,115,200 个测点读数，四个数不能互相替代。

## 近期补充：归档运维数据质量检查

- 新增 `ops` 子命令：只读检查归档库 `jac_notify_outbox` 积压/失败阻断、涂装真实告警范围过滤、生产日历覆盖/非生产窗口计数、健康快照掩码元数据覆盖率。
- 该检查独立于 MES 24 表 `gate`，不改变原有闸门阻断口径；只读、不发送通知、不修改工单或日历。
