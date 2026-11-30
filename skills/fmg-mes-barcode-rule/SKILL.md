---
name: fmg-mes-barcode-rule
description: 解析与校验峰梅 Pack 线的条码体系：总成码规则（Factory_AssemblyCodeRule）、电池包编码规则（Pack_BatteryCodeRule）、日期规则（Pack_BatteryDateRule）、43 倍率法字符映射（Pack_BatteryMagnificationRule）与铭牌分段（Pack_BatteryNameplateRule）。当需要判断一条码是否合规、拆出客户零件号/日期/序列号、或核对铭牌打印内容时使用。
entry: scripts/barcode_rule.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-barcode-rule/scripts/barcode_rule.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 电池包条码 / 铭牌 / 日期编码规则解析

## 五张规则表各自管什么

| 表 | 管什么 | 关键列 |
|---|---|---|
| `Factory_AssemblyCodeRule` | 客户零件号 → 总成码规则 | `CustomerPartNo`、`X6`、`X7`（第 6/7 位含义） |
| `Pack_BatteryCodeRule` | 电池包编码分段定义 | `FactoryCode`（工厂码）、`ProductTypeCode`、`BatteryTypeCode`、`CustomerSerialNo`、`ProjectSerialNo`、`InfoCode`、`BatteryType` |
| `Pack_BatteryDateRule` | 日期段怎么拼 | `Code`、`Position`（占位）、`DatePart`（年月日/年周）、`ModelExpression`、`ProductPN` |
| `Pack_BatteryMagnificationRule` | 43 倍率法字符→值映射（43 行） | `Character`、`DefinedValue`（0~42） |
| `Pack_BatteryNameplateRule` | 铭牌文本分段 | `BatteryType`、`RuleVersion`、`PackCodePrefix`、`VWCode`、`PartCode`、`DunsCode`、`BGRCode`、`SupplierCode`、`ProjectCode`、`BGRDate`、`ProductDate`、`AddInfo`、`Separator`、`Connector`、`Separator4` |

## 43 倍率法怎么用

条码逐字符按 `Pack_BatteryMagnificationRule` 映射成 0~42 的数值，再做加权求和，用结果对 43 取模得到校验位。**映射表和校验算法都属于客户规范**，库里只有映射表，没有算法代码。

```bash
# 用兜底表快速看逐位值（0-9→0-9，A-Z 去 I/O/Q → 10 起）
$PY $MES barcode PK2611000123

# 正式校验：先把 43 行映射表导出成 CSV，再喂给脚本
# SELECT Character, DefinedValue FROM Pack_BatteryMagnificationRule ORDER BY DefinedValue;
$PY $MES barcode PK2611000123 --rule-file magni43.csv
```

脚本输出：逐位字符、逐位映射值、简单和（mod 43）、位权加权和（mod 43）、映射表缺字符告警、日期候选。

**注意**：兜底表只有 33 个字符，正式表 43 个。出现"映射表缺字符"说明该条码用了兜底表里没有的符号（如 `-`、`/`、空格），必须换成正式表再算，否则校验位必错。

## 条码合规检查（长度 + 字符集 + 日期有效性）

```sql
-- 1) 长度分布异常（同型号应等长）
SELECT BatteryPackType, LEN(BatteryPackCode) AS 长度, COUNT(*) AS 数量
FROM Pack_BatteryPackInfo
WHERE IsDeleted = 0
GROUP BY BatteryPackType, LEN(BatteryPackCode)
ORDER BY BatteryPackType, 数量 DESC;
```

```sql
-- 2) 出现规则表未定义的字符（43 倍率表里查不到的字符）
SELECT DISTINCT SUBSTRING(p.BatteryPackCode, n.n, 1) AS 字符
FROM Pack_BatteryPackInfo p
CROSS JOIN (SELECT TOP 40 ROW_NUMBER() OVER (ORDER BY (SELECT 1)) AS n FROM sys.all_objects) n
WHERE n.n <= LEN(p.BatteryPackCode)
  AND SUBSTRING(p.BatteryPackCode, n.n, 1) NOT IN (SELECT Character FROM Pack_BatteryMagnificationRule)
  AND p.IsDeleted = 0;
```

```sql
-- 3) 条码里的日期与实际上线日期偏差过大（编错日期段）
SELECT BatteryPackCode, Date AS 条码日期, CONVERT(varchar(10), StartTime, 23) AS 实际上线,
       DATEDIFF(DAY, TRY_CONVERT(date, Date), CAST(StartTime AS date)) AS 偏差天数
FROM Pack_BatteryPackInfo
WHERE IsDeleted = 0 AND TRY_CONVERT(date, Date) IS NOT NULL
  AND ABS(DATEDIFF(DAY, TRY_CONVERT(date, Date), CAST(StartTime AS date))) > 7
ORDER BY ABS(DATEDIFF(DAY, TRY_CONVERT(date, Date), CAST(StartTime AS date))) DESC;
```

`Pack_BatteryPackInfo.Date` 是 `nvarchar(50)` 存的日期字符串，比较前必须 `TRY_CONVERT`。

## 铭牌规则取哪一版

同一 `BatteryType` 可能有多版铭牌规则。取最新启用版：

```sql
WITH cur AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY BatteryType ORDER BY RuleVersion DESC, Id DESC) AS rn
    FROM Pack_BatteryNameplateRule
    WHERE IsEnabled = 1
)
SELECT * FROM cur WHERE rn = 1;
```

同一 `BatteryType` 若有两条 `IsEnabled=1` 且 `RuleVersion` 相同 → 规则重复，打印内容不确定，必须清理。

## 日期段解析

```sql
SELECT Code, Position, DatePart, ModelExpression, ProductPN
FROM Pack_BatteryDateRule
ORDER BY ProductPN, Position;
```

`Position` 表示该段在条码中的起始位（或段名），`DatePart` 决定取年/月/日/年周。**不同 `ProductPN` 的编码布局可能不同**，解析前先按 PN 取规则，不要用一套正则打天下。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-barcode-rule/scripts/barcode_rule.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 条码长度不符 | `decode <code>` 报长度与规则不一致，或 `check --csv` 长度列不齐 | 阻断 | 1) 该包暂停过站，人工扫码复核；2) 核对规则版本与供应商打码机；3) 补规则或要求重打码 | 工艺 + 供应商质量 | 立即 |
| 字符集违规（出现 O / I 等易混字符） | `decode` 提示非法字符 | 重要 | 1) 判为供应商打码问题，整批退回；2) 要求供应商换码制并出整改报告 | 供应商质量 | 24 小时内 |
| 日期段非法（未来日期或超期 90 天） | `decode` 解析出的生产日期不合理 | 重要 | 1) 核对打码机时钟（NTP）；2) 该码段全部人工复核，不放行 | 设备 + 工艺 | 24 小时内 |
| 校验位不符 | `decode` 校验位校验失败 | 阻断 | 扫码即失败，流程直接断点：按不良码处理，不收料、不过站 | 工艺 | 立即 |
| 多版本规则并存 | `rules` 显示同一码长有两条有效规则 | 重要 | 1) 指定唯一生效版本；2) 其余置为停用并留生效日期 | 工艺 | 24 小时内 |
| 铭牌规则取错版本 | `nameplate` 输出与产线实际铭牌不一致 | 提示 | 核对铭牌表版本号，确认后更新字典；未确认前禁止改标 | 数据管理员 | 记入周报 |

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

输出三段：① 条码结构拆解表（位序/含义/取值/是否合规）；② 校验位计算过程；③ 不合规点与依据的规则表记录。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

