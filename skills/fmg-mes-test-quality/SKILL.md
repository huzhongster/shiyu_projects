---
name: fmg-mes-test-quality
description: 汇总 Pack 线 7 张同构测试表（EOL / DCR / OCV / 容量 / 箱体气密 / 过程绝缘耐压 / 软件刷写）以及气密首检、外观、相机、称重，计算各工站直通率 FPY、返修后通过率、按型号/班次/工站的 NG 分布，并区分"正常数据/返修数据/返修后数据"。当需要出质量日报、比较测试工站稳定性、或判断某型号异常时使用。
entry: scripts/test_quality.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-test-quality/scripts/test_quality.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# Pack 线测试数据总览与直通率

## 7 张测试表是同构的

| 表 | 测什么 | 差异列 |
|---|---|---|
| `Pack_TestEOL` | 下线综合电测 | 标准 22 列 |
| `Pack_TestDCR` | 直流内阻 | 同上 |
| `Pack_TestOCV` | 电池包 OCV | 另有 `KMax`/`KMin`/`VoltageDropMin`/`VoltageDropMax`/`OCVResultA`/`OCVResultB`/`ModuleCode`/`IsRetest` |
| `Pack_TestCapacity` | 容量 | 完成时间列叫 `FinishTime`（其他表是 `EndTime`） |
| `Pack_TestBoxAir` | 箱体气密 | 多 `BindStatus`/`OperateTime` |
| `Pack_BoxAirFirstCheck` | 气密首检 | 与 `Pack_TestBoxAir` **结构一致**，靠表区分 |
| `Pack_TestProcessInsulate` | 过程绝缘耐压 | 标准 22 列 |
| `Pack_TestSoftFlashing` | 软件刷写 | 标准 22 列 |

公共列：`BatteryPackCode`、`BatteryPackType`、`TestResult`（`ok` 为通过，**大小写不统一，判定用 `UPPER(TestResult)='OK'`**）、`StartTime`/`EndTime`、`WorkOrder`、`Process`、`TestDetail`（text JSON）、`StationCode`、`EquipmentCode`、`Location`（通道 1/2/3）、`ReworkStatus`（0正常 1返修 2返修后）、`ReworkId`。

## 统一的直通率口径

```sql
WITH t AS (
    SELECT 'EOL' AS TestName, BatteryPackCode, BatteryPackType, StationCode, EquipmentCode,
           TestResult, StartTime, ReworkStatus FROM Pack_TestEOL WHERE IsDeleted = 0
    UNION ALL SELECT 'DCR', BatteryPackCode, BatteryPackType, StationCode, EquipmentCode, TestResult, StartTime, ReworkStatus FROM Pack_TestDCR WHERE IsDeleted = 0
    UNION ALL SELECT 'OCV', BatteryPackCode, BatteryPackType, StationCode, EquipmentCode, TestResult, StartTime, ReworkStatus FROM Pack_TestOCV WHERE IsDeleted = 0
    UNION ALL SELECT 'CAP', BatteryPackCode, BatteryPackType, StationCode, EquipmentCode, TestResult, StartTime, ReworkStatus FROM Pack_TestCapacity WHERE IsDeleted = 0
    UNION ALL SELECT 'AIR', BatteryPackCode, BatteryPackType, StationCode, EquipmentCode, TestResult, StartTime, ReworkStatus FROM Pack_TestBoxAir WHERE IsDeleted = 0
    UNION ALL SELECT 'INS', BatteryPackCode, BatteryPackType, StationCode, EquipmentCode, TestResult, StartTime, ReworkStatus FROM Pack_TestProcessInsulate WHERE IsDeleted = 0
    UNION ALL SELECT 'SW',  BatteryPackCode, BatteryPackType, StationCode, EquipmentCode, TestResult, StartTime, ReworkStatus FROM Pack_TestSoftFlashing WHERE IsDeleted = 0
)
SELECT TestName,
       COUNT(*) AS 总次数,
       COUNT(DISTINCT BatteryPackCode) AS 涉及包数,
       SUM(CASE WHEN UPPER(TestResult) = 'OK' THEN 1 ELSE 0 END) AS OK次数,
       CAST(100.0 * SUM(CASE WHEN UPPER(TestResult) = 'OK' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 直通率,
       SUM(CASE WHEN ReworkStatus = 1 THEN 1 ELSE 0 END) AS 返修数据,
       SUM(CASE WHEN ReworkStatus = 2 THEN 1 ELSE 0 END) AS 返修后数据
FROM t
WHERE StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
GROUP BY TestName
ORDER BY 直通率;
```

**口径提醒**
- 直通率分母是**测试次数**不是包数；同一包复测会重复计数，这是 FPY 与"最终合格率"的差别。
- `ReworkStatus=1/2` 的记录要不要算进直通率，取决于汇报口径：算 = 真实设备能力，不算 = 只看首检。必须写明。
- 首检（`Pack_BoxAirFirstCheck`）不要混进批量直通率，单列。

## 一次通过率 vs 最终合格率

```sql
WITH first_try AS (
    SELECT BatteryPackCode,
           MIN(CASE WHEN UPPER(TestResult) = 'OK' THEN 1 ELSE 0 END) AS any_ok,
           MAX(CASE WHEN UPPER(TestResult) = 'OK' THEN 1 ELSE 0 END) AS final_ok,
           COUNT(*) AS attempts
    FROM Pack_TestEOL
    WHERE StartTime >= '2026-10-01' AND StartTime < '2026-12-01' AND IsDeleted = 0
    GROUP BY BatteryPackCode
)
SELECT COUNT(*) AS 测试包数,
       SUM(any_ok) AS 一次通过,
       SUM(final_ok) AS 最终通过,
       SUM(CASE WHEN attempts > 1 THEN 1 ELSE 0 END) AS 复测包数,
       CAST(100.0 * SUM(final_ok) / COUNT(*) AS decimal(5,2)) AS 最终合格率
FROM first_try;
```

## 按型号 × 工站找薄弱点

```sql
SELECT BatteryPackType, StationCode,
       COUNT(*) AS 次数,
       CAST(100.0 * SUM(CASE WHEN UPPER(TestResult) <> 'OK' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS NG率
FROM Pack_TestEOL
WHERE StartTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY BatteryPackType, StationCode
HAVING COUNT(*) >= 10
ORDER BY NG率 DESC;
```

## TestDetail 是 JSON，别整段 LIKE

`TestDetail` 是 `text`（上限 2GB）的 JSON 文本。SQL Server 2016+ 用 `JSON_VALUE`：

```sql
SELECT BatteryPackCode,
       JSON_VALUE(TestDetail, '$.Voltage')      AS 电压,
       JSON_VALUE(TestDetail, '$.Insulation')   AS 绝缘
FROM Pack_TestEOL
WHERE ISJSON(TestDetail) = 1
  AND StartTime >= '2026-10-01';
```

**先 `SELECT TOP 5 TestDetail` 看真实结构再写路径**，不同设备厂商的键名完全不同，猜键名是最常见的错误。若 JSON 键是中文或含空格，路径写成 `'$."电压值"'`。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-test-quality/scripts/test_quality.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| FPY 口径混淆（含不含返修 / 复测） | `fpy` 与 `--rework` 结果差很多 | 重要 | 1) 明确采用哪个口径并写进报表标题；2) 对外交付统一用首次通过率 | 质量 | 24 小时内 |
| 整段 LIKE 匹配 JSON 字符串 | `json-keys` 提示某字段需 LIKE 抽取 | 提示 | 改用 JSON 函数（`JSON_VALUE`）取键，LIKE 会误命中子串 | 开发 | 记入周报 |
| 同包多次测试未取最终值 | `pack` 命中同包多条测试记录 | 重要 | 口径固定为「末次有效测试」，复测结论要能区分 | 工艺 | 24 小时内 |
| 测试项缺失 | `schema` 显示应测项有缺列/全空 | 阻断 | 补测或补齐采集，缺项批次不出货 | 质量 | 立即 |
| NG 异常集中在单站 | `ng --group StationCode` 某站占比突出 | 重要 | 联动 `fmg-mes-ng-rootcause drill` 定位，不要只看总数 | 工艺 | 24 小时内 |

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

1. 各测试工站直通率一行一工站的汇总表。
2. NG 最多的 3 个「型号×工站」组合 + 各自 `TestDetail` 里的高频失败项（若设备有落明细）。
3. 返修率与复测率，附口径说明。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

