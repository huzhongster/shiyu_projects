# -*- coding: utf-8 -*-
"""jac-point-catalog :: 涂装车间 56 个工艺参数点主数据目录。

点号（``MQ-03``）对人没有意义，对分析却是一切的主键：工序、工位、责任设备、
规格限、关键度全挂在它下面。本技能把目录做成可查询接口，避免模型从对话里
猜点号、从数据里反推规格限。

规格限唯一来源
--------------
``conf/jac_spec_limits.json``（原始出处 ``mes_paint_process_spec``，取值见
手册 JH-PNT-STD-002 第 9 章）。**禁止**用样本均值 ±3σ 反推。

子命令
------
    list      [--process-code] [--criticality] [--nature] [--station] [--equipment-id]
    show      --point-id MQ-03
    processes
    specs     [--point-id] [--process-code]
    search    --query 色差
    check
"""
from __future__ import annotations

import pathlib
import sys

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from typing import Any  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_specs  # noqa: E402

#: 10 个涂装工序及其标准点数（合计 56）
PROCESS_ORDER = ("PT", "ED", "OV", "ZT", "MQ", "TS", "RW", "QC", "SJ", "SS")
PROCESS_NAMES = {
    "PT": "前处理", "ED": "电泳", "OV": "电泳烘干", "ZT": "中涂", "MQ": "面漆",
    "TS": "套色", "RW": "返修", "QC": "质检", "SJ": "输调漆", "SS": "输送",
}
EXPECTED_PER_PROCESS = {
    "PT": 8, "ED": 8, "OV": 4, "ZT": 9, "MQ": 10,
    "TS": 4, "RW": 3, "QC": 6, "SJ": 3, "SS": 1,
}
EXPECTED_POINTS = 56
EXPECTED_PROCESSES = 10

CAVEATS = [
    "规格限唯一来源 = conf/jac_spec_limits.json（origin: mes_paint_process_spec，"
    "手册 JH-PNT-STD-002 第 9 章）；禁止用样本均值 ±3σ 反推",
    "dict/point_dictionary.json 的 observed.cpk 用整体标准差（Ppk 口径），"
    "与 jac_specs.capability() 的组内 Cpk 不可混用",
    "全部 remark 为『模拟值，待客户工艺文件确认』，不得对外称客户已确认",
    "涂装设备主键是 区域/系统/设备 uid，不是 device_code（设备码跨区域复用）",
]


# --------------------------------------------------------------------------- #
# 取数
# --------------------------------------------------------------------------- #
def _all_points() -> dict[str, Any]:
    pts = jac_dict.points()
    if not pts:
        raise FileNotFoundError("点字典为空，请先运行 python tools/gen_dictionary.py")
    return pts


def _compact(pid: str, p: dict[str, Any]) -> dict[str, Any]:
    return {
        "point_id": pid,
        "process_code": p.get("process_code"),
        "process_name": p.get("process_name"),
        "seq": p.get("seq"),
        "param_name": p.get("param_name") or p.get("part_name"),
        "station_code": p.get("station_code"),
        "equipment_id": p.get("equipment_id"),
        "unit": p.get("unit"),
        "criticality": p.get("criticality"),
        "nature": p.get("nature"),
        "target_value": p.get("target_value", p.get("target")),
        "lower_limit": p.get("lower_limit", p.get("lsl")),
        "upper_limit": p.get("upper_limit", p.get("usl")),
    }


def _process_sort_key(code: Any) -> tuple[int, str]:
    text = str(code or "")
    return (PROCESS_ORDER.index(text) if text in PROCESS_ORDER else 99, text)


def _filter_points(args: argparse.Namespace) -> list[tuple[str, dict[str, Any]]]:
    pts = _all_points()
    rows = sorted(pts.items(), key=lambda kv: (_process_sort_key(kv[1].get("process_code")),
                                               kv[0]))
    for field, attr in (("process_code", "process_code"),
                        ("criticality", "criticality"),
                        ("nature", "nature"),
                        ("station_code", "station"),
                        ("equipment_id", "equipment_id")):
        want = getattr(args, attr, None)
        if want:
            rows = [(pid, p) for pid, p in rows if str(p.get(field) or "") == want]
    return rows


def _spec_view(pid: str) -> dict[str, Any]:
    spec = jac_dict.spec(pid) or {}
    return {
        "point_id": pid,
        "target": spec.get("target"),
        "lsl": spec.get("lsl"),
        "usl": spec.get("usl"),
        "tolerance": spec.get("tolerance"),
        "half_width": spec.get("half_width"),
        "unit": spec.get("unit"),
        "criticality": spec.get("criticality"),
        "nature": spec.get("nature"),
        "standard_ref": spec.get("standard_ref"),
        "limits_valid": spec.get("limits_valid"),
        "source": "conf/jac_spec_limits.json (origin: mes_paint_process_spec)",
    }


def _observed_view(p: dict[str, Any]) -> dict[str, Any]:
    obs = dict(p.get("observed") or {})
    n = int(obs.get("n") or 0)
    n_nok = int(obs.get("n_nok") or 0)
    obs["nok_rate"] = round(n_nok / n, 5) if n else None
    cpk = obs.get("cpk")
    obs["cpk_grade"] = jac_specs.grade(float(cpk)) if isinstance(cpk, (int, float)) else None
    obs["cpk_semantics"] = "整体标准差口径（≈Ppk），不是组内 Cpk"
    return obs


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def _list(args: argparse.Namespace) -> dict[str, Any]:
    rows = _filter_points(args)
    return jac_cli.ok({
        "n": len(rows),
        "filters": {k: v for k, v in {
            "process_code": args.process_code,
            "criticality": args.criticality,
            "nature": args.nature,
            "station_code": args.station,
            "equipment_id": args.equipment_id,
        }.items() if v},
        "points": [_compact(pid, p) for pid, p in rows],
        "note": "全量 56 点 = 10 个工序；筛选后 n 变少属正常",
    })


def _show(args: argparse.Namespace) -> dict[str, Any]:
    pid = (args.point_id or "").strip().upper()
    p = jac_dict.point(pid)
    if p is None:
        known = jac_dict.point_ids()
        return jac_cli.fail(
            f"点号 {args.point_id!r} 不存在（共 {len(known)} 个点）",
            kind="bad_input",
            hint=f"有效点号示例：{known[:6]}；用 list 查全部",
            valid_point_ids=known,
        )
    spec = _spec_view(pid)
    cross: dict[str, Any] = {}
    try:
        row = jac_db.query_one(
            "SELECT point_id, process_code, param_name, target_value, lower_limit, "
            "upper_limit, unit, equipment_id FROM mes_paint_process_spec WHERE point_id = %s",
            (pid,),
        )
    except Exception as exc:  # noqa: BLE001 —— 库连不上不该让 show 失败
        cross["db_error"] = f"{type(exc).__name__}: {exc}"
    else:
        if row is None:
            cross["in_db_spec"] = False
        else:
            cross["in_db_spec"] = True
            try:
                cross["limits_match_conf"] = bool(
                    abs(float(row["target_value"]) - float(spec["target"])) < 1e-6
                    and abs(float(row["lower_limit"]) - float(spec["lsl"])) < 1e-6
                    and abs(float(row["upper_limit"]) - float(spec["usl"])) < 1e-6
                )
            except (KeyError, TypeError, ValueError):
                cross["limits_match_conf"] = None
            cross["db_equipment_id"] = row.get("equipment_id")
    return jac_cli.ok({
        "point": _compact(pid, p),
        "spec": spec,
        "observed": _observed_view(p),
        "cross_check": cross,
        "label": jac_dict.label(pid),
        "remark": p.get("remark"),
        "caveats": CAVEATS,
    })


def _processes(args: argparse.Namespace) -> dict[str, Any]:
    pts = _all_points()
    grouped: dict[str, list[str]] = {code: [] for code in PROCESS_ORDER}
    for pid, p in pts.items():
        grouped.setdefault(str(p.get("process_code") or "?"), []).append(pid)
    rows = []
    for code in sorted(grouped, key=_process_sort_key):
        ids = sorted(grouped[code])
        crit: dict[str, int] = {}
        nature: dict[str, int] = {}
        for pid in ids:
            p = pts[pid]
            crit[str(p.get("criticality"))] = crit.get(str(p.get("criticality")), 0) + 1
            nature[str(p.get("nature"))] = nature.get(str(p.get("nature")), 0) + 1
        rows.append({
            "process_code": code,
            "process_name": PROCESS_NAMES.get(code) or next(
                (pts[i].get("process_name") for i in ids), None),
            "n": len(ids),
            "expected_n": EXPECTED_PER_PROCESS.get(code),
            "n_expected_ok": len(ids) == EXPECTED_PER_PROCESS.get(code),
            "point_ids": ids,
            "criticality_hist": crit,
            "nature_hist": nature,
        })
    return jac_cli.ok({
        "n_processes": len(rows),
        "n_points": len(pts),
        "processes": rows,
        "complete": len(pts) == EXPECTED_POINTS and all(r["n_expected_ok"] for r in rows),
    })


def _specs(args: argparse.Namespace) -> dict[str, Any]:
    pids = ([args.point_id.strip().upper()] if args.point_id
            else jac_dict.point_ids())
    if args.process_code:
        code = args.process_code.strip().upper()
        pids = [p for p in pids
                if str((jac_dict.point(p) or {}).get("process_code") or "") == code]
    unknown = [p for p in pids if jac_dict.spec(p) is None]
    if unknown and args.point_id:
        return jac_cli.fail(
            f"点 {unknown[0]} 没有规格限记录", kind="bad_input",
            hint="先跑 check 看 conf/jac_spec_limits.json 是否完整",
            valid_point_ids=jac_dict.point_ids(),
        )
    rows = [_spec_view(pid) for pid in pids if pid not in unknown]
    invalid = [r["point_id"] for r in rows
               if r["limits_valid"] is False
               or r["lsl"] is None or r["usl"] is None
               or not (float(r["lsl"]) < float(r["target"]) < float(r["usl"]))]
    return jac_cli.ok({
        "n": len(rows),
        "n_invalid": len(invalid),
        "invalid_point_ids": invalid,
        "points": rows,
        "rule": "限值唯一来源 = conf/jac_spec_limits.json；禁止用样本 ±3σ 反推",
    })


def _search(args: argparse.Namespace) -> dict[str, Any]:
    q = (args.query or "").strip()
    if not q:
        raise ValueError("必须提供 --query，例如 --query 色差 或 --query MQ-03")
    needle = q.lower()
    fields = ("point_id", "process_code", "process_name", "param_name",
              "station_code", "equipment_id", "criticality", "nature",
              "standard_ref", "remark", "unit")
    hits = []
    for pid, p in sorted(_all_points().items(),
                         key=lambda kv: (_process_sort_key(kv[1].get("process_code")),
                                         kv[0])):
        hay = {f: (str(p.get(f)).lower() if p.get(f) is not None else "")
               for f in fields}
        hay["point_id"] = pid.lower()
        matched = [f for f, v in hay.items() if needle in v]
        if matched:
            hits.append({
                "point_id": pid,
                "matched_on": matched,
                "process_code": p.get("process_code"),
                "param_name": p.get("param_name"),
                "station_code": p.get("station_code"),
                "equipment_id": p.get("equipment_id"),
                "criticality": p.get("criticality"),
            })
    if not hits:
        return jac_cli.ok({
            "query": q, "n": 0, "hits": [],
            "hint": "换个关键词：工序(面漆/中涂)、参数(色差/膜厚/施工黏度)、"
                    "点号(MQ-03)、设备(EAU102)、关键度(A/B/C)",
        })
    equipment = sorted({h["equipment_id"] for h in hits if h["equipment_id"]})
    return jac_cli.ok({
        "query": q, "n": len(hits), "hits": hits,
        "equipment_ids": equipment,
        "note": ("同一台涂装设备可能服务多个参数点："
                 + "、".join(equipment[:4])) if len(equipment) == 1 else None,
    })


def _check(args: argparse.Namespace) -> dict[str, Any]:
    pts = _all_points()
    problems: list[dict[str, Any]] = []

    def add(kind: str, **kw: Any) -> None:
        problems.append({"kind": kind, **kw})

    # 1) 规模与工序结构
    if len(pts) != EXPECTED_POINTS:
        add("point_count", expected=EXPECTED_POINTS, actual=len(pts))
    by_process: dict[str, list[str]] = {}
    for pid, p in pts.items():
        by_process.setdefault(str(p.get("process_code") or "?"), []).append(pid)
    if set(by_process) != set(PROCESS_ORDER):
        add("process_set", expected=list(PROCESS_ORDER), actual=sorted(by_process))
    for code, ids in sorted(by_process.items()):
        if len(ids) != EXPECTED_PER_PROCESS.get(code):
            add("process_size", process_code=code,
                expected=EXPECTED_PER_PROCESS.get(code), actual=len(ids))

    # 2) 点号前缀必须与 process_code 一致
    for pid, p in sorted(pts.items()):
        if pid[:2] != p.get("process_code"):
            add("prefix_process_mismatch", point_id=pid,
                prefix=pid[:2], process_code=p.get("process_code"))

    # 3) 规格限：完整、合法、与目录一致
    specs = jac_dict.spec_points()
    for pid, p in sorted(pts.items()):
        sp = specs.get(pid)
        if sp is None:
            add("spec_missing", point_id=pid)
            continue
        try:
            target, lsl, usl = float(sp["target"]), float(sp["lsl"]), float(sp["usl"])
        except (KeyError, TypeError, ValueError):
            add("spec_incomplete", point_id=pid)
            continue
        if not (lsl < target < usl):
            add("spec_order", point_id=pid, lsl=lsl, target=target, usl=usl)
        if not sp.get("limits_valid", False):
            add("spec_flagged_invalid", point_id=pid)
        for key, val in (("target_value", target), ("lower_limit", lsl),
                         ("upper_limit", usl)):
            try:
                if abs(float(p.get(key)) - val) > 1e-6:
                    add("spec_vs_catalog", point_id=pid, field=key,
                        catalog=p.get(key), spec=val)
            except (TypeError, ValueError):
                add("catalog_field_not_numeric", point_id=pid, field=key)

    # 4) 责任设备必须存在于设备台账
    equip_ids = {str(r["equipment_id"]) for r in jac_db.query(
        "SELECT equipment_id FROM mes_equipment", limit=None)}
    for pid, p in sorted(pts.items()):
        eq = str(p.get("equipment_id") or "")
        if eq and equip_ids and eq not in equip_ids:
            add("equipment_not_in_ledger", point_id=pid, equipment_id=eq)

    # 5) 字典与活库工艺规格表一致
    try:
        db_rows = jac_db.query(
            "SELECT point_id, target_value, lower_limit, upper_limit "
            "FROM mes_paint_process_spec", limit=None)
        db = {str(r["point_id"]): r for r in db_rows}
        if set(db) != set(pts):
            add("db_spec_mismatch",
                dict_only=sorted(set(pts) - set(db)),
                db_only=sorted(set(db) - set(pts)))
        for pid in sorted(set(db) & set(specs)):
            sp, row = specs[pid], db[pid]
            try:
                if (abs(float(row["target_value"]) - float(sp["target"])) > 1e-6
                        or abs(float(row["lower_limit"]) - float(sp["lsl"])) > 1e-6
                        or abs(float(row["upper_limit"]) - float(sp["usl"])) > 1e-6):
                    add("db_spec_value_drift", point_id=pid)
            except (KeyError, TypeError, ValueError):
                add("db_spec_value_unparsable", point_id=pid)
    except Exception as exc:  # noqa: BLE001
        add("db_unreachable", error=f"{type(exc).__name__}: {exc}")

    # 6) 实测快照尺寸（每点同一批车）
    sizes = {int((p.get("observed") or {}).get("n") or 0)
             for p in pts.values() if p.get("observed")}
    if len(sizes) > 1:
        add("observed_size_uneven", sizes=sorted(sizes))

    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "n_points": len(pts),
        "n_processes": len(by_process),
        "processes": {code: len(ids) for code, ids in
                      sorted(by_process.items(), key=lambda kv: _process_sort_key(kv[0]))},
        "n_problems": len(problems),
        "problems": problems[:40],
        "rule": "problems 非空时，不要用这些点做能力分析或对外结论",
    })


_HANDLERS = {
    "list": _list, "show": _show, "processes": _processes,
    "specs": _specs, "search": _search, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮涂装车间 56 个工艺参数点主数据目录", with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("list", parents=[common()], help="目录列表（可筛选）")
    p.add_argument("--process-code", dest="process_code", choices=list(PROCESS_ORDER),
                   help="按工序代码筛选：PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS")
    p.add_argument("--criticality", choices=["A", "B", "C"], help="按关键度筛选")
    p.add_argument("--nature", choices=["设计", "建议", "实测"], help="按指标性质筛选")
    p.add_argument("--station", help="按工位筛选，如 MQ-BOOTH-01")
    p.add_argument("--equipment-id", dest="equipment_id",
                   help="按责任设备 uid 筛选，如 SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1")

    p = sub.add_parser("show", parents=[common()], help="单点详情")
    p.add_argument("--point-id", "--point", dest="point_id", required=True,
                   help="点号，如 MQ-03")

    sub.add_parser("processes", parents=[common()], help="10 个工序 × 参数点矩阵")

    p = sub.add_parser("specs", parents=[common()], help="规格限清单")
    p.add_argument("--point-id", "--point", dest="point_id", help="只看一个点")
    p.add_argument("--process-code", dest="process_code",
                   choices=list(PROCESS_ORDER), help="只看一个工序")

    p = sub.add_parser("search", parents=[common()], help="模糊搜索参数点")
    p.add_argument("--query", required=True,
                   help="关键词：参数名 / 工序 / 工位 / 设备 uid / 关键度")

    sub.add_parser("check", parents=[common()], help="目录自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input", hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


def _main() -> int:
    # jac_cli 把 argparse 的 SystemExit(0) 统一折成 2；顶层 --help 单独放行。
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    return jac_cli.main(run, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(_main())
