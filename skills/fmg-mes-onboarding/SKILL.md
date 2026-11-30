---
name: fmg-mes-onboarding
description: 为刚接触峰梅 HSMES 库的工程师提供结构化上手材料：数据库全景、域划分、10 张必读表、业务术语与缩写对照（HSD/K值/DCR/EOL/FPY/BH）、三条按角色划分的学习路径（报表开发/接口联调/质量分析），并生成 Mermaid 数据地图。当需要新人培训、交接文档、或快速建立整体认知时使用。
entry: scripts/onboarding.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-onboarding/scripts/onboarding.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；`map` 输出 Mermaid 领域地图，`stats` 扫描真实技能目录统计。

# MES 数据地图与新人上手（术语表 / 三条学习路径）

## 一句话认知

这是一套**动力电池模组 + Pack 总装**的 MES 库：模组段把电芯装成模组（`Module_*`），Pack 段把模组装成电池包并做一整套测试（`Pack_*`）。所有追溯围绕两个业务键：**`ModuleBarcode`** 和 **`BatteryPackCode`**。

## 全景

| 域 | 表数 | 一句话 | 入口表 |
|---|---|---|---|
| Pack | 41 | 总装线：过站、拧紧、涂胶、焊接、7 类测试 | `Pack_BatteryPackInfo` |
| Module | 13 | 模组段：电芯来料、OCV 分档、模组绑定 | `Module_ModuleInfo`、`Module_CellIncomingData` |
| SYS | 11 | 权限：菜单/角色/按钮/组织/员工 | `SYS_Menu`、`SYS_Role` |
| Factory | 9 | 主数据：工单/BOM/物料/产品/编码规则 | `Factory_WorkOrder` |
| Print | 9 | 标签打印：模板/版本/任务/打印机 | `Print_Template`、`Print_Job` |
| LOG | 5 | 集成日志：报工/进出站/叫料/工单接收 | `LOG_ProcessReportPushLog` |
| Basic | 3 | 字典/表单配置/文件 | `Basic_DataDictionary` |

生成完整数据地图：

```bash
$PY $MES rel                 # 全部关系
$PY $MES er --prefix Pack_Test   # 某族 Mermaid ER
$PY $MES stats               # 域统计
```

## 十张必读表（按重要性）

| # | 表 | 为什么必读 |
|---|---|---|
| 1 | `Pack_BatteryPackInfo` | 包主档，所有 Pack 数据的入口 |
| 2 | `Pack_RouteProcessLifeCycle` | 唯一工步级事实表，节拍/返修/追溯都靠它 |
| 3 | `Pack_StationCrossInfo` | 过站流水，卡点分析唯一来源 |
| 4 | `Pack_BatteryScrew` | 拧紧，安全件，审核必查 |
| 5 | `Pack_TestEOL` | 下线电测，7 张同构测试表的模板 |
| 6 | `Pack_BatteryMaterial` | 物料绑定，批次召回的基础 |
| 7 | `Module_CellOcvTestData` | 电芯分档结果，模组一致性的源头 |
| 8 | `Module_ModuleMaterial` | 模组↔电芯绑定，三级追溯的中间环节 |
| 9 | `Factory_WorkOrder` | 工单，生产的起点 |
| 10 | `LOG_ProcessReportPushLog` | 报工上报，接口问题第一现场 |

## 术语表（缩写都在列注释里出现过）

| 术语 | 含义 | 落在哪 |
|---|---|---|
| **HSD** | 自放电（High Self-Discharge），按 K 值/压降率分档 | `Module_CellOcvTestData.hsd`、`Module_OcvHsdRule` |
| **K 值** | 单位时间电压降（mV/day），自放电指标 | `Module_CellIncomingData.k_value`、`Pack_TestOCV.KMax/KMin` |
| **OCV** | 开路电压 | `Pack_TestOCV`、`Module_CellOcvTestData` |
| **DCR** | 直流内阻 | `Pack_TestDCR` |
| **EOL** | 下线检测（End of Line） | `Pack_TestEOL` |
| **ACR** | 交流内阻 | `Module_CellIncomingData.acr_resistance` |
| **FPY** | 一次通过率 | 由 7 张测试表算，见 `fmg-mes-test-quality` |
| **BH** | 客户追溯系统代号 | `Factory_BhTraceLog` |
| **DM code** | DataMatrix 码 | `Pack_BatteryPackInfo.DataMatrixCode`/`DmcCode` |
| **总成码** | 客户零件号对应的整包编码 | `Factory_AssemblyCodeRule` |
| **43 倍率法** | 条码字符→数值的校验算法 | `Pack_BatteryMagnificationRule` |
| **拧紧点位** | 螺栓在包上的坐标位置 | `Pack_RouteProcessTightenPosition` |
| **首检** | 每批/每班首件的检验记录 | `Pack_BoxAirFirstCheck`、`Module_OcvFirstCheck`、`Module_FirstCheckBarcode` |

## 三条学习路径

**A. 报表开发（3 天）**
1. `Pack_BatteryPackInfo` + `Pack_TestEOL` → 写一张下线直通率报表（`fmg-mes-test-quality`）。
2. 加 `Pack_RouteProcessLifeCycle` → 做工站节拍（`fmg-mes-oee`）。
3. 加 `Pack_BatteryMaterial` → 做批次追溯（`fmg-mes-trace`）。
4. 用 `fmg-mes-dashboard` 出看板需求包。

**B. 接口联调（2 天）**
1. 读 `LOG_ProcessReportPushLog` 的 `RequestBody` → 看懂报工报文。
2. 读 `LOG_WorkOrderReceiveLog` → 看懂工单下发。
3. 跑单件诊断 SQL（`fmg-mes-integration` 的 UNION 那条）→ 学会定位断点。
4. 读 `LOG_StationCrossPushLog` → 理解进出站与第三方交互。

**C. 质量分析（3 天）**
1. 七张测试表结构与 `ReworkStatus` 口径（`fmg-mes-test-quality`）。
2. 扭矩/涂胶/焊接的参数表（`fmg-mes-tightening`、`fmg-mes-gluing`、`fmg-mes-welding`）。
3. CPK 与分层下钻（`fmg-mes-spc-cpk`、`fmg-mes-ng-rootcause`）。
4. 配方与分档规则（`fmg-mes-ocv-recipe`）。

## 五个"新手必踩"的坑

1. **用 `StationCode` 去重**统计进站次数 → 错。要用 `StationVisitId`。
2. **拿 Pack 良品数当所有工单的产量** → 错。`ProducedQty` 是已生产主口径；按
   `OrderType` 对账（电芯/模组/Pack），Pack 良品另看 `PackStatus=1`。
3. **把父子工步一起 `AVG(CycleSeconds)`** → 节拍偏低。限定 `StepLevel = 0`。
4. **`TestResult` 直接 `= 'OK'`** → 漏掉 `'ok'`。用 `UPPER()`。
5. **给日志表加 `IsDeleted = 0`** → 报"列名无效"。日志表没有该列。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-onboarding/scripts/onboarding.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 误用已弃用表 | `pitfalls` 里点名的弃用表出现在自己的 SQL 中 | 重要 | 按 `must-read` 换成现行表，旧表仅作历史查询 | 数据管理员 | 24 小时内 |
| 口径记错（含不含返修 / 复测） | 看板数字与现场差一个口径 | 重要 | 以对应 SKILL.md 的口径段为准，不确定就标注「口径待确认」 | 数据管理员 | 24 小时内 |
| 找不到表 / 字段 | `mes.py search` 搜不到 | 提示 | 换关键词再搜，或按前缀 `tables --prefix` 浏览；确实没有就登记需求 | 数据管理员 | 记入周报 |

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

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

