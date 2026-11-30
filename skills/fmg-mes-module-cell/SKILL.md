---
name: fmg-mes-module-cell
description: 分析模组段链路：电芯来料检验数据（尺寸、重量、ACR、绝缘、容量、K 值）、OCV 测试与分档结果、模组与电芯的绑定关系、模组过站与工艺参数采集。当需要追某模组用了哪些电芯、算电芯来料合格率、或分析分档一致性时使用。
entry: scripts/module_cell.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-module-cell/scripts/module_cell.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 模组段：电芯来料 / OCV 分档 / 模组绑定

## 模组段的数据链

```
Module_CellIncomingData   电芯来料（尺寸/重量/ACR/绝缘/容量/K值/出货电压）
  └─ Module_CellOcvTestData    OCV 测试与分档（电压档/二次压差/HSD自放电/内阻档/最终判定）
       └─ Module_OcvRecipe       判定配方（电压上下限、衰减系数、HSD、内阻限）
       └─ Module_OcvHsdRule      HSD 分档（季节 + 天数档 + 上下限百分比）
  └─ Module_ModuleMaterial     模组↔电芯绑定（ModuleBarcode + MaterialBarcode + CellPosition）
       └─ Module_ModuleInfo         模组主档
       └─ Module_TransitRecord      模组过站流水
       └─ Module_ProcessDataCollection  工艺参数纵表（含上下限与判定，最好用的一张）
```

## 来料合格率

```sql
SELECT material_code  AS 物料,
       customer_name  AS 客户,
       COUNT(*) AS 来料数,
       SUM(CASE WHEN final_judge_status = 1 THEN 1 ELSE 0 END) AS 合格,
       CAST(100.0 * SUM(CASE WHEN final_judge_status = 1 THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 合格率,
       AVG(acr_resistance) AS ACR均值, AVG(k_value) AS K值均值, AVG(capacity_mah) AS 容量均值
FROM Module_CellIncomingData
WHERE import_time >= '2026-10-01'
GROUP BY material_code, customer_name
ORDER BY 合格率;
```

`final_judge_status` 是整型状态码，语义看列注释（本库该列注释未写全，先 `SELECT DISTINCT final_judge_status FROM ...` 确认取值的实际含义，再判定）。

## 电芯 → 模组（正查 / 反查）

```sql
-- 模组用了哪些电芯（含位置）
SELECT mm.ModuleBarcode, mm.CellPosition, mm.MaterialBarcode AS 电芯条码,
       mm.LotNo, mm.MaterialCode, mm.BindTime,
       c.voltage, c.final_judge_result, c.primary_voltage_range, c.internal_resistance
FROM Module_ModuleMaterial mm
LEFT JOIN Module_CellOcvTestData c ON c.cell_barcode = mm.MaterialBarcode
WHERE mm.ModuleBarcode = N'MD2611000001' AND mm.IsDeleted = 0
ORDER BY mm.CellPosition;
```

```sql
-- 这颗电芯进了哪个模组 / 哪个包
SELECT c.cell_barcode, mm.ModuleBarcode, mm.CellPosition, pm.BatteryPackCode
FROM Module_CellOcvTestData c
LEFT JOIN Module_ModuleMaterial mm ON mm.MaterialBarcode = c.cell_barcode AND mm.IsDeleted = 0
LEFT JOIN Pack_BatteryMaterial pm ON pm.MaterialBarcode = mm.ModuleBarcode AND pm.IsDeleted = 0
WHERE c.cell_barcode = N'CL2611000001';
```

## 分档一致性：同模组内的电芯是否同档

混档是模组一致性问题的根源。用 `primary_voltage_range` 检查：

```sql
SELECT mm.ModuleBarcode,
       COUNT(DISTINCT c.primary_voltage_range) AS 电压档种类,
       COUNT(DISTINCT c.internal_resistance_range) AS 内阻档种类,
       COUNT(*) AS 电芯数,
       STDEV(c.voltage) AS 电压σ,          -- 注意：STDEV 需要数值列，voltage 为数值型时可用
       MIN(c.voltage) AS 最低, MAX(c.voltage) AS 最高,
       MAX(c.voltage) - MIN(c.voltage) AS 压差
FROM Module_ModuleMaterial mm
JOIN Module_CellOcvTestData c ON c.cell_barcode = mm.MaterialBarcode
WHERE mm.IsDeleted = 0
GROUP BY mm.ModuleBarcode
HAVING COUNT(DISTINCT c.primary_voltage_range) > 1
ORDER BY 压差 DESC;
```

同模组出现多种档位 = 分档规则失效或人工干预，必须查。

## 工艺参数（模组段最好用的表）

`Module_ProcessDataCollection` 是**纵表**，一行一个参数，自带 `LowerLimit`/`UpperLimit`/`JudgeResult`，不需要 join 配置表：

```sql
SELECT ProcessCode, ParamCode, ParamName, Unit,
       COUNT(*) AS n,
       AVG(CAST(ParamValue AS float)) AS 均值,
       MIN(CAST(ParamValue AS float)) AS 最小,
       MAX(CAST(ParamValue AS float)) AS 最大,
       SUM(CASE WHEN JudgeResult = 2 THEN 1 ELSE 0 END) AS NG
FROM Module_ProcessDataCollection
WHERE CreateTime >= '2026-10-01'
  AND ISNUMERIC(ParamValue) = 1
GROUP BY ProcessCode, ParamCode, ParamName, Unit
ORDER BY NG DESC;
```

`ParamValue` 是字符串列（因为要兼容文本参数），做统计必须 `CAST` + `ISNUMERIC` 过滤，否则整列报错。

## 过站流水

```sql
SELECT MaterialBarcode, ProcessCode, ProcessName, EquipmentCode,
       TransitType, TransitTime, IsSuccess, ErrorCode, ErrorMessage
FROM Module_TransitRecord
WHERE MaterialBarcode = N'MD2611000001'
ORDER BY TransitTime;
```

`TransitType` 区分进站/出站（值语义看注释或 `SELECT DISTINCT`）。事件型只增不改，没有 `IsDeleted`。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-module-cell/scripts/module_cell.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 同模组混档（档位不一致的电芯成组） | `mixgrade` 命中 | 阻断 | 拆组重配，混档模组不得流入下工序 | 工艺 | 立即 |
| 来料合格率异常下降 | `incoming` 某供应商/批次明显低于基线 | 重要 | 通知供应商并加严来料抽检，必要时切换供应商 | 质量 | 24 小时内 |
| 追溯断链（电芯 → 模组 → 包） | `trace` 缺环 | 阻断 | 断链模组不出货，按编码逐级补录 | 质量 | 立即 |
| 关键参数未采集 | `params` 某参数整列为空 | 重要 | 查采集配置与设备接口；补齐前该站参数结论标注「数据缺失」 | 设备 + IT | 24 小时内 |
| 在途超时（模组停留过久） | `transit` 超过阈值 | 提示 | 现场核对在制品，避免长时间静置影响电性能 | 生产 | 记入周报 |

### 处置原则

1) **先定性**：对照上表确认级别，定不了级的按高一级处理（宁可多停一次）。
2) **再止损**：阻断级先停线 / 停发货并留证（截图 + 导出 CSV + 记住时间窗），再查原因；重要级先隔离问题批次，不影响其他工单。
3) **后固化**：24 小时内补齐「时间窗 / 涉及编码 / 判定依据 / 处置结论 / 责任人」五要素，回填异常台账，并把触发条件补进本技能的检查项，防止复发。

### 脚本失败怎么办

> 本表所有技能通用：脚本跑不动属于**工具问题**，不要当成数据问题下结论。

| 现象 | 退出码 | 判定 | 处置 |
|---|---|---|---|
| `无法连接数据库：pyodbc/pymssql 均不可用` | — | 环境缺驱动（**不是数据问题**） | `pip install -r requirements.txt`；再用 `curl '/health?deep=1'` 确认 `db.probe.ok=true` 后重跑，缺驱动时不要下任何数据结论 |
| 结果里出现 `MOCK-CODE-*` / 数值整齐等差 | 0 | 连到了 mock 库（`tools/sqlserver_mirror.py` 合成的假数据） | 只能验证链路与口径，**禁止**当过程能力/结论汇报；换真实 MES 数据源或导出真 CSV 重跑 |
| `错误：…未找到列` / 提示实际列名 | 2 | CSV 列名与预期不符 | 按提示里的真实列名重传 `--col` / `--by`；或改用 `sql` 子命令导出标准列 |
| `错误：文件不存在 / 无法读取 / 编码错误` | 2 | 路径写错，或 CSV 是 GBK 编码 | 路径加引号重试；Excel 另存为「CSV UTF-8」后重跑 |
| `错误：字典中不存在表 X` | 2 | 表名写错，或用了已弃用表 | `python skills/fmg-mes-dict/scripts/mes.py search 关键词` 查正确表名 |
| 输出 `（无数据）` / 0 行 | 0 | 时间窗内无数据，或筛选条件过严 | 先放宽时间窗跑通链路，确认有数据后再逐步收窄条件 |
| 输出全 0 / 全 `-` | 0 | 该列数据源根本没采集（不是真的 0） | 按「数据缺失」条目处置：查采集点、联系设备/IT，禁止直接当 0 值出结论 |
| `技能执行超时` | timeout | 样本量过大 | 先用 `sql` 子命令加 `TOP 1000` 抽样定位问题，再按天/按班次分批跑 |
| `技能以 1 退出` 且带 Traceback | 1 | 脚本 bug 或非预期数据格式 | 保留 stderr 原文，改用 `sql` 子命令拿 SQL 手工执行取结论，并上报 IT |

> 拿不准就先空参数跑一次本脚本，看「## 子命令」里有哪些能力。

## 环境与铁律

字典资产：`skills/fmg-mes-dict/assets/data_dict.json`（153 表 / 2862 字段，由 `tools/build_data_dict_from_db.py` 从线上库元数据生成；历史 HTML 字典为 92 表 / 1869 字段）。

```bash
PY=python3
MES=skills/fmg-mes-dict/scripts/mes.py

$PY $MES search 扭矩        # 先定位表和字段，禁止臆造列名
$PY $MES table Pack_BatteryScrew
$PY $MES cols Pack_BatteryScrew --no-audit
```

1. **列名必须来自字典**：拼任何 SQL 前先 `cols <表>` 核对；字典查不到就明说查不到，不要猜。
2. **过滤口径**：业务表统一 `IsDeleted = 0`；查询必须带时间范围；日志表（`LOG_*`、`Module_Mes*Log`、`mes_upload_log_mes_log`）没有 `IsDeleted` 列，不要硬加。
3. **SQL Server 方言**：标识符 `[col]`，字符串 `N''`，分页用 `OFFSET/FETCH`，取前 N 行用 `TOP`。
4. **不假设能连库**：默认交付「可直接执行的 SQL + 结论模板」；若用户给了 CSV 导出，用 `$PY $MES spc/oee` 做离线统计。
5. **枚举值以列注释为准**：本库大量列是整型状态码（如 `PackStatus 0:生产中 1:完成下线 2:NG 3:返修上线`），注释里写了就用注释，没写就说"语义待确认"。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

