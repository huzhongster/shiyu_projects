---
name: fmg-mes-data-audit
description: 对 MES 库做系统性的数据质量体检：孤儿码（子表有记录但主档不存在）、业务键重复、主从状态不一致、时序倒挂、空值密度、逻辑删除残留与追溯完整性，输出按严重度排序的问题清单与修复建议。当需要做数据治理、上线前验收、或客户审核要看数据完整性证据时使用。
entry: scripts/data_audit.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-data-audit/scripts/data_audit.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 跨表数据质量稽核（孤儿 / 重复 / 时序 / 空值）

## 七类稽核项

| # | 类型 | 危害 | 典型原因 |
|---|---|---|---|
| 1 | 孤儿码 | 追溯断链、报表口径漏算 | 接口先写明细后写主档，主档事务回滚 |
| 2 | 业务键重复 | 重复计数、报表翻倍 | 重推/重发/无幂等 |
| 3 | 主从状态不一致 | 看板与实际不符 | 状态回写失败 |
| 4 | 时序倒挂 | 节拍为负、统计异常 | 设备时钟不同步 |
| 5 | 空值密度 | 伪必填列 | 接口未传/前端未采集 |
| 6 | 逻辑删除残留 | 已作废数据被引用 | 复位流程未级联 |
| 7 | 追溯完整性 | 客户审核不通过 | 工步/物料/测试未全落库 |

## 1) 孤儿码（这是本库最高发的质量问题）

```sql
-- 各事实表的包码在主档里不存在
SELECT 'Pack_BatteryScrew' AS 表名, COUNT(DISTINCT s.BatteryPackCode) AS 孤儿包数
FROM Pack_BatteryScrew s
LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = s.BatteryPackCode
WHERE s.IsDeleted = 0 AND p.Id IS NULL
UNION ALL
SELECT 'Pack_TestEOL', COUNT(DISTINCT t.BatteryPackCode)
FROM Pack_TestEOL t LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = t.BatteryPackCode
WHERE t.IsDeleted = 0 AND p.Id IS NULL
UNION ALL
SELECT 'Pack_StationCrossInfo', COUNT(DISTINCT c.BatteryPackCode)
FROM Pack_StationCrossInfo c LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = c.BatteryPackCode
WHERE c.IsDeleted = 0 AND p.Id IS NULL
UNION ALL
SELECT 'Pack_RouteProcessLifeCycle', COUNT(DISTINCT l.BatteryPackCode)
FROM Pack_RouteProcessLifeCycle l LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = l.BatteryPackCode
WHERE l.IsDeleted = 0 AND p.Id IS NULL
UNION ALL
SELECT 'Pack_GlueData', COUNT(DISTINCT g.BatteryPackCode)
FROM Pack_GlueData g LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = g.BatteryPackCode
WHERE g.IsDeleted = 0 AND p.Id IS NULL;
```

> 注意：`Pack_BatteryPackInfo` 有 `IsDeleted`，孤儿判定时主档侧**不能**加 `IsDeleted = 0`——被逻辑删除的主档仍算"存在"，否则会误报。要区分"不存在"和"已删主档"。

## 2) 业务键重复

```sql
SELECT BatteryPackCode, COUNT(*) AS 条数
FROM Pack_BatteryPackInfo WHERE IsDeleted = 0
GROUP BY BatteryPackCode HAVING COUNT(*) > 1
ORDER BY 条数 DESC;
```

一张表一张表跑（`mes.py audit <表>` 会自动生成）。重点查：`Pack_BatteryPackInfo`、`Module_ModuleInfo`、`Factory_WorkOrder`、`Print_Template`。

## 3) 主从状态不一致

```sql
-- 已下线但无完成时间 / 有完成时间但状态还是生产中
SELECT PackStatus, COUNT(*) AS 条数,
       SUM(CASE WHEN EndTime IS NULL THEN 1 ELSE 0 END) AS 无完成时间,
       SUM(CASE WHEN StartTime > EndTime THEN 1 ELSE 0 END) AS 时间倒挂
FROM Pack_BatteryPackInfo WHERE IsDeleted = 0
GROUP BY PackStatus;
```

```sql
-- 有测试记录但主档仍"生产中"
SELECT COUNT(DISTINCT t.BatteryPackCode) AS 有测试记录但未下线
FROM Pack_TestEOL t
JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = t.BatteryPackCode
WHERE p.PackStatus = 0 AND t.IsDeleted = 0 AND p.IsDeleted = 0;
```

## 4) 时序倒挂

```sql
SELECT '生命周期' AS 表名, COUNT(*) AS 倒挂条数
FROM Pack_RouteProcessLifeCycle
WHERE EndTime IS NOT NULL AND EndTime < StartTime
UNION ALL
SELECT '过站', COUNT(*) FROM Pack_StationCrossInfo
WHERE OutBoundTime IS NOT NULL AND OutBoundTime < InBoundTime
UNION ALL
SELECT '测试EOL', COUNT(*) FROM Pack_TestEOL
WHERE EndTime IS NOT NULL AND EndTime < StartTime
UNION ALL
SELECT '拧紧', COUNT(*) FROM Pack_BatteryScrew
WHERE FinishTime > GETDATE();
```

最后一条查的是**未来时间**（设备时钟跑快），这是最隐蔽的时序问题。

## 5) 空值密度

用 `mes.py audit <表>` 生成整表空值统计，人工看哪几列是"伪必填"。核心必填列清单（按业务重要性）：

| 表 | 必填列 | 缺失后果 |
|---|---|---|
| `Pack_BatteryPackInfo` | `BatteryPackCode`、`WorkOrderCode`、`BatteryPackType` | 无法追溯/统计 |
| `Pack_BatteryScrew` | `BatteryPackCode`、`ScrewBoltNo`、`Torque`、`Result` | 拧紧不可追溯 |
| `Pack_BatteryMaterial` | `BatteryPackCode`、`MaterialCode`、`LotNo` | 批次召回失效 |
| `Pack_RouteProcessLifeCycle` | `BatteryPackCode`、`StationCode`、`StepKey`、`Status` | 节拍与工步追溯失效 |
| `Module_CellOcvTestData` | `cell_barcode`、`voltage`、`final_judge_result` | 电芯分档失效 |

```sql
SELECT COUNT(*) AS 总数,
       SUM(CASE WHEN LotNo IS NULL OR LotNo = '' THEN 1 ELSE 0 END) AS 批次缺失,
       CAST(100.0 * SUM(CASE WHEN LotNo IS NULL OR LotNo = '' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 缺失率
FROM Pack_BatteryMaterial
WHERE CreateTime >= DATEADD(DAY, -30, GETDATE()) AND IsDeleted = 0;
```

## 6) 逻辑删除残留

```sql
-- 已删除的物料绑定仍被主档引用
SELECT COUNT(*) AS 已删绑定仍存在
FROM Pack_BatteryMaterial m
WHERE m.IsDeleted = 1
  AND EXISTS (SELECT 1 FROM Pack_BatteryPackInfo p WHERE p.BatteryPackCode = m.BatteryPackCode AND p.IsDeleted = 0);
```

```sql
-- 失效的生命周期记录仍没有失效原因（复位流程不规范）
SELECT COUNT(*) AS 无原因失效
FROM Pack_RouteProcessLifeCycle
WHERE IsDeleted = 1 AND (InvalidReason IS NULL OR InvalidReason = '');
```

## 7) 追溯完整性（客户审核必查）

```sql
-- 已下线的包，缺哪些环节
WITH done AS (
    SELECT p.BatteryPackCode
    FROM Pack_BatteryPackInfo p
    WHERE p.PackStatus = 1 AND p.EndTime >= DATEADD(DAY, -30, GETDATE()) AND p.IsDeleted = 0
)
SELECT COUNT(*) AS 下线包数,
       SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM Pack_StationCrossInfo c WHERE c.BatteryPackCode = d.BatteryPackCode) THEN 1 ELSE 0 END) AS 缺过站,
       SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM Pack_RouteProcessLifeCycle l WHERE l.BatteryPackCode = d.BatteryPackCode) THEN 1 ELSE 0 END) AS 缺工步,
       SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM Pack_BatteryMaterial m WHERE m.BatteryPackCode = d.BatteryPackCode) THEN 1 ELSE 0 END) AS 缺物料,
       SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM Pack_TestEOL t WHERE t.BatteryPackCode = d.BatteryPackCode) THEN 1 ELSE 0 END) AS 缺EOL,
       SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM Pack_BatteryScrew s WHERE s.BatteryPackCode = d.BatteryPackCode) THEN 1 ELSE 0 END) AS 缺拧紧
FROM done d;
```

五项任一不为 0，追溯就不完整。**这是审核最容易挂的一项**，也是最该优先修的一项。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-data-audit/scripts/data_audit.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 孤儿码（明细有主档无） | `orphan` / `audit` 命中 >0；主档侧**不能**加 IsDeleted=0，否则误报 | 阻断 | 1) 按包码清单冻结发货；2) 回补主档或把明细标记作废；3) 查接口「先写明细后写主档」的事务顺序 | 数据管理员 + IT | 立即 |
| 业务键重复（同码多条） | `dup --keys BatteryPackCode` 查出 COUNT(*)>1 | 阻断 | 1) 重复码的包全部隔离，不并入统计；2) 保留业务时间最早一条，其余置 IsDeleted=1 并留证据；3) 给上游接口加幂等键（包码+工步） | 数据管理员 + IT | 24 小时内 |
| 主从状态不一致（主档完工、明细缺工步） | `audit` 的 no_steps / 状态回写比对不为 0 | 重要 | 1) 用 `sql` 子命令导出差异清单；2) 找工步缺失的站点补采；3) 核对状态回写服务日志，确认是否回滚 | 工艺工程师 + IT | 24 小时内 |
| 时序倒挂（EndTime < StartTime / 未来时间） | `trace --csv life.csv` 命中负数时长或未来时间 | 重要 | 1) 这些包的节拍与工时统计一律剔除；2) 核对设备与时序服务时钟偏差（NTP）；3) 修完时钟后重跑确认倒挂归零 | 设备 + 数据管理员 | 24 小时内 |
| 空值密度超标（伪必填列） | `nulls --csv` 某列空值率超过 5% | 重要 | 1) 先判断是「接口没传」还是「前端没采集」；2) 该列不得参与任何统计口径；3) 补采集后重跑，连续三天为空才允许停用该列 | 工艺工程师 + IT | 24 小时内 |
| 逻辑删除残留（已作废数据仍被引用） | 明细引用的主档 IsDeleted=1 | 提示 | 1) 复位/返修流程补级联作废；2) 报表加主档 IsDeleted=0 关联；3) 记入周报观察，不单独追责 | 数据管理员 | 记入周报 |
| 追溯断链（工步/物料/测试不全） | `orphan` + BOM 绑定 + 测试记录三处任一为空 | 阻断 | 1) 该批次不出货，客户审核前必须闭环；2) 按包码逐项补录；3) 出口前在 `fmg-mes-trace` 再过一遍 `gaps` | 质量 + 工艺 + IT | 立即 |
| 查询报错「无效的列名 IsDeleted」 | `LOG_*` 等日志表本身没有 IsDeleted 列 | 提示 | 删掉该表的 IsDeleted 条件后重跑——这是脚本口径问题，不是数据问题 | 数据管理员 | 当场处理 |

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

问题清单表：类型 / 表 / 数量 / 占比 / 严重度 / 根因推断 / 修复 SQL（先给 count 验证，再给 update）。**永远先给验证 SQL，不要直接给 UPDATE**。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

