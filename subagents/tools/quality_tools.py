# -*- coding: utf-8 -*-
"""质量、工艺参数与首检工具。所有 SQL 使用字典中的真实表列。"""
from __future__ import annotations

from subagents.core import dictionary
from subagents.core.tooling import sql_tool

TEST_TABLES = {
    "Pack_TestEOL": "EndTime",
    "Pack_TestBoxAir": "EndTime",
    "Pack_TestDCR": "EndTime",
    "Pack_TestCapacity": "FinishTime",
    "Pack_TestProcessInsulate": "EndTime",
    "Pack_TestSoftFlashing": "EndTime",
}


def _time_where(start: str, end: str, column: str = "StartTime") -> str:
    return f"{column} >= '{start}' AND {column} < '{end}'"


@sql_tool
def build_test_event_query(start_time: str, end_time: str, test_table: str = "ALL") -> str:
    """Build a test-event query across six structurally compatible test tables. Use ALL or one exact table name. Pack_TestOCV is intentionally excluded because its schema has no TestResult/StartTime."""
    selected = list(TEST_TABLES) if test_table.upper() == "ALL" else [test_table]
    unknown = [t for t in selected if t not in TEST_TABLES]
    if unknown:
        return f"不支持的表：{', '.join(unknown)}；可选 {', '.join(TEST_TABLES)} 或 ALL。"
    union_parts = []
    for table in selected:
        # 同构是「结构兼容」而不是「列完全相同」：缺哪列就补 NULL，由字典判断，
        # 不要写死某张表的补丁（一张表补了新字段，写死的补丁会立刻变成错误）。
        columns = dictionary.column_names(table)
        extra = {
            name: (name if name in columns else "NULL")
            for name in ("RecipeNo", "ProgramNo", "ReworkStatus")
        }
        union_parts.append(
            f"""SELECT '{table}' AS TestTable, BatteryPackCode, BatteryPackType, WorkOrder,
       TestResult, StartTime, [{TEST_TABLES[table]}] AS EndTime,
       StationCode, EquipmentCode, Channel,
       {extra['RecipeNo']} AS RecipeNo, {extra['ProgramNo']} AS ProgramNo,
       {extra['ReworkStatus']} AS ReworkStatus
FROM [{table}]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time)}"""
        )
    union = "\nUNION ALL\n".join(union_parts)
    return f"""```sql
{union}
ORDER BY StartTime;
```

口径提醒：
- `TestResult` 必须用 `UPPER(TestResult)` 归一化，历史数据存在 `ok`/`OK` 混写。
- 六表同构不等于同一测试目的，禁止把气密首检混入批量直通率。
- 一次通过率应按电池包/工站的首次测试事件计算，不能对全部事件直接 `AVG`。"""


@sql_tool
def build_fpy_query(test_table: str, start_time: str, end_time: str) -> str:
    """Build a first-pass-yield query using the first test event per battery pack. Only accepts one of the six test tables."""
    if test_table not in TEST_TABLES:
        return f"不支持的表：{test_table}；可选 {', '.join(TEST_TABLES)}。"
    end_col = TEST_TABLES[test_table]
    return f"""```sql
WITH ranked AS (
  SELECT BatteryPackCode, TestResult, StartTime, Id,
         ROW_NUMBER() OVER (PARTITION BY BatteryPackCode ORDER BY StartTime, Id) AS rn
  FROM [{test_table}]
  WHERE IsDeleted = 0 AND {_time_where(start_time, end_time)}
)
SELECT COUNT(*) AS FirstTestPacks,
       SUM(CASE WHEN UPPER(LTRIM(RTRIM(TestResult))) = 'OK' THEN 1 ELSE 0 END) AS FirstPassPacks,
       CAST(100.0 * SUM(CASE WHEN UPPER(LTRIM(RTRIM(TestResult))) = 'OK' THEN 1 ELSE 0 END)
            / NULLIF(COUNT(*), 0) AS decimal(6,2)) AS FPYPercent
FROM ranked WHERE rn = 1;
```

> `FinishTime` 只在 `Pack_TestCapacity` 使用。若同一电池包同一时刻存在多条冲突记录，需先确认业务唯一键，不能直接认定首测。"""


@sql_tool
def build_parameter_drift_query(
    table: str,
    value_columns: str,
    group_columns: str,
    time_column: str,
    start_time: str,
    end_time: str,
) -> str:
    """Build a grouped min/max/avg/count query for measured parameter columns after validating every table and column against the dictionary."""
    try:
        info = dictionary.get_table(table)
        tname = dictionary.short(info["table"])
        available = dictionary.column_names(tname)
    except Exception as exc:
        return f"表无效：{exc}"
    values = [c.strip() for c in value_columns.split(",") if c.strip()]
    groups = [c.strip() for c in group_columns.split(",") if c.strip()]
    for col in values + groups + [time_column]:
        if col not in available:
            return f"列 `{col}` 不在 `{tname}`。可用列：{', '.join(sorted(available))}"
    if not values:
        return "至少提供一个数值列。"
    metrics = ",\n       ".join(
        f"AVG(TRY_CONVERT(float, [{c}])) AS Avg_{c}, MIN(TRY_CONVERT(float, [{c}])) AS Min_{c}, MAX(TRY_CONVERT(float, [{c}])) AS Max_{c}, COUNT([{c}]) AS N_{c}"
        for c in values
    )
    group_sql = ",\n       ".join(f"[{c}]" for c in groups) or "'ALL' AS Scope"
    group_by = f"\nGROUP BY {', '.join('[' + c + ']' for c in groups)}" if groups else ""
    return f"""```sql
SELECT {group_sql},
       {metrics},
       COUNT(*) AS RowsCount,
       SUM(CASE WHEN TRY_CONVERT(float, [{values[0]}]) IS NULL THEN 1 ELSE 0 END) AS ConvertFailures
FROM [{tname}]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time, time_column)}{group_by}
ORDER BY RowsCount DESC;
```

> 数值列若不是数值类型，`TRY_CONVERT` 的失败数必须单独报告；上下限应来自路线参数或用户提供的规格，不按字段名猜测。"""


@sql_tool
def build_vision_queries(start_time: str, end_time: str) -> str:
    """Build camera and appearance inspection queries for NG ranking and dimensional distribution."""
    return f"""## 相机检测
```sql
SELECT BatteryPackCode, CameraNumber, ProgramNumber, ProcessCode, Position,
       Result, IsRework, ReworkStatus, EquipmentCode, StationCode, CreateTime
FROM [Pack_BatteryCamera]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time, "CreateTime")}
ORDER BY CreateTime;
```
## 外观检测
```sql
SELECT BatteryPackCode, Appearance, Width, Length, Result, Position,
       ProcessCode, EquipmentCode, StationCode, CreateTime
FROM [Pack_AppearanceTesting]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time, "CreateTime")}
ORDER BY CreateTime;
```
> `Pack_BatteryCamera.Result` 字典写明 `1=OK, 2=NG`。`Appearance` 的缺陷分类字典未给出，必须先 `SELECT DISTINCT Appearance` 采样，禁止编造缺陷名称。"""


@sql_tool
def build_aux_process_queries(start_time: str, end_time: str) -> str:
    """Build Block-in-box and water-cleaning process queries, including text-to-number conversion failure counts."""
    return f"""## Block 入箱
```sql
SELECT BatteryPackCode, EquipmentCode, StationCode, BatteryPackType, TrayCode, ProcessCode,
       CleanResult, BotFilmResult,
       TRY_CONVERT(float, BBlockStroke) AS BlockStroke,
       TRY_CONVERT(float, BBlockForce) AS BlockForce,
       TRY_CONVERT(float, BInLenPres) AS InLenPressure,
       TRY_CONVERT(float, BInLen) AS InLen,
       TRY_CONVERT(float, InBoxSpeed) AS InBoxSpeed,
       SUM(CASE WHEN TRY_CONVERT(float, BBlockForce) IS NULL THEN 1 ELSE 0 END) OVER () AS ConvertFailures,
       CreateTime
FROM [Pack_BlockIntoBoxData]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time, "CreateTime")};
```
## 水冷板清洗
```sql
SELECT BatteryPackCode, EquipmentCode, StationCode, BatteryPackType, TrayCode, ProcessCode,
       CleanSpeed, CleanDist, CleanPosition, CleanResult, CreateTime
FROM [Pack_WaterCleaningData]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time, "CreateTime")};
```
> Block 表数值列可能以 varchar 存储，不能直接 SUM/AVG；先看转换失败率。水冷板 `CleanResult` 字典写明 `1=OK, 2=NG`。"""


@sql_tool
def build_ocv_distribution_query(start_time: str, end_time: str) -> str:
    """Build an OCV incoming-data distribution query for voltage, resistance, capacity and K value."""
    return f"""```sql
SELECT material_code, work_order_product_type, ocv_test_result,
       COUNT(*) AS Cells,
       AVG(TRY_CONVERT(float, ship_voltage)) AS AvgVoltage,
       AVG(TRY_CONVERT(float, acr_resistance)) AS AvgACR,
       AVG(TRY_CONVERT(float, capacity_mah)) AS AvgCapacity,
       AVG(TRY_CONVERT(float, k_value)) AS AvgK,
       MIN(TRY_CONVERT(float, k_value)) AS MinK,
       MAX(TRY_CONVERT(float, k_value)) AS MaxK
FROM [Module_CellIncomingData]
WHERE IsDeleted = 0 AND ocv_test_time >= '{start_time}' AND ocv_test_time < '{end_time}'
GROUP BY material_code, work_order_product_type, ocv_test_result
ORDER BY Cells DESC;
```

> `final_judge_status` 表示未使用/已使用/复投，不是合格/不合格。来料合格率需要明确质量限值与判定来源，不能拿该列硬算。"""


@sql_tool
def build_tightening_query(start_time: str, end_time: str) -> str:
    """Build a tightening query covering torque/angle limits, per-point deviation and rework status."""
    return f"""```sql
SELECT BatteryPackCode, ScrewBoltNo, TightenPositionId, ScrewProgramNo,
       TorqueMin, Torque, TorqueMax, AngleMin, Angle, AngleMax,
       ElectricMin, Electric, ElectricMax,
       CASE WHEN Torque < TorqueMin OR Torque > TorqueMax THEN 1 ELSE 0 END AS TorqueOutOfLimit,
       CASE WHEN Angle < AngleMin OR Angle > AngleMax THEN 1 ELSE 0 END AS AngleOutOfLimit,
       Result, ReworkStatus, EquipmentCode, StationCode, FinishTime
FROM [Pack_BatteryScrew]
WHERE IsDeleted = 0 AND {_time_where(start_time, end_time, "FinishTime")}
ORDER BY BatteryPackCode, ScrewOrderNum;
```
> 一个电池包有多个螺栓，包级合格判断必须所有点位满足；禁止直接 `AVG(Torque)` 代替逐点判定。"""


@sql_tool
def build_gluing_query(start_time: str, end_time: str) -> str:
    """Build a gluing query for speed, pressure, volume, temperature, margins and result distribution."""
    return f"""```sql
SELECT BatteryPackCode, BatteryPackType, EquipmentCode, StationCode, ProgramCode,
       GlueSpeed, GluePressureA, GluePressureB, GlueAmountA, GlueAmountB, GlueVolume,
       TemperatureControl, GelPortTemperature, LeftMargin, RightMargin, GlueSpacing,
       GlueWidth, Result, GluingPathResult, GelRuptureResult, ReworkStatus, GlueStartTime
FROM [Pack_GlueData]
WHERE IsDeleted = 0 AND GlueStartTime >= '{start_time}' AND GlueStartTime < '{end_time}'
ORDER BY GlueStartTime;
```
> 不要凭列名猜 `Result` 的 OK/NG 编码；先 `SELECT DISTINCT Result`。当前字典未写全该枚举。"""


@sql_tool
def build_welding_query(start_time: str, end_time: str) -> str:
    """Build a welding process plus post-weld geometry query joined by pack, station and position."""
    return f"""```sql
SELECT w.BatteryPackCode, w.StationCode, w.Position, w.WeldType,
       w.WeldOuterPower, w.WeldInnerPower, w.WeldSpeed, w.WeldAmp, w.WeldPressure,
       w.WeldShieldGasFlow, w.WeldDefocus, w.Result AS WeldResult,
       t.WeldLength_Min, t.WeldLength_Max, t.WeldWidth_Min, t.WeldWidth_Max,
       t.WeldSunken_Min, t.WeldBulge_Max, t.WeldOffset_Max, t.Result AS WeldTestResult
FROM [Pack_Welding] w
LEFT JOIN [Pack_WeldingTest] t
  ON t.BatteryPackCode = w.BatteryPackCode
 AND t.StationCode = w.StationCode
 AND t.Position = w.Position
WHERE w.IsDeleted = 0 AND (t.Id IS NULL OR t.IsDeleted = 0)
  AND w.CreateTime >= '{start_time}' AND w.CreateTime < '{end_time}'
ORDER BY w.BatteryPackCode, w.Position;
```
> 联合分析前先确认 `Position` 与 `Location` 的绑定层级，避免一焊多检造成笛卡尔放大。"""


QUALITY_TOOLS = [
    build_test_event_query,
    build_fpy_query,
    build_parameter_drift_query,
    build_vision_queries,
    build_aux_process_queries,
    build_ocv_distribution_query,
    build_tightening_query,
    build_gluing_query,
    build_welding_query,
]
