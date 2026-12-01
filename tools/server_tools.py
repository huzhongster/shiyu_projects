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
   把「MySQL 与 InfluxDB 是同一份拧紧数据的两个投影，不要相加」写在 `mes_sql` 的
   描述里，比写在系统提示词里更贴近使用场景。
4. **只读**。所有查询经 ``jac_db`` / ``jac_graph`` 的只读守卫；写入路径不存在。

工具清单
--------
    mes_sql             MES 事实库只读 SQL
    list_points         56 个拧紧点位目录
    describe_point      点位定义 + 规格限 + 观测画像
    point_capability    拧紧能力指数（Cpk/Cpl/Cpu/Cp/Ppk/Pp）
    ts_query            时序取数（InfluxDB，RFC3339 窗口）
    ts_profile          时序统计画像（均值/极值/趋势，轻量）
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

from core.paths import PROJECT_ROOT, REPORT_DIR, ensure_skill_path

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

KNOWN_MEASUREMENTS = ("mes_env_metric", "mes_tool_metric", "tightening_result")


def _ident(value: str, label: str) -> str:
    """校验「编码类」入参（设备号/点位号/参数码），挡住 Flux/Cypher 注入。"""
    v = (value or "").strip()
    if not v:
        raise ValueError(f"{label} 不能为空")
    if not _IDENT_RE.match(v):
        raise ValueError(f"{label} 只允许字母数字与 _.- ，收到 {value!r}")
    return v


def _flux_str(value: str) -> str:
    """把字符串安全地嵌进 Flux 双引号字面量。"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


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
    """以「数据中最后一条拧紧记录」为锚点回溯 N 天，返回 ``[start, end]`` 日期串。

    不用 ``date.today()``：POC 数据的生产区间固定在 2026-08-13→2026-11-12，
    与容器时钟解耦才能让「近 30 天」在半年后复现同样的结论。
    """
    jac_db = _lib("jac_db")
    last = jac_db.scalar("SELECT MAX(ts) FROM mes_tightening_result")
    end = last.date() if isinstance(last, datetime) else _as_date(str(last)[:10], date.today())
    return (end - timedelta(days=max(days, 1))).isoformat(), end.isoformat()


# ============================================================
# 1. MySQL 事实库
# ============================================================

@tool
def mes_sql(sql: str, max_rows: int = 200) -> str:
    """在江淮 MES 事实库（MySQL，库名 jac_poc_mes，19 张表）上执行只读 SQL（仅 SELECT/WITH）。

    常用表与关键列：
    - mes_tightening_result(230048 行)：vin, order_no, station_code, point_id, part_name, tool_id,
      ts（时间列，不是 tighten_time）, target_torque, peak_torque, final_torque, final_angle,
      status_code（OK/NOK）, error_code（E-ANGLE/E-LOW/E-HIGH/E-SLIP）, operator_id, shift, bolt_lot
    - mes_vehicle(4108)：vin, order_no, vehicle_model, color, produce_date, shift, vehicle_status
    - mes_defect_event(190)：event_id, vin, station_code, defect_part, defect_code, severity, detect_time, disposition
    - mes_spc_event：spc_id, point_id, monitor_param, chart_type, rule_name, trigger_time, actual_value, lcl, cl, ucl, alarm_level, vin
    - mes_iqc_inspection：inspect_no, material_no, batch_no, supplier_name, inspect_item, actual_val, judge_result
    - mes_supplier_profile：supplier_code, level_code, abnormal_freq, rpn_avg, quality_score, risk_level, snapshot_date（快照表，需去重）
    - mes_equipment_health：equipment_id, health_score, degrade_metric, root_cause_cat, snapshot_date（快照表，需去重）
    - mes_equipment(37)：resource_code, resource_type（工位/工具/设备）, line_name, station_code, calib_cycle_days
    - mes_curve_feature：curve_id, record_id, snug_torque, peak_angle, scatter_6sigma, judge_result
    - mes_rectify_order：rw_no, source, problem_desc, resp_dept, measure, status, verify_result
    - mes_material_bom, mes_trace_link, mes_supplier, mes_process_route, mes_work_order, mes_fmea_failure_mode

    口径提醒：
    1. 拧紧记录在 MySQL 与 InfluxDB 各有一份（同一事实的两个投影），**不要相加**。
    2. 缺陷码只有 6 个：D-ANG / D-HIGH / D-LOW / D-PT / D-SEAL / D-WD，没有 D-SLIP。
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
# 2. 点位目录 / 规格限 / 能力指数
# ============================================================

@tool
def list_points(door: str = "") -> str:
    """列出 56 个拧紧点位（4 扇门 × 14 个点位）的目录。

    不确定 point_id 编码规则时**先调本工具**，不要凭猜测拼 point_id。

    Args:
        door: 可选，按门过滤：左前门 / 右前门 / 左后门 / 右后门。留空返回全部。
    """
    try:
        jac_dict = _lib("jac_dict")
        points = jac_dict.points()
    except Exception as e:  # noqa: BLE001
        return _fail("dict_error", f"{type(e).__name__}: {e}", "运行 python tools/gen_dictionary.py 重新生成字典。")

    want = (door or "").strip()
    items = []
    for pid, p in sorted(points.items()):
        if want and p.get("door") != want:
            continue
        items.append(
            {
                "point_id": pid,
                "part_name": p.get("part_name"),
                "door": p.get("door"),
                "station_code": p.get("station_code"),
                "tool_id": p.get("tool_id"),
                "target_torque": p.get("target_torque"),
                "torque_range": [p.get("lower_torque"), p.get("upper_torque")],
                "criticality": p.get("criticality"),
                "door_seq": p.get("seq"),
            }
        )
    if not items:
        return _render(
            {
                "ok": True,
                "n": 0,
                "points": [],
                "doors": jac_dict.doors(),
                "note": f"门别 {want!r} 下没有点位；可用门别见 doors 字段。",
            }
        )
    return _render({"ok": True, "n": len(items), "doors": jac_dict.doors(), "points": items})


@tool
def describe_point(point_id: str) -> str:
    """读取单个点位的完整定义、规格限与历史观测画像。

    规格限是 Cpk 计算的**唯一合法来源**（conf/jac_spec_limits.json）。
    若该点位没有合法规格限，本工具会返回 ok=false / kind=no_spec_limit，
    此时不允许计算 Cpk，也不允许用 ±3σ 反推规格限。

    Args:
        point_id: 点位编码，如 LH-09、RR-14（前两位=门，后两位=序号）。
    """
    try:
        pid = _ident(point_id, "point_id")
    except ValueError as e:
        return _fail("bad_input", str(e), "点位编码形如 LH-09 / RR-14。")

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
    """计算单个点位的拧紧过程能力指数（Cp / Cpk / Cpl / Cpu / Ppk）。

    判级标准：Cpk≥1.67 优秀 / ≥1.33 合格 / ≥1.00 临界 / ≥0.67 不足 / <0.67 严重不足。
    Cpk 用批内标准差（移动极差/d2），Ppk 用总体标准差；两者差距大说明过程有漂移。
    样本范围默认取「数据末尾向前 90 天」，避免依赖容器时钟。

    Args:
        point_id: 点位编码，如 LH-09。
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
            "SELECT final_torque, status_code FROM mes_tightening_result "
            "WHERE point_id=%s AND ts >= %s AND ts < DATE_ADD(%s, INTERVAL 1 DAY) "
            "AND final_torque IS NOT NULL"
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

    values = [float(r["final_torque"]) for r in rows]
    if not values:
        return _render(
            {
                "ok": True,
                "point_id": pid,
                "n": 0,
                "window": {"start": d0, "end": d1, "shift": sh or "全部"},
                "result": None,
                "note": "该条件下没有任何拧紧记录，无法计算能力指数。请确认点位编码与时间范围。",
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
# 3. InfluxDB 时序
# ============================================================

def _build_flux(
    measurement: str,
    *,
    param_code: str,
    field_name: str,
    equipment: str,
    point_id: str,
    shift: str,
    start: str,
    end: str,
    agg: str,
    every: str,
    days: int = 30,
) -> str:
    jac_ts = _lib("jac_ts")
    d_start, d_end = _as_date_default(start, end, days=days)
    win = jac_ts.window(d_start.isoformat() + "T00:00:00Z", d_end.isoformat() + "T23:59:59Z")

    conds = [f'r._measurement == "{_flux_str(measurement)}"', f'r._field == "{_flux_str(field_name)}"']
    if param_code:
        conds.append(f'r.param_code == "{_flux_str(param_code)}"')
    if equipment:
        conds.append(f'r.equipment == "{_flux_str(equipment)}"')
    if point_id:
        conds.append(f'r.point_id == "{_flux_str(point_id)}"')

    keep = ["_time", "_value", "param_code", "equipment", "point_id", "tool_id", "shift"]
    lines = [
        'from(bucket: "{}")'.format(_lib("jac_env").get("JAC_INFLUXDB_BUCKET", "poc_ts")),
        f"  |> {win}",
        "  |> filter(fn: (r) => " + " and ".join(conds) + ")",
    ]
    sc = jac_ts.shift_clause(shift) if shift else ""
    if sc:
        lines.append("  |> " + sc)
    if agg:
        lines.append(f'  |> aggregateWindow(every: {every}, fn: {agg}, createEmpty: false)')
    lines.append("  |> keep(columns: [" + ", ".join(f'"{c}"' for c in keep) + "])")
    lines.append("  |> sort(columns: [\"_time\"])")
    return "\n".join(lines)


def _as_date_default(start: str, end: str, *, days: int) -> tuple[date, date]:
    """Influx 侧时间窗：以「数据末尾」为锚点，缺省回溯 days 天。"""
    if start and end:
        return _as_date(start, date.today()), _as_date(end, date.today())
    jac_ts = _lib("jac_ts")
    last = None
    try:
        rows = jac_ts.query(
            'from(bucket: "{}") |> range(start: 2026-08-13T00:00:00Z) '
            '|> filter(fn: (r) => r._measurement == "mes_tool_metric" and r._field == "value") '
            '|> keep(columns: ["_time"]) |> last()'.format(
                _lib("jac_env").get("JAC_INFLUXDB_BUCKET", "poc_ts")
            )
        )
        if rows:
            raw = rows[0].get("_time")
            last = raw if isinstance(raw, datetime) else None
    except Exception:  # noqa: BLE001  取不到就退回今天
        last = None
    end_d = (last or datetime.now(timezone.utc)).date()
    start_d = _as_date(start, end_d - timedelta(days=max(days, 1)))
    return start_d, _as_date(end, end_d)


@tool
def ts_query(
    measurement: str,
    param_code: str = "",
    field: str = "",
    equipment: str = "",
    point_id: str = "",
    shift: str = "",
    days: int = 30,
    start: str = "",
    end: str = "",
    agg: str = "",
    every: str = "1d",
    limit: int = 300,
) -> str:
    """查询 InfluxDB 时序库（bucket poc_ts）并返回「明细/聚合序列 + 描述统计」。

    三个 measurement 的结构不同，用错参数会返回 0 行：

    | measurement | 标签 | 字段 | param_code |
    |---|---|---|---|
    | mes_tool_metric | equipment, line, station, param_code, param_name | value, status, alarm_code | 有（11 个）|
    | mes_env_metric | 同上 | value, status | 有 |
    | tightening_result | point_id, tool_id, station, line, shift | final_torque / final_angle / peak_torque / ok / vin | **无** |

    口径提醒：
    1. 时间窗只接受 RFC3339（如 2026-10-10T00:00:00Z）；整数纳秒在 InfluxDB 2.1.1 上会静默返回 0 行。
    2. **P-TMP 必须带 equipment 过滤**（同一参数码在不同设备上语义不同）。
    3. 班次外的空转采样会污染 min/max，需要班次口径时传 shift（A=06:00-14:00，B=14:00-22:30，周日停产）。
    4. tightening_result 与 MySQL 的 mes_tightening_result 是同一份数据，**不要相加**。

    Args:
        measurement: 三选一（见上表）。
        param_code: 参数码，如 P-TMP / P-CUR；查 tightening_result 时留空。
        field: 取值字段。指标类默认 value；tightening_result 可传 final_torque / final_angle / peak_torque。
        equipment: 设备编码，如 TQ-026（P-TMP 必填）。
        point_id: 点位编码，仅 tightening_result 可用。
        shift: 班次 A / B，留空为全部。
        days: 未给 start/end 时的回溯天数（默认 30）。
        start: 起始时间 ISO8601。
        end: 结束时间 ISO8601。
        agg: 聚合函数 mean / min / max / sum / count / last，留空返回原始点。
        every: 聚合窗口，如 1d / 1h（仅 agg 非空时生效）。
        limit: 返回序列的最大点数（默认 300）。
    """
    try:
        m = _ident(measurement, "measurement")
        if m not in KNOWN_MEASUREMENTS:
            raise ValueError(f"measurement 必须是 {KNOWN_MEASUREMENTS} 之一")
        for label, val in (("param_code", param_code), ("equipment", equipment), ("point_id", point_id)):
            if val:
                _ident(val, label)
        sh = (shift or "").strip().upper()
        if sh and sh not in ("A", "B"):
            raise ValueError("shift 只能是 A / B")
        if agg and agg not in ("mean", "min", "max", "sum", "count", "last"):
            raise ValueError("agg 只能是 mean/min/max/sum/count/last 或留空")
        if agg and not re.match(r"^\d+[smhdw]$", every or ""):
            raise ValueError("every 形如 1d / 12h / 30m")

        jac_ts = _lib("jac_ts")
        field_name = field.strip() or ("final_torque" if m == "tightening_result" else "value")
        if m == "tightening_result" and field_name not in jac_ts.TIGHTENING_FIELDS:
            raise ValueError(
                f"tightening_result 的 field 只能是 {jac_ts.TIGHTENING_FIELDS}"
            )
        if m != "tightening_result" and not param_code:
            raise ValueError(f"{m} 必须给 param_code（可用 {', '.join(jac_ts.param_codes(m)[:11])}）")
        if m == "mes_tool_metric" and param_code == "P-TMP" and not equipment:
            return _fail(
                "need_filter",
                "P-TMP 在多台设备上语义不同（涂装烘箱温度 / 工具轴端温度），不带 equipment 的均值没有意义。",
                "请补 equipment，例如 TQ-026；可用设备清单见 mes_equipment 表或 dict/ts_dictionary.json。",
            )

        sk = _lib("jac_stats")
        flux = _build_flux(
            m, param_code=param_code, field_name=field_name, equipment=equipment,
            point_id=point_id, shift=sh, start=start, end=end, agg=agg, every=every,
            days=days,
        )
        rows = jac_ts.query(flux)
    except ValueError as e:
        return _fail("bad_input", str(e), "参数不合法，请对照工具说明修正。")
    except Exception as e:  # noqa: BLE001
        return _fail("influx_error", f"{type(e).__name__}: {e}", "检查 InfluxDB 连通性与 token；时间窗必须是 RFC3339。")

    points: list[dict[str, Any]] = []
    for r in rows:
        t = r.get("_time")
        if isinstance(t, datetime):
            t = t.isoformat()
        points.append({"time": t, "value": r.get("_value")})

    values = [float(p["value"]) for p in points if isinstance(p["value"], (int, float))]
    payload: dict[str, Any] = {
        "ok": True,
        "measurement": m,
        "filters": {
            "param_code": param_code or None,
            "field": field_name,
            "equipment": equipment or None,
            "point_id": point_id or None,
            "shift": sh or None,
            "agg": agg or "raw",
            "every": every if agg else None,
        },
        "n": len(values),
        "flux": flux,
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
            "该条件在时序库中无数据。常见原因：①param_code 与 measurement 不匹配"
            "（tightening_result 没有 param_code）；②时间窗超出数据区间 2026-08-13→2026-11-12；"
            "③设备/点位编码不存在。"
        )
    return _render(payload)


@tool
def ts_profile(
    param_code: str,
    equipment: str = "",
    measurement: str = "mes_tool_metric",
    days: int = 30,
    shift: str = "",
    start: str = "",
    end: str = "",
) -> str:
    """给某个时序参数做「轻量统计画像」：只管结论，不返回明细序列。

    适合回答"某参数近 N 天什么水平 / 有没有漂移 / 波动多大"。返回：
    样本量、均值、标准差、min/max、中位数、P95、变异系数，以及**按日均值序列**
    计算的线性趋势（斜率 / 方向 / R²）。

    Args:
        param_code: 参数码，如 P-TMP / P-CUR / P-FORC。
        equipment: 设备编码。P-TMP 必填。
        measurement: mes_tool_metric（默认）或 mes_env_metric。
        days: 回溯天数（默认 30）。
        shift: 班次 A / B，留空为全部。
        start: 起始时间 ISO8601。
        end: 结束时间 ISO8601。
    """
    raw = ts_query.invoke(
        {
            "measurement": measurement,
            "param_code": param_code,
            "equipment": equipment,
            "shift": shift,
            "days": days,
            "start": start,
            "end": end,
            "agg": "mean",
            "every": "1d",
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
                "slope_per_day": round(float(trend["slope"]), 4),
                "direction": sk.trend_direction(daily),
                "r_squared": round(float(trend.get("r2", 0.0)), 4),
            }
            payload["trend_note"] = (
                "斜率为「每个采样窗口（默认 1 天）的平均变化量」；"
                "R²<0.3 时不要声称存在趋势。"
            )
    except Exception as e:  # noqa: BLE001
        payload["trend_error"] = f"{type(e).__name__}: {e}"

    payload.pop("series", None)
    payload.pop("flux", None)
    return _render(payload)


# ============================================================
# 4. Neo4j 图谱
# ============================================================

@tool
def graph_trace(vin: str = "", lot: str = "", point_id: str = "", equipment: str = "") -> str:
    """全链路追溯（Neo4j 图谱）。四选一传参，返回对应的追溯链路。

    **只能传一个参数**，传多个会返回 bad_input 错误（避免静默丢掉一个条件）。
    需要「先用批次定位、再用 VIN 收窄」时拆成两次调用。

    - vin：VIN → 装配批次 → 批次供应商 / 物料 → 物料供应商 → 缺陷
    - lot：螺栓批次号（如 LOT-2610-B）→ 供应商（PRODUCED_BY）/ 物料（OF_MATERIAL）
    - point_id：点位 → 安装工具 → 所属工位
    - equipment：设备 → 可能失效模式（PFMEA）

    图谱事实：9 类标签、4,478 节点、4,508 关系。关系无属性，最多允许 5 跳。
    口径提醒：追溯召回的数量**不等于**异常规模（召回约 26 台 VIN 时，异常只是其中约 24 台）。

    Args:
        vin: 车辆 VIN（17 位）。
        lot: 螺栓批次号。
        point_id: 点位编码，如 LH-09。
        equipment: 设备编码，如 TQ-011。
    """
    given = {k: v for k, v in (("vin", vin), ("lot", lot), ("point_id", point_id), ("equipment", equipment)) if (v or "").strip()}
    if not given:
        return _fail("bad_input", "四个参数必须至少给一个", "例如 vin=… 或 lot=LOT-2610-B。")
    if len(given) > 1:
        # 不要静默只取第一个：模型给出两个入参时通常是想"用 lot 定位 + 用 vin 收窄"，
        # 悄悄丢掉一个会让它基于半份数据下结论，还查不出原因。
        return _fail(
            "bad_input",
            f"一次只能追溯一种对象，收到 {list(given)}",
            "请拆成多次调用，例如先 graph_trace(lot=LOT-2610-B) 再用得到的 VIN 调 graph_trace(vin=…)。",
        )

    key, value = next(iter(given.items()))
    try:
        jac_graph = _lib("jac_graph")
        if key == "vin":
            payload = {"kind": "vin", "vin": value.strip().upper(), "result": jac_graph.trace_vin(value.strip().upper())}
        elif key == "lot":
            code = _ident(value, "lot")
            payload = {
                "kind": "lot",
                "lot": code,
                "supplier": jac_graph.batch_supplier(code),
                "materials": jac_graph.batch_material(code),
            }
        elif key == "point_id":
            code = _ident(value, "point_id")
            payload = {"kind": "point", "point_id": code, "result": jac_graph.point_equipment(code)}
        else:
            code = _ident(value, "equipment")
            payload = {"kind": "equipment", "equipment": code, "result": jac_graph.equipment_failure_modes(code)}
    except ValueError as e:
        return _fail("bad_input", str(e), "编码只允许字母数字与 _.-")
    except Exception as e:  # noqa: BLE001
        return _fail("graph_error", f"{type(e).__name__}: {e}", "检查 Neo4j 连通性；关系类型注意 Batch→Supplier 是 PRODUCED_BY。")

    empty = all(not v for k, v in payload.items() if k in ("result", "supplier", "materials"))
    payload["ok"] = True
    payload["n"] = _count_rows(payload)
    if empty:
        payload["note"] = f"图谱中没有 {key}={value!r} 的链路。VIN 需要 17 位且必须存在于 mes_vehicle。"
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
    """读取图谱规模概览：9 类标签的节点数、9 种关系类型的边数。

    用于回答"图里有什么""规模多大"，以及校核追溯能力边界。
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
    """把长报告落盘成 markdown 文件，返回可下载路径。

    对话正文超过约 1,500 字时改用本工具：正文只留结论摘要，细节放报告文件。
    文件写入 log/reports/（在 /download 白名单内）。

    Args:
        title: 报告标题（也用于生成文件名）。
        markdown: 完整 markdown 正文。
    """
    if not (markdown or "").strip():
        return _fail("bad_input", "markdown 不能为空", "把要落盘的正文传进来。")
    try:
        jac_report = _lib("jac_report")
        safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", (title or "report").strip())[:60] or "report"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = REPORT_DIR / f"{stamp}-{safe}.md"
        saved = jac_report.save(markdown, path)
    except Exception as e:  # noqa: BLE001
        return _fail("write_error", f"{type(e).__name__}: {e}", "检查 log/reports 目录权限。")

    rel = Path(saved).relative_to(PROJECT_ROOT) if Path(saved).is_relative_to(PROJECT_ROOT) else Path(saved)
    return _render(
        {
            "ok": True,
            "path": str(rel),
            "abs_path": saved,
            "bytes": len(markdown.encode("utf-8")),
            "download_url": f"/download?path={rel}",
            "note": "报告已落盘。请在对话正文里给出结论摘要与这个下载链接，不要把全文再贴一遍。",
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
    3. **过程能力维在 POC 数据里多为中性 80 分**：拧紧过程样本只覆盖 T2/T3 供应商，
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
    list_points,
    describe_point,
    point_capability,
    ts_query,
    ts_profile,
    graph_trace,
    graph_overview,
    run_skill,
    attachment_read,
    supplier_t1_profile,
    finalize_report,
]

TOOL_NAMES = [t.name for t in CUSTOM_TOOLS]

__all__ = ["CUSTOM_TOOLS", "TOOL_NAMES"]
