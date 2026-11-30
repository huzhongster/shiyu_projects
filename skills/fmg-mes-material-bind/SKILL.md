---
name: fmg-mes-material-bind
description: 分析 Pack_BatteryMaterial、Pack_BatteryMaterialBatch、Module_ModuleMaterial 三张绑定与批次表：计算单包用料、批次消耗进度、物料有效期与剩余量、绑定/解绑异常（重复绑定、未解绑、超期上料），并核对与 BOM 的一致性。当需要回答"这批料还能用多久""哪些包用了超期料""物料为什么对不上账"时使用。
entry: scripts/material_bind.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-material-bind/scripts/material_bind.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 物料批次绑定 / 消耗 / 有效期与断料预警

## 三张表分工

| 表 | 粒度 | 关键列 |
|---|---|---|
| `Pack_BatteryMaterial` | 一包 × 一种物料 × 一个条码 | `BatteryPackCode`、`MaterialType`、`MaterialCode`、`MaterialBarcode`、`LotNo`、`Quantity`、`StationCode`、`Process`、`IsUnbind`、`MaterialSerialNo` |
| `Pack_BatteryMaterialBatch` | 一个批次 × 一个工站 | `LotNo`、`MaterialCode`、`LotCount`、`Quantity`、`DownQuantity`、`ConsumeNum`、`IsDown`、`IsRunout`、`ExpiredDate`、`IsForced` |
| `Module_ModuleMaterial` | 一模组 × 一电芯/物料 × 位置 | `ModuleBarcode`、`MaterialBarcode`、`CellPosition`、`Quantity`、`BindTime`、`UnbindTime`、`UnbindProcess` |

## 物料对不上账的三个原因

1. **重复绑定**：同一条码绑到多个包（`MaterialBarcode` 重复且未解绑）。
2. **只绑不解**：`IsUnbind = 0` 但包已下线，占用不释放，库存虚低。
3. **批次表没扣减**：`Pack_BatteryMaterial` 有消耗记录，`Pack_BatteryMaterialBatch.ConsumeNum` 没同步。

```sql
-- 1) 同一条码绑多个包
SELECT MaterialBarcode, MaterialCode, COUNT(DISTINCT BatteryPackCode) AS 包数,
       COUNT(*) AS 绑定记录数
FROM Pack_BatteryMaterial
WHERE IsDeleted = 0 AND MaterialBarcode IS NOT NULL AND MaterialBarcode <> ''
GROUP BY MaterialBarcode, MaterialCode
HAVING COUNT(DISTINCT BatteryPackCode) > 1
ORDER BY 包数 DESC;
```

```sql
-- 2) 已下线但未解绑
SELECT m.BatteryPackCode, m.MaterialCode, m.MaterialBarcode, m.LotNo, m.BindTime,
       p.EndTime, p.PackStatus
FROM Pack_BatteryMaterial m
JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = m.BatteryPackCode
WHERE m.IsDeleted = 0 AND m.IsUnbind = 0
  AND p.PackStatus IN (1, 2) AND p.EndTime IS NOT NULL;
```

```sql
-- 3) 批次消耗对不上
SELECT b.LotNo, b.MaterialCode, b.Quantity AS 上料总量, b.ConsumeNum AS 批次表已扣,
       ISNULL(x.实际绑定, 0) AS 绑定表合计
FROM Pack_BatteryMaterialBatch b
LEFT JOIN (
    SELECT LotNo, MaterialCode, SUM(ISNULL(Quantity, 0)) AS 实际绑定
    FROM Pack_BatteryMaterial WHERE IsDeleted = 0
    GROUP BY LotNo, MaterialCode
) x ON x.LotNo = b.LotNo AND x.MaterialCode = b.MaterialCode
WHERE b.IsDeleted = 0 AND ABS(ISNULL(b.ConsumeNum, 0) - ISNULL(x.实际绑定, 0)) > 0
ORDER BY ABS(ISNULL(b.ConsumeNum, 0) - ISNULL(x.实际绑定, 0)) DESC;
```

## 有效期与超期料

```sql
-- 哪些包用了过期料
SELECT p.BatteryPackCode, p.EndTime, m.MaterialCode, m.LotNo, b.ExpiredDate,
       DATEDIFF(DAY, b.ExpiredDate, m.BindTime) AS 超期天数, b.IsForced
FROM Pack_BatteryMaterial m
JOIN Pack_BatteryMaterialBatch b ON b.LotNo = m.LotNo AND b.MaterialCode = m.MaterialCode
JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = m.BatteryPackCode
WHERE m.IsDeleted = 0 AND b.ExpiredDate IS NOT NULL
  AND m.BindTime > b.ExpiredDate
ORDER BY 超期天数 DESC;
```

`IsForced = 1` 表示强制上料（已审批放行），这类也要列出来——审核看的是"有没有走强制流程"，不是"有没有超期"。

## 断料预警

```sql
SELECT LotNo, MaterialCode, MaterialName, StationCode,
       Quantity AS 上料量, DownQuantity AS 已下料, ConsumeNum AS 已消耗,
       Quantity - ISNULL(ConsumeNum, 0) AS 剩余,
       ExpiredDate,
       DATEDIFF(DAY, GETDATE(), ExpiredDate) AS 距过期天数,
       IsRunout, IsForced
FROM Pack_BatteryMaterialBatch
WHERE IsDeleted = 0 AND IsRunout = 0
ORDER BY 剩余;
```

按当前节拍换算可用工时：`剩余 / 单包用量 × 节拍`。单包用量取上面 BOM 对比里的 `单包实耗`。

## 模组段电芯位置

```sql
-- 模组内电芯位置分布（检查缺位/重位）
SELECT ModuleBarcode, COUNT(*) AS 电芯数,
       COUNT(DISTINCT CellPosition) AS 位置数,
       MIN(CellPosition) AS 最小位, MAX(CellPosition) AS 最大位
FROM Module_ModuleMaterial
WHERE IsDeleted = 0 AND MaterialType IS NOT NULL
GROUP BY ModuleBarcode
HAVING COUNT(*) <> COUNT(DISTINCT CellPosition)
ORDER BY 电芯数 DESC;
```

`CellPosition` 是字符串还是整数决定排序方式；先 `SELECT DISTINCT CellPosition` 看格式（可能是 `A1`/`B2`）。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-material-bind/scripts/material_bind.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 物料对不上账（BOM 用量 ≠ 绑定数） | `reconcile` 存在非零差异 | 阻断 | 1) 隔离该批次；2) 现场盘点；3) 差异写清是漏扫还是多扫 | 生产 + 质量 | 立即 |
| 一包多绑（同一电芯绑多个包） | `reconcile` 命中电芯码重复 | 阻断 | 追溯链被污染，先锁定受影响的包码，再逐条解绑重建 | 质量 | 立即 |
| 超期物料 | `risks` 命中超过有效期 | 重要 | 1) 隔离评估；2) 需要特采的走特采单并留痕 | 质量 | 24 小时内 |
| 断料 / 欠料 | `shortage` 为非空清单 | 重要 | 按清单补料或调整排产，不要用替代料顶替（会污染 BOM 追溯） | 生产 | 24 小时内 |
| 电芯位置缺失 | `risks` 位置列为空 | 提示 | 补录位置；补不了的该包不允许做模组级追溯查询 | 数据管理员 | 记入周报 |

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

1. 对账表：批次上料 / 已扣 / 绑定合计 / 差额。
2. 风险清单：重复绑定、超期料（含 `IsForced`）、只绑不解。
3. 断料预警 TOP10（剩余量 + 可用工时 + 有效期）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

