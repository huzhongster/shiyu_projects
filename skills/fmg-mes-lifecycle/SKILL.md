---
name: fmg-mes-lifecycle
description: 解释并分析 Pack_RouteProcessLifeCycle 的工步执行模型：ExecutionId、StationVisitId、StepLevel、AttemptNo、PreviousLifeCycleId 构成的父子与重试关系，识别重复进站、返修链路、卡在进行中的悬空工步，并计算真实节拍。当需要排查"同一工步跑了两遍""产品卡在某个工站""返修了几次"时使用。
entry: scripts/lifecycle.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-lifecycle/scripts/lifecycle.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 工序生命周期与过站时序分析（重复进站 / 返修链 / 悬空工步）

## 这张表怎么读

`Pack_RouteProcessLifeCycle` 是本库**唯一的工步级事实表**（50 列），一条记录 = 一个工步的一次实际执行。

| 列 | 语义 | 用法 |
|---|---|---|
| `ExecutionId` | 产品本次完整生产流程的 ID | 一次上线的全部工步共享；返修上线会换新值 |
| `StationVisitId` | 一次进站的唯一 ID | **区分同一产品多次进入同一工站**的关键，不要用 `StationCode` 去重 |
| `ParentId` / `StepLevel` / `StepKey` | 父子工步树 | `StepLevel=0` 顶层工序，`1` 一级子工步；`StepKey` 如 `PROCESS`、`POSITION_01` |
| `ProcessOrder` / `StepOrder` / `OrderTitle` | 展示排序 | `OrderTitle` 是给人看的（2.2），**不参与唯一键** |
| `AttemptNo` | 第几次执行 | 首次 1；重试/返修/重做递增 |
| `PreviousLifeCycleId` | 上一条执行 | 串成重试链 |
| `ExecutionType` | 0正常 1返修 2复测 3重做 | 与 `ReworkId` 配合 |
| `Status` | 1进行中 2已完成 3已取消 | `Status=1` 且超时 = 悬空 |
| `Result` | 真实库已完成记录为 2（表示「完成」，不是 NG） | NG 必须看业务质量表；不要按 2=NG 统计 |
| `CycleSeconds` | 自动计算时长 | 节拍分析主指标，**不要再用 EndTime-StartTime 重算** |
| `IsDeleted` + `InvalidReason`/`InvalidTime` | 复位失效 | 复位后旧记录 `IsDeleted=1`，统计时要排除 |

## 三类高频异常

### 1) 重复进站（同一 Visit 被写了两次）

```sql
SELECT ExecutionId, StationVisitId, StationCode, StepKey,
       COUNT(*) AS rows_cnt, MIN(AttemptNo) AS min_att, MAX(AttemptNo) AS max_att
FROM Pack_RouteProcessLifeCycle
WHERE StartTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY ExecutionId, StationVisitId, StationCode, StepKey
HAVING COUNT(*) > 1
ORDER BY rows_cnt DESC;
```

判定：`rows_cnt > 1` 且 `min_att = max_att` → 上位机重复提交（幂等失效）；`max_att > min_att` → 正常的重试递增。

### 2) 返修链回溯（递归 CTE）

```sql
WITH chain AS (
    SELECT Id, BatteryPackCode, StationCode, ProcessName, StepKey, AttemptNo,
           ExecutionType, Result, StartTime, PreviousLifeCycleId, 0 AS lvl
    FROM Pack_RouteProcessLifeCycle
    WHERE Id = @lifeCycleId                       -- 从最新的 NG 记录往上追
    UNION ALL
    SELECT p.Id, p.BatteryPackCode, p.StationCode, p.ProcessName, p.StepKey, p.AttemptNo,
           p.ExecutionType, p.Result, p.StartTime, p.PreviousLifeCycleId, c.lvl + 1
    FROM Pack_RouteProcessLifeCycle p
    JOIN chain c ON p.Id = c.PreviousLifeCycleId
    WHERE c.lvl < 20
)
SELECT lvl, Id, StationCode, ProcessName, StepKey, AttemptNo, ExecutionType, Result, StartTime
FROM chain ORDER BY lvl DESC;
```

### 3) 悬空工步（进行中超过 4 小时）

```sql
SELECT BatteryPackCode, StationCode, ProcessName, StepKey, AttemptNo, StartTime,
       DATEDIFF(MINUTE, StartTime, GETDATE()) AS stuck_min
FROM Pack_RouteProcessLifeCycle
WHERE Status = 1 AND IsDeleted = 0
  AND StartTime < DATEADD(HOUR, -4, GETDATE())
ORDER BY stuck_min DESC;
```

悬空通常是 PLC 出站信号丢失 / MES 出站接口异常。对策：查同期 `LOG_StationCrossPushLog` 该包的出站记录，再决定复位（`InvalidReason` 留痕）还是补录。

## 真实节拍（排除等待与返修）

```sql
SELECT StationCode,
       COUNT(*) AS 执行次数,
       COUNT(DISTINCT StationVisitId) AS 实际进站,
       AVG(CycleSeconds) AS 平均CT,
       MAX(CycleSeconds) AS 最大CT,
       SUM(ISNULL(NGCount, 0)) AS NG次数,
       SUM(CASE WHEN AttemptNo > 1 THEN 1 ELSE 0 END) AS 重试次数
FROM Pack_RouteProcessLifeCycle
WHERE StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
  AND StepLevel = 0 AND IsDeleted = 0
GROUP BY StationCode
ORDER BY 平均CT DESC;
```

**两个口径陷阱**：
- 子工步（`StepLevel=1`）的 `CycleSeconds` 之和会大于父工序，一起 AVG 会拉低节拍。算工站节拍只取 `StepLevel=0`。
- 返修记录（`ExecutionType=1`）时长通常远高于正常，做能力分析要单独分组。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-lifecycle/scripts/lifecycle.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 重复过站 | `dupes` 命中同一包同一工步多条 | 重要 | 1) 保留业务时间最早一条，其余置 IsDeleted=1；2) 查是否为人工手动过站 | 工艺 | 24 小时内 |
| 工步未闭环（只进不出） | `dangling --hours 2` 命中 | 重要 | 现场确认在制品实际位置：在机未完成 → 等待；已流走 → 补离开记录 | 生产 | 24 小时内 |
| 节拍为负 | `stats` 出现负数工时 | 提示 | 设备时钟不同步，配对 `fmg-mes-data-audit trace` 一起确认 | IT | 记入周报 |
| StepLevel 混用 | 同一路线出现两种层级编码 | 提示 | 统一层级口径后重跑，历史数据不回改，只做映射 | 数据管理员 | 记入周报 |
| 主档有、生命周期无 | `chain` 补不出完整链 | 阻断 | 该包不能出货，按追溯断链处理并逐工步补采 | 质量 + 工艺 | 立即 |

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

> 本技能另有专项排查：见上文「三类高频异常」，两者结论冲突时以本节分级为准。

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

## 与过站表的关系

`Pack_StationCrossInfo` 是**进站/出站事件**（一进一出可能拆两条：`Type=1`、`Type=2`），生命周期是**工步执行**。两者用 `BatteryPackCode + StationCode + 时间窗` 对齐：

```sql
SELECT c.BatteryPackCode, c.StationCode, c.InBoundTime, c.OutBoundTime,
       DATEDIFF(SECOND, c.InBoundTime, c.OutBoundTime) AS cross_sec,
       SUM(l.CycleSeconds) AS step_sec_sum
FROM Pack_StationCrossInfo c
LEFT JOIN Pack_RouteProcessLifeCycle l
       ON l.BatteryPackCode = c.BatteryPackCode AND l.StationCode = c.StationCode
      AND l.StartTime >= c.InBoundTime AND l.StartTime <= ISNULL(c.OutBoundTime, GETDATE())
      AND l.IsDeleted = 0
WHERE c.InBoundTime >= '2026-11-20' AND c.IsDeleted = 0
GROUP BY c.BatteryPackCode, c.StationCode, c.InBoundTime, c.OutBoundTime
HAVING SUM(l.CycleSeconds) > DATEDIFF(SECOND, c.InBoundTime, c.OutBoundTime) * 1.1;
```

差额大说明工步时长被重复累加或过站时间没打准；`step_sec_sum` 远小于 `cross_sec` 说明等待时间（换台车、等 AGV）没被工步覆盖。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

