---
name: fmg-mes-gluing
description: 解析 Pack_GlueData 的 43 列涂胶参数，按「速度-压力-胶量-比例-温控-几何」六组做分布与合格率分析，识别断胶、偏移、宽度超差、温控异常，并关联工艺路线参数限值判断是参数问题还是设备问题。当涂胶工站出现 NG 或需要优化涂胶参数时使用。
entry: scripts/gluing.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-gluing/scripts/gluing.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 涂胶工艺数据分析（速度/压力/胶量/几何）

## 43 列怎么分组

| 组 | 列 | 关注点 |
|---|---|---|
| 时间 | `GlueStartTime`、`GlueEndTime` | 单件涂胶时长，骤降 = 路径被跳过 |
| 温控 | `TemperatureControl`、`GelPortTemperature` | 胶温偏离 → 粘度变 → 胶量与宽度全偏 |
| 程序 | `ProgramCode`、`ProcessCode`、`Position` | 换程序是参数突变的头号原因 |
| 速度 | `GlueSpeedA`、`GlueSpeedB`、`GlueSpeed`、`GlueSpeedU`、`GlueSpeedL` | A/B 胶各自速度与上下限 |
| 压力 | `GluePressureA`、`GluePressureB` | 压力波动直接导致胶量波动 |
| 胶量 | `GlueAmountA`、`GlueAmountB`、`GlueVolume`、`GlueRatio` | 比例失配 = 固化不良 |
| 几何 | `GlueWidth`、`LeftMargin`、`RightMargin`、`GlueSpacing` | 宽度/边距/间距，最常用的判定项 |
| 缺陷 | `GluingPathResult`（路径）、`GelRuptureResult`（断胶）、`Result`（总判定） | 三个结果列可能不一致，要看明细 |

## 三个结果列不一致时以谁为准

`Result` 是总判定，但 `GluingPathResult` / `GelRuptureResult` 是分项。出现"分项 NG 而总判定 OK"说明判定逻辑漏了某项：

```sql
SELECT COUNT(*) AS 总数,
       SUM(CASE WHEN Result = 2 AND (GluingPathResult = 2 OR GelRuptureResult = 2) THEN 1 ELSE 0 END) AS 分项NG总判OK,
       SUM(CASE WHEN Result = 1 AND (GluingPathResult = 2 OR GelRuptureResult = 2) THEN 1 ELSE 0 END) AS 分项NG总判NG
FROM Pack_GlueData
WHERE GlueStartTime >= '2026-10-01' AND IsDeleted = 0;
```

> `Result`/`GluingPathResult`/`GelRuptureResult` 的取值语义（1/2 还是文本）先 `SELECT TOP 20` 看实际值再写条件，本库不同工站写法不统一。

## 参数-缺陷关联

```sql
SELECT
  CASE WHEN GelRuptureResult = 2 THEN '断胶' ELSE '正常' END AS 分组,
  COUNT(*) AS n,
  AVG(GlueSpeed) AS 速度, AVG(GluePressureA) AS 压力A, AVG(GlueAmountA) AS 胶量A,
  AVG(GlueWidth) AS 宽度, AVG(TemperatureControl) AS 温控, AVG(GelPortTemperature) AS 胶口温度
FROM Pack_GlueData
WHERE GlueStartTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY CASE WHEN GelRuptureResult = 2 THEN '断胶' ELSE '正常' END;
```

断胶组若 `胶口温度` 明显低、`压力A` 明显低 → 供胶/温控问题；若各项都正常 → 路径/喷嘴问题（看 `ProgramCode` 与 `Position`）。

## 边距偏移（几何问题最容易被忽略）

```sql
SELECT Position,
       COUNT(*) AS n,
       AVG(LeftMargin) AS 左均值, STDEV(LeftMargin) AS 左σ,
       AVG(RightMargin) AS 右均值, STDEV(RightMargin) AS 右σ,
       SUM(CASE WHEN LeftMargin < 0 OR RightMargin < 0 THEN 1 ELSE 0 END) AS 越界
FROM Pack_GlueData
WHERE GlueStartTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY Position
ORDER BY 越界 DESC;
```

左右边距一正一负且绝对值接近 → 整条胶线整体偏移（视觉标定或夹具定位），不是胶宽问题。

## 涂胶时长异常（路径被跳过）

```sql
SELECT BatteryPackCode, Position, ProgramCode,
       DATEDIFF(SECOND, GlueStartTime, GlueEndTime) AS 时长秒
FROM Pack_GlueData
WHERE GlueStartTime >= '2026-10-01' AND IsDeleted = 0
  AND DATEDIFF(SECOND, GlueStartTime, GlueEndTime) < 5
ORDER BY 时长秒;
```

## 限值从哪来

涂胶的 UCL/LCL 在 `Pack_RouteProcessParameter`（`ParamterMapCode` 对应参数名，`UpperControlLimit`/`LowerControlLimit`/`UOMCode`）。`Pack_GlueData` 自身**不带限值列**，所以要判断超差必须 join 配置：

```sql
SELECT g.Position, p.ParamterMapCode, p.LowerControlLimit, p.UpperControlLimit, p.UOMCode,
       AVG(CASE WHEN p.ParamterMapCode = 'GlueWidth' THEN g.GlueWidth END) AS 实测宽度均值
FROM Pack_GlueData g
CROSS JOIN Pack_RouteProcessParameter p
WHERE g.GlueStartTime >= '2026-10-01' AND g.IsDeleted = 0
  AND p.ProcessCode = g.ProcessCode AND p.ParamterMapCode = 'GlueWidth'
GROUP BY g.Position, p.ParamterMapCode, p.LowerControlLimit, p.UpperControlLimit, p.UOMCode;
```

参数名先查实际值：`SELECT DISTINCT ParamterMapCode FROM Pack_RouteProcessParameter WHERE ProcessCode = '<涂胶工序>'`，不要假设叫 `GlueWidth`。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-gluing/scripts/gluing.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 三个结果列互相冲突 | `analyze` 中 Result=OK 但 NG 标记非空 | 阻断 | 1) 按严格者为准判该包不合格；2) 隔离批次；3) 查判定逻辑写入顺序 | 工艺 | 立即 |
| 涂胶时长异常（路径被跳过） | `duration --min` 命中下限以下记录 | 阻断 | 该包返工或降级；核对程序路径点，补齐漏涂位置 | 工艺 + 设备 | 立即 |
| 边距 / 胶宽偏移超差 | `margin --csv` 超限值 | 重要 | 调整点胶参数并做首件确认，确认后批量放行 | 工艺 | 24 小时内 |
| 限值与工艺配置不符 | `limits` 输出与现行工艺卡不一致 | 重要 | 以工艺卡为准更新字典，并在下次评审时双向核对 | 工艺 + 数据管理员 | 24 小时内 |
| 胶重 / 胶宽整列缺失 | `analyze` 该列全为空 | 提示 | 按「数据缺失」处理：查采集点，禁止当成 0 参与均值 | 数据管理员 | 记入周报 |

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

> 本技能另有专项排查：见上文「涂胶时长异常（路径被跳过）」，两者结论冲突时以本节分级为准。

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

