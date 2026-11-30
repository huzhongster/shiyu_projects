---
name: fmg-mes-tightening
description: 分析 Pack_BatteryScrew 的多螺栓拧紧数据：按点位算一次合格率与 Cpk、识别单点偏差与螺栓顺序异常、检测记录限值与工艺配置不一致（配置漂移）、关联拧紧点位图与工艺参数。当需要评估拧紧工站稳定性、客户审核要拧紧曲线证据、或排查扭矩超差时使用。
entry: scripts/tightening.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-tightening/scripts/tightening.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 拧紧扭矩 / 角度 / 电动量分析

## 数据模型

`Pack_BatteryScrew` 一条 = 一个螺栓的一次拧紧结果：

`BatteryPackCode`、`ScrewBoltNo`（螺栓号）、`ScrewOrderNum`（拧紧顺序）、`TightenId`（一次拧紧作业）、`TightenPositionId`（点位）、`Torque`/`TorqueMin`/`TorqueMax`、`Angle`/`AngleMin`/`AngleMax`、`Electric`/`ElectricMin`/`ElectricMax`、`Result`、`FinishTime`、`EquipmentCode`、`StationCode`、`ProcessCode`、`RouteCode`、`Version`、`ScrewProgramNo`、`ReworkStatus`/`ReworkId`。

> `Pack_BatteryScrew.Result` 是 bit：**1=OK，0=NG**。不要套用生命周期表的 `Result=2`。

点位几何在 `Pack_RouteProcessTightenPosition`（`PointX`/`PointY`/`Sort`/`ScrewGunNo`/`OkImg`/`NgImg`），控制限在 `Pack_RouteProcess.ScrewTorqueMin|Max`、`ScrewAngleMin|Max`、`ScrewElectricMin|Max`。

## 一次合格 = 该包所有螺栓都 OK

单螺栓合格率会高估工站能力。按包聚合才是真实一次合格率：

```sql
WITH per_pack AS (
    SELECT BatteryPackCode, TightenId,
           COUNT(*) AS 螺栓数,
           SUM(CASE WHEN Result = 0 THEN 1 ELSE 0 END) AS NG数,
           MIN(FinishTime) AS 开始, MAX(FinishTime) AS 结束
    FROM Pack_BatteryScrew
    WHERE FinishTime >= '2026-10-01' AND FinishTime < '2026-12-01'
      AND ReworkStatus = 0 AND IsDeleted = 0
    GROUP BY BatteryPackCode, TightenId
)
SELECT COUNT(*) AS 拧紧包数,
       SUM(CASE WHEN NG数 = 0 THEN 1 ELSE 0 END) AS 一次合格包,
       CAST(100.0 * SUM(CASE WHEN NG数 = 0 THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 包级一次合格率,
       AVG(CAST(螺栓数 AS float)) AS 平均螺栓数,
       SUM(CASE WHEN 螺栓数 < 8 THEN 1 ELSE 0 END) AS 螺栓数不足包
FROM per_pack;
```

## 单点偏差（哪个点位在拖后腿）

```sql
SELECT ScrewBoltNo,
       COUNT(*) AS n,
       AVG(Torque) AS 均值, STDEV(Torque) AS σ,
       MIN(Torque) AS 最小, MAX(Torque) AS 最大,
       AVG(TorqueMax - TorqueMin) AS 公差带宽,
       CAST(100.0 * SUM(CASE WHEN Result = 0 THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS NG率
FROM Pack_BatteryScrew
WHERE FinishTime >= '2026-10-01' AND IsDeleted = 0 AND ReworkStatus = 0
GROUP BY ScrewBoltNo
ORDER BY NG率 DESC, σ DESC;
```

`σ` 明显大于其他点位 → 该点位夹具/枪头/螺纹质量有问题。`均值` 偏离中心 → 程序参数或枪的标定偏差。

## 配置漂移：记录里的限值 ≠ 工艺配置

记录表自带 `TorqueMin`/`TorqueMax` 快照，用来对比**写入当时**的限值与**当前**配置：

```sql
SELECT s.RouteCode, s.ProcessCode, s.ScrewBoltNo,
       MIN(s.TorqueMin) AS 记录最小限, MAX(s.TorqueMin) AS 记录最小限_最大,
       MIN(s.TorqueMax) AS 记录最大限, MAX(s.TorqueMax) AS 记录最大限_最大,
       rp.ScrewTorqueMin AS 当前配置Min, rp.ScrewTorqueMax AS 当前配置Max,
       COUNT(*) AS 记录数
FROM Pack_BatteryScrew s
LEFT JOIN Pack_RouteProcess rp
       ON rp.RouteCode = s.RouteCode AND rp.ProcessCode = s.ProcessCode
WHERE s.FinishTime >= '2026-10-01' AND s.IsDeleted = 0
GROUP BY s.RouteCode, s.ProcessCode, s.ScrewBoltNo, rp.ScrewTorqueMin, rp.ScrewTorqueMax
HAVING MIN(s.TorqueMin) <> MAX(s.TorqueMin)          -- 同一螺栓历史限值变过
    OR MIN(s.TorqueMin) <> rp.ScrewTorqueMin
ORDER BY 记录数 DESC;
```

限值中途变过而路线版本没变 → 追溯时无法解释当时为何判定 NG/OK，属于审核红线。

## 螺栓顺序异常

```sql
SELECT BatteryPackCode, TightenId,
       STRING_AGG(CAST(ScrewBoltNo AS varchar(10)), '->') WITHIN GROUP (ORDER BY ScrewOrderNum) AS 实际顺序
FROM Pack_BatteryScrew
WHERE FinishTime >= '2026-11-20' AND IsDeleted = 0
GROUP BY BatteryPackCode, TightenId
HAVING COUNT(DISTINCT ScrewOrderNum) <> COUNT(*);   -- 顺序号重复或缺失
```

顺序错乱常见于双枪并行（`IsScrewGun2Enabled = 1`）时 `ScrewGunNo` 未区分。

## 曲线级证据

**本库不存扭矩-角度曲线**，只有终值（`Torque`/`Angle`/`Electric`）和结果。客户要曲线时：

1. 表里没有 → 明确告知曲线在设备本地（拧紧枪控制器/上位机日志），库里只有终值。
2. 可提供 `TightenId` + `FinishTime` + `ScrewProgramNo` 供设备侧对号取曲线。
3. 不要用终值编造"曲线形状"。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-tightening/scripts/tightening.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 螺栓不齐套（点位数不足） | `pack` 命中点数少于标准 | 阻断 | 该包隔离返工，补齐所有螺栓后重新拧紧并留曲线 | 工艺 | 立即 |
| 单点扭矩偏差超限 | `points` 报某点位超上下限 | 重要 | 1) 复紧或返工；2) 校准该轴扭矩传感器 | 工艺 | 24 小时内 |
| 限值漂移（字典 ≠ 工艺卡） | `drift` 命中 | 重要 | 以工艺卡为准，改限值后重算历史合格率 | 工艺 | 24 小时内 |
| 拧紧顺序异常 | `sequence` 报顺序与工艺不符 | 重要 | 查拧紧程序与工位号映射，顺序错会影响密封性能 | 设备 + 工艺 | 24 小时内 |
| 扭矩曲线缺失 | `pack` 显示曲线记录为空 | 提示 | 查采集与存储；无曲线的螺栓无法做失效分析 | 数据管理员 | 记入周报 |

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

> 本技能另有专项排查：见上文「螺栓顺序异常」，两者结论冲突时以本节分级为准。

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

1. 包级一次合格率 + 单点 NG 率排行。
2. 控制限漂移清单（若有）。
3. 需要设备侧配合的证据清单（曲线、标定记录）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

