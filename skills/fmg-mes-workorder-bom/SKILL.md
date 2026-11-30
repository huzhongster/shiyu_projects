---
name: fmg-mes-workorder-bom
description: 解读厂级 ERP 下发到产线 MES 的工单（Factory_WorkOrder 及其 20 列 ERP 扩展字段）、工单类型映射（Factory_WorkOrderType）、BOM 主明细（Factory_BomMain/BomItem）、物料与产品主数据，计算工单进度、齐套情况与计划达成，并排查工单接收异常。当需要回答"这单做到哪了""为什么没开工单""物料够不够"时使用。
entry: scripts/workorder_bom.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-workorder-bom/scripts/workorder_bom.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 工单 / BOM / 物料齐套与生产进度

## 工单表的双层结构

`Factory_WorkOrder` 同时装了**产线字段**和**ERP 原样字段**：

| 列 | 来源 | 说明 |
|---|---|---|
| `OrderCode` / `WorkOrderCode` | 产线 | 本系统工单号（两者可能不同，`Pack_BatteryPackInfo.WorkOrderCode` 关联的是哪个需实测确认） |
| `ClientName`、`CustomerPartNo` | 产线/ERP | 客户与客户零件号 |
| `FId`、`FEntryId` | ERP | 金蝶/用友类 ERP 的主表 ID 与分录 ID |
| `FFMDLCPLX`、`FFMDLCS`、`FFMDLCXDM`、`FFMDLDCLX`、`FFMDLGGDM`、`FFMDLSCDZ` | ERP | 产品类型/参数/车型代码/电池类型/规格代码/生产地址（字段名是 ERP 自定义字段拼音缩写） |
| `PlanStart` / `PlanEnd` / `Planner` | 计划 | 计划起止与计划员 |
| `RequiredQty` / `ProducedQty` | 计划/回写 | 需求数与已产数 |
| `Segment` / `OrderStatus` / `OrderType` | 产线 | 段别（模组/Pack）、状态、类型 |

`FFMDL*` 这套字段名**必须看实际数据才能确定语义**，注释里没写。先：

```sql
SELECT TOP 50 FId, FEntryId, FFMDLCPLX, FFMDLCS, FFMDLCXDM, FFMDLDCLX, FFMDLGGDM, FFMDLSCDZ
FROM Factory_WorkOrder ORDER BY Id DESC;
```

对照 `Factory_WorkOrderType` 的 `CustomerPartNo`/`ProductType`/`ProductCode`/`OrderProductCode` 反推映射关系。

## 工单进度（ProducedQty 为已生产主口径，按 OrderType 对账）

**计划达成率 = 已生产数 ÷ RequiredQty**，已生产数优先 `ProducedQty`；ERP 为 0 时
回退对应 MES 源表记录数。`ProducedQty` 是 ERP 回写值，当前真实库里与 MES 记录数
逐单对得上，但历史异常中断时仍可能滞后，所以必须用 MES 记录数对账。
但 **不能用一张 `Pack_BatteryPackInfo` 算所有工单**：`Factory_WorkOrder` 混有 4 种
`OrderType`，产出落在不同表：

| OrderType | 产品 | MES 产出源 | 良品/NG |
|---|---|---|---|
| 1 | 电芯 | `Module_CellIncomingData.work_order_no` | 无 Pack 良品判定 |
| 2 | 模组 1P19S | `Module_ModuleInfo.WorkOrderNo` | 无 Pack 良品判定 |
| 3 | 模组 1P14S | `Module_ModuleInfo.WorkOrderNo` | 无 Pack 良品判定 |
| 4 | Pack | `Pack_BatteryPackInfo.WorkOrderCode` | `PackStatus`：0 生产中 / 1 完成下线 / 2 NG / 3 返修上线 |

示例：`GD26112000009-9` 是模组工单，`ProducedQty=406`，`Module_ModuleInfo` 也是
406 条；它在 `Pack_BatteryPackInfo` 里 **0 条**，所以不能用 Pack 表的 0 当成没生产。

按类型对账的骨架：

```sql
SELECT w.WorkOrderCode, w.OrderType, w.CustomerPartNo,
       w.RequiredQty, w.ProducedQty,
       CASE w.OrderType
         WHEN 1 THEN (SELECT COUNT(*) FROM Module_CellIncomingData c
                      WHERE c.work_order_no = w.WorkOrderCode AND c.IsDeleted = 0)
         WHEN 2 THEN (SELECT COUNT(*) FROM Module_ModuleInfo m
                      WHERE m.WorkOrderNo = w.WorkOrderCode AND m.IsDeleted = 0)
         WHEN 3 THEN (SELECT COUNT(*) FROM Module_ModuleInfo m
                      WHERE m.WorkOrderNo = w.WorkOrderCode AND m.IsDeleted = 0)
         WHEN 4 THEN (SELECT COUNT(*) FROM Pack_BatteryPackInfo p
                      WHERE p.WorkOrderCode = w.WorkOrderCode AND p.IsDeleted = 0)
       END AS MesQty
FROM Factory_WorkOrder w
WHERE w.IsDeleted = 0
ORDER BY w.PlanStart DESC;
```

Pack 工单再单独看 `PackStatus=1` 的良品下线数；模组/电芯没有这个判定，回答时
良品/NG 必须写「—」或「无此口径」，不能写 0。**不要把 Pack 良品数当所有工单的
达成率分子**；`GD26112000009-9` 的 406 就是模组已生产数，不是 0。

## 最后一件标记

`Pack_BatteryPackInfo.IslastOrder = 1` 表示该单最后一件。用来校验"实际下线数是否等于需求数"：

```sql
SELECT WorkOrderCode, COUNT(*) AS 包数, MAX(CAST(IslastOrder AS int)) AS 有末件标记
FROM Pack_BatteryPackInfo
WHERE IsDeleted = 0 AND WorkOrderCode IS NOT NULL
GROUP BY WorkOrderCode
HAVING MAX(CAST(IslastOrder AS int)) = 0 OR COUNT(*) <> MAX(CAST(IslastOrder AS int)) * 0 + COUNT(*);
```

简化版直接看：有末件标记但包数 < RequiredQty，或没末件标记却已停线。

## BOM 与齐套

`Factory_BomMain`（`BomCode`/`BomName`/`Version`/`IsDisable`）+ `Factory_BomItem`（`BomCode`、`MaterialCode`、`Quantity`、`CodingType`、`IsNecessary`、`fmMaterialCode`、`OperationCode`）。

`fmMaterialCode` 与 `MaterialCode` 是两套编码（`fm` 前缀表示母公司物料），**不要混用**：产线扫码用的是哪个需要实测。

```sql
-- 单包实际用料 vs BOM 标准用量
SELECT b.MaterialCode, b.MaterialName, b.Quantity AS BOM标准,
       ISNULL(SUM(m.Quantity), 0) AS 实际消耗,
       COUNT(DISTINCT m.BatteryPackCode) AS 涉及包数,
       CAST(ISNULL(SUM(m.Quantity), 0) / NULLIF(COUNT(DISTINCT m.BatteryPackCode), 0) AS decimal(10,3)) AS 单包实耗
FROM Factory_BomItem b
LEFT JOIN Pack_BatteryMaterial m ON m.MaterialCode = b.MaterialCode AND m.IsDeleted = 0
WHERE b.BomCode = @bomCode
GROUP BY b.MaterialCode, b.MaterialName, b.Quantity
ORDER BY ABS(ISNULL(SUM(m.Quantity), 0) / NULLIF(COUNT(DISTINCT m.BatteryPackCode), 0) - b.Quantity) DESC;
```

偏差大的物料 = BOM 错 或 扫码多扫/漏扫。这两种要分开查：看 `Pack_BatteryMaterial` 里该物料的 `MaterialSerialNo` 是否有重复。

## 工单接收异常

```sql
SELECT InterfaceType, HandleStatus, COUNT(*) AS 次数,
       MIN(CreateTime) AS 首次, MAX(CreateTime) AS 末次,
       SUM(ISNULL(TotalCount, 0)) AS 报文工单数,
       SUM(ISNULL(SuccessCount, 0)) AS 成功数,
       SUM(ISNULL(FailCount, 0)) AS 失败数
FROM LOG_WorkOrderReceiveLog
WHERE CreateTime >= DATEADD(DAY, -7, GETDATE())
GROUP BY InterfaceType, HandleStatus
ORDER BY 次数 DESC;
```

`HandleStatus` 取值先 `SELECT DISTINCT` 确认。失败记录的 `Message` / `ResponseBody` 是唯一线索——**`RequestBody` 是 text，可能很大，先 `LEN()` 看长度再取**：

```sql
SELECT TOP 5 Id, InterfaceType, LEN(RequestBody) AS 报文长度, LEFT(Message, 500) AS 消息
FROM LOG_WorkOrderReceiveLog
WHERE HandleStatus <> 1
ORDER BY CreateTime DESC;
```

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-workorder-bom/scripts/workorder_bom.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 超产（实际产出 > 计划） | `progress` 超出计划数量 | 重要 | 1) 停投产；2) 核对是否跨工单串号；3) 多出的包单独隔离确认归属 | 生产 | 24 小时内 |
| 零产出 | `progress` 计划 > 0 但实际为 0 | 重要 | 查是否未开工、未回传，或工单号与包码对不上 | 生产 | 24 小时内 |
| 孤儿包（不属于任何工单） | `anomaly` 命中 | 阻断 | 追溯无法归批：先冻结，再按生产时间窗回找工单 | 质量 | 立即 |
| BOM 缺项 / 用量为 0 | `bom-check` 命中 | 阻断 | 停投产，补齐 BOM 后重下发；缺项会导致漏投料 | 工艺 | 立即 |
| 工单接收异常（接收数 ≠ 下发数） | `receive` 差异非零 | 重要 | 重推工单并核对条数，差异期间按实际接收数为准 | IT | 24 小时内 |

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

> 本技能另有专项排查：见上文「工单接收异常」，两者结论冲突时以本节分级为准。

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

1. 工单进度表（需求/已建/已下线/NG/返修/完成率）。
2. 异常工单清单（无建包、完成率 < 80%、需求数与实际数不符）。
3. 齐套偏差 TOP5 物料与判定（BOM 错 / 漏扫 / 超耗）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

