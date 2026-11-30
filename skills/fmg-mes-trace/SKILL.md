---
name: fmg-mes-trace
description: 面向电池包条码或模组条码做正向履历（这包电芯/物料/工艺参数/测试结果怎么来的）与反向追溯（某个物料批次/设备/工站流向了哪些包，用于召回与围堵）。当需要回答"这包的完整生产履历""这批物料装到了哪些包""客户投诉某包要查原因"时使用。
entry: scripts/trace.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-trace/scripts/trace.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 电池包 / 模组单件全链路追溯

## 追溯链路的真实结构

本库没有统一的追溯主表，履历是**按工站横向散落在 15+ 张事实表**里，靠 `BatteryPackCode` / `ModuleBarcode` / `cell_barcode` 三个业务键串起来：

```
电芯 cell_barcode
  └─ Module_CellIncomingData / Module_CellOcvTestData      （来料 + OCV 分档）
       └─ Module_ModuleMaterial  (CellPosition 记录电芯在模组里的位置)
            └─ Module_ModuleInfo (ModuleBarcode)
                 └─ Pack_BatteryMaterial (MaterialBarcode = ModuleBarcode)
                      └─ Pack_BatteryPackInfo (BatteryPackCode)
                           ├─ Pack_StationCrossInfo        进出站
                           ├─ Pack_RouteProcessLifeCycle   工步执行（时间/结果/返修）
                           ├─ Pack_BatteryScrew            拧紧
                           ├─ Pack_GlueData                涂胶
                           ├─ Pack_Welding / WeldingTest   焊接 / 焊后
                           ├─ Pack_TestEOL/DCR/OCV/Capacity/BoxAir/ProcessInsulate/SoftFlashing
                           ├─ Pack_BatteryCamera / AppearanceTesting / BatteryWeigh
                           └─ Factory_BhTraceLog           对外 BH 追溯上报记录
```

| 表 | 追溯角色 | 关键列 |
|---|---|---|
| `Pack_BatteryPackInfo` | 包主档，一切的入口 | `BatteryPackCode`、`WorkOrderCode`、`PackStatus`、`StartTime`/`EndTime`、`CurrentStationCode`、`DataMatrixCode`、`PrintCodeSN` |
| `Pack_StationCrossInfo` | 过站流水（一进一出） | `Type`（1入站/2出站）、`InBoundTime`/`OutBoundTime`、`TrolleyCode`、`AGVCode`、`MessageJson` |
| `Pack_RouteProcessLifeCycle` | 工步级履历（最细粒度） | `ExecutionId`、`StationVisitId`、`StepKey`、`AttemptNo`、`Result`、`CycleSeconds`、`PreviousLifeCycleId` |
| `Pack_BatteryMaterial` | 物料/模组绑定 | `MaterialType`、`MaterialBarcode`、`LotNo`、`Quantity`、`CellPosition`（模组段） |
| `Factory_BhTraceLog` | 对外上报是否成功 | `PackCode`、`IsSuccess`、`PushCount`、`Response` |
| `Module_ModuleMaterial` | 模组↔电芯 | `ModuleBarcode`、`MaterialBarcode`、`CellPosition`、`UnbindTime` |

## 正向追溯：一条 SQL 出全履历

```sql
DECLARE @code nvarchar(100) = N'PK2611000123';   -- 电池包条码 / 模组码

SELECT '00-主档' AS Seg, BatteryPackCode AS Ref,
       CONVERT(nvarchar(19), StartTime, 120) AS T,
       CONCAT('状态=', PackStatus, ' | 工单=', WorkOrderCode, ' | 类型=', BatteryPackType,
              ' | 当前工站=', CurrentStationCode, ' | 配方=', RecipeCode) AS Info
FROM Pack_BatteryPackInfo WHERE BatteryPackCode = @code AND IsDeleted = 0
UNION ALL
SELECT '01-过站', StationCode, CONVERT(nvarchar(19), COALESCE(OutBoundTime, InBoundTime), 120),
       CONCAT('Type=', Type, ' 入站=', InBoundResult, ' 出站=', OutBoundResult,
              ' 台车=', TrolleyCode, ' AGV=', AGVCode)
FROM Pack_StationCrossInfo WHERE BatteryPackCode = @code AND IsDeleted = 0
UNION ALL
SELECT '02-工步', StationCode, CONVERT(nvarchar(19), StartTime, 120),
       CONCAT(ProcessName, '/', StepKey, ' 第', AttemptNo, '次 结果=', Result,
              ' 耗时=', CycleSeconds, 's 执行类型=', ExecutionType)
FROM Pack_RouteProcessLifeCycle WHERE BatteryPackCode = @code AND IsDeleted = 0
UNION ALL
SELECT '03-物料', StationCode, CONVERT(nvarchar(19), BindTime, 120),
       CONCAT(MaterialType, ':', MaterialCode, ' 条码=', MaterialBarcode, ' 批次=', LotNo, ' 数量=', Quantity)
FROM Pack_BatteryMaterial WHERE BatteryPackCode = @code AND IsDeleted = 0
UNION ALL
SELECT '04-拧紧', StationCode, CONVERT(nvarchar(19), FinishTime, 120),
       CONCAT('螺栓', ScrewBoltNo, ' 扭矩=', Torque, '[', TorqueMin, ',', TorqueMax, '] 角度=', Angle,
              '[', AngleMin, ',', AngleMax, '] 结果=', Result)
FROM Pack_BatteryScrew WHERE BatteryPackCode = @code AND IsDeleted = 0
UNION ALL
SELECT '05-测试', StationCode, CONVERT(nvarchar(19), StartTime, 120),
       CONCAT('EOL结果=', TestResult, ' 返修状态=', ReworkStatus)
FROM Pack_TestEOL WHERE BatteryPackCode = @code AND IsDeleted = 0
ORDER BY T;
```

`Result` / `PackStatus` 等状态码语义见各表列注释；`Result` 在生命周期表为 `1=OK 2=NG 3=跳过 4=超时`。

## 反向追溯：批次围堵

```sql
-- 某物料批次装到了哪些包（召回范围）
DECLARE @lot nvarchar(50) = N'L20261101-01';
SELECT m.LotNo, m.MaterialCode, m.MaterialName, m.BatteryPackCode,
       p.WorkOrderCode, p.PackStatus, p.EndTime
FROM Pack_BatteryMaterial m
LEFT JOIN Pack_BatteryPackInfo p ON p.BatteryPackCode = m.BatteryPackCode AND p.IsDeleted = 0
WHERE m.LotNo = @lot AND m.IsDeleted = 0
ORDER BY p.EndTime DESC;
```

```sql
-- 某台设备在某时段参与过哪些包（设备异常围堵）
SELECT DISTINCT BatteryPackCode, StationCode, EquipmentCode,
       MIN(StartTime) AS FirstSeen, MAX(EndTime) AS LastSeen
FROM Pack_RouteProcessLifeCycle
WHERE EquipmentCode = N'EQ-002'
  AND StartTime >= '2026-11-20' AND StartTime < '2026-11-21'
  AND IsDeleted = 0
GROUP BY BatteryPackCode, StationCode, EquipmentCode;
```

```sql
-- 电芯 → 模组 → 电池包 三级正查
SELECT c.cell_barcode, c.voltage, c.final_judge_result, c.recipe_code,
       mm.ModuleBarcode, mm.CellPosition,
       pm.BatteryPackCode, pm.LotNo
FROM Module_CellOcvTestData c
LEFT JOIN Module_ModuleMaterial mm ON mm.MaterialBarcode = c.cell_barcode
LEFT JOIN Pack_BatteryMaterial pm ON pm.MaterialBarcode = mm.ModuleBarcode
WHERE c.cell_barcode = N'CL2611000001';
```

## 追溯断链排查（这五项查完还没结果就是数据没落库）

1. `Pack_RouteProcessLifeCycle` 该包**一条记录都没有** → 上位机没写生命周期，或写到了别的库。
2. 生命周期有、`Pack_StationCrossInfo` 没有 → 进站接口未调通，看 `LOG_StationCrossPushLog` 的 `PushStatus`/`ErrorMessage`。
3. 测试表有记录但 `TestDetail` 为 NULL → 只落了结论没落明细，明细在设备本地。
4. 物料表 `LotNo` 全空 → 扫码枪没扫批次，追溯只能到物料编码级。
5. `Factory_BhTraceLog.IsSuccess = 0` 且 `PushCount` 持续增长 → 对外上报失败，本地数据完整但客户侧查不到。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-trace/scripts/trace.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 追溯断链（五项任一断） | `gaps` 命中非空 | 阻断 | 断链批次不出货；按包码 → 模组 → 电芯逐级补录，补齐后用 `gaps` 复验 | 质量 | 立即 |
| 反查范围过大 | `reverse` 命中超过 10 万条 | 提示 | 缩小时间窗或按设备/工单分批，避免拖垮库也不便于人工核对 | IT | 记入周报 |
| 跨版本路线追溯 | `chain` 显示同一包跨了两个路线版本 | 重要 | 结论中标注「推断」，跨版本工步对应关系需工艺确认 | 工艺 | 24 小时内 |
| 数据未落库 | `forward` / `reverse` 查不到应有记录 | 阻断 | 查落库服务与队列积压；未落库期间的包按「追溯不可用」处理 | IT + 质量 | 立即 |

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

> 本技能另有专项排查：见上文「追溯断链排查（这五项查完还没结果就是数据没落库）」，两者结论冲突时以本节分级为准。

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

## 交付物

1. 时间轴明细表（按 `T` 升序，段名保留 `00~05` 便于压缩）。
2. 关键结论：首末工站、总在制时长、返修次数（`AttemptNo > 1` 的记录数）、NG 工站清单。
3. 若有对外上报，附 `Factory_BhTraceLog` 的成功率。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

