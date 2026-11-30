---
name: fmg-mes-integration
description: 基于 5 张 LOG 表、2 张模组 MES 日志表与 BH 追溯上报表，统计产线 MES 与厂级 MES / ERP / AGV / 客户系统之间各接口的成功率、重试次数、积压量与错误码分布，定位推送失败与数据不一致的根因。当出现"厂级 MES 看不到数据""工单下不来""AGV 不叫料""客户查不到追溯"时使用。
entry: scripts/integration.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-integration/scripts/integration.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 接口健康度监控（报工 / 工单 / 进出站 / 叫料 / BH 上报）

## 六条对外链路

| 链路 | 表 | 方向 | 关键列 |
|---|---|---|---|
| 工序报工 | `LOG_ProcessReportPushLog` | 产线 MES → 厂级 MES `pushProcessReport` | `SourceEventId`、`ProductSn`、`PushStatus`、`ResponseCode`、`RetryCount`、`FirstPushTime`/`LastPushTime` |
| 工单接收 | `LOG_WorkOrderReceiveLog` | 厂级 ERP → 产线 MES | `InterfaceType`、`HandleStatus`、`TotalCount`/`SuccessCount`/`FailCount`、`Message` |
| 进出站推送 | `LOG_StationCrossPushLog` | 产线 → 第三方 | `Direction`、`PushStatus`、`RequestBody`/`ResponseBody`、`RequestTime` |
| AGV 叫料 | `LOG_TransportRequestPushLog` | 产线 → AGV 调度 | `RequestId`、`PickAgvCode`、`RobotTaskCode`、`PushStatus`、`RetryCount` |
| BH 追溯上报 | `Factory_BhTraceLog` | 产线 → 客户 BH | `PackCode`、`PushUrl`、`IsSuccess`、`PushCount`、`Response` |
| 电芯数据拉取 | `Module_MesCellFetchLog` / `Module_MesUploadLog` | 双向 | `cell_barcode`、`is_success`、`elapsed_ms`、`upsert_type` |

共性：**这些表都没有 `IsDeleted`**，不要去加；`RequestBody`/`ResponseBody` 是 `text`，先 `LEN()` 再取。

## 成功率总览

```sql
DECLARE @from datetime = DATEADD(DAY, -1, GETDATE());

SELECT '报工' AS 接口, COUNT(*) AS 总数,
       SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END) AS 成功,
       CAST(100.0 * SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS decimal(5,2)) AS 成功率,
       MAX(RetryCount) AS 最大重试
FROM LOG_ProcessReportPushLog WHERE FirstPushTime >= @from
UNION ALL
SELECT '进出站', COUNT(*), SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END),
       CAST(100.0 * SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS decimal(5,2)),
       NULL
FROM LOG_StationCrossPushLog WHERE RequestTime >= @from
UNION ALL
SELECT '叫料', COUNT(*), SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END),
       CAST(100.0 * SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS decimal(5,2)),
       MAX(RetryCount)
FROM LOG_TransportRequestPushLog WHERE FirstPushTime >= @from
UNION ALL
SELECT 'BH追溯', COUNT(*), SUM(CASE WHEN IsSuccess = 1 THEN 1 ELSE 0 END),
       CAST(100.0 * SUM(CASE WHEN IsSuccess = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS decimal(5,2)),
       MAX(PushCount)
FROM Factory_BhTraceLog WHERE PushTime >= @from;
```

`PushStatus`/`HandleStatus` 的取值语义未写进注释。执行前先：

```sql
SELECT PushStatus, COUNT(*) FROM LOG_ProcessReportPushLog GROUP BY PushStatus;
```

若只有 0/1 则 `1=成功`；若有别的取值（如 2=处理中），条件要改成 `IN (...)`。

## 错误码分布（先看错误码，不要先看报文）

```sql
SELECT ResponseCode, LEFT(ErrorMessage, 200) AS 错误摘要, COUNT(*) AS 次数,
       MIN(FirstPushTime) AS 首次, MAX(LastPushTime) AS 末次
FROM LOG_ProcessReportPushLog
WHERE PushStatus <> 1 AND FirstPushTime >= DATEADD(DAY, -7, GETDATE())
GROUP BY ResponseCode, LEFT(ErrorMessage, 200)
ORDER BY 次数 DESC;
```

同一错误码集中在某个时间段 = 对端服务抖动；分散且长期存在 = 报文格式/字段缺失。

## 积压与重试风暴

```sql
 SELECT SourceEventId, WorkOrderCode, ProductSn, PushStatus, RetryCount,
       DATEDIFF(MINUTE, FirstPushTime, GETDATE()) AS 积压分钟,
       LEFT(ErrorMessage, 200) AS 错误
FROM LOG_ProcessReportPushLog
WHERE PushStatus <> 1 AND RetryCount >= 3
ORDER BY 积压分钟 DESC;
```

`RetryCount` 持续涨而 `LastPushTime` 不动 = 重试线程挂了，不是对端拒收。

## 数据不一致的三步排查

"厂级 MES 没有这条报工"，按顺序：

1. **本地有没有报工**：`Pack_RouteProcessLifeCycle` 该 `BatteryPackCode` 是否有完成记录。没有 → 问题在本地产线，不在接口。
2. **有没有生成推送日志**：`LOG_ProcessReportPushLog WHERE ProductSn = @code`。没有 → 推送没触发（事件监听/事务未提交）。
3. **推送是否成功**：`PushStatus` + `ResponseBody`。失败 → 看对端返回；成功但对端说没有 → 对端落库失败或 key 不一致。

```sql
DECLARE @code nvarchar(100) = N'PK2611000123';
SELECT '本地工步' AS 环节, COUNT(*) AS 记录数 FROM Pack_RouteProcessLifeCycle WHERE BatteryPackCode = @code AND IsDeleted = 0
UNION ALL SELECT '推送日志', COUNT(*) FROM LOG_ProcessReportPushLog WHERE ProductSn = @code
UNION ALL SELECT '推送成功', COUNT(*) FROM LOG_ProcessReportPushLog WHERE ProductSn = @code AND PushStatus = 1
UNION ALL SELECT 'BH上报', COUNT(*) FROM Factory_BhTraceLog WHERE PackCode = @code
UNION ALL SELECT 'BH成功', COUNT(*) FROM Factory_BhTraceLog WHERE PackCode = @code AND IsSuccess = 1;
```

这一条 SQL 就是接口类工单的**第一诊断**，一条就能定位断在哪一段。

## 电芯数据拉取性能

```sql
SELECT CAST(fetch_time AS date) AS 日期,
       COUNT(*) AS 拉取次数,
       SUM(CASE WHEN is_success = 1 THEN 1 ELSE 0 END) AS 成功,
       AVG(elapsed_ms) AS 平均耗时ms,
       MAX(elapsed_ms) AS 最慢ms
FROM Module_MesCellFetchLog
WHERE fetch_time >= DATEADD(DAY, -7, GETDATE())
GROUP BY CAST(fetch_time AS date)
ORDER BY 日期;
```

`elapsed_ms` 的 P95 超过 3000 就是联调隐患（现场表现为扫码后等电芯数据超时）。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-integration/scripts/integration.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 接口成功率跌破阈值 | `health` 低于 99%（关键接口 99.9%） | 阻断 | 1) 先看错误码分布；2) 系统性失败就暂停推送并通知对端；3) 恢复后补推并核对条数 | IT | 立即 |
| 错误码高度集中 | `errors --top` 单一错误码占比超过 50% | 重要 | 定点修对端接口，不要全局重试（会放大故障） | IT | 24 小时内 |
| 积压与重试风暴 | `latency` 与失败条数同时陡增 | 重要 | 限流并暂停自动重试，通知对端后再开 | IT | 24 小时内 |
| 接口成功但数据不一致 | `diagnose` 对账条数不符 | 重要 | 以落库为准做对账，差异包码逐条补推 | IT + 数据管理员 | 24 小时内 |
| 拉取耗时超 SLA | `latency` P95 超过约定值 | 提示 | 对端加索引或分页拉取，记录到接口台账 | IT | 记入周报 |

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

> 本技能另有专项排查：见上文「数据不一致的三步排查」，两者结论冲突时以本节分级为准。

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

1. 接口健康度表（接口 / 总数 / 成功率 / 最大重试 / P95 耗时）。
2. 失败 Top5 错误码 + 时间聚集性判断。
3. 单件诊断（断在哪一段）。
4. 结论区分三种归因：**对端拒收 / 本地未触发 / 重试线程失效**，处置动作完全不同。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

