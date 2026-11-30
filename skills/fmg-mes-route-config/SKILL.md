---
name: fmg-mes-route-config
description: 对 Pack_Route / Pack_RouteProcess / Pack_RouteProcessParameter / Pack_RouteProcessTightenPosition / Pack_RouteTool / Pack_StationParam / Pack_StationParamInfo 做配置体检：找出限值倒挂、拧紧工序缺点位、参数缺失、控制限与实测不符、路线版本漂移、NG 出站指向不存在工站。当需要在上线前核对工艺配置、或解释"为什么这个参数没有判定"时使用。
entry: scripts/route_config.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-route-config/scripts/route_config.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 工艺路线配置核查（限值倒挂 / 缺点位 / 版本漂移）

## 配置的五层结构

```
Pack_Route                  路线（RouteCode + Version + ProductType）
  └─ Pack_RouteProcess      工序（WorkstationCode + ProcessCode + ProcessSort，64 列，拧紧/上料/打印规则都在这）
       ├─ Pack_RouteProcessParameter         参数控制限（UpperControlLimit / LowerControlLimit）
       ├─ Pack_RouteProcessTightenPosition   拧紧点位（PointX/PointY/ScrewGunNo）
       ├─ Pack_RouteImageLibrary / WarningImage  图库与 NG 预警图
       └─ Pack_RouteTool                     工具（IP/Port/IsEnable）
Pack_StationParam + Pack_StationParamInfo   工站级参数下发表（EquipmentCode + RecipeID + ParameterCode + TargetValue + UCL/LCL）
```

**关键认知**：同一条控制限在库里可能存了两份——`Pack_RouteProcessParameter`（工艺视角）与 `Pack_StationParamInfo`（设备下发视角）。两边不一致就是"配方没下发成功"。

## 体检 1：限值倒挂

```sql
-- 拧紧控制限（工序级）
SELECT RouteCode, Version, ProcessCode, ProcessName, ScrewBoltNo,
       ScrewTorqueMin, ScrewTorqueMax, ScrewAngleMin, ScrewAngleMax, ScrewElectricMin, ScrewElectricMax
FROM Pack_RouteProcess
WHERE IsEnable_Check() /* 见下 */ AND (
      ScrewTorqueMin > ScrewTorqueMax OR ScrewAngleMin > ScrewAngleMax OR ScrewElectricMin > ScrewElectricMax)
ORDER BY RouteCode, ProcessSort;
```

（`Pack_RouteProcess` 没有 `IsEnable` 列，启用状态看 `Pack_Route.IsEnable`，删掉上面占位条件后按 `RouteCode` 关联。）

```sql
-- 参数控制限（工艺 vs 设备下发）
SELECT r.RouteCode, r.ProcessCode, r.ParamterMapCode,
       r.LowerControlLimit AS 工艺LCL, r.UpperControlLimit AS 工艺UCL,
       i.LowerControlLimit AS 设备LCL, i.UpperControlLimit AS 设备UCL
FROM Pack_RouteProcessParameter r
LEFT JOIN Pack_StationParamInfo i
       ON i.ParameterCode = r.ParamterMapCode AND i.RouteCode = r.RouteCode
WHERE r.LowerControlLimit > r.UpperControlLimit
   OR (i.ParameterCode IS NOT NULL AND (
        i.LowerControlLimit <> r.LowerControlLimit OR i.UpperControlLimit <> r.UpperControlLimit))
ORDER BY r.RouteCode, r.ProcessCode;
```

## 体检 2：拧紧工序缺点位 / 点位数与螺栓数不符

```sql
SELECT p.RouteCode, p.ProcessCode, p.ProcessName,
       p.ScrewBoltNo AS 应拧螺栓数,
       COUNT(t.Id) AS 已配点位数,
       p.IsScrewGun2Enabled
FROM Pack_RouteProcess p
LEFT JOIN Pack_RouteProcessTightenPosition t ON t.RouteProcessID = p.Id
WHERE p.ScrewBoltNo IS NOT NULL AND p.ScrewBoltNo > 0
GROUP BY p.RouteCode, p.ProcessCode, p.ProcessName, p.ScrewBoltNo, p.IsScrewGun2Enabled
HAVING COUNT(t.Id) < p.ScrewBoltNo;
```

## 体检 3：NG 出站指向不存在的工站

```sql
SELECT r.RouteCode, r.ProcessCode, r.ProcessName, r.NGOutNextStationCode, r.OKOutNextStationCode
FROM Pack_RouteProcess r
WHERE (r.NGOutNextStationCode IS NOT NULL AND r.NGOutNextStationCode <> ''
       AND NOT EXISTS (SELECT 1 FROM Pack_StationParam s WHERE s.StationCode = r.NGOutNextStationCode))
   OR (r.OKOutNextStationCode IS NOT NULL AND r.OKOutNextStationCode <> ''
       AND NOT EXISTS (SELECT 1 FROM Pack_StationParam s WHERE s.StationCode = r.OKOutNextStationCode));
```

## 体检 4：版本漂移（配置改了但履历还是旧版本）

```sql
SELECT l.RouteCode, l.RouteVersion AS 履历版本, r.Version AS 当前配置版本, COUNT(*) AS 记录数
FROM Pack_RouteProcessLifeCycle l
JOIN Pack_Route r ON r.RouteCode = l.RouteCode
WHERE l.StartTime >= '2026-10-01' AND l.IsDeleted = 0
  AND ISNULL(l.RouteVersion, '') <> ISNULL(r.Version, '')
GROUP BY l.RouteCode, l.RouteVersion, r.Version
ORDER BY 记录数 DESC;
```

有记录就说明改配置**没有发布新版本**，或者改动只改了老版本（追溯时无法解释当时为什么这么判定）。

## 体检 5：参数定义了但从未采集到

```sql
SELECT r.RouteCode, r.ProcessCode, r.ParamterMapCode
FROM Pack_RouteProcessParameter r
WHERE NOT EXISTS (
    SELECT 1 FROM Module_ProcessDataCollection d
    WHERE d.ParamCode = r.ParamterMapCode AND d.ProcessCode = r.ProcessCode)
  AND NOT EXISTS (
    SELECT 1 FROM Pack_Screw_Or_Test_Placeholder);   -- Pack 侧参数落在各测试表明细 JSON 里，见下
```

Pack 线的参数实测值大多**不在纵表**，而在 `Pack_TestEOL.TestDetail` / `Pack_TestOCV.TestJson` / `Pack_GlueData` 的独立列里。所以这条检查只对模组段（`Module_ProcessDataCollection` 是纵表）成立；Pack 侧要按工序类型落到对应表：

| 工序类型 | 实测值落表 | 取值列 |
|---|---|---|
| 拧紧 | `Pack_BatteryScrew` | `Torque`、`Angle`、`Electric` |
| 涂胶 | `Pack_GlueData` | `GlueSpeed`/`GluePressureA`/`GlueAmountA`/`GlueWidth`… |
| 焊接 | `Pack_Welding` | `WeldOuterPower`/`WeldSpeed`/`WeldShieldGasFlow`… |
| 焊后检 | `Pack_WeldingTest` | `WeldLength_Min`/`WeldSunken_Min`/`WeldOffset_Max` |
| 称重 | `Pack_BatteryWeigh` | `Weight` |
| 电测 | `Pack_TestEOL/DCR/OCV/Capacity/ProcessInsulate/SoftFlashing` | `TestDetail`（JSON 文本） |
| 气密 | `Pack_TestBoxAir` / `Pack_BoxAirFirstCheck` | `TestDetail` |
| 相机/外观 | `Pack_BatteryCamera` / `Pack_AppearanceTesting` | `Result`/`Position` |

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-route-config/scripts/route_config.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 限值倒挂（LSL > USL） | `limits` 报倒挂 | 阻断 | 该站判定全错：立即修正限值并重算已过站批次 | 工艺 | 立即 |
| 点位数少于螺栓数 | `positions` 点位数 < 工艺要求 | 重要 | 补点位配置，未补前该站不得放行（会漏锁） | 工艺 | 24 小时内 |
| NG 出站不存在 | `ng-out` 指向的工站不在路线里 | 重要 | 补路线或改出口，NG 包会卡在系统里 | 工艺 | 24 小时内 |
| 路线版本漂移 | `drift` 显示产线实际版本 ≠ 字典 | 提示 | 同步版本号；跨版本追溯结论要标注「推断」 | 数据管理员 | 记入周报 |
| 参数从未采集 | `coverage` 某点位无任何数据 | 重要 | 查采集配置与设备接口，无数据不得声称「已控制」 | 设备 + IT | 24 小时内 |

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

输出一张「配置问题清单」：问题类型 / 路线 / 工序 / 具体列 / 当前值 / 建议值 / 影响面（引用该工序的记录数）。**不要直接改数据**，只出清单和修复 SQL 草稿。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

