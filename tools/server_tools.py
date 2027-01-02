# -*- coding: utf-8 -*-
"""tools.server_tools —— Agent 可调用的取数与分析工具。

设计原则（与 changcheng_project 一致，但更严格）
------------------------------------------------
1. **工具是唯一事实来源**。模型不允许凭记忆回答数字，因此每个工具都必须返回
   「数据 + 口径 + 空结果说明」三件套。
2. **错误是给模型看的输入，不是给运维看的日志**。所有异常都翻译成结构化信封::

       {"ok": false, "kind": "sql_error", "error": "...", "hint": "..."}

   不带栈回溯。模型读到 ``hint`` 就能自己改查询，比让人工介入快得多。
3. **口径陷阱写在 docstring 里**。docstring 就是工具描述，会被拼进每一次模型请求。
   把「涂装参数结果只在 MySQL，TDengine 存的是设备测点」写在 `mes_sql` 的
   描述里，比写在系统提示词里更贴近使用场景。
4. **只读**。所有查询经 ``jac_db`` / ``jac_graph`` 的只读守卫；写入路径不存在。

工具清单
--------
    mes_sql             MES 事实库只读 SQL
    toolsnet_sql        ToolsNet 拧紧库只读 SQL（SQL Server / schema ACDC）
    list_points         56 个涂装工艺参数点目录
    describe_point      点位定义 + 规格限 + 观测画像
    point_capability    涂装参数能力指数（Cpk/Cpl/Cpu/Cp/Ppk/Pp）
    ts_query            时序取数（TDengine 宽表，测点=列名）
    ts_profile          时序统计画像（均值/极值/趋势，轻量）
    render_ts_chart     注册答案下方趋势图（只回元数据，曲线由 /ts/chart 拉取）
    graph_trace         全链路追溯（VIN/批次/点位/设备）
    graph_overview      图谱规模与标签分布
    run_skill           调用 skills/ 下的技能脚本
    finalize_report     落盘 markdown 报告
"""
from __future__ import annotations

import importlib
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from langchain_core.tools import tool

from core import db_driver
from core.paths import PROJECT_ROOT, ensure_skill_path

logger = logging.getLogger("jac_s800.tools")

# ── 共享库惰性导入 ──
# 不在模块顶层 import jac_*：那会在服务启动时就加载 pandas/numpy/pymysql/neo4j，
# 拖慢冷启动，也让「只跑 /health」的场景无谓地依赖三个数据库驱动。
_LIB: dict[str, Any] = {}


def _lib(name: str) -> Any:
    """惰性导入 ``skills/_shared/<name>.py``（平铺导入）。"""
    mod = _LIB.get(name)
    if mod is None:
        ensure_skill_path()
        mod = importlib.import_module(name)
        _LIB[name] = mod
    return mod


# ── 序列化与信封 ──
def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", "replace")
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    return str(value)


def _render(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=_jsonable)


def _fail(kind: str, error: str, hint: str = "", **extra: Any) -> str:
    return _render({"ok": False, "kind": kind, "error": error, "hint": hint, **extra})


_IDENT_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


def _ident(value: str, label: str) -> str:
    """校验「编码类」入参（设备号/点位号/测点列名），挡住 SQL/Cypher 注入。"""
    v = (value or "").strip()
    if not v:
        raise ValueError(f"{label} 不能为空")
    if not _IDENT_RE.match(v):
        raise ValueError(f"{label} 只允许字母数字与 _.- ，收到 {value!r}")
    return v


def _as_date(value: str | None, default: date) -> date:
    """把 ``YYYY-MM-DD`` / ``YYYY-MM-DDTHH:MM:SS`` 解析成 date。"""
    if not value:
        return default
    text = value.strip().replace("/", "-")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError as e:
        raise ValueError(f"时间格式应为 YYYY-MM-DD 或 ISO8601，收到 {value!r}") from e


def _mysql_bounds(days: int) -> tuple[str, str]:
    """以「数据中最后一条涂装参数记录」为锚点回溯 N 天，返回 ``[start, end]`` 日期串。

    不用 ``date.today()``：POC 数据的生产区间固定在 2026-08-13→2026-11-12，
    与容器时钟解耦才能让「近 30 天」在半年后复现同样的结论。
    """
    jac_db = _lib("jac_db")
    last = jac_db.scalar("SELECT MAX(ts) FROM mes_paint_param_result")
    end = last.date() if isinstance(last, datetime) else _as_date(str(last)[:10], date.today())
    return (end - timedelta(days=max(days, 1))).isoformat(), end.isoformat()


# ============================================================
# 1. MySQL 事实库
# ============================================================

@tool
def mes_sql(sql: str, max_rows: int = 200) -> str:
    """在江淮涂装 MES 事实库（MySQL，库名 jac_paint_mes，24 张表）上执行只读 SQL（仅 SELECT/WITH）。

    常用表与关键列：
    - mes_paint_param_result(230048 行)：vin, order_no, process_code, process_name, station_code,
      point_id, param_name, equipment_id, ts（时间列）, measure_value, target_value,
      lower_limit, upper_limit, unit, status_code（OK/NOK）,
      error_code（E-LOW/E-HIGH/E-DEV/E-MISS）, sample_seq, operator_id, shift, batch_no
    - mes_paint_process_spec(56)：point_id, process_code, process_name, station_code, param_name,
      unit, target_value, lower_limit, upper_limit, criticality, nature, standard_ref, equipment_id
    - mes_vehicle(4108)：vin, order_no, vehicle_model, color, produce_date, shift, vehicle_status
    - mes_defect_event(190)：event_id, vin, station_code, defect_part, defect_code, severity, detect_time, disposition
    - mes_spc_event：spc_id, point_id, monitor_param, chart_type, rule_name, trigger_time, actual_value, lcl, cl, ucl, alarm_level, vin
    - mes_iqc_inspection：inspect_no, material_no, batch_no, supplier_name, inspect_item, actual_val, judge_result
    - mes_supplier_profile：supplier_code, level_code, abnormal_freq, rpn_avg, quality_score, risk_level, snapshot_date（快照表，需去重）
    - mes_equipment_health：equipment_id, health_score, degrade_metric, root_cause_cat, snapshot_date（快照表，需去重）
    - mes_equipment(113)：equipment_id（区域/系统/设备）, device_code, resource_type（设备/工位）, area_name, system_code
    - mes_paint_curve_feature：curve_id, record_id, curve_type, pmt_peak_c, film_mean, scatter_6sigma, judge_result
    - mes_rectify_order：rw_no, source, problem_desc, resp_dept, measure, status, verify_result
    - mes_material_bom, mes_trace_link, mes_supplier, mes_work_order, mes_fmea_failure_mode

    口径提醒：
    1. 涂装参数结果**只存在 MySQL**（230,048 行）；TDengine 存的是设备六测点
       （100 台设备按 1 分钟采样；数据覆盖范围与行数以实时查询为准），两者不是同一实体，不要相加也不要互相校验。
    2. 涂装缺陷码 10 个：D-PRT / D-ORO / D-SAG / D-COL / D-CRA / D-PIN / D-BLM / D-ADH / D-GLS / D-SEAL。
    3. 良率分母是 79 个生产日（2026-08-13→2026-11-12，周日停产），不是 92 个日历日。
    4. 快照表（*_profile / *_health）按业务键取最新 snapshot_date 后再统计。

    Args:
        sql: 单条只读 SQL。聚合查询可放心写；明细查询请自带 LIMIT。
        max_rows: 返回行数上限（默认 200，超过会截断并标注）。
    """
    cap = max(1, min(int(max_rows), 2000))
    try:
        jac_db = _lib("jac_db")
        # 多取 1 行用来判断"后面还有没有"。只取 cap 行时，"恰好 cap 行"既可能是被截断
        # 也可能正好取完，无法区分——旧实现用 `len(rows) >= cap` 判 truncated，
        # 于是 200 行的结果一律被标成"已截断"，模型会误以为还有数据没看到。
        rows = jac_db.query(sql, limit=cap + 1)
    except ValueError as e:  # 只读守卫 / 参数错误
        return _fail("readonly_guard", str(e), "只允许 SELECT / WITH 查询。")
    except Exception as e:  # noqa: BLE001  pymysql 异常带列名提示，直接回给模型
        name = type(e).__name__
        hint = "检查表名/列名拼写；时间列是 ts，状态列是 status_code、错误列是 error_code。"
        if "Unknown column" in str(e) or "doesn't exist" in str(e):
            hint = "列名或表名不存在。可先用 SELECT * ... LIMIT 1 确认列名，或参考系统提示词中的列清单。"
        return _fail("sql_error", f"{name}: {e}", hint)

    truncated = len(rows) > cap
    if truncated:
        rows = rows[:cap]
    return _render(
        {
            "ok": True,
            "n_rows": len(rows),
            "truncated": truncated,
            "columns": list(rows[0].keys()) if rows else [],
            "rows": rows,
            "note": "结果被行数上限截断，聚合请改用 COUNT/SUM/AVG 而不是拉明细。" if truncated else "",
        }
    )


# ============================================================
# 1b. ToolsNet（Atlas Copco 拧紧机）原始质量记录
# ============================================================

#: 允许查询的 schema。**只开 ``ACDC``**：``TNDC_Legacy`` 是旧版 PowerFocus 键表、
#: ``master`` / ``sys`` 是系统库，跟拧紧质量分析无关，放开只会扩大误查面。
_TOOLSNET_SCHEMAS = frozenset({"ACDC"})

#: 允许查询的表白名单（``ACDC`` schema 下与拧紧质量分析相关的 31 张表）。
#:
#: 不放开的典型表：``Graph`` / ``UnBoundGraph``（曲线二进制，几百 KB 一行，
#: 模型读不动也解析不出）、``EventParameterFloat/Int/String``（设备事件噪声）、
#: ``*Keys``（旧版键表）。确实要查时找运维评估后再加。
_TOOLSNET_TABLES = frozenset({
    # 结果主体
    "Result", "ResultTightening", "ResultToTool", "ResultStatusType",
    "ResultStep", "ResultStepIndex", "ResultStepValueFloat",
    "ResultExtraInformation", "ResultToResultExtraInformation",
    "ResultIdentification", "ResultToResultIdentifier",
    "ResultToErrorInformation", "ErrorInformation",
    "ResultToShift", "ResultToJobResult", "JobResult",
    # 工具（枪）与程序
    "Tool", "ToolType", "ToolToUnit", "Program", "ProgramType",
    "ProgramParameter", "ProgramParameterType", "ProgramData",
    # 单元 / 位置 / 班次
    "Unit", "UnitToProgram", "Position", "Shift", "ShiftGroup",
    "ShiftToShiftGroup", "ShiftGroupStructure",
})

#: 从 SQL 里抓 ``FROM`` / ``JOIN`` 后的目标（``schema.Table`` 或 ``Table``）。
_TSQL_TARGET_RE = re.compile(
    r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)",
    re.IGNORECASE,
)

#: 抓 CTE 名（``WITH x AS (`` / ``, y AS (``），它们的 ``FROM x`` 不算库表。
_TSQL_CTE_RE = re.compile(
    r"\b(?:with|,)\s+([A-Za-z_][A-Za-z0-9_]*)\s+as\s*\(", re.IGNORECASE
)


def _toolsnet_guard(sql: str) -> str:
    """表白名单校验。返回空串表示通过，否则返回拒绝原因。

    只做「能不能查」的判断，不做语法解析：``FROM ACDC.Result r``、
    ``JOIN ResultTightening rt``、``FROM [ACDC].[Result]`` 三种写法都要认。
    子查询里的 ``FROM`` 同样会被抓到——这正是想要的（``IN (SELECT … FROM master.x)``
    必须被拦）。
    """
    text = re.sub(r"[\[\]`\"]", "", sql or "")
    schemas = {s.lower() for s in _TOOLSNET_SCHEMAS}
    tables = {t.lower() for t in _TOOLSNET_TABLES}
    # CTE 名字会被 ``FROM x`` 抓到，但它是本地定义的，不是库表
    ctes = {m.lower() for m in _TSQL_CTE_RE.findall(text)}
    for raw in _TSQL_TARGET_RE.findall(text):
        parts = raw.split(".")
        if len(parts) == 1 and parts[0].lower() in ctes:
            continue
        schema = "ACDC" if len(parts) == 1 else parts[0]
        table = parts[-1]
        if schema.lower() not in schemas:
            return f"schema {schema!r} 不在白名单（只允许 ACDC）"
        if table.lower() not in tables:
            return (
                f"表 {table!r} 不在白名单"
                f"（共 {len(_TOOLSNET_TABLES)} 张：{', '.join(sorted(_TOOLSNET_TABLES)[:6])} …）"
            )
    return ""


@tool
def toolsnet_sql(sql: str, max_rows: int = 200) -> str:
    """在 Atlas Copco ToolsNet 拧紧库（SQL Server，schema ``ACDC``）上执行只读 SQL（仅 SELECT/WITH）。

    这是**涂装车间拧紧机（Atlas Copco / PowerFocus）的原始拧紧结果**，与 MySQL 的
    ``mes_paint_param_result``（涂装工艺参数）是两个系统、两份数据，**不能相加也不能互查**。

    关键表与列：
    - ACDC.Result：结果主体。ID（主键）、ResultDateTime（时间列）、ProgramID、
      ResultStatusTypeID、UnitID、PositionID、ResultStatusType（关联表）
    - ACDC.ResultTightening：拧紧量实测值。ResultID、FinalTorque（终拧扭矩 Nm）、
      FinalAngle（终拧角度 °）、RundownAngle（拧入角度 °）、
      以及各自的状态列 FinalTorqueStatusID / FinalAngleStatusID / RundownAngleStatusID
    - ACDC.ResultToTool → ACDC.Tool：枪映射。Tool.SerialNumber（枪序列号，前端「选枪」用的就是它）、
      Tool.Identifier（枪名）、Tool.MaxTorque（额定扭矩，判「超物理量程」用）
    - ACDC.ResultStatusType：LanguageConstant（'OK' / 'NOK' / 'NIO' 等文本）、ID（数字）
    - ACDC.Program / ProgramParameter / ProgramParameterType：程序与程序限值。
      ProgramParameterTypeID：1=Final Torque、2=Final Angle、8=Rundown Angle；
      ProgramParameter.LimitLow / LimitHigh / ParameterValue 是规格限
    - ACDC.Unit / Position / Shift / JobResult：工位、位置、班次、作业批次

    三条必须遵守的口径（写错就是错误答案）：
    1. **时间锚点是 ``MAX(ResultDateTime)``，不是本机当前时间。** 本库的 ResultDateTime
       远到 2026-12，用 ``GETDATE()`` 算「近 24 小时」几乎必空。正确写法：
       ``WHERE r.ResultDateTime >= DATEADD(HOUR,-24,(SELECT MAX(ResultDateTime) FROM ACDC.Result))``。
    2. **OK/NOK 只能按 ``ResultStatusType.LanguageConstant`` 判断，不能按数字 ID。**
       该表是随机分布的全状态集合，ID 与业务语义在不同安装间不稳定。
    3. **明细查询必须自带 ``ResultDateTime`` 谓词 + 行数上限。** ``ACDC.Result``
       是十万级大表，裸 ``SELECT *`` 会扫全表。工具已用 ``fetchmany`` 截断返回，
       但扫库成本已经发生——请用 ``TOP (n)`` 或时间窗收窄。

    排序约定：明细一律 ``ORDER BY r.ResultDateTime DESC``（最新在前）。

    Args:
        sql: 单条只读 SQL（T-SQL 方言，不能写 MySQL 的 ``LIMIT``；用 ``SELECT TOP (n)``）。
        max_rows: 返回给模型的行数上限（默认 200，硬上限 200）。超过会被截断并标注。
    """
    cap = max(1, min(int(max_rows), 200))
    reason = _toolsnet_guard(sql)
    if reason:
        return _fail(
            "table_not_allowed",
            reason,
            "只允许查询 ACDC schema 下的拧紧结果/枪/程序/班次白名单表；"
            "曲线表 Graph 与旧版 *Keys 表不开放。",
        )
    try:
        tn = _lib("toolsnet_db")
        # 多取 1 行用来区分「恰好 cap 行」与「被截断」——理由同 mes_sql。
        rows = tn.query(sql, limit=cap + 1)
    except PermissionError as e:
        return _fail("readonly_guard", str(e), "只允许 SELECT / WITH 查询。")
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        if name == "ToolsNetUnavailable":
            return _fail(
                "store_unavailable",
                str(e),
                "ToolsNet（Atlas Copco SQL Server）未接入或连接失败："
                "检查 config/db_config.json 的 toolsnet 段与 pyodbc/ODBC Driver 18。",
            )
        hint = "T-SQL 方言：用 SELECT TOP (n) 而不是 LIMIT；时间加法用 DATEADD。"
        if "Invalid object name" in str(e) or "Invalid column name" in str(e):
            hint = "表名或列名不存在。可先 SELECT TOP 1 * FROM ACDC.<表> 确认列名。"
        return _fail("sql_error", f"{name}: {e}", hint)

    truncated = len(rows) > cap
    if truncated:
        rows = rows[:cap]
    return _render(
        {
            "ok": True,
            "source": "toolsnet",
            "n_rows": len(rows),
            "truncated": truncated,
            "columns": list(rows[0].keys()) if rows else [],
            "rows": rows,
            "note": (
                "结果被行数上限截断，聚合请改用 COUNT/SUM/AVG 而不是拉明细。"
                if truncated else ""
            ),
        }
    )


# ============================================================
# 2. 点位目录 / 规格限 / 能力指数
# ============================================================

@tool
def list_points(process: str = "") -> str:
    """列出 56 个涂装工艺参数点的目录（10 个工序）。

    不确定 point_id 编码规则时**先调本工具**，不要凭猜测拼 point_id。

    Args:
        process: 可选，按工序过滤：前处理 / 电泳 / 电泳烘干 / 中涂 / 面漆 / 套色 / 返修 / 质检 / 输调漆 / 输送。留空返回全部。
    """
    try:
        jac_dict = _lib("jac_dict")
        points = jac_dict.points()
    except Exception as e:  # noqa: BLE001
        return _fail("dict_error", f"{type(e).__name__}: {e}", "运行 python tools/gen_dictionary.py 重新生成字典。")

    want = (process or "").strip()
    items = []
    for pid, p in sorted(points.items()):
        if want and p.get("process_name") != want:
            continue
        items.append(
            {
                "point_id": pid,
                "param_name": p.get("param_name"),
                "process_name": p.get("process_name"),
                "station_code": p.get("station_code"),
                "equipment_id": p.get("equipment_id"),
                "unit": p.get("unit"),
                "target_value": p.get("target_value"),
                "value_range": [p.get("lower_limit"), p.get("upper_limit")],
                "criticality": p.get("criticality"),
                "seq": p.get("seq"),
            }
        )
    if not items:
        return _render(
            {
                "ok": True,
                "n": 0,
                "points": [],
                "processes": jac_dict.processes(),
                "note": f"工序 {want!r} 下没有参数点；可用工序见 processes 字段。",
            }
        )
    return _render({"ok": True, "n": len(items), "processes": jac_dict.processes(), "points": items})


@tool
def describe_point(point_id: str) -> str:
    """读取单个点位的完整定义、规格限与历史观测画像。

    规格限是 Cpk 计算的**唯一合法来源**（conf/jac_spec_limits.json）。
    若该点位没有合法规格限，本工具会返回 ok=false / kind=no_spec_limit，
    此时不允许计算 Cpk，也不允许用 ±3σ 反推规格限。

    Args:
        point_id: 参数点编码，如 MQ-03、ZT-08（前两位=工序，后两位=序号）。
    """
    try:
        pid = _ident(point_id, "point_id")
    except ValueError as e:
        return _fail("bad_input", str(e), "参数点编码形如 MQ-03 / ZT-08。")

    try:
        jac_dict = _lib("jac_dict")
        jac_specs = _lib("jac_specs")
        point = jac_dict.point(pid)
        if point is None:
            return _fail(
                "unknown_point",
                f"点位 {pid} 不存在",
                f"可用点位：{', '.join(jac_dict.point_ids()[:20])} …",
            )
        payload: dict[str, Any] = {
            "ok": True,
            "point_id": pid,
            "label": jac_dict.label(pid),
            "definition": point,
        }
        try:
            payload["spec_limits"] = jac_specs.require_limits(pid)
            payload["spec_source"] = "conf/jac_spec_limits.json"
        except (KeyError, ValueError) as e:
            payload["spec_limits"] = None
            payload["spec_limits_error"] = str(e)
            payload["spec_source"] = "conf/jac_spec_limits.json（无有效规格限）"
        return _render(payload)
    except FileNotFoundError as e:
        return _fail("missing_artifact", str(e), "运行 python tools/gen_dictionary.py 重新生成字典与规格限。")
    except Exception as e:  # noqa: BLE001
        return _fail("internal", f"{type(e).__name__}: {e}", "")


@tool
def point_capability(point_id: str, days: int = 90, shift: str = "", start: str = "", end: str = "") -> str:
    """计算单个参数点的涂装过程能力指数（Cp / Cpk / Cpl / Cpu / Ppk）。

    判级标准：Cpk≥1.67 优秀 / ≥1.33 合格 / ≥1.00 临界 / ≥0.67 不足 / <0.67 严重不足。
    Cpk 用批内标准差（移动极差/d2），Ppk 用总体标准差；两者差距大说明过程有漂移。
    样本范围默认取「数据末尾向前 90 天」，避免依赖容器时钟。

    Args:
        point_id: 参数点编码，如 MQ-03。
        days: 未给 start/end 时，从数据末尾向前回溯的天数（默认 90）。
        shift: 可选班次过滤，A 或 B。
        start: 可选起始日期 YYYY-MM-DD。
        end: 可选结束日期 YYYY-MM-DD。
    """
    try:
        pid = _ident(point_id, "point_id")
        sh = (shift or "").strip().upper()
        if sh and sh not in ("A", "B"):
            raise ValueError("shift 只能是 A / B")
        jac_db = _lib("jac_db")
        jac_specs = _lib("jac_specs")
        if start or end:
            default_start, default_end = _mysql_bounds(max(days, 1))
            d0 = _as_date(start, _as_date(default_start, date.today())).isoformat()
            d1 = _as_date(end, _as_date(default_end, date.today())).isoformat()
        else:
            d0, d1 = _mysql_bounds(max(days, 1))

        sql = (
            "SELECT measure_value, status_code FROM mes_paint_param_result "
            "WHERE point_id=%s AND ts >= %s AND ts < "
            f"{db_driver.sql_add_days('%s', 1, jac_db.db_config().get('dialect'))} "
            "AND measure_value IS NOT NULL"
        )
        params: list[Any] = [pid, d0, d1]
        if sh:
            sql += " AND shift=%s"
            params.append(sh)
        rows = jac_db.query(sql, params, limit=None)
    except ValueError as e:
        return _fail("bad_input", str(e), "参数校验失败，请检查点位编码 / 班次 / 日期格式。")
    except Exception as e:  # noqa: BLE001
        return _fail("sql_error", f"{type(e).__name__}: {e}", "检查数据库连通性与表结构。")

    values = [float(r["measure_value"]) for r in rows]
    if not values:
        return _render(
            {
                "ok": True,
                "point_id": pid,
                "n": 0,
                "window": {"start": d0, "end": d1, "shift": sh or "全部"},
                "result": None,
                "note": "该条件下没有任何涂装参数记录，无法计算能力指数。请确认点位编码与时间范围。",
            }
        )

    try:
        report = jac_specs.capability(pid, values)
    except (KeyError, ValueError) as e:
        return _fail(
            "no_spec_limit",
            f"点位 {pid} 缺少有效规格限，禁止计算 Cpk：{e}",
            "不允许用 ±3σ 反推规格限。可改为报告实际分布（均值/极差/超差计数）。",
        )

    nok = sum(1 for r in rows if str(r.get("status_code") or "").upper() == "NOK")
    payload = {
        "ok": True,
        "point_id": pid,
        "window": {"start": d0, "end": d1, "shift": sh or "全部"},
        "n": len(values),
        "n_nok": nok,
        "nok_rate_pct": round(nok / len(values) * 100, 3),
        "capability": report,
        "limits": jac_specs.limits(pid),
        "note": (
            "Cpk 使用批内标准差（移动极差/d2）估计，Ppk 使用总体标准差；"
            "两者差距大说明过程存在漂移或异常批次。"
        ),
    }
    return _render(payload)


# ============================================================
# 3. TDengine 时序（宽表：测点是列名，不是 tag）
# ============================================================

#: 逻辑名 → 超级表（库名映射在 ``jac_ts.TD_TABLEDB``：equip/env/alarm → paint_ts）
TD_SUPERTABLES = ("equip", "env", "alarm")

_AGG_FUNCS = ("avg", "min", "max", "sum", "count", "spread")


def _sql_str(value: str) -> str:
    """把字符串安全地嵌进 TDengine 单引号字面量。"""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _every_seconds(every: str) -> int:
    """``30m`` / ``1h`` / ``1d`` → 秒（``INTERVAL`` 只认秒）。"""
    m = re.match(r"^(\d+)([smhd])$", (every or "").strip().lower())
    if not m:
        raise ValueError("every 形如 30m / 1h / 1d")
    unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    return max(1, int(m.group(1)) * unit)


def _as_date_default(start: str, end: str, *, days: int) -> tuple[date, date]:
    """TDengine 侧时间窗：以「数据末尾」为锚点，缺省回溯 days 天。

    不用 ``date.today()``：本项目时序数据是历史数据集，数据末尾以实时查询为准，
    用今天做锚点可能查到空集。
    """
    if start and end:
        return _as_date(start, date.today()), _as_date(end, date.today())
    jac_ts = _lib("jac_ts")
    end_d = None
    try:
        rows = jac_ts.td_query(
            f"SELECT MAX(ts) AS t FROM {jac_ts.td_table('equip')}")
        last = jac_ts.td_local(rows[0].get("t")) if rows else None
        if last:
            end_d = last.date()
    except Exception:  # noqa: BLE001  取不到就退回今天
        end_d = None
    end_d = end_d or date.today()
    # days=N 表示"含 end 当天在内一共 N 个自然日"，不是 N+1 天。
    start_d = _as_date(start, end_d - timedelta(days=max(days, 1) - 1))
    return start_d, _as_date(end, end_d)


@tool
def ts_query(
    metric: str,
    supertable: str = "equip",
    device: str = "",
    entity: str = "",
    area: str = "",
    run_state: int = -1,
    days: int = 30,
    start: str = "",
    end: str = "",
    agg: str = "",
    every: str = "1h",
    limit: int = 300,
) -> str:
    """查询 TDengine 时序库并返回「序列 + 描述统计」。

    存储形态是**宽表**（一行 = 一台设备一分钟，一个测点是一**列**），
    没有 ``param_code`` / ``field`` / ``shift`` 这类概念。三张超级表结构不一：

    | supertable | 表 | 列（测点） | 行数 |
    |---|---|---|---|
    | equip | paint_ts.st_equip_metric | temp_c / bearing_index / bearing_temp_c / speed_rpm / vib_mm_s / unbalance_um / current_a / voltage_v | 100 台设备按 1 分钟采样；行数与覆盖范围以实时查询为准 |
    | env | paint_ts.st_env_metric | temp_c / humidity_pct / pressure_pa / pm_pct / dew_point_c | 0（演示库未造数）|
    | alarm | paint_ts.st_alarm_event | alarm_code / alarm_level / metric_code / metric_value / threshold / duration_ms / message（非数值列）| 0（演示库未造数）|

    口径提醒：
    1. 时间窗按天传入即可（YYYY-MM-DD）；工具内部转成毫秒 epoch 并在返回时用
       ``jac_ts.td_local()`` 还原成本地时间（REST 直接吐出的是 UTC 的 Z 串，切前 10 位会差一天）。
    2. **temp_c 一列三种语义**：涂装烘箱 OVEN ≈145℃、前处理 PRETREAT ≈38℃、后处理 TREAT ≈68℃。
       求整表均值得到的是无意义的混合温度，必须按 ``area_name`` / 设备分组或只查单台设备。
    3. 停机行**不是 NULL**：``run_state=0`` 时 speed_rpm=0、unbalance_um=NULL。
       要「真实运行态水平」请传 ``run_state=1``，否则停机零值会把均值拉低。
    4. 数据覆盖范围与行数以实时查询为准（先查 ``MIN(ts)`` / ``MAX(ts)``）；``voltage_v`` 全库为空，``bearing_temp_c`` 是 FAN/PUMP 的合成补充列。
    5. 涂装参数结果只存在于 MySQL（mes_paint_param_result）；TDengine 存的是设备测点，
       两者不是同一实体，**禁止相加或互相校验**。

    Args:
        metric: 测点列名，如 temp_c / vib_mm_s。equip 表只能取 8 个列之一。
        supertable: equip（默认）/ env / alarm。
        device: device_code（tag device_code）。可能跨区域复用：命中多张子表时会
            返回 ``ambiguous_device``，不会静默合并；此时改用 ``entity``。
        entity: 设备实体：子表名（如 ``d_spmt02_eau103fan061_ma1``）或
            ``区域/系统/设备`` uid。与 ``device`` 二选一，优先用它。
        area: 区域名（tag area_name），如 面漆喷房排风；可用于收敛复用码。
        run_state: 0=只取停机行，1=只取运行行，-1=不限（默认）。
        days: 未给 start/end 时的回溯自然日数（含 end 当天，默认 30）。
        start: 起始日期 YYYY-MM-DD。
        end: 结束日期 YYYY-MM-DD。
        agg: 聚合函数 avg / min / max / sum / count / spread，留空返回原始点。
        every: 聚合窗口，如 30m / 1h / 1d（仅 agg 非空时生效）。
        limit: 返回序列的最大点数（默认 300）。
    """
    try:
        st = (supertable or "equip").strip().lower()
        if st not in TD_SUPERTABLES:
            raise ValueError(f"supertable 只能是 {TD_SUPERTABLES} 之一")
        column = (metric or "").strip()
        jac_ts = _lib("jac_ts")
        if not column:
            raise ValueError(
                "metric 必填（TDengine 的测点就是列名），equip 表可选 "
                + ", ".join(sorted(jac_ts.TD_METRIC_COLUMNS))
            )
        if st == "equip" and column not in jac_ts.TD_METRIC_COLUMNS:
            raise ValueError(
                f"equip 表的测点列只有 {sorted(jac_ts.TD_METRIC_COLUMNS)}，收到 {column!r}"
            )
        _ident(column, "metric")
        if entity and device:
            raise ValueError("entity 与 device 只能给一个：entity 传子表名/uid，device 传 device_code")
        if device:
            _ident(device, "device")
        if area:
            if len(area) > 32 or any(ch in area for ch in "'\"`;"):
                raise ValueError("area 传区域名（≤32 字符，不能含引号或分号）")

        ident = (entity or device or "").strip()
        resolved_tbname = ""
        if ident and st == "equip":
            jac_dict = _lib("jac_dict")
            matches = jac_dict.resolve_equipment(ident)
            if area and len(matches) > 1:
                matches = [m for m in matches
                           if str(m.get("area_name") or "") == area
                           or str(m.get("area_code") or "") == area]
            if not matches:
                scope = f"或与 area={area!r} 不匹配" if area else ""
                raise ValueError(
                    f"设备 {ident!r} 不存在{scope}（equip 表）；先用 "
                    "run_skill(jac-tdengine-skill, [\"devices\", \"--code\", ...]) "
                    "查子表名，或改用 区域/系统/设备 uid"
                )
            if len(matches) > 1:
                return _fail(
                    "ambiguous_device",
                    f"设备标识 {ident!r} 命中 {len(matches)} 张子表，无法确定是哪一台",
                    "改用 entity 传子表名或 区域/系统/设备 uid；候选见 candidates",
                    candidates=[{
                        "tbname": m.get("subtable_name"),
                        "uid": m.get("uid"),
                        "device_code": m.get("device_code"),
                        "area_name": m.get("area_name"),
                        "system_code": m.get("system_code"),
                    } for m in matches],
                )
            resolved_tbname = str(matches[0].get("subtable_name") or "")
        elif ident and entity:
            raise ValueError("env / alarm 表没有设备注册表；请用 device 传 device_code")

        if run_state not in (-1, 0, 1):
            raise ValueError("run_state 只能是 0（停机）/ 1（运行）/ -1（不限）")
        fn = (agg or "").strip().lower()
        if fn and fn not in _AGG_FUNCS:
            raise ValueError(f"agg 只能是 {'/'.join(_AGG_FUNCS)} 或留空")
        interval = _every_seconds(every) if fn else 0

        d_start, d_end = _as_date_default(start, end, days=days)
        if d_start > d_end:
            raise ValueError(f"时间窗反了：start={d_start} > end={d_end}")
        t0 = jac_ts.td_day(d_start.isoformat())
        t1 = jac_ts.td_day(d_end.isoformat()) + 86_400_000 - 1
        wheres = [jac_ts.td_ts_clause(t0, t1), f"{column} IS NOT NULL"]
        if resolved_tbname:
            wheres.append(f"tbname = '{_sql_str(resolved_tbname)}'")
        elif device:
            wheres.append(f"device_code = '{_sql_str(device)}'")
        if area and not resolved_tbname:
            wheres.append(f"area_name = '{_sql_str(area)}'")
        if run_state in (0, 1):
            wheres.append(f"run_state = {run_state}")
        table = jac_ts.td_table(st)
        cond = " AND ".join(w for w in wheres if w)
        if fn:
            sql = (
                f"SELECT _wstart AS ts, {fn}({column}) AS v, COUNT({column}) AS n "
                f"FROM {table} WHERE {cond} INTERVAL({interval}s) ORDER BY ts"
            )
        else:
            sql = f"SELECT ts, {column} AS v FROM {table} WHERE {cond} ORDER BY ts"

        sk = _lib("jac_stats")
        rows = jac_ts.td_query(sql)
    except ValueError as e:
        return _fail("bad_input", str(e), "参数不合法，请对照工具说明修正。")
    except Exception as e:  # noqa: BLE001
        try:
            td_url = str(_lib("jac_ts").td_config().get("url") or "")
        except Exception:  # noqa: BLE001 —— 诊断失败不能盖住原始错误
            td_url = ""
        return _fail(
            "store_error",
            f"{type(e).__name__}: {e}",
            f"检查 TDengine REST 连通性（{td_url or '当前配置'}）与库名；时间窗应为 YYYY-MM-DD。",
        )

    points: list[dict[str, Any]] = []
    for r in rows:
        t = jac_ts.td_local(r.get("ts"))
        points.append({"time": t.isoformat() if t else r.get("ts"), "value": r.get("v")})

    values = [float(p["value"]) for p in points if isinstance(p["value"], (int, float))]
    payload: dict[str, Any] = {
        "ok": True,
        "supertable": st,
        "table": table,
        "filters": {
            "metric": column,
            "device": device or None,
            "entity": entity or None,
            "resolved_tbname": resolved_tbname or None,
            "area": area or None,
            "run_state": run_state if run_state in (0, 1) else None,
            "agg": fn or "raw",
            "every": every if fn else None,
            "window": [d_start.isoformat(), d_end.isoformat()],
        },
        "n": len(values),
        "sql": sql,
    }
    if values:
        payload["summary"] = sk.describe(values)
        payload["series"] = points[: max(1, min(int(limit), 3000))]
        if len(points) > len(payload["series"]):
            payload["series_truncated_from"] = len(points)
    else:
        payload["summary"] = None
        payload["series"] = []
        payload["note"] = (
            "该条件在时序库中无数据。常见原因：①env / alarm 两张超级表在演示库中是空的（0 行）；"
            "②时间窗超出实际数据覆盖范围（先查 MIN(ts)/MAX(ts)）；③设备标识拼写不符；"
            "④该测点列在这台设备上本来就没有值（全库看 voltage_v 恒空）。"
        )
        payload["hint"] = (
            "设备身份优先用 entity（子表名/uid），device 是可能复用的 device_code；"
            "查子表先跑 run_skill(jac-tdengine-skill, [\"devices\", \"--code\", ...])。"
        )
    return _render(payload)


@tool
def ts_profile(
    metric: str,
    device: str = "",
    entity: str = "",
    supertable: str = "equip",
    area: str = "",
    run_state: int = 1,
    days: int = 30,
    start: str = "",
    end: str = "",
) -> str:
    """给某个时序测点做「轻量统计画像」：只管结论，不返回明细序列。

    适合回答"某测点近期什么水平 / 有没有漂移 / 波动多大"。返回：
    样本量、均值、标准差、min/max、中位数、P95、变异系数，以及**按小时均值序列**
    计算的线性趋势（斜率 / 方向 / R²）。按 ``every`` 聚合后的每个点是一个采样窗口。

    默认 ``run_state=1``：停机行里 speed_rpm=0、unbalance_um=NULL，
    混入会把均值拉低——要「运行态水平」就不要改成 -1。

    Args:
        metric: 测点列名，如 temp_c / vib_mm_s / current_a。
        device: device_code；可能跨区域复用，命中多张子表会报 ``ambiguous_device``。
        entity: 设备实体：子表名或 ``区域/系统/设备`` uid。与 ``device`` 二选一，优先用它。
        supertable: equip（默认）/ env / alarm。
        area: 区域名；可用于收敛复用的 device_code。
        run_state: 1=只看运行行（默认），0=只看停机行，-1=不限。
        days: 回溯自然日数（含 end 当天，默认 30，锚点为数据末尾）。
        start: 起始日期 YYYY-MM-DD。
        end: 结束日期 YYYY-MM-DD。
    """
    raw = ts_query.invoke(
        {
            "metric": metric,
            "supertable": supertable,
            "device": device,
            "entity": entity,
            "area": area,
            "run_state": run_state,
            "days": days,
            "start": start,
            "end": end,
            "agg": "avg",
            "every": "1h",
            "limit": 400,
        }
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if not payload.get("ok") or not payload.get("n"):
        return _render(payload)

    try:
        sk = _lib("jac_stats")
        series = payload.get("series") or []
        daily = [float(p["value"]) for p in series if isinstance(p.get("value"), (int, float))]
        trend = sk.linear_fit(list(range(len(daily))), daily) if len(daily) >= 3 else None
        if trend and trend.get("slope") is not None:
            payload["trend"] = {
                "slope_per_window": round(float(trend["slope"]), 4),
                "window": (payload.get("filters") or {}).get("every") or "raw",
                "direction": sk.trend_direction(daily),
                "r_squared": round(float(trend.get("r2", 0.0)), 4),
            }
            payload["trend_note"] = (
                "斜率为「每个采样窗口（默认 1 小时均值）的平均变化量」；"
                "窗口少于 3 个不判趋势，R²<0.3 时不要声称存在趋势。"
            )
    except Exception as e:  # noqa: BLE001
        payload["trend_error"] = f"{type(e).__name__}: {e}"

    payload.pop("series", None)
    payload.pop("sql", None)
    if not device and not entity:
        payload["caveat"] = (
            "未指定 device/entity：样本是该测点在全厂 100 台设备上的汇总。"
            "temp_c 同时包含烘箱(OVEN ≈145℃)/前处理(PRETREAT ≈38℃)/后处理(TREAT ≈68℃)三种语义，"
            "这个均值只能当整体水平，不能当某台设备的工艺温度。"
        )
    return _render(payload)


# ============================================================
# 4. Neo4j 图谱
# ============================================================

@tool
def render_ts_chart(
    entity: str,
    param: str,
    title: str = "",
    start: str = "",
    end: str = "",
    days: int = 1,
    methods: str = "",
    run_state: int = 1,
    max_points: int = 800,
) -> str:
    """注册一张 TDengine 设备时序趋势图（答案下方图表卡，不返回曲线点）。

    什么时候用：
    - 用户问题涉及**单台设备、单个测点随时间变化的趋势/波动/越限/抖动/异常抖动/
      野值/漂移/卡滞**，且回答需要让用户“看见”曲线；
    - 例如“EAU102 轴承温度当前数据窗口内是不是在漂”“EAU103 这段振动抖不抖”。
    什么时候不用：
    - 单值、Top N、排名、纯汇总、没有时间序列的问题；不要为了“好看”强行画图。
    - 每轮最多注册 1~2 张图；多设备/多测点先拆成多次问答或先给表格。

    参数口径：
    - ``entity`` 必须是 TDengine 子表名（如 ``d_spmt02_eau102fan061_ma1``），
      不要用会复用的 ``device_code``；
    - ``param`` 必须是列名：``temp_c`` / ``current_a`` / ``speed_rpm`` /
      ``vib_mm_s`` / ``unbalance_um`` / ``bearing_temp_c`` / ``bearing_index``；
    - ``start`` / ``end`` 用 ``YYYY-MM-DD HH:MM:SS``；不传则按数据末端回溯 ``days`` 天；
    - ``methods`` 逗号分隔：``limit,jitter,ajit,outlier,drift,stuck``；
    - 时间窗必须与答案中声明的窗口一致，不要文字回答一个时段、图却画另一个窗口。

    返回的是图表元数据（标题/实体/测点/精确时间窗/摘要），前端会用同一组参数
    调用 ``/ts/chart`` 拉取有界曲线。数据不足时返回 ``ok=false``，此时不要画图，
    在正文里说明“样本不足/无读数”。
    """
    try:
        from services import ts_chart  # noqa: PLC0415

        ent = _ident(entity, "entity")
        prm = _ident(param, "param")
        meth = [x.strip() for x in (methods or "").split(",") if x.strip()] or None
        # 图表是面向运行态展示的：-1（不过滤）仍按 1 处理，避免把停机段画进趋势
        rs = 1 if int(run_state) < 0 else int(run_state)
        chart = ts_chart.describe_chart(
            ent, prm, start=start or None, end=end or None,
            days=max(1, int(days or 1)), methods=meth,
            run_state=rs, max_points=max(100, min(int(max_points or 800), 1200)),
        )
        if chart.get("insufficient") or int(chart.get("n") or 0) <= 0:
            return _render({
                "ok": False,
                "kind": "insufficient_data",
                "error": "该设备/测点在指定窗口内没有足够样本，不能生成趋势图",
                "hint": "先用 ts_profile/ts_query 确认数据窗口；正文里说明数据不足，不要画空图",
                "chart": None,
            })
        if str(title or "").strip():
            chart["title"] = str(title).strip()[:120]
        keep = (
            "specVersion", "id", "kind", "format", "title",
            "entity", "param", "label", "unit", "runState", "query",
            "window", "dataWindow", "coarse", "summary", "rulesNature", "notes",
        )
        meta = {k: chart.get(k) for k in keep}
        return _render({
            "ok": True,
            "chart": meta,
            "hint": "图表已注册；正文不需要重复输出图表 JSON，答案下方会自动渲染曲线。",
        })
    except Exception as exc:  # noqa: BLE001 - 给模型可读错误
        return _fail("chart_error", f"{type(exc).__name__}: {exc}",
                     "确认 entity 是子表名、param 是列名、时间窗在数据范围内")


@tool
def graph_trace(
    tool_serial: str = "", failure_mode: str = "", process_code: str = "",
    vin: str = "", lot: str = "", point_id: str = "", equipment: str = "",
) -> str:
    """车门拧紧图谱追溯（Neo4j Tightening*）。一次只传一个有效参数。

    涂装 ``Paint*`` 图谱已下线，旧参数 ``vin/lot/point_id/equipment`` 会返回
    弃用提示，不再查询涂装图。

    - tool_serial：拧紧枪序列号，如 A6830172 → 关联拧紧点/程序/失效模式/控制措施
    - failure_mode：失效模式 ID，如 FM-001 → 所属工序、受影响拧紧枪、控制措施
    - process_code：工序编码，如 DT-P1 → 工位与失效模式

    Args:
        tool_serial: 拧紧枪序列号。
        failure_mode: PFMEA 失效模式 ID。
        process_code: 车门拧紧工序编码。
        vin: 已弃用（旧涂装图谱参数）。
        lot: 已弃用（旧涂装图谱参数）。
        point_id: 已弃用（旧涂装图谱参数）。
        equipment: 已弃用（旧涂装图谱参数）。
    """
    legacy = {k: v for k, v in (("vin", vin), ("lot", lot),
                                 ("point_id", point_id), ("equipment", equipment))
              if (v or "").strip()}
    if legacy:
        return _fail(
            "deprecated",
            f"涂装 Neo4j 图谱（Paint*）已清理下线，旧参数 {sorted(legacy)} 不再可查",
            "车门拧紧图谱请用 tool_serial=拧紧枪序列号、failure_mode=FM-xxx 或 process_code=DT-Px；"
            "也可打开 /knowledge/graph 查看。",
        )
    given = {k: v for k, v in (("tool_serial", tool_serial),
                                ("failure_mode", failure_mode),
                                ("process_code", process_code)) if (v or "").strip()}
    if not given:
        return _fail("bad_input", "三个参数必须至少给一个",
                     "例如 tool_serial=A6830172 或 failure_mode=FM-001。")
    if len(given) > 1:
        return _fail("bad_input", f"一次只能追溯一种对象，收到 {list(given)}",
                     "请拆成多次调用。")
    key, value = next(iter(given.items()))
    try:
        jac_graph = _lib("jac_graph")
        if key == "tool_serial":
            code = _ident(value, "tool_serial")
            result = jac_graph.trace_tool(code)
        elif key == "failure_mode":
            code = _ident(value, "failure_mode").upper()
            result = jac_graph.failure_mode_chain(code)
        else:
            code = _ident(value, "process_code").upper()
            result = jac_graph.process_overview(code)
    except ValueError as e:
        return _fail("bad_input", str(e), "编码只允许字母数字与 _.-")
    except Exception as e:  # noqa: BLE001
        return _fail("graph_error", f"{type(e).__name__}: {e}",
                     "检查 Neo4j 连通性；确认已执行车门拧紧图谱重建。")
    payload = {"ok": True, "kind": key, "value": value.strip(), **result}
    if not result.get("found"):
        payload["note"] = f"车门拧紧图谱中没有 {key}={value!r}。"
    payload["n"] = (
        len(result.get("links") or []) + len(result.get("failure_modes") or [])
        if key == "tool_serial" else
        (len(result.get("tool_serials") or []) + len(result.get("controls") or []))
        if key == "failure_mode" else
        (len(result.get("stations") or []) + len(result.get("failure_modes") or []))
    )
    return _render(payload)


def _count_rows(payload: dict[str, Any]) -> int:
    total = 0
    for key in ("result", "supplier", "materials"):
        v = payload.get(key)
        if isinstance(v, list):
            total += len(v)
        elif isinstance(v, dict):
            total += sum(len(x) for x in v.values() if isinstance(x, list)) or 1
    return total


@tool
def graph_overview() -> str:
    """读取 Neo4j 车门拧紧图谱规模：Tightening* 标签节点数与关系类型边数。

    涂装 Paint* 图谱已清理下线；本工具只返回车门拧紧图谱。
    """
    try:
        jac_graph = _lib("jac_graph")
        return _render({"ok": True, **jac_graph.stats()})
    except Exception as e:  # noqa: BLE001
        return _fail("graph_error", f"{type(e).__name__}: {e}", "检查 Neo4j 容器是否在运行。")


# ============================================================
# 5. 技能脚本 / 报告落盘
# ============================================================

@tool
def run_skill(skill: str, argv: Optional[list[str]] = None) -> str:
    """调用 skills/ 目录下某个技能的 CLI 脚本（统一 JSON 输出）。

    复杂分析（SPC 判异、根因打分、供应商画像、数据质量门禁）优先走技能脚本，
    不要临时自己写统计口径——技能里的口径是评审过的。

    技能清单可用 /health 或 skills/_shared/check_skills.py 查看。

    Args:
        skill: 技能目录名，如 jac-mysql-skill。
        argv: 传给脚本的参数列表（不含 --json，工具会自动加），
            如 ["nok", "--group", "door", "--days", "30"]。

    注意：参数名是 ``argv`` 而不是 ``args``——``BaseTool.args`` 是 LangChain 的
    保留属性，同名参数会被 Pydantic 重命名成 ``v__args`` 暴露给模型。
    """
    from core import skill_bridge

    res = skill_bridge.run_script(skill, argv or [], force_json=True)
    return _render(res)


@tool
def finalize_report(title: str, markdown: str) -> str:
    """把长报告登记为服务端文件，返回可下载的文件 ID。

    对话正文超过约 1,500 字时改用本工具：正文只留结论摘要，细节放报告文件。
    文件内容保存在数据库文件表，客户端只通过服务端 ID 下载，不接触文件路径。

    Args:
        title: 报告标题（也用于生成文件名）。
        markdown: 完整 markdown 正文。
    """
    if not (markdown or "").strip():
        return _fail("bad_input", "markdown 不能为空", "把要落盘的正文传进来。")
    try:
        from services import file_store  # noqa: PLC0415

        safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", (title or "report").strip())[:60] or "report"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        meta = file_store.store_bytes(
            (markdown or "").encode("utf-8"), purpose="report",
            filename=f"{stamp}-{safe}.md",
        )
    except Exception as e:  # noqa: BLE001
        return _fail("write_error", f"{type(e).__name__}: {e}", "检查归档数据库可用性。")

    return _render(
        {
            "ok": True,
            "title": (title or "未命名报告").strip(),
            "file_id": meta["file_id"],
            "bytes": int(meta["bytes"]),
            "download_url": f"/api/v1/files/{meta['file_id']}",
            "note": "报告已保存。请在对话正文里给出结论摘要与下载卡片，不要把全文再贴一遍。",
        }
    )


@tool
def attachment_read(
    attachment_id: str,
    selector: str = "",
    offset: int = 0,
    limit: int = 80,
) -> str:
    """按行区间读取用户本轮上传附件的正文（长表格/长文档的精读入口）。

    用户在「AI 智能问答」里上传的附件，其解析结果已内联在提问里（只含表头 + 前
    20 行 / 前 40 行）。如果回答需要看更后面的数据，用本工具按区间取，**不要凭空
    推测**后面有什么。

    Args:
        attachment_id: 附件 ID（形如 ``att-1a2b3c4d``，在提问的「附件 N」标题里给出）。
        selector: Excel 工作表名（可选）；给了就只看这张表，其它文件忽略。
        offset: 起始行号（0 开始）。
        limit: 返回行数，最大 400。
    """
    from services import attachment as attachment_service

    aid = (attachment_id or "").strip()
    if not aid:
        return _fail("bad_input", "attachment_id 不能为空",
                     "从提问开头的「附件 N：文件名（attachment_id=...）」里取。")
    try:
        res = attachment_service.read_slice(
            aid, selector=(selector or "").strip(),
            offset=int(offset or 0), limit=int(limit or 80),
        )
    except Exception as e:  # noqa: BLE001
        return _fail("read_error", f"{type(e).__name__}: {e}", "确认附件 ID 与行号。")
    if not res.get("ok"):
        return _fail("read_error", str(res.get("error") or "读取失败"),
                     "附件可能过期（7 天 TTL）或已被删除，请让用户重新上传。",
                     attachment_id=aid)
    return _render({
        "ok": True,
        "kind": "attachment",
        "attachment_id": aid,
        "name": res.get("name"),
        "from_line": res.get("from"),
        "to_line": res.get("to"),
        "total_lines": res.get("total"),
        "text": res.get("text"),
        "note": "若还需更多行，按返回的 to_line 作为下一次 offset 继续读。",
    })


@tool
def supplier_t1_profile(
    supplier_code: str = "",
    band: str = "",
    top_n: int = 20,
) -> str:
    """读取 T1 级供应商质量画像（六维建模：来料合格率 / 过程能力 / 交付履约 / 整改及时率 / 变更频次 / 索赔）。

    两个用法：

    1. 不给 ``supplier_code`` → 返回当前快照下全部 T1 供应商的画像卡列表 + 红/黄/绿分布。
       这是回答「哪些 T1 供应商风险最高」「给一份供应商排名」的入口。
    2. 给 ``supplier_code`` → 返回单个供应商的完整画像：总分/等级/风险等级、6 个维度的
       得分与权重、支撑指标、过程能力快照（Cpk_min / SPC 红灯 / 判异次数）、以及窗口内的
       变更事件（让步接收批次 + 工程变更整改）与索赔事件（退货批次 × 缺陷等级单价）。

    口径提醒：
    1. 评分窗口是快照日回溯 28 天（``window.snapshot_days``）；权重以
       ``conf/supplier_t1_weights.json`` 为准，6 维权重合计 100。
    2. 风险色带：A/B→绿、C→黄、D/E→红；触发一票否决（veto）时直接压到红。
    3. **过程能力维在 POC 数据里多为中性 80 分**：涂装过程样本只覆盖 T2/T3 供应商，
       T1 无 ``mes_supplier_process_sample`` 记录时该维度一律记中性分，``cpk_min`` 为 null。
       这时要如实说明「无过程数据」，不要说成「过程能力良好」。
    4. 某维度窗口内没有任何记录（如从未发生退货）记满分 100；「没数据」与「没问题」
       在 ``metrics`` 里靠 ``None`` 区分，不要混为一谈。

    Args:
        supplier_code: 供应商编码，如 ``SUP-T1-003``。留空则返回列表。
        band: 列表模式下按风险色带过滤，取值 ``红`` / ``黄`` / ``绿``。
        top_n: 列表模式返回条数上限（默认 20）。
    """
    from services import supplier_t1 as t1_service

    code = (supplier_code or "").strip()
    try:
        if code:
            data = t1_service.profile(code)
        else:
            want = (band or "").strip()
            if want and want not in t1_service.BAND_ORDER:
                return _fail("bad_input", f"band 只能是 红/黄/绿，收到 {band!r}",
                             "想按风险等级排序时不要传 band，直接看列表顺序（红→黄→绿）。")
            page = t1_service.profiles(band=want or None, page=1, page_size=max(1, min(int(top_n or 20), 100)))
            data = {
                "snapshotDate": page.get("snapshotDate"),
                "stats": page.get("stats") or {},
                "suppliers": page.get("rows") or [],
            }
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        hint = ("T1 画像只覆盖 T1 级供应商；T2/T3 请看 mes_supplier_profile 或 run_skill 里的供应商技能。"
                if "T1" in msg else "确认供应商编码是否存在；可先不带 supplier_code 拉列表。")
        return _fail("not_found" if "画像" in msg else "profile_error", msg, hint, supplier_code=code or None)

    if not code:
        return _render({
            "ok": True,
            "kind": "supplier_t1_list",
            "snapshot_date": data.get("snapshotDate"),
            "stats": data.get("stats"),
            "n": len(data.get("suppliers") or []),
            "suppliers": data.get("suppliers"),
            "note": "列表按红→黄→绿、风险分降序排列。要细节就再调本工具并传 supplier_code。",
        })

    # 明细模式：事件明细可能上百条，进模型的只截前若干条，并说明被截断
    events_cap = 8
    change_events = data.get("changeEvents") or []
    claim_events = data.get("claimEvents") or []
    payload = {
        "ok": True,
        "kind": "supplier_t1_profile",
        "snapshot_date": data.get("snapshotDate"),
        "supplier": {
            "code": data.get("code"),
            "name": data.get("name"),
            "level": data.get("level"),
            "score": data.get("score"),
            "grade": data.get("grade"),
            "grade_label": data.get("gradeLabel"),
            "band": data.get("band"),
            "risk": data.get("risk"),
            "risk_score": data.get("riskScore"),
            "veto": data.get("veto"),
            "veto_reason": data.get("vetoReason"),
        },
        "dims": data.get("dims"),
        "metrics": data.get("metrics"),
        "process": data.get("process"),
        "penetration": data.get("penetration"),
        "change_events": {
            "n": len(change_events),
            "shown": change_events[:events_cap],
        },
        "claim_events": {
            "n": len(claim_events),
            "amount_total": round(sum(float(e.get("amount") or 0) for e in claim_events), 2),
            "shown": claim_events[:events_cap],
        },
        "computed_at": data.get("computedAt"),
        "engine_version": data.get("engineVersion"),
        "note": "dims 里 weight 是权重（合计 100）、score 是该维得分、contribution 是加权贡献分；"
                "process.cpkMin 为 null 表示该供应商在 POC 数据里没有过程样本，不是「能力不足」。",
    }
    return _render(payload)


CUSTOM_TOOLS = [
    mes_sql,
    toolsnet_sql,
    list_points,
    describe_point,
    point_capability,
    ts_query,
    ts_profile,
    render_ts_chart,
    graph_trace,
    graph_overview,
    run_skill,
    attachment_read,
    supplier_t1_profile,
    finalize_report,
]

TOOL_NAMES = [t.name for t in CUSTOM_TOOLS]

__all__ = ["CUSTOM_TOOLS", "TOOL_NAMES"]
