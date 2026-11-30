---
name: fmg-mes-sql-review
description: 对写好的 SQL 做静态审查，按本库真实约定检查：漏 IsDeleted 过滤、给日志表硬加 IsDeleted、事实表缺时间范围、父子工步混算节拍、多螺栓混算扭矩、TestResult 大小写、中文字面量缺 N 前缀、SELECT *、隐式连接、索引列套函数、物理删除等，输出按严重度排序的问题清单。当要上线一段查询、做代码评审、或排查慢查询前使用。
entry: scripts/sql_review.py
agent_created: true
---

# MES 库 SQL 静态审查（软删除 / 日志表 / 口径 / 性能）

## 为什么需要专门的审查器

通用 SQL linter 不知道本库的三条硬约束：① 业务表有 `IsDeleted` 软删除；② 日志表**没有** `IsDeleted`；③ 口径有陷阱（父子工步、多螺栓、TestResult 大小写）。这套规则集就是把这些年踩过的坑固化成检查项。

## 用法

```bash
PY=python3
REV=skills/fmg-mes-sql-review/scripts/sql_review.py

$PY $REV query.sql          # 审文件
cat query.sql | $PY $REV    # 管道输入
```

脚本路径：`skills/fmg-mes-sql-review/scripts/sql_review.py`

## 规则集

| 级别 | 规则 | 触发条件 | 为什么危险 |
|---|---|---|---|
| 高 | 漏软删除过滤 | 表有 `IsDeleted` 但 SQL 未出现 | 已删除/已作废记录被算进结果，报表偏大 |
| 高 | 日志表无 IsDeleted | 对 `LOG_*` 等加 `IsDeleted` | 直接报"列名无效" |
| 高 | 无条件更新 | `UPDATE`/`DELETE` 无 `WHERE` | 改全表 |
| 高 | 隐式连接 | `FROM a, b` | 漏 WHERE 即笛卡尔积 |
| 中 | 缺时间范围 | 事实表无 `StartTime`/`EndTime`/`CreateTime` 条件 | 全表扫，大表卡死 |
| 中 | 口径错误-节拍 | `AVG(CycleSeconds)` 无 `StepLevel` | 父子工步混算，节拍偏低 |
| 中 | 口径错误-扭矩 | `AVG(Torque)` 无 `ScrewBoltNo` | 多螺栓混算掩盖真实波动 |
| 中 | 大小写不一致 | `TestResult = 'ok'` | 漏计 `'OK'` |
| 中 | 缺 N 前缀 | 中文字面量未加 `N` | 非 Unicode 排序规则下丢字 |
| 中 | SELECT * | 无 `TOP` 的 `SELECT *` | 大文本列（`TestDetail` 2GB）拖垮 IO |
| 中 | 前置通配 LIKE | `LIKE '%x'` | 索引失效 |
| 中 | 索引列套函数 | `ISNULL(col,..)` / `CONVERT(...) = 常量` 在 WHERE | 索引失效 |
| 中 | NOT IN | `NOT IN (子查询)` | 子查询含 NULL 返回空集 |
| 中 | 物理删除 | `DELETE` | 断追溯链，违反软删除约定 |

## 静态审查查不出来的

必须人工确认：

1. **执行计划**：缺索引的 JOIN 键（如 `Pack_RouteProcessLifeCycle.BatteryPackCode` 是否建了索引）。
2. **数据量假设**：`TOP 100` 够不够、分页 `OFFSET` 深翻页是否可接受。
3. **业务语义**：`PackStatus = 1` 到底是"完成下线"还是别的（以注释为准）。
4. **并发**：长事务、锁升级、`NOLOCK` 用不用（本库不禁 `NOLOCK`，但报表读脏数据要评估）。
5. **时区**：`GETDATE()` 是服务器时间，跨时区部署要注意。

## 索引建议（先看现有索引再用）

```sql
SELECT t.name AS 表名, i.name AS 索引名, i.type_desc AS 类型,
       STRING_AGG(c.name, ',') WITHIN GROUP (ORDER BY ic.key_ordinal) AS 索引列
FROM sys.indexes i
JOIN sys.tables t ON t.object_id = i.object_id
JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
WHERE t.name IN ('Pack_RouteProcessLifeCycle', 'Pack_StationCrossInfo', 'Pack_TestEOL', 'Pack_BatteryScrew')
  AND ic.is_included_column = 0
GROUP BY t.name, i.name, i.type_desc
ORDER BY t.name, i.name;
```

本库最该有的索引（按查询频率）：

| 表 | 建议索引 | 原因 |
|---|---|---|
| `Pack_RouteProcessLifeCycle` | `(BatteryPackCode)`、`(StationCode, StartTime)` | 追溯与节拍都查这两个维度 |
| `Pack_StationCrossInfo` | `(BatteryPackCode)`、`(StationCode, InBoundTime)` | 追溯与卡点 |
| `Pack_TestEOL` 等 7 表 | `(BatteryPackCode)`、`(StartTime)` | 直通率与追溯 |
| `Pack_BatteryScrew` | `(BatteryPackCode)`、`(StationCode, ScrewBoltNo)` | 追溯与分组 |
| `Pack_BatteryMaterial` | `(BatteryPackCode)`、`(LotNo)` | 正反追溯 |
| `Print_Job` | `(idempotency_key)`、`(status, created_at)` | 幂等与积压查询 |

```sql
-- 生成索引脚本模板（确认后再执行，索引会拖慢写入）
CREATE NONCLUSTERED INDEX [IX_Pack_RouteProcessLifeCycle_BatteryPackCode]
ON [Pack_RouteProcessLifeCycle] ([BatteryPackCode])
INCLUDE ([StationCode], [ProcessName], [Result], [StartTime], [CycleSeconds]);
```

`INCLUDE` 覆盖查询列，避免回表。**先在生产低峰建，或 `ONLINE = ON`（企业版）**。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-sql-review/scripts/sql_review.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 审查通过但执行报错 | 静态审查无命中，实际执行失败 | 重要 | 静态审查覆盖不到语义与执行计划：拿实际执行计划再看，别把「通过」当「正确」 | 开发 | 24 小时内 |
| 读取文件编码错误 | 报 UnicodeDecodeError | 提示 | 文件另存为 UTF-8；脚本已用 utf-8-sig 兼容 BOM | 开发 | 当场处理 |
| 从 stdin 读不到内容 | 审查输出「未发现规则命中项」但明显有问题 | 提示 | 确认管道是否真的传入了 SQL，或改用 `文件路径` 参数 | 开发 | 当场处理 |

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

问题清单表（级别/规则/行号/问题/建议）+ 一句总结（有几项高危）。**不要直接改写用户 SQL**，先给问题，用户确认后再改。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

