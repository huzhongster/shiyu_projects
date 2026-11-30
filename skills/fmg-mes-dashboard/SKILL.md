---
name: fmg-mes-dashboard
description: 按业务域（质量/产能/接口/追溯/打印）生成一份可直接交付的看板需求包：KPI 卡片定义、每张卡的取数口径与 SQL、以及自带样式的 HTML 骨架（浅色、无外链、可直接打开）。当需要给车间大屏做需求说明、给领导出指标清单、或快速搭一个静态看板原型时使用。
entry: scripts/dashboard.py
agent_created: true
---

# 生产看板需求包（KPI 卡片 + 取数 SQL + HTML 骨架）

## 五个预置域

| 域 | 看板 | 核心指标 |
|---|---|---|
| `quality` | 质量看板 | 下线包数、EOL/气密直通率、返修数、NG 工站 TOP3、复测率 |
| `oee` | 产能看板 | 下线包数、实际 UPH、瓶颈工站、平均在制时长、悬空工步 |
| `integration` | 接口健康度 | 报工/工单/进出站/BH 上报成功率、积压条数 |
| `trace` | 追溯看板 | 在制包数、卡点超 1h、无生命周期记录的包、批次缺失率 |
| `print` | 标签打印 | 当日任务数、失败数、打印机可用数、模板发布数 |

```bash
PY=python3
DASH=skills/fmg-mes-dashboard/scripts/dashboard.py

$PY $DASH --domain quality -o dashboard_quality.html
$PY $DASH --domain integration -o dashboard_api.html
$PY $DASH --domain oee -o dashboard_oee.html
```

脚本路径：`skills/fmg-mes-dashboard/scripts/dashboard.py`

生成的 HTML 是**需求包**不是实时看板：KPI 卡片显示"待取数"，下方给出可直接在 SSMS 执行的 SQL。要变实时，把 SQL 接到后端接口（见 `fmg-mes-scaffold`），前端按卡片填值即可。

## 指标定义要落到口径

做看板最大的争议不是技术，是**同一指标两个人算出不同的数**。每张卡必须写清四件事：

| 要素 | 例子 |
|---|---|
| 分子 | `UPPER(TestResult) = 'OK'` 的次数 |
| 分母 | 同一时间窗内该工站全部测试次数（含返修数据？） |
| 时间字段 | `StartTime`（开始）还是 `EndTime`（完成） |
| 过滤 | `IsDeleted = 0`、`ReworkStatus` 是否排除 |

例：直通率
- 口径 A（设备能力）：分母含返修数据 → 数值低，反映设备真实水平。
- 口径 B（交付质量）：分母只算首检 → 数值高，反映发出去的货好不好。
- **两个都对，但一份看板里只能用一个并注明**。

## 常用 KPI 的取数模板

**当日下线包数**
```sql
SELECT COUNT(*) FROM Pack_BatteryPackInfo
WHERE PackStatus = 1
  AND EndTime >= CAST(GETDATE() AS date) AND EndTime < DATEADD(DAY, 1, CAST(GETDATE() AS date))
  AND IsDeleted = 0;
```

**实际 UPH**
```sql
SELECT COUNT(*) AS 包数,
       DATEDIFF(MINUTE, MIN(EndTime), MAX(EndTime)) AS 跨度分钟,
       CAST(COUNT(*) * 60.0 / NULLIF(DATEDIFF(MINUTE, MIN(EndTime), MAX(EndTime)), 0) AS decimal(6,2)) AS UPH
FROM Pack_BatteryPackInfo
WHERE PackStatus = 1 AND EndTime >= CAST(GETDATE() AS date) AND IsDeleted = 0;
```

**NG 工站 TOP3**
```sql
SELECT TOP 3 StationCode, COUNT(*) AS NG数
FROM (
    SELECT StationCode FROM Pack_TestEOL WHERE UPPER(TestResult) <> 'OK' AND IsDeleted = 0
    UNION ALL SELECT StationCode FROM Pack_TestBoxAir WHERE UPPER(TestResult) <> 'OK' AND IsDeleted = 0
    UNION ALL SELECT StationCode FROM Pack_TestDCR WHERE UPPER(TestResult) <> 'OK' AND IsDeleted = 0
) t
WHERE 1 = 1 /* 加时间范围：见下方提醒 */
GROUP BY StationCode ORDER BY NG数 DESC;
```

**悬空工步**
```sql
SELECT COUNT(*) FROM Pack_RouteProcessLifeCycle
WHERE Status = 1 AND IsDeleted = 0 AND StartTime < DATEADD(HOUR, -4, GETDATE());
```

## 刷新频率与性能

| 域 | 建议刷新 | 注意 |
|---|---|---|
| 质量/产能 | 5 分钟 | 查当日数据，量可控 |
| 接口健康度 | 1 分钟 | LOG 表增长快，必须有时间条件 + 索引 |
| 追溯 | 30 秒 | 卡点查询走 `OutBoundTime IS NULL`，要索引 |
| 打印 | 1 分钟 | `Print_Job` 有 `status, created_at` 索引才扛得住 |

大屏刷新最忌讳**无时间条件的 COUNT(*)**——`Pack_RouteProcessLifeCycle` 单表百万级，每秒一次 COUNT 会把库拖垮。要么加时间窗，要么用定时汇总表。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-dashboard/scripts/dashboard.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 卡片数字与现场对不上 | 同一指标和现场报表差 3% 以上 | 重要 | 1) 先在页面上核对口径与时间窗；2) 确认是否含返修/复测；3) 结论里写清口径 | 数据管理员 | 24 小时内 |
| 需求包生成到错误目录 | 输出文件不在预期位置 | 提示 | 用 `-o 目标路径` 显式指定；注意脚本只写文件不建目录 | 开发 | 记入周报 |
| 领域参数非法 | 命令行报 invalid choice | 提示 | 看报错里列出的 choices，或用不带参数的方式查看可用领域 | 开发 | 当场处理 |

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

1. 指标清单表（指标 / 分子 / 分母 / 时间字段 / 过滤条件 / 刷新频率）。
2. 每张卡的 SQL。
3. HTML 骨架文件（可直接打开看版式）。
4. 一句风险提示：哪些指标依赖弃用表或语义待确认。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

