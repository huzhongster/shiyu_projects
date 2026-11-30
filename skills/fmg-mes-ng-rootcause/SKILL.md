---
name: fmg-mes-ng-rootcause
description: 按「时间 → 工站 → 设备 → 班次/操作员 → 型号/物料批次 → 工艺参数」六层依次下钻，定位 NG 集中点，并用同包对照（NG 包 vs OK 包参数分布）验证可疑因子，输出可复现的根因假设与验证 SQL。当出现批量 NG、客诉、或良率突然下降需要定位原因时使用。
entry: scripts/ng_rootcause.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-ng-rootcause/scripts/ng_rootcause.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# NG 分层下钻与根因定位

> 脚本默认 NG 值不含 `2`：`Pack_RouteProcessLifeCycle.Result=2` 是「工步完成」，
> 不是 NG。焊接 `Pack_WeldingTest`、涂胶 `Pack_GlueData` 等 1/2 判定的表，
> 请显式传 `--ng-values 2`；拧紧 `Pack_BatteryScrew` 直接按默认 `0` 判 NG。

## 下钻顺序（从便宜到贵，不要跳步）

1. **时间**：是突变还是渐变？突变 → 换型/换批/改配置；渐变 → 磨损/漂移。
2. **工站**：NG 集中在哪个工站？集中 → 该工站设备/参数；分散 → 来料或设计。
3. **设备**：同工站多台设备只有一台异常 → 设备问题。
4. **班次/操作员**：`OperatorCode`/`OperateCode` 集中 → 人。
5. **型号/物料批次**：`BatteryPackType` + `Pack_BatteryMaterial.LotNo` 集中 → 来料。
6. **工艺参数**：NG 包与 OK 包的参数分布对比，看均值/方差差异。

## 第 1 层：时间

```sql
SELECT CAST(StartTime AS date) AS 日期, COUNT(*) AS 次数,
       SUM(CASE WHEN UPPER(TestResult) <> 'OK' THEN 1 ELSE 0 END) AS NG,
       CAST(100.0 * SUM(CASE WHEN UPPER(TestResult) <> 'OK' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS NG率
FROM Pack_TestEOL
WHERE StartTime >= DATEADD(DAY, -30, GETDATE()) AND IsDeleted = 0
GROUP BY CAST(StartTime AS date) ORDER BY 日期;
```

## 第 2 层：工站 × 设备

```sql
SELECT StationCode, EquipmentCode, Location,
       COUNT(*) AS 次数,
       SUM(CASE WHEN UPPER(TestResult) <> 'OK' THEN 1 ELSE 0 END) AS NG,
       CAST(100.0 * SUM(CASE WHEN UPPER(TestResult) <> 'OK' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS NG率
FROM Pack_TestEOL
WHERE StartTime >= '2026-11-15' AND StartTime < '2026-11-22' AND IsDeleted = 0
GROUP BY StationCode, EquipmentCode, Location
HAVING COUNT(*) >= 20
ORDER BY NG率 DESC;
```

## 第 3 层：班次与操作员

```sql
SELECT OperateCode AS 操作员,
       DATEPART(HOUR, StartTime) / 8 AS 班次,     -- 0=0-8点 1=8-16 2=16-24，按实际班制改
       COUNT(*) AS 次数,
       CAST(100.0 * SUM(CASE WHEN UPPER(TestResult) <> 'OK' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS NG率
FROM Pack_TestEOL
WHERE StartTime >= '2026-11-15' AND IsDeleted = 0
GROUP BY OperateCode, DATEPART(HOUR, StartTime) / 8
HAVING COUNT(*) >= 10
ORDER BY NG率 DESC;
```

## 第 4 层：型号 × 物料批次

```sql
SELECT p.BatteryPackType, m.LotNo, m.MaterialCode,
       COUNT(DISTINCT p.BatteryPackCode) AS 包数,
       SUM(CASE WHEN UPPER(t.TestResult) <> 'OK' THEN 1 ELSE 0 END) AS NG
FROM Pack_BatteryPackInfo p
JOIN Pack_BatteryMaterial m ON m.BatteryPackCode = p.BatteryPackCode AND m.IsDeleted = 0
LEFT JOIN Pack_TestEOL t ON t.BatteryPackCode = p.BatteryPackCode AND t.IsDeleted = 0
WHERE p.StartTime >= '2026-11-15' AND p.IsDeleted = 0
GROUP BY p.BatteryPackType, m.LotNo, m.MaterialCode
HAVING COUNT(DISTINCT p.BatteryPackCode) >= 5
ORDER BY NG DESC;
```

## 第 5 层：同包对照（最关键的一步）

把 NG 包和 OK 包在**同一工站同一参数**上的分布拉出来对比。差别不在均值而在尾部，就说明是"偶发超限"而不是"整体偏移"。

```sql
WITH cls AS (
    SELECT BatteryPackCode,
           CASE WHEN UPPER(TestResult) = 'OK' THEN 'OK' ELSE 'NG' END AS grp
    FROM Pack_TestEOL
    WHERE StartTime >= '2026-11-15' AND IsDeleted = 0
)
SELECT c.grp,
       COUNT(*) AS n,
       AVG(s.Torque) AS 扭矩均值, STDEV(s.Torque) AS 扭矩σ,
       AVG(s.Angle) AS 角度均值, STDEV(s.Angle) AS 角度σ,
       AVG(s.Electric) AS 电动量均值
FROM cls c
JOIN Pack_BatteryScrew s ON s.BatteryPackCode = c.BatteryPackCode AND s.IsDeleted = 0 AND s.ReworkStatus = 0
GROUP BY c.grp;
```

## 第 6 层：参数超限件与 NG 件的交叉

```sql
WITH bad_screw AS (
    SELECT DISTINCT BatteryPackCode
    FROM Pack_BatteryScrew
    WHERE Result = 0 AND FinishTime >= '2026-11-15' AND IsDeleted = 0
)
SELECT COUNT(*) AS 拧紧NG包数,
       SUM(CASE WHEN e.BatteryPackCode IS NOT NULL THEN 1 ELSE 0 END) AS 其中EOL也NG,
       CAST(100.0 * SUM(CASE WHEN e.BatteryPackCode IS NOT NULL THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 传导率
FROM bad_screw b
LEFT JOIN (SELECT DISTINCT BatteryPackCode FROM Pack_TestEOL
           WHERE UPPER(TestResult) <> 'OK' AND IsDeleted = 0) e
       ON e.BatteryPackCode = b.BatteryPackCode;
```

传导率高 → 上游工站是原因；传导率低 → 两个工站各自有问题，别硬串因果。

## 结论模板

| 项 | 内容 |
|---|---|
| 现象 | 时段 / NG 数 / NG 率 / 对比基线 |
| 集中点 | 工站 / 设备 / 批次 / 班次（只写有数据支撑的） |
| 可疑因子 | 参数名 + NG 组 vs OK 组的均值与 σ 差异 |
| 因果强度 | 传导率 / 相关系数 / 时间吻合度 |
| 验证动作 | 具体到"调某参数到某值，跑 50 件看 NG 率" |
| 排除项 | 已查过且无差异的因子（避免重复劳动） |

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-ng-rootcause/scripts/ng_rootcause.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 各维度都无显著因子 | `drill` / `compare` 命中的差异都在噪声范围内 | 重要 | 1) 扩大样本量与时间窗；2) 换维度（换班次 / 换设备 / 换供应商）；3) 仍无结论就如实写「未定位」 | 工艺 | 24 小时内 |
| 样本量不足 | 任一分组样本少于 30 | 提示 | 结论必须标注「推断」，不得作为停线依据 | 质量 | 记入周报 |
| 辛普森悖论（分层后趋势反转） | `conduct` 提示分层前后不一致 | 重要 | 按混杂因子（设备 / 班次 / 供应商）分层重算，以分层结果为准 | 质量 | 24 小时内 |
| 参数与 NG 无相关 | `compare` 的 p 值不显著 | 提示 | 转查人机料法环其他维度，不要强行归因到参数 | 工艺 | 记入周报 |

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

**禁止**：不要在没有任何对照数据时给出"可能是来料问题"这类无证据结论。宁可写"当前数据无法区分 A 与 B，需要补采 X"。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

