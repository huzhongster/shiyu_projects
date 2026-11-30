---
name: fmg-mes-welding
description: 把 Pack_Welding 的焊接工艺参数（功率、离焦、速度、频率、振幅、保护气、压力）与 Pack_WeldingTest 的焊后几何检测（熔宽、熔深、凹陷、凸起、偏移）配对，定位缺陷对应的参数漂移，并关联 Pack_PoleAddressing 的极柱寻址偏差与 Pack_PoleCleaning 的清洗参数。当焊接工站出现虚焊/偏焊/外观缺陷时使用。
entry: scripts/welding.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-welding/scripts/welding.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 焊接参数与焊后检测联合分析

## 三张表的分工

| 表 | 记录什么 | 关键列 |
|---|---|---|
| `Pack_PoleAddressing` | 焊前极柱定位 | `PoleCount`、`TermZDev`（极柱 Z 向偏差）、`MesResult` |
| `Pack_PoleCleaning` | 焊前清洗 | `CleanDist`、`CleanFreq`、`CleanSpeed`、`CleanPower`、`DeviceNum` |
| `Pack_Welding` | 焊接过程参数 + 结果 | `WeldOuterPower`/`WeldInnerPower`、`WeldDefocus`/`WeldDefocusComp`、`WeldSpeed`、`WeldFreq`、`WeldAmp`、`WeldPressure`、`WeldShieldGasFlow`、`WeldNum`、`WeldType`、`Result` |
| `Pack_WeldingTest` | 焊后检测几何量 | `WeldLength_Min/Max`、`WeldWidth_Min/Max`、`WeldSunken_Min`、`WeldBulge_Max`、`WeldOffset_Max`、`Result` |

注意：`Pack_PoleCleaning` 的中文注释写的是"焊接数据"，`Pack_Welding` 也是"焊接数据"——**两张表注释相同**，靠列名区分（有 `Clean*` 的是清洗）。

## 焊接参数漂移检测（按 2 小时窗口）

```sql
SELECT DATEADD(HOUR, DATEDIFF(HOUR, 0, CreateTime) / 2 * 2, 0) AS 时段,
       COUNT(*) AS n,
       AVG(WeldOuterPower) AS 外环功率, STDEV(WeldOuterPower) AS 功率σ,
       AVG(WeldDefocus) AS 离焦, AVG(WeldSpeed) AS 速度,
       AVG(WeldShieldGasFlow) AS 保护气, AVG(WeldPressure) AS 压力,
       SUM(CASE WHEN Result = 2 THEN 1 ELSE 0 END) AS NG
FROM Pack_Welding
WHERE CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01' AND IsDeleted = 0
GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, CreateTime) / 2 * 2, 0)
ORDER BY 时段;
```

保护气流量下滑是最常见的渐变型失效；功率 σ 变大通常是镜片污染或电源不稳。

## 参数 → 缺陷映射表

| 缺陷（`Pack_WeldingTest`） | 优先排查参数 |
|---|---|
| `WeldSunken_Min` 偏大（凹陷） | `WeldOuterPower` 偏高、`WeldSpeed` 偏慢、`WeldShieldGasFlow` 不足 |
| `WeldBulge_Max` 偏大（凸起） | 功率偏高、`WeldPressure` 偏高、`WeldFreq` 不匹配 |
| `WeldOffset_Max` 偏大（偏位） | `TermZDev`（寻址偏差）、夹具定位、`WeldDefocusComp` |
| `WeldWidth_Min` 偏小（熔宽不足） | 功率偏低、速度偏快、离焦偏差 |
| `WeldLength_Min` 偏小（有效长度不足） | `WeldNum` 段数、路径程序 |

## 联表定位：NG 焊缝的参数画像

`Pack_WeldingTest` 与 `Pack_Welding` 没有直接外键，只能用 `BatteryPackCode + StationCode + Position + 时间邻近` 对齐：

```sql
WITH t AS (
    SELECT BatteryPackCode, StationCode, Position, Result,
           WeldWidth_Min, WeldSunken_Min, WeldOffset_Max, CreateTime
    FROM Pack_WeldingTest
    WHERE CreateTime >= '2026-10-01' AND IsDeleted = 0
),
w AS (
    SELECT BatteryPackCode, StationCode, Position, Result,
           WeldOuterPower, WeldSpeed, WeldShieldGasFlow, WeldDefocus, CreateTime
    FROM Pack_Welding
    WHERE CreateTime >= '2026-10-01' AND IsDeleted = 0
)
SELECT CASE WHEN t.Result = 2 THEN '焊后NG' ELSE '焊后OK' END AS 分组,
       COUNT(*) AS n,
       AVG(w.WeldOuterPower) AS 功率, AVG(w.WeldSpeed) AS 速度,
       AVG(w.WeldShieldGasFlow) AS 保护气, AVG(w.WeldDefocus) AS 离焦,
       AVG(t.WeldWidth_Min) AS 熔宽最小, AVG(t.WeldSunken_Min) AS 凹陷
FROM t
JOIN w ON w.BatteryPackCode = t.BatteryPackCode AND w.StationCode = t.StationCode
      AND w.Position = t.Position
      AND ABS(DATEDIFF(SECOND, w.CreateTime, t.CreateTime)) < 300
GROUP BY CASE WHEN t.Result = 2 THEN '焊后NG' ELSE '焊后OK' END;
```

300 秒窗口是经验值，按实际工站节拍调。窗口过大引入错配，过小丢样本。

## 清洗与寻址的前置影响

```sql
-- 寻址偏差与焊后偏位是否同向
SELECT a.BatteryPackCode, a.Position, a.TermZDev, t.WeldOffset_Max, t.Result
FROM Pack_PoleAddressing a
JOIN Pack_WeldingTest t
  ON t.BatteryPackCode = a.BatteryPackCode AND t.Position = a.Position
WHERE a.CreateTime >= '2026-10-01' AND a.IsDeleted = 0 AND t.IsDeleted = 0
ORDER BY ABS(a.TermZDev) DESC;
```

`TermZDev` 大且 `WeldOffset_Max` 也随之大 → 寻址是根因，不用去调焊接功率。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-welding/scripts/welding.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 焊接参数漂移 | `trend --csv --window` 均值/极差越界 | 重要 | 校准设备并复核漂移期内的焊点质量，必要时加做破坏性抽检 | 工艺 | 24 小时内 |
| 未配对焊缝（有焊接无测试） | `pair` 命中只出现在一侧的条码 | 重要 | 补测或补记录；未配对的焊点不能判定合格 | 工艺 | 24 小时内 |
| 参数与缺陷无关联 | `defects` 分析不显著 | 提示 | 转查材料 / 工装 / 人员，不要强行归因到焊接参数 | 工艺 | 记入周报 |
| 寻址偏移 | `address` 报焊点坐标与程序不符 | 重要 | 校正工装坐标并做首件确认，偏移会造成虚焊 | 设备 | 24 小时内 |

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

## 交付

1. 焊接参数趋势（功率/速度/保护气/离焦）+ NG 叠加。
2. 缺陷-参数对照表（分组均值差）。
3. 根因排序：寻址 > 清洗 > 焊接参数 > 夹具（按证据强度，不按猜测）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

