# -*- coding: utf-8 -*-
"""生产执行、主数据、发号器、首检与上传对账工具。"""
from __future__ import annotations

from subagents.core import dictionary
from subagents.core.tooling import sql_tool


def _where_time(start: str, end: str, column: str = "CreateTime") -> str:
    return f"{column} >= '{start}' AND {column} < '{end}'"


@sql_tool
def build_workorder_progress_query(work_order_code: str = "", start_time: str = "", end_time: str = "") -> str:
    """Build work-order progress and BOM variance queries. Work order code is optional; time range filters on master CreateTime."""
    code_filter = f" AND wo.WorkOrderCode = N'{work_order_code}'" if work_order_code else ""
    time_filter = f" AND wo.CreateTime >= '{start_time}' AND wo.CreateTime < '{end_time}'" if start_time and end_time else ""
    return f"""## 工单计划 vs 已生产
```sql
SELECT wo.WorkOrderCode, wo.OrderCode, wo.OrderType, wo.CustomerPartNo, wo.OrderStatus,
       wo.RequiredQty, wo.ProducedQty, wo.RequiredQty - wo.ProducedQty AS Gap,
       wo.PlanStart, wo.PlanEnd
FROM [Factory_WorkOrder] wo
WHERE wo.IsDeleted = 0{code_filter}{time_filter}
ORDER BY wo.PlanStart DESC;
```
## BOM 用量
```sql
SELECT wo.WorkOrderCode, bi.BomCode, bi.MaterialCode, bi.MaterialName,
       bi.Quantity AS BomQty, bi.IsNecessary
FROM [Factory_WorkOrder] wo
JOIN [Factory_BomMain] bm ON bm.BomCode = wo.FFMDLCPLX AND bm.IsDeleted = 0
JOIN [Factory_BomItem] bi ON bi.BomCode = bm.BomCode AND bi.IsDeleted = 0
WHERE wo.IsDeleted = 0{code_filter};
```
> `ProducedQty` 是已生产主口径；按 `OrderType`（1 电芯 / 2、3 模组 / 4 Pack）对账，
> **不要用 `Pack_BatteryPackInfo` 去算模组/电芯工单**。Pack 良品/NG 另看 `PackStatus`。
> `Factory_WorkOrder.FFMDLCPLX` 到 `Factory_BomMain.BomCode` 的对应关系需先用样本确认；不要把候选字段直接当已确认外键。"""


@sql_tool
def build_material_exposure_query(lot_no: str) -> str:
    """Build material batch status, consumption and exposed-pack queries for one lot."""
    lot = lot_no.replace("'", "''")
    return f"""```sql
SELECT b.*, 
       CASE WHEN b.ExpiredDate IS NOT NULL AND b.ExpiredDate < CAST(GETDATE() AS date) THEN 1 ELSE 0 END AS ExpiredCandidate
FROM [Pack_BatteryMaterialBatch] b
WHERE b.LotNo = N'{lot}' AND b.IsDeleted = 0;

SELECT m.BatteryPackCode, m.MaterialName, m.MaterialSerialNo, m.Quantity, m.ConsumeNum,
       m.FinishTime, m.StationCode, m.ReworkStatus
FROM [Pack_BatteryMaterial] m
WHERE m.LotNo = N'{lot}' AND m.IsDeleted = 0
ORDER BY m.FinishTime;
```
> `IsForced` 字典含义是“是否强制下料”，不是强制上料或审批放行；`ExpiredDate` 的有效期口径需按物料类型确认。"""


@sql_tool
def build_masterdata_consistency_queries(product_code: str = "") -> str:
    """Build read-only checks for product-to-customer-part, BOM, route/step/parameter links and ERP/MES material mappings."""
    product_filter = f" WHERE p.ProductCode = N'{product_code}'" if product_code else " WHERE p.IsDeleted = 0"
    if product_code:
        product_filter += " AND p.IsDeleted = 0"
    return f"""## 产品主数据断链
```sql
SELECT p.ProductCode, p.ProductName, p.ProductType, p.MaterialCode, p.BomCode,
       p.PathCode, p.StepCode, p.ParamCode, p.PlcFormula,
       CASE WHEN b.BomCode IS NULL THEN 1 ELSE 0 END AS MissingBom,
       CASE WHEN r.RouteCode IS NULL THEN 1 ELSE 0 END AS MissingRouteCandidate
FROM [Factory_Product] p
LEFT JOIN [Factory_BomMain] b ON b.BomCode = p.BomCode AND b.IsDeleted = 0
LEFT JOIN [Pack_Route] r ON r.RouteCode = p.PathCode AND r.IsDeleted = 0
{product_filter};
```
## 客户零件号映射
```sql
SELECT wt.CustomerPartNo, wt.ProductType, wt.ProductCode, p.ProductName
FROM [Factory_WorkOrderType] wt
LEFT JOIN [Factory_Product] p ON p.ProductCode = wt.ProductCode AND p.IsDeleted = 0
WHERE wt.IsDeleted = 0{(" AND wt.ProductCode = N'" + product_code + "'") if product_code else ""};
```
## ERP/MES 物料双编码
```sql
SELECT MaterialCode, COUNT(*) AS RowsPerCode, COUNT(DISTINCT FmMaterialCode) AS FmCodes,
       COUNT(DISTINCT MaterialUnit) AS Units
FROM [Factory_Material]
WHERE IsDeleted = 0
GROUP BY MaterialCode
HAVING COUNT(*) > 1 OR COUNT(DISTINCT FmMaterialCode) > 1 OR COUNT(DISTINCT MaterialUnit) > 1;
```
> `Factory_Product.MaterialCode` 注释是客户零件号，不等于 ERP 物料编码。`PathCode/StepCode/ParamCode` 的父子关系需按路线配置核实。"""


@sql_tool
def build_first_article_queries(start_time: str, end_time: str) -> str:
    """Build first-article coverage checks for Pack air-tight first check, module first-check barcode and OCV first check."""
    return f"""## 1. 气密首检 vs 批量气密
```sql
SELECT fc.BatteryPackCode, fc.StationCode, fc.RecipeNo, fc.ProgramNo, fc.TestResult, fc.CreateTime
FROM [Pack_BoxAirFirstCheck] fc
WHERE fc.IsDeleted = 0 AND {_where_time(start_time, end_time)}
ORDER BY fc.CreateTime;
```
## 2. 模组首检条码
```sql
SELECT Barcode, TrolleyCode, ProductType, StationCode, WorkStationName, CreateTime
FROM [Module_FirstCheckBarcode]
WHERE IsDeleted = 0 AND {_where_time(start_time, end_time)}
ORDER BY CreateTime;
```
## 3. OCV 首检（只记录内阻，不判定）
```sql
SELECT cell_barcode, internal_resistance, process_code, equipment_code, CreateTime
FROM [Module_OcvFirstCheck]
WHERE IsDeleted = 0 AND {_where_time(start_time, end_time)}
ORDER BY CreateTime;
```
## 4. 有生产但同工站无首检候选
```sql
SELECT DISTINCT lc.StationCode, CAST(lc.StartTime AS date) AS ProductionDate
FROM [Pack_RouteProcessLifeCycle] lc
WHERE lc.IsDeleted = 0 AND {_where_time(start_time, end_time, "lc.StartTime")}
  AND NOT EXISTS (
    SELECT 1 FROM [Pack_BoxAirFirstCheck] fc
    WHERE fc.StationCode = lc.StationCode AND fc.IsDeleted = 0
      AND CAST(fc.CreateTime AS date) = CAST(lc.StartTime AS date)
  );
```
> 首检频次、换型后时限属于现场制度，字典没有配置表；没有制度输入时只能报告覆盖缺口，不能自行判定违规。"""


@sql_tool
def build_sequence_audit_queries(seq_date: str) -> str:
    """Build sequence generator consistency checks for Pack line codes and module short/long barcode serials on a yyyyMMdd date."""
    return f"""## Pack 发号器重复/异常
```sql
SELECT LineCode, SeqDate, COUNT(*) AS RowsPerKey, MIN(CurrentSeq) AS MinSeq,
       MAX(CurrentSeq) AS MaxSeq, SUM(CASE WHEN CurrentSeq <= 0 THEN 1 ELSE 0 END) AS NonPositive
FROM [Factory_CodeSeq]
WHERE IsDeleted = 0 AND SeqDate = '{seq_date}'
GROUP BY LineCode, SeqDate
HAVING COUNT(*) > 1 OR MIN(CurrentSeq) <= 0;
```
## 模组长短码发号器
```sql
SELECT SerialKey, SerialDate, COUNT(*) AS RowsPerKey, MIN(CurrentSerial) AS MinSerial,
       MAX(CurrentSerial) AS MaxSerial, SUM(CASE WHEN CurrentSerial <= 0 THEN 1 ELSE 0 END) AS NonPositive
FROM [Module_BarcodeSerial]
WHERE IsDeleted = 0 AND SerialDate = '{seq_date}'
GROUP BY SerialKey, SerialDate
HAVING COUNT(*) > 1 OR MIN(CurrentSerial) <= 0;
```
## 当日已生成号段
```sql
SELECT BatteryPackCode, SerialNo, [Date], CreateTime
FROM [Pack_BatteryPackInfo]
WHERE IsDeleted = 0 AND [Date] = '{seq_date}'
ORDER BY SerialNo;
```
> 发号器当前值与已发最大序列的“断号”检查必须按 `SerialKey` 和日期分段，不能跨长短模组或跨日比较。"""


@sql_tool
def build_oee_queries(start_time: str, end_time: str) -> str:
    """Build cycle-time, bottleneck and output queries. OEE cannot be completed without planned production time and downtime reasons."""
    return f"""## 工步节拍（父子工步分开）
```sql
SELECT StepLevel, ProcessCode, ProcessName, COUNT(*) AS Executions,
       AVG(CAST(CycleSeconds AS float)) AS AvgCycleSeconds,
       MAX(CycleSeconds) AS MaxCycleSeconds
FROM [Pack_RouteProcessLifeCycle]
WHERE IsDeleted = 0 AND {_where_time(start_time, end_time, "StartTime")}
GROUP BY StepLevel, ProcessCode, ProcessName
ORDER BY StepLevel, AvgCycleSeconds DESC;
```
## 工站产量
```sql
SELECT StationCode, COUNT(DISTINCT BatteryPackCode) AS Packs,
       MIN(InBoundTime) AS FirstIn, MAX(OutBoundTime) AS LastOut
FROM [Pack_StationCrossInfo]
WHERE IsDeleted = 0 AND InBoundTime >= '{start_time}' AND InBoundTime < '{end_time}'
GROUP BY StationCode ORDER BY Packs DESC;
```
## 返修/重复执行
```sql
SELECT ExecutionType, COUNT(*) AS Executions, COUNT(DISTINCT BatteryPackCode) AS Packs
FROM [Pack_RouteProcessLifeCycle]
WHERE IsDeleted = 0 AND {_where_time(start_time, end_time, "StartTime")}
GROUP BY ExecutionType;
```
> 字典没有班次、计划停机、保养计划表；只能算节拍、产量和可用性代理指标，不能伪造完整 OEE。"""


@sql_tool
def build_cell_ingest_recon_queries(start_time: str, end_time: str) -> str:
    """Build three-stage reconciliation across raw upload task logs, incoming cell data and MES upload call logs."""
    return f"""## 1. 原始上传任务日志
```sql
SELECT task, step, ok, http, COUNT(*) AS Events, MIN(ts) AS FirstTs, MAX(ts) AS LastTs
FROM [mes_upload_log_mes_log]
WHERE ts >= '{start_time}' AND ts < '{end_time}'
GROUP BY task, step, ok, http ORDER BY Events DESC;
```
## 2. 正式来料批次
```sql
SELECT upload_batch_no, COUNT(*) AS Cells, COUNT(DISTINCT cell_barcode) AS DistinctCells,
       MIN(upload_seq) AS MinSeq, MAX(upload_seq) AS MaxSeq, MIN(import_time) AS FirstImport
FROM [Module_CellIncomingData]
WHERE IsDeleted = 0 AND import_time >= '{start_time}' AND import_time < '{end_time}'
GROUP BY upload_batch_no ORDER BY Cells DESC;
```
## 3. MES 上传调用
```sql
SELECT is_success, COUNT(*) AS Calls, COUNT(DISTINCT cell_barcode) AS Cells,
       SUM(CASE WHEN error_message IS NOT NULL AND error_message <> '' THEN 1 ELSE 0 END) AS ErrorRows
FROM [Module_MesUploadLog]
WHERE IsDeleted = 0 AND CreateTime >= '{start_time}' AND CreateTime < '{end_time}'
GROUP BY is_success;
```
## 4. 已入库未成功上传候选
```sql
SELECT i.cell_barcode, i.upload_batch_no, i.import_time
FROM [Module_CellIncomingData] i
WHERE i.IsDeleted = 0 AND i.import_time >= '{start_time}' AND i.import_time < '{end_time}'
  AND NOT EXISTS (
    SELECT 1 FROM [Module_MesUploadLog] u
    WHERE u.cell_barcode = i.cell_barcode AND u.is_success = 1 AND u.IsDeleted = 0
  );
```
> 原始日志 `ts` 的单位和时区必须抽样确认；三段数量相等不是充分条件，还要按批次与条码去重。"""


@sql_tool
def build_intralogistics_queries(start_time: str, end_time: str) -> str:
    """Build AGV request health, trolley conflict and station waiting queries. PushStatus=0/1/2 is documented; always sample before relying on it."""
    return f"""## AGV 请求健康度
```sql
SELECT TaskType, PushStatus, ResponseCode, COUNT(*) AS Requests,
       SUM(CASE WHEN RobotTaskCode IS NULL OR RobotTaskCode = '' THEN 1 ELSE 0 END) AS MissingRobotTask,
       AVG(DATEDIFF(second, FirstPushTime, LastPushTime)) AS AvgRetrySpanSeconds,
       MAX(RetryCount) AS MaxRetry
FROM [LOG_TransportRequestPushLog]
WHERE IsDeleted = 0 AND FirstPushTime >= '{start_time}' AND FirstPushTime < '{end_time}'
GROUP BY TaskType, PushStatus, ResponseCode
ORDER BY Requests DESC;
```
## 台车同时占用多个包/工站
```sql
SELECT TrolleyCode, COUNT(DISTINCT BatteryPackCode) AS Packs,
       COUNT(DISTINCT StationCode) AS Stations
FROM [Pack_StationCrossInfo]
WHERE IsDeleted = 0 AND InBoundTime < '{end_time}'
  AND (OutBoundTime IS NULL OR OutBoundTime >= '{start_time}')
GROUP BY TrolleyCode
HAVING COUNT(DISTINCT BatteryPackCode) > 1 OR COUNT(DISTINCT StationCode) > 1;
```
> `PushStatus=1` 只说明上抛成功，仍需检查 `ResponseCode` 的业务成功码，避免“伪成功”。"""


@sql_tool
def build_equipment_queries(start_time: str, end_time: str) -> str:
    """Build equipment status, button call and application release queries. Alarm tables are deprecated and must not support MTBF or downtime."""
    return f"""## 设备状态
```sql
SELECT EquipmentCode, EquipmentStatus, WorkStationName, StationCode, IsOutLine,
       OnlineMode, IsAuto, IsCheck, CreateTime
FROM [Pack_EquipmentStatus]
WHERE IsDeleted = 0 AND {_where_time(start_time, end_time)}
ORDER BY EquipmentCode, CreateTime;
```
## 按钮呼叫
```sql
SELECT StationCode, ButtonType, CallType, ButtonTimes, CreateTime
FROM [Pack_ButtonCallRecord]
WHERE IsDeleted = 0 AND {_where_time(start_time, end_time)}
ORDER BY CreateTime;
```
## 上位机发布包
```sql
SELECT ApplicationCode, VersionNo, ReleaseChannel, PublishStatus, MinSupportedVersion,
       Sha256, PublishedAt
FROM [SYS_ApplicationRelease]
WHERE IsDeleted = 0 ORDER BY PublishedAt DESC;
```
> `Pack_EquipmentAlarmConfig` 注释写明弃用，`Pack_EquipmentAlarmLog` 为暂时弃用。没有设备当前安装版本遥测表，不能证明现场一致性。"""


@sql_tool
def build_integration_queries(start_time: str, end_time: str) -> str:
    """Build health queries for process-report, station-cross, work-order receive and BH trace integrations."""
    return f"""## 报工推送
```sql
SELECT PushStatus, ResponseCode, COUNT(*) AS Events, SUM(RetryCount) AS Retries
FROM [LOG_ProcessReportPushLog]
WHERE IsDeleted = 0 AND CreateTime >= '{start_time}' AND CreateTime < '{end_time}'
GROUP BY PushStatus, ResponseCode ORDER BY Events DESC;
```
## 进出站推送
```sql
SELECT Direction, PushStatus, COUNT(*) AS Events
FROM [LOG_StationCrossPushLog]
WHERE IsDeleted = 0 AND RequestTime >= '{start_time}' AND RequestTime < '{end_time}'
GROUP BY Direction, PushStatus ORDER BY Events DESC;
```
## 工单接收
```sql
SELECT InterfaceType, HandleStatus, SUM(TotalCount) AS Total, SUM(SuccessCount) AS Success,
       SUM(FailCount) AS Failed, COUNT(*) AS Calls
FROM [LOG_WorkOrderReceiveLog]
WHERE IsDeleted = 0 AND CreateTime >= '{start_time}' AND CreateTime < '{end_time}'
GROUP BY InterfaceType, HandleStatus ORDER BY Calls DESC;
```
## BH 追溯
```sql
SELECT PushType, IsSuccess, COUNT(*) AS Events, SUM(PushCount) AS Pushes
FROM [Factory_BhTraceLog]
WHERE IsDeleted = 0 AND PushTime >= '{start_time}' AND PushTime < '{end_time}'
GROUP BY PushType, IsSuccess;
```
> `PushStatus`、`HandleStatus` 的完整枚举字典未写全，先 `SELECT DISTINCT` 再定义成功率。"""


@sql_tool
def build_print_chain_query(start_time: str, end_time: str) -> str:
    """Build print job and receipt timeline queries. Status is a string enum, never compare it to integers."""
    return f"""```sql
SELECT j.id, j.scenario_code, j.workstation_code, j.template_id, j.template_version_id,
       j.printer_device_key, j.status, j.dispatch_attempts, j.last_error_code,
       j.created_at, j.updated_at, j.last_receipt_at,
       r.status AS receipt_status, r.occurred_at, r.error_code, r.error_message
FROM [Print_Job] j
LEFT JOIN [Print_JobReceipt] r ON r.job_id = j.id AND r.deleted_at IS NULL
WHERE j.deleted_at IS NULL AND j.created_at >= '{start_time}' AND j.created_at < '{end_time}'
ORDER BY j.created_at DESC;
```
> `Print_Job.status` 与 `Print_JobReceipt.status` 是 `Pending/Printing/Success/Failed` 字符串。`Success` 仅表示已发送，不保证物理出纸。"""


@sql_tool
def build_permission_matrix_query(user_code: str = "") -> str:
    """Build role-menu-button permission queries. MenuButtonCodes is a comma-separated string and must be matched with delimiters."""
    user_filter = f" AND e.EmpCode = N'{user_code}'" if user_code else ""
    return f"""```sql
SELECT e.EmpCode, e.EmpName, r.ID AS RoleID, r.Name AS RoleName,
       rm.SystemID, rm.MenuID, m.MenuName, m.RouterPath, rm.MenuButtonCodes
FROM [SYS_Employee] e
JOIN [SYS_RoleUsers] ru ON ru.UserID = e.UserID AND ru.IsDeleted = 0
JOIN [SYS_Role] r ON r.ID = ru.RoleID AND r.IsDeleted = 0
JOIN [SYS_RoleMenu] rm ON rm.RoleID = r.ID AND rm.IsDeleted = 0
LEFT JOIN [SYS_Menu] m ON m.ID = rm.MenuID AND m.IsDeleted = 0
WHERE e.IsDeleted = 0{user_filter}
ORDER BY e.EmpCode, r.Name, m.Sort;
```
> 按钮权限必须使用 `',' + MenuButtonCodes + ',' LIKE '%,CODE,%'`，否则 `ADD` 会误匹配 `ADMIN`。"""


@sql_tool
def build_retention_size_query(table: str, time_column: str = "") -> str:
    """Build row-count and large-column storage estimates for one real table. Do not run with production write credentials."""
    try:
        info = dictionary.get_table(table)
        tname = dictionary.short(info["table"])
        available = dictionary.column_names(tname)
    except Exception as exc:
        return f"表无效：{exc}"
    if time_column and time_column not in available:
        return f"时间列 `{time_column}` 不在 `{tname}`。"
    large = [c for c in info["columns"] if str(c.get("type", "")).lower() in {"text", "ntext", "image", "varbinary", "nvarchar", "varchar"}]
    size_expr = ",\n       ".join(
        f"SUM(DATALENGTH([{c['name']}])) AS Bytes_{c['name']}" for c in large[:12]
    ) or "0 AS NoLargeColumn"
    time_select = f", MIN([{time_column}]) AS MinTime, MAX([{time_column}]) AS MaxTime" if time_column else ""
    return f"""```sql
SELECT COUNT_BIG(*) AS RowsCount,
       {size_expr}{time_select}
FROM [{tname}]
WHERE {("[" + time_column + "] IS NOT NULL") if time_column else "1 = 1"};
```
> 这是估算，不代表备份、索引和日志空间。大批量表先看执行计划与分区，避免全表扫描影响生产。"""


@sql_tool
def build_json_profile_query(table: str, json_column: str, top: int = 5000) -> str:
    """Build a SQL Server OPENJSON key/type/empty-rate profile for a real JSON column after validating it."""
    try:
        info = dictionary.get_table(table)
        tname = dictionary.short(info["table"])
        available = dictionary.column_names(tname)
    except Exception as exc:
        return f"表无效：{exc}"
    if json_column not in available:
        return f"列 `{json_column}` 不在 `{tname}`。"
    return f"""```sql
WITH src AS (
  SELECT TOP {max(1, min(top, 20000))} [{json_column}] AS payload
  FROM [{tname}]
  WHERE [{json_column}] IS NOT NULL AND ISJSON([{json_column}]) = 1
)
SELECT j.[key] AS JsonKey, COUNT(*) AS Occurrences,
       COUNT(DISTINCT j.[type]) AS TypeCount,
       SUM(CASE WHEN j.[value] IS NULL OR j.[value] = '' THEN 1 ELSE 0 END) AS EmptyValues,
       MIN(j.[value]) AS SampleMin, MAX(j.[value]) AS SampleMax
FROM src
CROSS APPLY OPENJSON(src.payload) j
GROUP BY j.[key]
ORDER BY Occurrences DESC;
```
> 没有 JSON 样本时不能推断键结构。该查询只覆盖 `ISJSON=1` 的记录，坏 JSON 需单独统计。"""


PRODUCTION_TOOLS = [
    build_workorder_progress_query,
    build_material_exposure_query,
    build_masterdata_consistency_queries,
    build_first_article_queries,
    build_sequence_audit_queries,
    build_oee_queries,
    build_cell_ingest_recon_queries,
    build_intralogistics_queries,
    build_equipment_queries,
    build_integration_queries,
    build_print_chain_query,
    build_permission_matrix_query,
    build_retention_size_query,
    build_json_profile_query,
]
