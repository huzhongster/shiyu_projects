---
name: fmg-mes-ddl-impact
description: 在改动 MES 表结构前评估影响面：哪些事实表引用了该业务键、哪些 LOG 表把字段冻结进了 JSON、哪些上位机按列名直写、是否需要同步发布上位机版本（SYS_ApplicationRelease），并生成可回滚的迁移脚本骨架。当需要加字段、改类型、改长度、拆表或下线字段时使用。
entry: scripts/ddl_impact.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-ddl-impact/scripts/ddl_impact.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 表结构变更影响分析 / 迁移脚本 / 上位机发布

## 先跑影响面

```bash
$PY $MES impact Pack_BatteryPackInfo
```

输出两部分：**下游引用本表的表**（改字段会波及）与**本表引用的主数据表**。`BatteryPackCode`、`ModuleBarcode`、`WorkOrderCode` 这三类业务键的下游表通常 20+ 张，改它们的类型/长度必须全链路评估。

## 本库改表的四个特殊风险

### 1) LOG 表把报文冻进 JSON

`LOG_ProcessReportPushLog.RequestBody`、`LOG_StationCrossPushLog.RequestBody`、`Factory_BhTraceLog.Payload` 存的是**当时的完整 JSON**。改字段不影响这些历史 JSON 的存储，但**解析代码会崩**：

```sql
-- 报文里含该字段的历史记录量（决定要不要写兼容解析）
SELECT COUNT(*) AS 报文条数
FROM LOG_ProcessReportPushLog
WHERE RequestBody LIKE '%BatteryPackCode%'
  AND FirstPushTime >= DATEADD(DAY, -90, GETDATE());
```

### 2) 上位机按列名直写

产线 MES 与上位机（`Pack_StationParam` 下发的设备）之间有列名耦合。**改列名 = 上位机写不进数据**，必须同时发版：

```sql
-- 当前在用的上位机版本
SELECT ApplicationCode, VersionNo, MinSupportedVersion, IsMandatory, PublishedAt
FROM SYS_ApplicationRelease
WHERE PublishStatus = 1 AND IsDeleted = 0
ORDER BY ApplicationCode, PublishedAt DESC;
```

发版流程：升 `VersionNo` → 上传 ZIP 与 `Sha256` → 设 `MinSupportedVersion`（旧版本低于它必须强升）→ `PublishStatus = 1` → 现场更新。

### 3) 打印模板字段绑定

`Print_TemplateDraft.document_json` 绑的是字段名。改字段名要同步改模板并**发布新版本**（只改草稿不生效）：

```sql
SELECT t.template_code, t.id,
       CASE WHEN d.document_json LIKE '%BatteryPackCode%' THEN '绑定该字段' ELSE '' END AS 绑定情况
FROM Print_Template t
LEFT JOIN Print_TemplateDraft d ON d.template_id = t.id
WHERE t.deleted_at IS NULL;
```

### 4) 索引与数据量

改字段前先看数据量，决定能不能在线改：

```sql
SELECT t.name AS 表名, SUM(p.rows) AS 行数
FROM sys.tables t
JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
WHERE t.name IN ('Pack_RouteProcessLifeCycle', 'Pack_StationCrossInfo', 'Pack_TestEOL', 'Pack_BatteryScrew')
GROUP BY t.name ORDER BY 行数 DESC;
```

## 变更类型与安全做法

| 变更 | 风险 | 做法 |
|---|---|---|
| 加可空列 | 低 | `ALTER TABLE ADD [Col] nvarchar(50) NULL`；避免加 NOT NULL 无默认值 |
| 加 NOT NULL 列 | 中 | 先加可空 → 回填 → 再加约束，分三步 |
| 改长度变大 | 低 | `nvarchar(50) → nvarchar(100)` 一般安全 |
| 改长度变小 | **高** | 先查 `MAX(LEN(col))`，有超长数据会截断/报错 |
| 改类型 | **高** | 建新列 → 双写 → 回填 → 切读 → 删旧列 |
| 改列名 | **高** | 上位机/模板/报文全链路同步，必须发版 |
| 删列 | **高** | 先标记废弃（注释加 DEPRECATED），观察 1~2 个迭代再删 |

```sql
-- 改长度前必查
SELECT MAX(LEN([BatteryPackCode])) AS 最长, COUNT(*) AS 行数,
       SUM(CASE WHEN LEN([BatteryPackCode]) > 50 THEN 1 ELSE 0 END) AS 超50位
FROM Pack_BatteryPackInfo;
```

## 迁移脚本骨架（可回滚）

```sql
-- ============================================
-- 迁移：<变更说明>      版本：V2026.11.23.01
-- 影响表：<表名>        回滚脚本见文件末尾
-- ============================================
SET XACT_ABORT ON;
BEGIN TRAN;

-- 1) 前置校验：不满足就回滚退出
IF EXISTS (SELECT 1 FROM Pack_BatteryPackInfo WHERE LEN([BatteryPackCode]) > 50)
BEGIN
    RAISERROR('存在超长 BatteryPackCode，迁移中止', 16, 1);
    ROLLBACK TRAN; RETURN;
END

-- 2) 变更
ALTER TABLE [Pack_BatteryPackInfo] ADD [NewCol] nvarchar(50) NULL;
GO

-- 3) 回填（分批，每批 5000，避免长事务锁表）
WHILE 1 = 1
BEGIN
    UPDATE TOP (5000) [Pack_BatteryPackInfo]
    SET [NewCol] = '默认值'
    WHERE [NewCol] IS NULL;
    IF @@ROWCOUNT = 0 BREAK;
END
GO

-- 4) 记录
INSERT INTO Print_MigrationHistory (migration_id, applied_at)
VALUES ('V2026.11.23.01_Pack_BatteryPackInfo_NewCol', GETDATE());
GO

COMMIT TRAN;
-- ROLLBACK: ALTER TABLE [Pack_BatteryPackInfo] DROP COLUMN [NewCol];
```

`Print_MigrationHistory` 是打印库的迁移表，**不要拿它记录主库迁移**。主库若没有迁移表，先建一张：

```sql
CREATE TABLE [SYS_SchemaMigration] (
    [migration_id] nvarchar(100) NOT NULL PRIMARY KEY,
    [applied_at]   datetime2 NOT NULL DEFAULT SYSDATETIME(),
    [applied_by]   nvarchar(50) NULL,
    [note]         nvarchar(500) NULL
);
```

## 变更评审清单

1. 影响表清单（`impact` 输出）✅
2. 历史数据量 ✅
3. LOG 报文兼容性 ✅
4. 上位机是否需发版 ✅
5. 打印模板是否需重新发布 ✅
6. 回滚脚本 ✅
7. 验证 SQL（改完怎么证明没坏）✅

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-ddl-impact/scripts/ddl_impact.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 未知下游引用 | `impact` 提示「未在字典登记但字段名相同」 | 重要 | 1) 全库再搜一次关键字；2) 结论里必须标注「推断」；3) 与开发确认后再改 | IT + DBA | 24 小时内 |
| 缩短长度导致截断 | `impact` 目标列长度变短且现有数据 reten 超长 | 阻断 | 1) 先跑 `max(LEN(col))` 校验；2) 有超长就分批清洗或先扩列后迁移 | DBA | 立即 |
| 改类型精度丢失（decimal / float 互转） | `plan` 输出类型变更 | 重要 | 1) 在副本库验证最大小数位与极值；2) 通过后再上生产 | DBA | 24 小时内 |
| 迁移不可回滚 | `plan` 生成的变更没有对应回滚语句 | 重要 | 补回滚脚本（DROP / 反向 ALTER）并在预发演练一次 | DBA | 24 小时内 |
| 字典版本未升级 | 改表后 `db_schema/sql` 未同步版本号 | 提示 | 同步更新 DDL 脚本与 data_dict.json，否则后续技能全部按旧结构分析 | IT | 记入周报 |
| 大表锁表风险 | 目标表行数超过 500 万 | 阻断 | 改走在线变更工具或分批迁移，安排在非生产窗口执行 | DBA + 生产 | 立即 |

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

> 本技能另有专项排查：见上文「迁移脚本骨架（可回滚）」，两者结论冲突时以本节分级为准。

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

**不做的事**：不直接在生产库执行 DDL；不写 `DROP COLUMN`（除非用户明确确认且有备份）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

