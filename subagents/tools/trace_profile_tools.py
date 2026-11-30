# -*- coding: utf-8 -*-
"""追溯结构化工具：一次返回电池包/模组的时间轴摘要，而不是让模型逐段跑 SQL。

``build_pack_trace_queries`` 仍是「把 SQL 交给模型执行」的兜底；这两个工具
直接执行只读查询并合并成结论，适合客户投诉、批次围堵这类需要快速看到链路
断点的场景。

所有分段查询独立降级：某张表不可用时只标记该段缺失，不让整次追溯失败。
"""
from __future__ import annotations

import re
from typing import Any

from subagents.core.tooling import tool

_CODE_RE = re.compile(r"^[A-Za-z0-9._\-]{1,80}$")
_MAX = 20


def _clean(code: str) -> str:
    text = str(code or "").strip()
    if not text or not _CODE_RE.match(text):
        raise ValueError("编码只允许字母、数字、点、下划线、短横线，长度 1~80")
    return text.replace("'", "''")


def _query(sql: str, limit: int = _MAX) -> list[dict[str, Any]]:
    from services import data_service

    payload = data_service.query(sql, max_rows=limit)
    return list(payload.get("rows") or [])


def _section(
    title: str,
    sql: str,
    render: Any,
    *,
    limit: int = _MAX,
) -> list[str]:
    try:
        rows = _query(sql, limit=limit)
    except Exception as exc:  # noqa: BLE001 - 单段失败不影响整条追溯
        return [f"### {title}", f"> 不可用：{type(exc).__name__}: {exc}"]
    if not rows:
        return [f"### {title}", "> 无记录（不是「正常」，是该段数据缺失）。"]
    return [f"### {title}", *render(rows)]


def _fail(exc: Exception) -> str:
    detail = getattr(exc, "message", "") or str(exc)
    hint = getattr(exc, "hint", "") or ""
    lines = [f"追溯失败：{detail}"]
    if hint:
        lines.append(f"提示：{hint}")
    lines.append("不要编造链路，请说明缺哪一段。")
    return "\n".join(lines)


@tool
def trace_pack_profile(battery_pack_code: str, limit: int = 12) -> str:
    """按电池包码返回结构化追溯摘要：主档、过站、工序、物料、测试与日志。

    参数：
    * battery_pack_code：电池包条码（只允许字母/数字/点/下划线/短横线）。
    * limit：每段最多返回多少条，默认 12，最大 20。

    这是摘要，不是完整明细；需要逐条核查时再用 ``build_pack_trace_queries`` +
    ``run_readonly_sql``。物料到模组、模组到包的候选关系必须标注「候选」。
    """
    try:
        code = _clean(battery_pack_code)
        cap = max(1, min(int(limit or 12), _MAX))
    except (TypeError, ValueError) as exc:
        return f"参数不合法：{exc}"

    lines = [f"## 电池包追溯：`{battery_pack_code}`"]
    master = _section(
        "主档",
        "SELECT TOP 1 BatteryPackCode, BatteryPackType, WorkOrderCode, PackStatus, "
        "CurrentStationCode, Process, TrolleyCode, StartTime, EndTime, RepairTime "
        "FROM Pack_BatteryPackInfo "
        f"WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0",
        lambda rows: [
            f"- 产品 {rows[0].get('BatteryPackType') or '—'}；工单 "
            f"{rows[0].get('WorkOrderCode') or '—'}；状态 "
            f"{rows[0].get('PackStatus')}；当前工位 "
            f"{rows[0].get('CurrentStationCode') or '—'}"
        ],
        limit=1,
    )
    lines.extend(master)
    if any("不可用" in line for line in master) or "> 无记录" in "\n".join(master):
        lines.append("> 主档都没有查到，后续分段只作为候选证据，不能据此判定链路完整。")

    lines.extend(
        _section(
            "过站",
            "SELECT TOP {limit} StationCode, InBoundTime, OutBoundTime, "
            "InBoundResult, OutBoundResult, TrolleyCode, EquipmentCode "
            "FROM Pack_StationCrossInfo "
            f"WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 "
            "ORDER BY InBoundTime DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('StationCode') or '—'}：进 "
                f"{row.get('InBoundTime') or '—'} / 出 {row.get('OutBoundTime') or '—'}"
                f"（进站 {row.get('InBoundResult')}，出站 {row.get('OutBoundResult')}）"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.extend(
        _section(
            "工序完成",
            "SELECT TOP {limit} StationCode, ProcessName, ProcessOrder, Result, "
            "StepLevel, AttemptNo, StartTime, EndTime, CycleSeconds, NGCount "
            "FROM Pack_RouteProcessLifeCycle "
            f"WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 "
            "ORDER BY StartTime DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('EndTime') or row.get('StartTime') or '—'} "
                f"{row.get('StationCode') or '—'} / {row.get('ProcessName') or '—'}"
                f"（步序 {row.get('ProcessOrder')}，层级 {row.get('StepLevel')}，"
                f"结果 {row.get('Result')}，循环 {row.get('CycleSeconds')} s）"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.extend(
        _section(
            "物料绑定",
            "SELECT TOP {limit} MaterialName, MaterialSerialNo, LotNo, Quantity, "
            "StationCode, FinishTime, MaterialType "
            "FROM Pack_BatteryMaterial "
            f"WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 "
            "ORDER BY FinishTime DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('MaterialName') or '—'} / 序列 "
                f"{row.get('MaterialSerialNo') or '—'} / 批次 {row.get('LotNo') or '—'}"
                f" × {row.get('Quantity')}（{row.get('StationCode') or '—'}）"
                for row in rows
            ],
            limit=cap,
        )
    )

    # 各测试表的结束列/程序号列并不完全同构：Capacity 用 FinishTime 且没有
    # ProgramNo。逐表按真实列拼 SQL，避免 UNION 里引用不存在的列。
    test_specs = (
        ("Pack_TestEOL", "EndTime", "ProgramNo"),
        ("Pack_TestBoxAir", "EndTime", "ProgramNo"),
        ("Pack_TestDCR", "EndTime", "ProgramNo"),
        ("Pack_TestCapacity", "FinishTime", "NULL"),
        ("Pack_TestProcessInsulate", "EndTime", "ProgramNo"),
        ("Pack_TestSoftFlashing", "EndTime", "ProgramNo"),
    )
    test_parts = []
    for table, end_col, program_expr in test_specs:
        test_parts.append(
            f"SELECT * FROM (SELECT TOP {cap} '{table}' AS TestTable, TestResult, "
            f"StartTime, [{end_col}] AS EndTime, StationCode, {program_expr} AS ProgramNo "
            f"FROM [{table}] WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 "
            f"ORDER BY [{end_col}] DESC) AS [{table}]"
        )
    tests_sql = "\nUNION ALL\n".join(test_parts)
    tests_sql += "\nORDER BY EndTime DESC, StartTime DESC"
    lines.extend(
        _section(
            "测试事件",
            tests_sql,
            lambda rows: [
                f"- {row.get('EndTime') or row.get('StartTime') or '—'} "
                f"{row.get('TestTable')}：{row.get('TestResult') or '—'}"
                f"（{row.get('StationCode') or '—'}，程序 {row.get('ProgramNo') or '—'}）"
                for row in rows
            ],
            limit=cap * 6,
        )
    )
    lines.extend(
        _section(
            "操作日志",
            "SELECT TOP {limit} CreateTime, LogType, StationCode, Message "
            "FROM LOG_OperationLog "
            f"WHERE BatteryPackCode = N'{code}' AND IsDeleted = 0 "
            "ORDER BY CreateTime DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('CreateTime') or '—'} [{row.get('LogType') or '—'}] "
                f"{str(row.get('Message') or '')[:180]}"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.append(
        "> 这是摘要；完整明细用 `build_pack_trace_queries` 逐段执行。"
        "物料/模组到包的关联若依赖 MaterialSerialNo 语义，必须标为候选。"
    )
    return "\n".join(lines)


@tool
def trace_module_profile(module_barcode: str, limit: int = 15) -> str:
    """按模组码返回结构化追溯摘要：主档、电芯/物料绑定、过站、工艺参数与候选包。

    参数：
    * module_barcode：模组条码。
    * limit：每段最多返回多少条，默认 15，最大 20。

    模组码到 Pack 的关联依赖 ``Pack_BatteryMaterial.MaterialSerialNo`` 的现场
    绑定语义，只能输出**候选包**，不能直接声称已完成围堵判定。
    """
    try:
        code = _clean(module_barcode)
        cap = max(1, min(int(limit or 15), _MAX))
    except (TypeError, ValueError) as exc:
        return f"参数不合法：{exc}"

    lines = [f"## 模组追溯：`{module_barcode}`"]
    lines.extend(
        _section(
            "主档",
            "SELECT TOP 1 ModuleBarcode, ModuleType, WorkOrderNo, "
            "WorkOrderProductType, CreateTime "
            "FROM Module_ModuleInfo "
            f"WHERE ModuleBarcode = N'{code}' AND IsDeleted = 0",
            lambda rows: [
                f"- 类型 {rows[0].get('ModuleType') or '—'}；工单 "
                f"{rows[0].get('WorkOrderNo') or '—'}；创建 "
                f"{rows[0].get('CreateTime') or '—'}"
            ],
            limit=1,
        )
    )
    lines.extend(
        _section(
            "电芯/物料绑定",
            "SELECT TOP {limit} CellPosition, MaterialBarcode, MaterialName, "
            "MaterialType, LotNo, Quantity, ProcessCode, BindTime "
            "FROM Module_ModuleMaterial "
            f"WHERE ModuleBarcode = N'{code}' AND IsDeleted = 0 "
            "ORDER BY CellPosition".replace("{limit}", str(cap)),
            lambda rows: [
                f"- 位置 {row.get('CellPosition') or '—'}："
                f"{row.get('MaterialName') or '—'} / {row.get('MaterialBarcode') or '—'}"
                f" / 批次 {row.get('LotNo') or '—'}（绑定 {row.get('BindTime') or '—'}）"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.extend(
        _section(
            "过站",
            "SELECT TOP {limit} ProcessCode, ProcessName, TransitType, "
            "TransitTime, IsSuccess, ErrorCode, ErrorMessage "
            "FROM Module_TransitRecord "
            f"WHERE MaterialBarcode = N'{code}' AND IsDeleted = 0 "
            "ORDER BY TransitTime DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('TransitTime') or '—'} {row.get('ProcessName') or '—'}"
                f"（{row.get('TransitType') or '—'}，成功 "
                f"{row.get('IsSuccess')}）"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.extend(
        _section(
            "工艺参数",
            "SELECT TOP {limit} ParamCode, ParamName, COUNT(*) AS n, "
            "AVG(TRY_CONVERT(float, ParamValue)) AS avgValue, "
            "MIN(TRY_CONVERT(float, ParamValue)) AS minValue, "
            "MAX(TRY_CONVERT(float, ParamValue)) AS maxValue, "
            "SUM(CASE WHEN JudgeResult = 0 THEN 1 ELSE 0 END) AS ng "
            "FROM Module_ProcessDataCollection "
            f"WHERE Barcode = N'{code}' AND IsDeleted = 0 "
            "GROUP BY ParamCode, ParamName ORDER BY n DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('ParamName') or row.get('ParamCode') or '—'}："
                f"n={row.get('n')}，均值 {row.get('avgValue')}，范围 "
                f"{row.get('minValue')}~{row.get('maxValue')}，NG {row.get('ng')}"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.extend(
        _section(
            "候选 Pack（依赖 MaterialSerialNo 绑定语义）",
            "SELECT DISTINCT TOP {limit} p.BatteryPackCode, p.BatteryPackType, "
            "p.WorkOrderCode, p.EndTime "
            "FROM Pack_BatteryPackInfo p "
            "JOIN Pack_BatteryMaterial bm ON bm.BatteryPackCode = p.BatteryPackCode "
            f"WHERE bm.MaterialSerialNo = N'{code}' AND p.IsDeleted = 0 "
            "AND bm.IsDeleted = 0 ORDER BY p.EndTime DESC".replace("{limit}", str(cap)),
            lambda rows: [
                f"- {row.get('BatteryPackCode')}（{row.get('BatteryPackType') or '—'}，"
                f"工单 {row.get('WorkOrderCode') or '—'}，下线 {row.get('EndTime') or '—'}）"
                for row in rows
            ],
            limit=cap,
        )
    )
    lines.append(
        "> 候选 Pack 仅表示 Pack 侧物料序列号等于该模组码；是否真实绑定必须抽样确认，"
        "不能直接作为召回范围。"
    )
    return "\n".join(lines)


TRACE_PROFILE_TOOLS = [trace_pack_profile, trace_module_profile]
