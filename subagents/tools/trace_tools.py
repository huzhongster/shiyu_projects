# -*- coding: utf-8 -*-
"""追溯与围堵工具：生成按真实列名拼接的分步 SQL，不直接执行。"""
from __future__ import annotations

from subagents.core.tooling import sql_tool

TEST_TABLES = [
    "Pack_TestEOL", "Pack_TestBoxAir", "Pack_TestDCR",
    "Pack_TestCapacity", "Pack_TestProcessInsulate", "Pack_TestSoftFlashing",
]


def _q(value: str) -> str:
    return value.replace("'", "''")


@sql_tool
def build_pack_trace_queries(battery_pack_code: str) -> str:
    """Build an ordered SQL bundle for one battery pack: master record, station crossings, step lifecycle, material/module bindings, tests and operation logs. Execute each SELECT separately with run_readonly_sql."""
    code = _q(battery_pack_code)
    tests = "\nUNION ALL\n".join(
        f"SELECT '{t}' AS TestTable, BatteryPackCode, TestResult, StartTime, "
        + ("FinishTime" if t == "Pack_TestCapacity" else "EndTime")
        + f" AS EndTime, StationCode, EquipmentCode FROM [{t}] "
        + f"WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0"
        for t in TEST_TABLES
    )
    return f"""## 1. 电池包主档
```sql
SELECT * FROM [Pack_BatteryPackInfo] WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0;
```
## 2. 工站进出站
```sql
SELECT * FROM [Pack_StationCrossInfo] WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 ORDER BY InBoundTime;
```
## 3. 工步生命周期（父子工步需按 StepLevel 分开看）
```sql
SELECT * FROM [Pack_RouteProcessLifeCycle] WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 ORDER BY StartTime, StepLevel, ProcessOrder;
```
## 4. 物料与模组绑定
```sql
SELECT * FROM [Pack_BatteryMaterial] WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 ORDER BY CreateTime;
```
## 5. 测试事件（六张同构表）
```sql
{tests}
ORDER BY StartTime;
```
## 6. 操作日志
```sql
SELECT * FROM [LOG_OperationLog] WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 ORDER BY CreateTime;
```"""


@sql_tool
def build_module_trace_queries(module_barcode: str) -> str:
    """Build SQL for one module: module master, bound cells/materials, process data, transit records and any pack-side usage candidates."""
    code = _q(module_barcode)
    return f"""## 1. 模组主档
```sql
SELECT * FROM [Module_ModuleInfo] WHERE ModuleBarcode = N'{code}' AND IsDeleted = 0;
```
## 2. 模组物料/电芯绑定
```sql
SELECT * FROM [Module_ModuleMaterial] WHERE ModuleBarcode = N'{code}' AND IsDeleted = 0 ORDER BY CellPosition;
```
## 3. 工艺数据纵表
```sql
SELECT * FROM [Module_ProcessDataCollection] WHERE ModuleBarcode = N'{code}' AND IsDeleted = 0 ORDER BY CollectTime;
```
## 4. 模组过站
```sql
SELECT * FROM [Module_TransitRecord] WHERE ModuleBarcode = N'{code}' AND IsDeleted = 0 ORDER BY InBoundTime;
```
## 5. Pack 侧可能引用（按物料序列号候选，需抽样确认语义）
```sql
SELECT * FROM [Pack_BatteryMaterial] WHERE MaterialSerialNo = N'{code}' AND IsDeleted = 0;
```"""


@sql_tool
def build_cell_containment_queries(cell_barcode: str) -> str:
    """Build a containment SQL bundle for one cell: incoming record, module binding, and candidate finished packs through module material serials."""
    code = _q(cell_barcode)
    return f"""## 1. 电芯来料
```sql
SELECT * FROM [Module_CellIncomingData] WHERE cell_barcode = N'{code}' AND IsDeleted = 0;
```
## 2. 所在模组
```sql
SELECT * FROM [Module_ModuleMaterial] WHERE MaterialBarcode = N'{code}' AND IsDeleted = 0;
```
## 3. 模组主档
```sql
SELECT m.* FROM [Module_ModuleInfo] m
JOIN [Module_ModuleMaterial] mm ON mm.ModuleBarcode = m.ModuleBarcode
WHERE mm.MaterialBarcode = N'{code}' AND m.IsDeleted = 0 AND mm.IsDeleted = 0;
```
## 4. 候选电池包（依赖 Pack 侧 MaterialSerialNo 与模组码的现场绑定语义）
```sql
SELECT p.* FROM [Pack_BatteryPackInfo] p
JOIN [Pack_BatteryMaterial] bm ON bm.BatteryPackCode = p.BatteryPackCode
WHERE bm.MaterialSerialNo IN (
  SELECT ModuleBarcode FROM [Module_ModuleMaterial] WHERE MaterialBarcode = N'{code}' AND IsDeleted = 0
) AND p.IsDeleted = 0 AND bm.IsDeleted = 0;
```"""


@sql_tool
def build_lot_containment_queries(lot_no: str) -> str:
    """Build SQL to find all packs/modules exposed to a material lot. Returns candidate paths and explicitly marks joins needing field-semantic confirmation."""
    lot = _q(lot_no)
    return f"""## 1. Pack 侧直接绑定
```sql
SELECT BatteryPackCode, MaterialName, MaterialSerialNo, LotNo, Quantity, FinishTime
FROM [Pack_BatteryMaterial] WHERE LotNo = N'{lot}' AND IsDeleted = 0 ORDER BY FinishTime;
```
## 2. 物料批次状态
```sql
SELECT * FROM [Pack_BatteryMaterialBatch] WHERE LotNo = N'{lot}' AND IsDeleted = 0;
```
## 3. 模组侧直接绑定
```sql
SELECT ModuleBarcode, MaterialBarcode, MaterialName, LotNo, CellPosition, BindTime
FROM [Module_ModuleMaterial] WHERE LotNo = N'{lot}' AND IsDeleted = 0 ORDER BY ModuleBarcode, CellPosition;
```
## 4. 候选包级扩散
```sql
SELECT DISTINCT p.BatteryPackCode, p.BatteryPackType, p.WorkOrderCode, p.EndTime
FROM [Pack_BatteryPackInfo] p
JOIN [Pack_BatteryMaterial] bm ON bm.BatteryPackCode = p.BatteryPackCode
WHERE bm.LotNo = N'{lot}' AND p.IsDeleted = 0 AND bm.IsDeleted = 0;
```
## 5. 模组到包的候选关联
> 模组码与 Pack 侧物料序列的绑定语义必须先用样本确认，禁止直接把候选结果当成最终围堵范围。
```sql
SELECT DISTINCT p.BatteryPackCode, mm.ModuleBarcode
FROM [Module_ModuleMaterial] mm
JOIN [Pack_BatteryMaterial] bm ON bm.MaterialSerialNo = mm.ModuleBarcode
JOIN [Pack_BatteryPackInfo] p ON p.BatteryPackCode = bm.BatteryPackCode
WHERE mm.LotNo = N'{lot}' AND mm.IsDeleted = 0 AND bm.IsDeleted = 0 AND p.IsDeleted = 0;
```"""


TRACE_TOOLS = [
    build_pack_trace_queries,
    build_module_trace_queries,
    build_cell_containment_queries,
    build_lot_containment_queries,
]
