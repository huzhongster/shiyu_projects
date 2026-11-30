# 电池包拧紧工步 OEE 三段拆解：取数口径 + 只读 SQL（SQL Server）

> 交付对象：峰梅集团 MES 数据智能体 / mes-oee-analyst
> 状态：**口径设计稿，未连库执行**。所有 SQL 均为单条只读 `SELECT`/CTE，未做任何写操作。
> 列名来源：`describe_mes_table` 字典实测（Pack_BatteryScrew 37 字段、Pack_RouteProcessLifeCycle 50 字段、Pack_StationParam 29 字段、Pack_EquipmentStatus 22 字段、Pack_BatteryPackInfo 32 字段、Pack_StationCrossInfo 24 字段）。
> 标注约定：**【字典事实】**=字典已确认；**【推断】**=同名列/业务经验推断，需样本验证；**【待现场确认】**=必须由现场或工艺给出。

---

## 0. 一句话结论（先行）

1. **拧紧工步的 OEE 只能做「两段半」**：良率可做到螺栓级/包级双口径（数据充分）；性能开动率可做但**理论节拍无字典列支撑**，只能用历史最优/P95 代理，属【推断】；可用率只能做**设备状态快照差分的近似值**，且**无法区分计划/非计划停机**。
2. **完整 OEE 不可交付**：缺班次日历、计划停机、保养/换型台账，`Pack_EquipmentAlarmConfig/Log` 已弃用不得用于停机率。任何给出单一 OEE 百分比的输出都应视为**不可信**。
3. **工步界定推荐以 `Pack_RouteProcessLifeCycle`（StepLevel=0 + ProcessCode）为主口径**，`Pack_BatteryScrew` 作为螺栓级良率与拧紧点位的下钻口径；两者不可混用做分母。
4. **时间口径推荐 `FinishTime` 优先、`CreateTime` 兜底**，并显式输出兜底占比；`FinishTime` 可空是已知风险。
5. **产量口径必须先定义**：`Pack_BatteryScrew` 行数（螺栓数）、`Pack_StationCrossInfo` 过站数、`Pack_BatteryPackInfo` 下线包数三者不可互换，本文件统一以「包数」为产能分母、「螺栓数」为良率分母。

---

# A. 口径定义

## A.1 「拧紧工步」的界定方式：两种口径与推荐

### 口径甲：以 `Pack_BatteryScrew` 圈定（螺栓明细口径）

```sql
-- 圈定条件（示例，实际值需现场确认）
WHERE IsDeleted = 0
  AND ProcessCode IN (N'<拧紧工序号>')      -- 【待现场确认】拧紧工序的 ProcessCode 取值
  AND StationCode IN (N'<拧紧工站>')        -- 【待现场确认】拧紧工站清单
  AND FinishTime >= @Start AND FinishTime < @End
```

- 粒度：**一行 = 一颗螺栓的一次拧紧结果**（`ScrewBoltNo` 拧紧枪编号 + `ScrewOrderNum` 螺丝序号 + `Location` 位置号）。
- 优点：有扭矩/角度/电流的实测值与上下限，**唯一能做逐行超限判定的表**；有 `ReworkStatus` 可精确剔除返修。
- 缺点：**没有 CycleSeconds**，无法直接算节拍；一颗螺栓一行，不能当「工步执行次数」用；`ProcessName` 是 `varchar(100)`（非 Unicode），中文匹配需注意排序规则。

### 口径乙：以 `Pack_RouteProcessLifeCycle` 圈定（工步执行口径）

```sql
WHERE IsDeleted = 0
  AND StepLevel = 0                 -- 【字典事实】0=顶层工序，1=一级子工步
  AND ProcessCode IN (N'<拧紧工序号>')
  AND StartTime >= @Start AND StartTime < @End
```

- 粒度：**一行 = 一个工步的一次实际执行**（`ExecutionId` + `StationVisitId` + `AttemptNo` 区分重复进站/重试）。
- 优点：有 `CycleSeconds`（`decimal(18,0)`，秒，由 StartTime/EndTime 自动计算）、`Result`(1=OK/2=NG/3=跳过/4=超时)、`ExecutionType`(0正常/1返修/2复测/3重做)、`AttemptNo`、`ParentId`/`StepLevel`，**是唯一能做节拍与性能开动率的表**。
- 缺点：无扭矩/角度明细，良率只能到工步级 OK/NG，不能做超限判定。

### 差异对照

| 维度 | 甲：Pack_BatteryScrew | 乙：Pack_RouteProcessLifeCycle |
|---|---|---|
| 粒度 | 螺栓 × 1 次 | 工步 × 1 次执行 |
| 节拍 | 无 CycleSeconds，不可算 | 有 CycleSeconds |
| 良率 | 螺栓级 + 超限判定 | 工步级 OK/NG |
| 返修剔除 | `ReworkStatus in (1,2)` | `ExecutionType in (1,2,3)` + `AttemptNo>1` |
| 重复计时风险 | 无（明细行） | **有**：父子工步（StepLevel 0/1）会重复计时，必须只取一层 |
| 并联工位 | 有 StationCode，可数 | 有 StationCode，可数 |

### 推荐

**推荐口径乙作为 OEE 主口径（性能 + 可用率 + 工步级良率），口径甲作为良率下钻与螺栓级判定的补充口径。**

理由：
1. OEE 三段中两段（性能、可用率）的分子分母都建立在「时间」上，只有乙有 `CycleSeconds` 与 `StartTime/EndTime`；用甲无法闭合。
2. 乙自带 `StepLevel`/`ParentId`，可以**显式规避父子工步重复计时**（铁律要求）；甲没有层级概念，无法识别重复。
3. 甲的价值在良率精度（逐行超限），把它作为乙的良率下钻层，两者通过 `BatteryPackCode` + `StationCode` + 时间窗对齐，**但分母各自独立，不交叉相加**。
4. 若现场只关心「拧紧这一道工序的产出与合格」，且拧紧工站是单工位，则甲也可独立成表；但**不得用甲的行数当工步执行次数**。

> **【待现场确认】** 拧紧工序在 `Pack_RouteProcessLifeCycle.ProcessCode` 与 `Pack_BatteryScrew.ProcessCode` 中是否为同一套编码。两表都有 `ProcessCode`，但前者是 `nvarchar(100)` 快照、后者是 `varchar(50)`，**存在编码体系不一致的可能**，必须先用 B.0 的核实 SQL 比对。

---

## A.2 时间口径：FinishTime vs CreateTime

| 候选 | 语义【字典事实】 | 评价 |
|---|---|---|
| `Pack_BatteryScrew.FinishTime` | 完成时间 | **首选**。语义即「拧紧完成时刻」，与节拍终点一致 |
| `Pack_BatteryScrew.CreateTime` | 记录创建时间 | 兜底。通常是报文落库时间，可能晚于实际拧紧完成（网络/批量写入延迟） |
| `Pack_RouteProcessLifeCycle.StartTime` | 工步开始时间，进入工步并创建生命周期记录时写入 | 节拍窗口的**起点**，用于时间窗过滤更稳（不会因 EndTime 空而漏行） |
| `Pack_RouteProcessLifeCycle.EndTime` | 工步结束时间，完成或取消时写入 | 可空（进行中/已取消未写） |

**推荐规则：**

- 螺栓级（甲）：`COALESCE(FinishTime, CreateTime)` 作为拧紧完成时刻，**同时输出 `FinishTime IS NULL` 的行数与占比**。
- 工步级（乙）：时间窗过滤用 `StartTime`（不会漏掉未结束的行），节拍统计用 `CycleSeconds`（已由系统按 Start/End 计算），并**排除 `Status<>2`（非已完成）与 `CycleSeconds IS NULL`**。
- 跨表对齐（甲↔乙）：用 `BatteryPackCode` + `StationCode` + 时间窗，**不要用时间戳等值 join**（两表时钟源不同）。

**风险：**
1. `FinishTime` 可空 → 若大量为空，`COALESCE` 会把落库时间当完成时间，**系统性高估节拍、低估 UPH**。
2. `CycleSeconds` 是 `decimal(18,0)`，**秒级取整**，短节拍工步（<10s）相对误差大；P95 与均值都会被放大。
3. `CreateTime` 可能被 `ModifyTime` 场景污染（若系统在更新时重写 CreateTime，需样本验证）——**【待验证】**。
4. 时区/夏令时：字典未标注时区，跨表比较前需确认全部为同一时区——**【待现场确认】**。

---

## A.3 良率口径（两套）

### 口径 L1：螺栓级一次合格率（Bolt FPY）

- **分母**：时间窗内、`IsDeleted=0`、`ReworkStatus = 0`（正常数据）的螺栓行数。
  - 排除 `ReworkStatus in (1,2)`：1=返修数据、2=返修后数据。**理由**：返修行与返修后行是同一颗螺栓的重复记录，计入分母会重复计数并人为拉低/拉高合格率。
  - **【待现场确认】** `ReworkStatus IS NULL` 的行如何处理。建议：单独计数并单列展示，默认**不计入分母**（保守），或按 0 处理（宽松），两种结果都要给出。
- **分子（判定 A，以 Result 为准）**：`Result = 1` 的行数。
- **分子（判定 B，以超限为准）**：同时满足以下全部条件的行数：
  ```
  Torque  BETWEEN TorqueMin  AND TorqueMax
  AND Angle   BETWEEN AngleMin   AND AngleMax
  AND Electric BETWEEN ElectricMin AND ElectricMax
  ```
  - 任一 Min/Max 为 NULL 时：该维度**视为不可判定**，需单列 `UndecidableRows` 计数，**不得默认判合格**。
  - 建议实现为三态：`PASS / FAIL / UNDECIDABLE`，`UNDECIDABLE` 不计入分子也不计入分母，单独披露。
- **差异处理**：`Result=1` 但超限（假合格）、`Result=0` 但未超限（假不合格）两类差异行数必须单独输出。
  - **以哪个为准：【待现场确认】**。默认建议**以判定 B（超限）为准**，因为它是可复核的物理量；`Result` 可能来自拧紧枪程序内部逻辑（含策略、斜率、多段扭矩等本表未落库的判据），本表字段不足以复现。
  - 若现场确认 `Result` 由 PLC 按同一组 Min/Max 判定，则两者应一致，差异行即为**数据质量问题**，需回溯采集链路。

### 口径 L2：包级一次合格率（Pack FPY）

- **聚合键**：`BatteryPackCode`（**不是** `BatteryPackCode + StationCode`）。
  - 理由：一个包可能跨多个 `StationCode`（多工位/多枪/多段拧紧），包级合格的定义是「该包**全部**拧紧螺栓一次合格」，必须跨工站聚合。
  - 若现场拧紧只在一个工站完成，两种聚合键结果相同；跨工站时按 `BatteryPackCode` 聚合才是正确口径。
- **分母**：时间窗内出现过至少 1 条有效拧紧记录（`ReworkStatus=0`）的**去重包数**。
- **分子**：包内**所有**螺栓判定均为 PASS 的包数（`MIN(判定)=PASS` 且无 FAIL/UNDECIDABLE）。
  - 含 `UNDECIDABLE` 的包：单列为「不可判定包」，不计入分子也不计入分母。
- **注意**：包级 FPY 恒 ≤ 螺栓级 FPY（数学上），若出现包级 > 螺栓级，说明聚合键或去重逻辑有误，需排查。
- **与 `Pack_BatteryPackInfo.PackStatus` 的关系**：`PackStatus=2`(NG) 是**包级最终状态**，含非拧紧工站的 NG 原因，**不能**直接当拧紧良率分母。仅可作为交叉校验。

---

## A.4 性能开动率口径

### 理论节拍来源

- **【字典事实】`Pack_StationParam` 29 个字段中没有任何理论节拍/标准工时列**（字段为：EquipmentCode、StationCode、StationName、WipOrder、WipOrderType、DirectWriteToEquipment、Customer、ProductNo、ProductDesc、ProcessID、Version、OprSequenceNo、OperationCode、OprSequenceDesc、FirstArticleNum、DebugNum、RecipeID、ModuleType、StepID、StepType、RouteCode 等）。`FirstArticleNum`/`DebugNum` 是首件/调机**数量**，不是节拍。
- 因此理论节拍只有三条路：
  1. **向现场/工艺索取标准节拍（STANDARD_CT）** —— 唯一可用于正式 OEE 的来源，**【待现场确认】**。
  2. **历史最优代理**：`MIN(CycleSeconds)` 或 P5，作为「理论最快」。风险：可能来自异常快行（数据错误、跳过工步），需先做异常值剔除。
  3. **历史 P95 代理**：把 P95 当「典型节拍」，此时性能开动率 ≈ 均值/P95，**这不是 OEE 的性能开动率**，只能叫「节拍一致性指标」。必须显式标注为代理指标。

### 实际节拍统计量

- **推荐 P95 而非均值**：`CycleSeconds` 分布右偏（含换型、卡料、人工干预长尾），均值会被长尾拉高，掩盖真实节拍能力。P95 更能代表「稳定生产时的节拍」。
- 但**性能开动率的标准公式用平均实际节拍**：`性能 = (理论CT × 实际产出) / 实际运行时间`。因此：
  - 若用标准 CT：`性能 = (STANDARD_CT × 合格产出数) / 有效运行时间`。
  - 若用代理 CT：`性能_proxy = P95_CT / AVG_CT`（≤1 才有意义，>1 说明分布异常）。
- **两者都要给，且标注哪个是正式口径、哪个是代理。**

### 并联工位折算

- 并联工位数 `N` 来自 `Pack_StationParam` 按 `ProcessCode` + `StationCode` 去重计数（**注意：该表无 ProcessCode 列，只有 `ProcessID`/`OperationCode`/`StepID`**，需先核实映射关系，见 B.0）。
- **有效节拍 = 平均 CT / N**（N 个工位并行，单件产出间隔缩短为 1/N）。
- **有效产能 = 3600 / 有效节拍 × 可动率 × 良率**（件/小时）。
- 风险：若 N 个工位并非完全并行（存在共用工装、单枪多工位切换），折算会**高估**产能。**【待现场确认】** 并联工位是否真正独立。

---

## A.5 可用率口径

### 现状：只能做近似

`Pack_EquipmentStatus` 是**当前状态快照 + 变更混合体**（字典说明），不是纯事件流水。可用做法：

- 按 `EquipmentCode` 排序 `CreateTime`，用 `LEAD(CreateTime)` 求相邻记录差值，作为「上一条状态持续时长」。
- 按 `EquipmentStatus` 汇总时长，得到各状态占比。

**不可复原/不可区分（必须声明）：**

1. **早于最早记录的时段不可复原**：窗口起点到该设备第一条记录之间的时长是**未知**的，不能算作任何状态。必须单列 `UncoveredSeconds`。
2. **窗口末尾不可复原**：最后一条记录到窗口终点之间无后继记录，无法确定状态持续到何时。建议**截断到窗口终点**并标注为「假设持续到窗口末」。
3. **无法区分计划停机与非计划停机**：`EquipmentStatus` 是自由文本 `nvarchar(50)`，字典未给枚举值。**必须先用 B.0 核实实际取值分布**，再人工映射到「运行/待机/故障/计划保养」。映射表本身是【推断】，需现场确认。
4. **`IsOutLine`/`OnlineMode`/`IsAuto` 是快照属性**，不能当事件用；`OnlineMode=2 清线`/`3 循环跑` 可能对应计划性停机，但**字典未定义其时间语义**，不能直接当计划停机。
5. **弃用表禁用**：`Pack_EquipmentAlarmConfig` / `Pack_EquipmentAlarmLog` 已弃用，**禁止**用于停机率/MTBF。

### 若现场提供停机台账的替代口径

设现场提供 `DowntimeLog(EquipmentCode, StationCode, StartTime, EndTime, DowntimeType, ReasonCode, IsPlanned)`：

```
计划生产时间 PPT = 班次时长 − 计划停机（IsPlanned=1）
实际运行时间 ROT = PPT − 非计划停机（IsPlanned=0）
可用率 = ROT / PPT
```

此时可用率才是**正式口径**；当前 `Pack_EquipmentStatus` 差分只能给「状态占比」，**不能叫可用率**，建议命名为 `Availability_Proxy`。

---

## A.6 当前数据无法支撑的指标（显式缺口清单）

| 指标 | 缺什么 | 结论 |
|---|---|---|
| **完整 OEE** | 班次日历、计划生产时间、计划停机、换型时间、保养计划 | **不可交付**。只能给三段各自的代理值，且不得相乘成单一 OEE |
| **MTBF / MTTR** | 故障事件流水（起止 + 原因）；弃用报警表不可用 | **不可交付** |
| **计划停机率** | 计划停机台账 | **不可交付** |
| **换型损失 / 换型时间** | 换型事件表（`Pack_StationParam.RecipeID` 只是当前配方，非换型事件） | **不可交付** |
| **理论节拍 / 标准工时** | `Pack_StationParam` 无此列 | **不可交付**，需现场提供 |
| **设备状态枚举语义** | `EquipmentStatus` 取值字典 | **待核实**，核实前可用率映射为【推断】 |
| **拧紧工序编码映射** | 两表 `ProcessCode` 是否同源 | **待核实** |
| **班次内爬坡/午休/换型趋势** | 班次定义、休息时段 | **不可交付**（只能按小时看节拍曲线，无法归因） |

> 说明：物理出纸、设备安装版本等与 OEE 无关项按要求不列。

---

# B. SQL（全部只读，SQL Server 方言）

**通用约定**
- 参数：`@Start datetime`、`@End datetime`（左闭右开 `>= @Start AND < @End`）。
- 所有业务表带 `IsDeleted = 0`。
- 所有查询带时间范围（铁律）。
- 分页用 `OFFSET/FETCH`，取前 N 用 `TOP`。
- 字符串用 `N''`。
- **版本要求**：`PERCENTILE_CONT` 需 SQL Server 2012+；`APPROX_PERCENTILE` 需 SQL Server 2022+（且需兼容级别 110+）。下文默认用 `PERCENTILE_CONT`，并给出 `APPROX_PERCENTILE` 替代注释。

---

## B.0 前置核实 SQL（必须先跑，确认列存在与取值）

### B.0.1 核实 `Pack_StationParam` 是否有理论节拍列

```sql
-- 口径：元数据核实，只读。确认 Pack_StationParam 是否存在节拍/工时类列
SELECT c.name AS ColumnName, t.name AS DataType, c.max_length, c.is_nullable
FROM sys.columns c
JOIN sys.types t ON c.user_type_id = t.user_type_id
WHERE c.object_id = OBJECT_ID(N'dbo.Pack_StationParam')
  AND (c.name LIKE N'%Cycle%' OR c.name LIKE N'%Time%' OR c.name LIKE N'%Takt%'
       OR c.name LIKE N'%Standard%' OR c.name LIKE N'%CT%' OR c.name LIKE N'%Second%')
ORDER BY c.column_id;
-- 预期：返回 0 行 → 确认无理论节拍列（与字典一致）
```

### B.0.2 核实 `Pack_StationParam` 与 `Pack_RouteProcessLifeCycle` 的工序编码映射

```sql
-- 口径：核实两表工序编码是否同源。只读。
-- 注意：Pack_StationParam 无 ProcessCode 列（字典事实），只有 ProcessID/OperationCode/StepID
SELECT TOP (50)
       sp.StationCode, sp.ProcessID, sp.OperationCode, sp.StepID, sp.OprSequenceNo, sp.RouteCode,
       lc.ProcessCode, lc.ProcessName, lc.StepLevel
FROM [Pack_StationParam] sp
LEFT JOIN [Pack_RouteProcessLifeCycle] lc
       ON lc.StationCode = sp.StationCode
      AND lc.IsDeleted = 0
      AND lc.StartTime >= @Start AND lc.StartTime < @End
WHERE sp.IsDeleted = 0
ORDER BY sp.StationCode;
-- 若 lc.ProcessCode 大量为 NULL → 两表工站编码不同源，需现场提供映射
```

### B.0.3 核实 `Pack_EquipmentStatus.EquipmentStatus` 取值分布

```sql
-- 口径：枚举核实。只读。可用率映射前必跑
SELECT EquipmentStatus, COUNT(*) AS Cnt, COUNT(DISTINCT EquipmentCode) AS EquipCnt
FROM [Pack_EquipmentStatus]
WHERE IsDeleted = 0
  AND CreateTime >= @Start AND CreateTime < @End
GROUP BY EquipmentStatus
ORDER BY Cnt DESC;
```

### B.0.4 核实拧紧工序/工站在两表中的取值

```sql
-- 口径：圈定条件核实。只读。确认拧紧的 ProcessCode / StationCode / ProcessName 实际取值
SELECT N'Screw' AS Src, ProcessCode, StationCode, ProcessName, COUNT(*) AS Cnt
FROM [Pack_BatteryScrew]
WHERE IsDeleted = 0 AND FinishTime >= @Start AND FinishTime < @End
GROUP BY ProcessCode, StationCode, ProcessName
UNION ALL
SELECT N'LifeCycle', ProcessCode, StationCode, ProcessName, COUNT(*) AS Cnt
FROM [Pack_RouteProcessLifeCycle]
WHERE IsDeleted = 0 AND StepLevel = 0 AND StartTime >= @Start AND StartTime < @End
GROUP BY ProcessCode, StationCode, ProcessName
ORDER BY Src, Cnt DESC;
```

### B.0.5 核实 `FinishTime` 空值率与 `ReworkStatus` 分布

```sql
-- 口径：数据质量核实。只读。
SELECT
    COUNT(*) AS TotalRows,
    SUM(CASE WHEN FinishTime IS NULL THEN 1 ELSE 0 END) AS FinishTimeNullRows,
    CAST(100.0 * SUM(CASE WHEN FinishTime IS NULL THEN 1 ELSE 0 END) / NULLIF(COUNT(*),0) AS decimal(5,2)) AS FinishTimeNullPct,
    SUM(CASE WHEN ReworkStatus IS NULL THEN 1 ELSE 0 END) AS ReworkStatusNullRows,
    SUM(CASE WHEN ReworkStatus = 0 THEN 1 ELSE 0 END) AS Rework0,
    SUM(CASE WHEN ReworkStatus = 1 THEN 1 ELSE 0 END) AS Rework1,
    SUM(CASE WHEN ReworkStatus = 2 THEN 1 ELSE 0 END) AS Rework2,
    SUM(CASE WHEN Result IS NULL THEN 1 ELSE 0 END) AS ResultNullRows
FROM [Pack_BatteryScrew]
WHERE IsDeleted = 0
  AND COALESCE(FinishTime, CreateTime) >= @Start
  AND COALESCE(FinishTime, CreateTime) <  @End;
```

---

## B.1 拧紧工步节拍分布（按 StationCode）

**口径**：工步级（口径乙）。`StepLevel=0` 取顶层工序，避免父子工步重复计时；`Status=2` 已完成；`CycleSeconds` 非空。
**参数**：`@Start`、`@End`、`@ProcessCode`（拧紧工序号，待现场确认）。
**版本**：`PERCENTILE_CONT` 需 2012+。

```sql
-- 口径：拧紧工步节拍分布（工步级，StepLevel=0，排除父子重复计时）
-- 参数：@Start, @End, @ProcessCode
-- 只读：单条 SELECT
WITH base AS (
    SELECT StationCode,
           CAST(CycleSeconds AS float) AS CT
    FROM [Pack_RouteProcessLifeCycle]
    WHERE IsDeleted = 0
      AND StepLevel = 0                       -- 【字典事实】0=顶层工序
      AND Status = 2                          -- 【字典事实】2=已完成
      AND CycleSeconds IS NOT NULL
      AND ProcessCode = @ProcessCode          -- 【待现场确认】拧紧工序号
      AND StartTime >= @Start AND StartTime < @End
)
SELECT StationCode,
       COUNT(*)                                              AS Executions,
       CAST(AVG(CT) AS decimal(10,2))                        AS AvgCT,
       CAST(MIN(CT) AS decimal(10,2))                        AS MinCT,
       CAST(MAX(CT) AS decimal(10,2))                        AS MaxCT,
       CAST(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY CT) OVER (PARTITION BY StationCode) AS decimal(10,2)) AS P50CT,
       CAST(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY CT) OVER (PARTITION BY StationCode) AS decimal(10,2)) AS P95CT
FROM base
GROUP BY StationCode
ORDER BY P95CT DESC;
-- 注：PERCENTILE_CONT 是窗口函数，与 GROUP BY 混用需在子查询中先算，见下方修正版
```

**修正版（窗口函数与聚合分离，推荐直接用这条）：**

```sql
-- 口径：拧紧工步节拍分布（修正版，窗口函数与聚合分离）
-- 参数：@Start, @End, @ProcessCode
WITH base AS (
    SELECT StationCode, CAST(CycleSeconds AS float) AS CT
    FROM [Pack_RouteProcessLifeCycle]
    WHERE IsDeleted = 0
      AND StepLevel = 0
      AND Status = 2
      AND CycleSeconds IS NOT NULL
      AND ProcessCode = @ProcessCode
      AND StartTime >= @Start AND StartTime < @End
),
agg AS (
    SELECT StationCode, COUNT(*) AS Executions,
           AVG(CT) AS AvgCT, MIN(CT) AS MinCT, MAX(CT) AS MaxCT
    FROM base GROUP BY StationCode
),
pct AS (
    SELECT DISTINCT StationCode,
           PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY CT) OVER (PARTITION BY StationCode) AS P50CT,
           PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY CT) OVER (PARTITION BY StationCode) AS P95CT
    FROM base
)
SELECT a.StationCode, a.Executions,
       CAST(a.AvgCT AS decimal(10,2)) AS AvgCT,
       CAST(a.MinCT AS decimal(10,2)) AS MinCT,
       CAST(a.MaxCT AS decimal(10,2)) AS MaxCT,
       CAST(p.P50CT AS decimal(10,2)) AS P50CT,
       CAST(p.P95CT AS decimal(10,2)) AS P95CT,
       CAST(p.P95CT / NULLIF(a.AvgCT,0) AS decimal(6,3)) AS P95_over_Avg
FROM agg a
LEFT JOIN pct p ON p.StationCode = a.StationCode
ORDER BY p.P95CT DESC;
-- SQL Server 2022+ 可用 APPROX_PERCENTILE(CT, 0.95) WITHIN GROUP (ORDER BY CT) 替代 PERCENTILE_CONT，性能更好
```

**父子工步重复计时自检（配套查询）：**

```sql
-- 口径：确认 StepLevel=1 子工步是否与 StepLevel=0 父工序时间重叠（重复计时证据）
-- 只读
SELECT TOP (100)
       c.Id AS ChildId, c.StepLevel, c.StepKey, c.StartTime AS ChildStart, c.EndTime AS ChildEnd,
       c.CycleSeconds AS ChildCT,
       p.Id AS ParentId, p.StartTime AS ParentStart, p.EndTime AS ParentEnd,
       p.CycleSeconds AS ParentCT
FROM [Pack_RouteProcessLifeCycle] c
JOIN [Pack_RouteProcessLifeCycle] p ON p.Id = c.ParentId AND p.IsDeleted = 0
WHERE c.IsDeleted = 0
  AND c.StepLevel = 1
  AND c.StartTime >= @Start AND c.StartTime < @End
ORDER BY c.StartTime;
-- 若 ChildStart/ChildEnd 落在 ParentStart/ParentEnd 内 → 父子重复计时成立，节拍统计必须只取一层
```

---

## B.2 螺栓级一次合格率（两套判定 + 差异行数）

**口径**：口径甲。分母 = `ReworkStatus=0` 的螺栓行；排除 `ReworkStatus in (1,2)`。
**参数**：`@Start`、`@End`、`@ProcessCode`。
**三态判定**：PASS / FAIL / UNDECIDABLE（Min/Max 缺失时不可判定，不默认合格）。

```sql
-- 口径：螺栓级一次合格率，Result 判定 vs 超限判定 双口径对比
-- 参数：@Start, @End, @ProcessCode
-- 只读：单条 SELECT
WITH base AS (
    SELECT StationCode, ProcessCode, BatteryPackCode, ScrewBoltNo, ScrewOrderNum,
           Result, Torque, TorqueMin, TorqueMax,
           Angle, AngleMin, AngleMax,
           Electric, ElectricMin, ElectricMax
    FROM [Pack_BatteryScrew]
    WHERE IsDeleted = 0
      AND ReworkStatus = 0                                  -- 排除 1=返修 2=返修后
      AND ProcessCode = @ProcessCode                        -- 【待现场确认】
      AND COALESCE(FinishTime, CreateTime) >= @Start
      AND COALESCE(FinishTime, CreateTime) <  @End
),
judged AS (
    SELECT *,
        -- 判定 A：以 Result(bit) 为准
        CASE WHEN Result = 1 THEN 'PASS'
             WHEN Result = 0 THEN 'FAIL'
             ELSE 'UNDECIDABLE' END AS JudgeA,
        -- 判定 B：逐行超限（三态）
        CASE
          WHEN Torque IS NULL OR Angle IS NULL OR Electric IS NULL
            OR TorqueMin IS NULL OR TorqueMax IS NULL
            OR AngleMin IS NULL OR AngleMax IS NULL
            OR ElectricMin IS NULL OR ElectricMax IS NULL
            THEN 'UNDECIDABLE'
          WHEN Torque BETWEEN TorqueMin AND TorqueMax
           AND Angle  BETWEEN AngleMin  AND AngleMax
           AND Electric BETWEEN ElectricMin AND ElectricMax
            THEN 'PASS'
          ELSE 'FAIL'
        END AS JudgeB
    FROM base
)
SELECT StationCode, ProcessCode,
       COUNT(*) AS TotalBolts,
       -- 判定 A
       SUM(CASE WHEN JudgeA='PASS' THEN 1 ELSE 0 END) AS PassA,
       SUM(CASE WHEN JudgeA='FAIL' THEN 1 ELSE 0 END) AS FailA,
       SUM(CASE WHEN JudgeA='UNDECIDABLE' THEN 1 ELSE 0 END) AS UndecidableA,
       CAST(100.0 * SUM(CASE WHEN JudgeA='PASS' THEN 1 ELSE 0 END)
            / NULLIF(SUM(CASE WHEN JudgeA<>'UNDECIDABLE' THEN 1 ELSE 0 END),0) AS decimal(6,2)) AS FPY_A_Pct,
       -- 判定 B
       SUM(CASE WHEN JudgeB='PASS' THEN 1 ELSE 0 END) AS PassB,
       SUM(CASE WHEN JudgeB='FAIL' THEN 1 ELSE 0 END) AS FailB,
       SUM(CASE WHEN JudgeB='UNDECIDABLE' THEN 1 ELSE 0 END) AS UndecidableB,
       CAST(100.0 * SUM(CASE WHEN JudgeB='PASS' THEN 1 ELSE 0 END)
            / NULLIF(SUM(CASE WHEN JudgeB<>'UNDECIDABLE' THEN 1 ELSE 0 END),0) AS decimal(6,2)) AS FPY_B_Pct,
       -- 差异行数
       SUM(CASE WHEN JudgeA='PASS' AND JudgeB='FAIL' THEN 1 ELSE 0 END) AS FalsePass_A1_B0,
       SUM(CASE WHEN JudgeA='FAIL' AND JudgeB='PASS' THEN 1 ELSE 0 END) AS FalseFail_A0_B1,
       SUM(CASE WHEN JudgeA<>'UNDECIDABLE' AND JudgeB='UNDECIDABLE' THEN 1 ELSE 0 END) AS B_UndecidableOnly
FROM judged
GROUP BY StationCode, ProcessCode
ORDER BY TotalBolts DESC;
-- 说明：FPY 分母已剔除 UNDECIDABLE；若现场要求 UNDECIDABLE 计入分母，需另出一版并标注
-- 【待现场确认】Result 与超限判定不一致时以哪个为准；默认建议以判定 B（超限）为准
```

**差异明细下钻（定位问题行）：**

```sql
-- 口径：Result 与超限判定不一致的明细行，用于数据质量回溯
-- 只读，TOP 200
SELECT TOP (200)
       Id, BatteryPackCode, StationCode, ProcessCode, ScrewBoltNo, ScrewOrderNum, Location,
       Result, Torque, TorqueMin, TorqueMax, Angle, AngleMin, AngleMax,
       Electric, ElectricMin, ElectricMax, FinishTime, CreateTime, ReworkStatus
FROM [Pack_BatteryScrew]
WHERE IsDeleted = 0
  AND ReworkStatus = 0
  AND ProcessCode = @ProcessCode
  AND COALESCE(FinishTime, CreateTime) >= @Start
  AND COALESCE(FinishTime, CreateTime) <  @End
  AND (
        (Result = 1 AND NOT (Torque BETWEEN TorqueMin AND TorqueMax
                         AND Angle  BETWEEN AngleMin  AND AngleMax
                         AND Electric BETWEEN ElectricMin AND ElectricMax))
     OR (Result = 0 AND (Torque BETWEEN TorqueMin AND TorqueMax
                     AND Angle  BETWEEN AngleMin  AND AngleMax
                     AND Electric BETWEEN ElectricMin AND ElectricMax))
      )
ORDER BY COALESCE(FinishTime, CreateTime) DESC;
```

---

## B.3 包级一次合格率

**口径**：口径甲，按 `BatteryPackCode` 聚合（跨 StationCode）。
**聚合键选择