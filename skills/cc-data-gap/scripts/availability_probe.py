#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""刷新实测层快照 ``conf/cc_data_availability.json``。

这是 ``cc-data-gap`` 里**唯一**会连数据库的脚本。其余脚本（总表、KPI 反查、
自检）都只读这份 JSON，所以它们可以在完全离线的环境里秒出结论，也不会
因为时序库抖动而给出不同的答案。

它只写"行数 / 首末时间 / 表在不在"，**不写任何结论**——结论在
``skills/_shared/cc_kpi.py``，人工判定在 ``conf/cc_collection_manifest.json``。

示例::

    python3 scripts/availability_probe.py              # 探测并写回
    python3 scripts/availability_probe.py --dry-run    # 只看，不写
    python3 scripts/availability_probe.py --fmt table  # 打印体检表
    python3 scripts/availability_probe.py --skip-mysql # 只探时序库

写回采用**合并**而不是覆盖：人工写在条目里的 ``note`` 会保留，只更新
``rows`` / ``series`` / ``first_ms`` / ``last_ms`` / ``first_text`` /
``last_text`` / ``status``；``_meta.window`` 也跟着实测首末时间重算。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
for _p in (_HERE.parents[1] / "_shared",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_cli as cli       # noqa: E402
import cc_dict as cd       # noqa: E402
import cc_kpi as kp        # noqa: E402
import cc_paths            # noqa: E402

TZ = _dt.timezone(_dt.timedelta(hours=8))

#: 关注的 measurement（不在 bucket 里的也要列出来，写 rows=0 + measurement_absent）
MEASUREMENTS = ["equipment_ts", "equipment_ts_reject",
                "equipment_status", "equipment_alarm"]

#: 1 分钟降采样在**独立 bucket** 里，主桶的 schema.measurements 看不到它，
#: 必须单独探——否则回补完成后快照仍写着 not_materialized（很误导）。
ROLLUP_BUCKET = "changcheng_line_ts_1m"
ROLLUP_MEASUREMENT = "equipment_ts_1m"
ROLLUP_FIELD = "paramMean"

#: 优先用它做计数：混合类型的 measurement 里只有数值字段能 count
PREFERRED_FIELDS = ("paramValue", "paramMean", "value", "count")

#: MySQL 侧关注的表
MYSQL_TABLES = ["cc_capability_index"]


# ---------------------------------------------------------------------------
# InfluxDB
# ---------------------------------------------------------------------------
def _measurements(cl, bucket: Optional[str] = None) -> List[str]:
    flux = 'import "influxdata/influxdb/schema" schema.measurements(bucket: "%s")'
    if bucket is None:
        bucket = cd.storage_model().get("bucket", "changcheng_line_ts")
    out: List[str] = []
    for t in cl.query_api().query(flux % bucket):
        for r in t.records:
            out.append(str(r.get_value()))
    return sorted(set(out))


def _text(ms: Optional[int]) -> Optional[str]:
    """epoch ms -> 北京时间的可读文本（给人看的，不含任何结论）。"""
    if ms is None:
        return None
    return _dt.datetime.fromtimestamp(ms / 1000, TZ).strftime("%Y-%m-%d %H:%M:%S")


def _probe_rollup(cl) -> Dict[str, Any]:
    """探 1 分钟降采样桶（bucket 与主桶不同）。"""
    node: Dict[str, Any] = {"bucket": ROLLUP_BUCKET, "field": ROLLUP_FIELD}
    try:
        if ROLLUP_MEASUREMENT not in _measurements(cl, ROLLUP_BUCKET):
            return {**node, "rows": 0, "series": 0,
                    "status": "measurement_absent"}
        got = _count(cl, ROLLUP_BUCKET, ROLLUP_MEASUREMENT, ROLLUP_FIELD)
    except Exception as exc:                      # noqa: BLE001
        return {**node, "rows": None, "series": None,
                "status": "probe_failed", "error": f"{type(exc).__name__}: {exc}"}
    return {**node, **got,
            "first_text": _text(got.get("first_ms")),
            "last_text": _text(got.get("last_ms")),
            "status": "ingesting" if got.get("rows") else "empty"}


def _fields(cl, bucket: str, meas: str) -> List[str]:
    # 不用 schema.measurementFieldKeys：2.1.1 的 start 只吃 duration 字面量（-30d），
    # 而本项目数据停在 2026-08-01，相对窗口会查出一片空白并误报 no_fields。
    flux = (f'from(bucket: "{bucket}") |> range(start: 1970-01-01T00:00:00Z) '
            f'|> filter(fn: (r) => r._measurement == "{meas}") '
            '|> keep(columns: ["_field"]) |> group() |> distinct(column: "_field")')
    out: List[str] = []
    for t in cl.query_api().query(flux):
        for r in t.records:
            out.append(str(r.get_value()))
    return out


def _count(cl, bucket: str, meas: str, field: str) -> Dict[str, Any]:
    """返回 ``{rows, series, first_ms, last_ms}``。"""
    base = (f'from(bucket: "{bucket}") |> range(start: 1970-01-01T00:00:00Z) '
            f'|> filter(fn: (r) => r._measurement == "{meas}" and r._field == "{field}") ')
    qapi = cl.query_api()

    rows, series = 0, 0
    flux = (base + '|> keep(columns: ["_value", "deviceId", "paramCode"]) '
                   '|> group(columns: ["deviceId", "paramCode"]) |> count()')
    for t in qapi.query(flux):
        for r in t.records:
            rows += int(r.get_value() or 0)
            series += 1

    bounds: Dict[str, Any] = {}
    for key, fn in (("first_ms", "first"), ("last_ms", "last")):
        # first()/last() 需要 _value 列存在，只留 _time 会报 no column "_value" exists
        q = (base + '|> group() |> sort(columns: ["_time"]) '
                    f'|> {fn}() |> keep(columns: ["_time"])')
        for t in qapi.query(q):
            for r in t.records:
                ts = r.values.get("_time")
                if ts is not None:
                    bounds[key] = int(ts.timestamp() * 1000)
    return {"rows": rows, "series": series, **bounds}


def probe_influx() -> Dict[str, Any]:
    import cc_db as db

    st = cd.storage_model()
    bucket = str(st.get("bucket") or "changcheng_line_ts")
    node: Dict[str, Any] = {"bucket": bucket, "measurements": {}}
    try:
        with db._conn() as cl:
            present = _measurements(cl)
            node["_present_measurements"] = present
            for meas in MEASUREMENTS:
                if meas not in present:
                    node["measurements"][meas] = {
                        "rows": 0, "series": 0, "status": "measurement_absent"}
                    continue
                flds = _fields(cl, bucket, meas)
                field = next((f for f in PREFERRED_FIELDS if f in flds),
                             flds[0] if flds else None)
                if field is None:
                    node["measurements"][meas] = {
                        "rows": 0, "series": 0, "status": "no_fields"}
                    continue
                got = _count(cl, bucket, meas, field)
                node["measurements"][meas] = {
                    **got, "field": field,
                    "fields": sorted(flds),
                    "first_text": _text(got.get("first_ms")),
                    "last_text": _text(got.get("last_ms")),
                    "status": "ingesting" if got["rows"] else "empty",
                }
            # 降采样桶是另一个 bucket，单独探（主桶 presence 列表里没有它）
            node["measurements"][ROLLUP_MEASUREMENT] = _probe_rollup(cl)
    except Exception as exc:                      # noqa: BLE001
        node["error"] = f"{type(exc).__name__}: {exc}"
        cli.warn(f"InfluxDB 探测失败：{node['error']}（保留旧快照）")
    return node


# ---------------------------------------------------------------------------
# MySQL（可选，失败不影响主流程）
# ---------------------------------------------------------------------------
def probe_mysql() -> Dict[str, Any]:
    root = _HERE.parents[2]      # scripts/cc-data-gap/skills -> 项目根
    node: Dict[str, Any] = {"database": None, "tables": {}}
    try:
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from core.config_manager import get_connection     # noqa: WPS433
        conn = get_connection()
    except Exception as exc:                               # noqa: BLE001
        node["error"] = f"{type(exc).__name__}: {exc}"
        cli.note("MySQL 未探测（不阻塞）：" + node["error"][:120])
        return node
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            node["database"] = (cur.fetchone() or [None])[0]
            for table in MYSQL_TABLES:
                try:
                    cur.execute(f"SELECT COUNT(*) FROM `{table}`")
                    node["tables"][table] = {"rows": int((cur.fetchone() or [0])[0]),
                                             "status": "ok"}
                except Exception as exc:                   # noqa: BLE001
                    node["tables"][table] = {"rows": None, "status": "missing",
                                             "error": str(exc)[:120]}
    finally:
        try:
            conn.close()
        except Exception:                                  # noqa: BLE001
            pass
    return node


# ---------------------------------------------------------------------------
# 配置侧（不连库）
# ---------------------------------------------------------------------------
def probe_config() -> Dict[str, Any]:
    th = cd.thresholds()
    cycle = th.get("cycle_time") or {}
    takt = cycle.get("takt_time_s")

    specs_total = specs_both = engineering = source_declared = 0
    revision = None
    try:
        raw = json.loads(cc_paths.paths().spec_limits.read_text(encoding="utf-8"))
        revision = (raw.get("_meta") or {}).get("revision")
        specs = raw.get("specs") or {}
        specs_total = len(specs)
        for val in specs.values():
            if not isinstance(val, dict):
                continue
            if val.get("lsl") is not None and val.get("usl") is not None:
                specs_both += 1
            src = str(val.get("source") or "").strip().lower()
            if src:
                source_declared += 1
            if src in ("engineering", "drawing", "工装图纸", "manual"):
                engineering += 1
    except Exception as exc:                                # noqa: BLE001
        cli.note(f"规范限读取失败：{type(exc).__name__}: {exc}")

    total = analyzable = skipped = 0
    reasons: Dict[str, int] = {}
    for pt in cd.iter_points():
        total += 1
        g = cd.guard(pt)
        if g.get("skip"):
            skipped += 1
            code = str(g.get("code"))
            reasons[code] = reasons.get(code, 0) + 1
        else:
            analyzable += 1

    shifts = list((cd.shift_windows() or {}).keys())
    return {
        "takt_time_s": takt,
        "specs": {
            "points_total": total,
            "with_spec": specs_total,
            "with_both_limits": specs_both,
            "engineering": engineering,
            "source_declared": source_declared,
            "revision": revision,
        },
        "shift_field": {"present": bool(shifts), "values": shifts},
        "points": {"total": total, "analyzable": analyzable,
                   "skipped": skipped, "skip_reasons": reasons},
    }


# ---------------------------------------------------------------------------
# 合并写回
# ---------------------------------------------------------------------------
def _merge(old: Any, new: Any) -> Any:
    """字典深合并：``new`` 的非 None 值覆盖 ``old``，``old`` 独有的键（如 note）保留。"""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return new if new is not None else old
    out = dict(old)
    for k, v in new.items():
        if v is None:
            continue
        out[k] = _merge(old.get(k), v) if isinstance(v, dict) else v
    return out


def build_snapshot(*, skip_mysql: bool = False) -> Dict[str, Any]:
    old = kp.availability(refresh=True)
    now = _dt.datetime.now(TZ).replace(microsecond=0)
    influx = probe_influx()
    mysql = {} if skip_mysql else probe_mysql()
    cfg = probe_config()

    snap: Dict[str, Any] = {
        "_meta": {
            **(old.get("_meta") or {}),
            "probe_version": int((old.get("_meta") or {}).get("probe_version") or 1) + 1,
            "probed_at": now.isoformat(),
            "probed_by": "availability_probe.py",
            "probe_version_note": "每次运行 +1；cc_kpi 用 probed_at 判断快照是否过期",
        },
        "influx": {k: v for k, v in influx.items() if k != "measurements"},
        "mysql": {k: v for k, v in mysql.items() if k != "tables"},
        "config": cfg,
    }
    snap["influx"]["measurements"] = _merge(
        ((old.get("influx") or {}).get("measurements") or {}),
        influx.get("measurements") or {})
    snap["mysql"]["tables"] = _merge(
        ((old.get("mysql") or {}).get("tables") or {}),
        mysql.get("tables") or {})
    # 行数为 0 时首末时间必须清掉，否则会留上一次探测的旧值误导读者
    for meas, node in snap["influx"]["measurements"].items():
        if not node.get("rows"):
            for key in ("first_ms", "last_ms", "first_text", "last_text"):
                node.pop(key, None)
    # _meta.window 同理：停在旧窗口会让读者以为库里只有那一天的数据
    main = (snap["influx"]["measurements"] or {}).get("equipment_ts") or {}
    first_ms, last_ms = main.get("first_ms"), main.get("last_ms")
    if first_ms and last_ms:
        snap["_meta"]["window"] = {
            "start": _dt.datetime.fromtimestamp(first_ms / 1000, TZ)
                        .replace(microsecond=0).isoformat(),
            "stop": _dt.datetime.fromtimestamp(last_ms / 1000, TZ)
                       .replace(microsecond=0).isoformat(),
            "span_hours": round((last_ms - first_ms) / 3_600_000, 1),
            "note": "窗口 = 实测首末时间（北京时间）；任何超出该范围的同比/环比/"
                    "周月趋势都是 insufficient_history",
        }
    # config 段整体替换（这些数字每次现算，不需要保留旧值）
    for key in ("_doc_takt_time_s", "note"):
        if key in (old.get("config") or {}):
            snap["config"][key] = old["config"][key]
    return snap


def _summary_rows(snap: Dict[str, Any]) -> List[List[Any]]:
    rows: List[List[Any]] = []
    for meas, node in ((snap.get("influx") or {}).get("measurements") or {}).items():
        rows.append(["influx", meas, node.get("rows"), node.get("series"),
                     node.get("status"), node.get("first_ms")])
    for tbl, node in ((snap.get("mysql") or {}).get("tables") or {}).items():
        rows.append(["mysql", tbl, node.get("rows"), None, node.get("status"), None])
    cfg = snap.get("config") or {}
    specs = cfg.get("specs") or {}
    rows.append(["config", "takt_time_s", cfg.get("takt_time_s"), None,
                 "present" if cfg.get("takt_time_s") is not None else "null", None])
    rows.append(["config", "specs.engineering", specs.get("engineering"), None,
                 "present" if specs.get("engineering") else "empty", None])
    pts = cfg.get("points") or {}
    rows.append(["config", "points.analyzable", pts.get("analyzable"),
                 pts.get("total"), f"skipped={pts.get('skipped')}", None])
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="刷新 conf/cc_data_availability.json（唯一连库的 cc-data-gap 脚本）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    cli.add_format_args(ap, default="table")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    ap.add_argument("--skip-mysql", action="store_true", help="跳过 MySQL 探测")
    args = ap.parse_args(argv)

    target = kp.availability_path()
    snap = build_snapshot(skip_mysql=args.skip_mysql)

    headers = ["来源", "对象", "行数", "序列", "状态", "首条时间(ms)"]
    notes = [f"写回目标：{target}"]
    if args.dry_run:
        notes.append("--dry-run：未写文件")

    if not args.dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        tmp.replace(target)
        kp.clear_cache()
        notes.append("已刷新；cc_kpi 的就绪度会立刻反映新行数")

    for meas in ("equipment_status", "equipment_alarm"):
        node = ((snap.get("influx") or {}).get("measurements") or {}).get(meas) or {}
        if not node.get("rows"):
            notes.append(f"⚠ {meas} 行数 0（{node.get('status')}）→ "
                         "依赖它的 KPI 一律 blocked，禁止声称有运行状态/报警数据")

    cli.emit(_summary_rows(snap), headers, fmt=args.fmt, out=args.out,
             title="实测层快照", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
