# -*- coding: utf-8 -*-
"""jac-point-catalog :: scripts/main.py —— 56 个拧紧点的主数据目录。

为什么需要它
------------
点号（``LH-09``）对人没有意义，对分析却是一切的主键：部位、工位、工具、
规格限、关键度全挂在它下面。这个技能把「目录」做成可查询的接口，避免模型
从对话里猜点号、从数据里反推规格限。

子命令
------
    list   [--door] [--criticality] [--strategy] [--station] [--tool-id]
    show    --point-id ID
    doors
    specs  [--point-id ID] [--metric torque|angle]
    search --query TEXT
    check
"""
from __future__ import annotations

import sys
import pathlib

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from typing import Any, Iterable  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_specs  # noqa: E402

PREFIX_DOOR = {"LH": "左前门", "RH": "右前门", "LR": "左后门", "RR": "右后门"}
EXPECTED_POINTS = 56
EXPECTED_PER_DOOR = 14
EXPECTED_DOORS = set(PREFIX_DOOR.values())
EXPECTED_TOOL_PREFIX = "TQ-"

CAVEATS = [
    "observed.cpk 用整体标准差（≈Ppk 口径），与 jac_specs.capability() 的组内 "
    "Cpk 不可混用（同点同数据可以相差 0.8 以上）",
    "mes_process_route.angle_tolerance 是半宽(±)，spec.angle.tolerance 是全宽；"
    "本技能统一输出 angle_half_width 并标注单位",
    "所有 remark 均为『模拟值，待客户工艺文件确认』，不得对外称客户已确认",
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
        "point_id": pid, "door": p.get("door"), "seq": p.get("seq"),
        "part_name": p.get("part_name"), "station_code": p.get("station_code"),
        "tool_id": p.get("tool_id"), "criticality": p.get("criticality"),
        "strategy": p.get("strategy"), "bolt_spec": p.get("bolt_spec"),
        "target_torque": p.get("target_torque"),
        "lower_torque": p.get("lower_torque"),
        "upper_torque": p.get("upper_torque"),
    }


def _filter_points(args: argparse.Namespace) -> list[tuple[str, dict[str, Any]]]:
    pts = _all_points()
    rows = sorted(pts.items(), key=lambda kv: (kv[1].get("door") or "", kv[0]))
    for field, attr in (("door", "door"), ("criticality", "criticality"),
                        ("strategy", "strategy"), ("station_code", "station"),
                        ("tool_id", "tool_id")):
        want = getattr(args, attr, None)
        if want:
            rows = [(pid, p) for pid, p in rows if p.get(field) == want]
    return rows


def _limits_view(point_id: str, metric: str) -> dict[str, Any]:
    """规格限视图。角度额外给出半宽并核对与路线表的一致性。"""
    spec = jac_dict.spec(point_id) or {}
    lim = spec.get(metric) or {}
    out: dict[str, Any] = {
        "point_id": point_id,
        "metric": metric,
        "target": lim.get("target"),
        "lsl": lim.get("lsl"),
        "usl": lim.get("usl"),
        "tolerance_full_width": lim.get("tolerance"),
        "defined": bool(lim.get("lsl") is not None and lim.get("usl") is not None),
        "source": "conf/jac_spec_limits.json (origin: mes_process_route)",
    }
    if metric == "torque":
        out["half_width"] = lim.get("half_width",
                                    round(lim.get("tolerance", 0) / 2, 4)
                                    if lim.get("tolerance") else None)
    else:
        pt = jac_dict.point(point_id) or {}
        half = pt.get("angle_tolerance")
        out["angle_half_width"] = half
        out["half_width_agrees_with_route"] = (
            None if half is None or lim.get("target") is None
            else abs((lim["target"] - lim["lsl"]) - half) < 1e-6)
        out["note"] = "angle_half_width 来自 mes_process_route.angle_tolerance（±）"
    try:
        out["symmetric"] = (abs((lim["target"] - lim["lsl"])
                                - (lim["usl"] - lim["target"])) < 1e-6)
    except (KeyError, TypeError):
        out["symmetric"] = None
    return out


def _observed_view(p: dict[str, Any]) -> dict[str, Any]:
    obs = dict(p.get("observed") or {})
    n = obs.get("n") or 0
    n_nok = obs.get("n_nok") or 0
    out = dict(obs)
    out["nok_rate"] = round(n_nok / n, 5) if n else None
    cpk = obs.get("cpk")
    out["cpk_grade"] = jac_specs.grade(float(cpk)) if isinstance(cpk, (int, float)) else None
    out["cpk_semantics"] = "以整体标准差计算的 Ppk 口径"
    return out


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def _list(args: argparse.Namespace) -> dict[str, Any]:
    rows = _filter_points(args)
    return jac_cli.ok({
        "n": len(rows),
        "filters": {k: v for k, v in {
            "door": args.door, "criticality": args.criticality,
            "strategy": args.strategy, "station_code": args.station,
            "tool_id": args.tool_id}.items() if v},
        "points": [_compact(pid, p) for pid, p in rows],
        "note": "全量 56 点 = 4 樘门 × 14；筛选后 n 变少属正常" if len(rows) != EXPECTED_POINTS else None,
    })


def _show(args: argparse.Namespace) -> dict[str, Any]:
    pid = (args.point_id or "").strip().upper()
    p = jac_dict.point(pid)
    if p is None:
        known = jac_dict.point_ids()
        return jac_cli.fail(f"点号 {args.point_id!r} 不存在（共 {len(known)} 个点）",
                            kind="bad_input",
                            hint=f"有效点号示例：{known[:6]}；用 list 查全部",
                            valid_point_ids=known)
    spec = jac_dict.spec(pid) or {}
    cross: dict[str, Any] = {}
    try:
        row = jac_db.query_one(
            "SELECT target_torque, lower_torque, upper_torque, angle_tolerance "
            "FROM mes_process_route WHERE point_id = %s", (pid,))
    except Exception as exc:  # noqa: BLE001 —— 库连不上不该让 show 失败
        cross["db_error"] = f"{type(exc).__name__}: {exc}"
    else:
        if row is None:
            cross["in_db_route"] = False
        else:
            cross["in_db_route"] = True
            tq = spec.get("torque") or {}
            try:
                cross["route_limits_match"] = bool(
                    abs(float(row["target_torque"]) - float(tq["target"])) < 1e-6
                    and abs(float(row["lower_torque"]) - float(tq["lsl"])) < 1e-6
                    and abs(float(row["upper_torque"]) - float(tq["usl"])) < 1e-6)
            except (KeyError, TypeError, ValueError):
                cross["route_limits_match"] = None
    return jac_cli.ok({
        "point": _compact(pid, p),
        "spec": {
            "torque": _limits_view(pid, "torque"),
            "angle": _limits_view(pid, "angle"),
            "limits_valid": spec.get("limits_valid"),
        },
        "observed": _observed_view(p),
        "cross_check": cross,
        "label": jac_dict.label(pid),
        "remark": p.get("remark"),
        "caveats": CAVEATS,
    })


def _doors(args: argparse.Namespace) -> dict[str, Any]:
    pts = _all_points()
    matrix: dict[str, list[str]] = {d: [] for d in PREFIX_DOOR.values()}
    for pid, p in pts.items():
        matrix.setdefault(p.get("door") or "未知", []).append(pid)
    rows = []
    for door, ids in matrix.items():
        ids.sort()
        prefix = ids[0][:2] if ids else None
        crit: dict[str, int] = {}
        strat: dict[str, int] = {}
        for pid in ids:
            p = pts[pid]
            crit[p.get("criticality")] = crit.get(p.get("criticality"), 0) + 1
            strat[p.get("strategy")] = strat.get(p.get("strategy"), 0) + 1
        rows.append({
            "door": door, "prefix": prefix, "n": len(ids),
            "point_ids": ids,
            "seq_range": [min((pts[i].get("seq") or 0) for i in ids),
                          max((pts[i].get("seq") or 0) for i in ids)] if ids else None,
            "criticality_hist": crit, "strategy_hist": strat,
            "prefix_matches_door": PREFIX_DOOR.get(prefix) == door,
            "n_expected_ok": len(ids) == EXPECTED_PER_DOOR,
        })
    return jac_cli.ok({
        "n_doors": len(matrix),
        "n_points": len(pts),
        "doors": rows,
        "complete": (len(pts) == EXPECTED_POINTS
                     and all(r["n"] == EXPECTED_PER_DOOR for r in rows)),
    })


def _specs(args: argparse.Namespace) -> dict[str, Any]:
    metric = (args.metric or "torque").lower()
    if metric not in ("torque", "angle"):
        raise ValueError(f"--metric 只支持 torque / angle，收到 {metric!r}")
    pids = ([args.point_id.strip().upper()] if args.point_id
            else jac_dict.point_ids())
    unknown = [p for p in pids if jac_dict.spec(p) is None]
    if unknown and args.point_id:
        return jac_cli.fail(f"点 {unknown[0]} 没有规格限记录", kind="bad_input",
                            hint="先跑 check 看 conf/jac_spec_limits.json 是否完整",
                            valid_point_ids=jac_dict.point_ids())
    rows = [_limits_view(pid, metric) for pid in pids if pid not in unknown]
    invalid = [r["point_id"] for r in rows
               if r["defined"] is False or r["symmetric"] is False]
    return jac_cli.ok({
        "metric": metric,
        "n": len(rows),
        "n_invalid": len(invalid),
        "invalid_point_ids": invalid,
        "points": rows,
        "rule": "限值唯一来源 = mes_process_route；禁止用样本 ±3σ 反推",
    })


def _search(args: argparse.Namespace) -> dict[str, Any]:
    q = (args.query or "").strip()
    if not q:
        raise ValueError("必须提供 --query，例如 --query 锁体 或 --query TQ-014")
    needle = q.lower()
    fields = ("point_id", "part_name", "station_code", "tool_id", "bolt_spec",
              "criticality", "strategy", "door", "property_class", "remark")
    hits = []
    for pid, p in sorted(_all_points().items()):
        hay = {f: (str(p.get(f)).lower() if p.get(f) is not None else "")
               for f in fields}
        hay["point_id"] = pid.lower()
        matched = [f for f, v in hay.items() if needle in v]
        if matched:
            hits.append({"point_id": pid, "matched_on": matched,
                         "door": p.get("door"), "part_name": p.get("part_name"),
                         "tool_id": p.get("tool_id"),
                         "criticality": p.get("criticality")})
    if not hits:
        return jac_cli.ok({"query": q, "n": 0, "hits": [],
                           "hint": "换个关键词：部位名(锁体/铰链)、工位(LH-MOUNT-01)、"
                                   "工具(TQ-014)、螺栓(M6/M8)、关键度(A/B/C)"})
    # 工具命中时提示「一把工具服务多点」的连带影响
    tool_ids = sorted({h["tool_id"] for h in hits if h["tool_id"]})
    return jac_cli.ok({
        "query": q, "n": len(hits), "hits": hits,
        "tool_ids": tool_ids,
        "note": ("命中工具 " + "、".join(tool_ids) + "：该工具服务的所有点都会受同一"
                 "工具级异常影响") if len(hits) > 1 and tool_ids else None,
    })


def _check(args: argparse.Namespace) -> dict[str, Any]:
    pts = _all_points()
    problems: list[dict[str, Any]] = []

    def add(kind: str, **kw: Any) -> None:
        problems.append({"kind": kind, **kw})

    # 1) 规模与门结构
    if len(pts) != EXPECTED_POINTS:
        add("point_count", expected=EXPECTED_POINTS, actual=len(pts))
    by_door: dict[str, list[str]] = {}
    for pid, p in pts.items():
        by_door.setdefault(p.get("door") or "未知", []).append(pid)
    if set(by_door) != EXPECTED_DOORS:
        add("door_set", expected=sorted(EXPECTED_DOORS), actual=sorted(by_door))
    for door, ids in by_door.items():
        if len(ids) != EXPECTED_PER_DOOR:
            add("door_size", door=door, expected=EXPECTED_PER_DOOR, actual=len(ids))
        seqs = sorted(pts[i].get("seq") for i in ids)
        if seqs != list(range(1, len(ids) + 1)):
            add("door_seq", door=door, seqs=seqs)

    # 2) 点号前缀必须与 door 一致（LR 是左后，最容易记混）
    for pid, p in sorted(pts.items()):
        want = PREFIX_DOOR.get(pid[:2])
        if want is None:
            add("prefix_unknown", point_id=pid)
        elif want != p.get("door"):
            add("prefix_door_mismatch", point_id=pid, prefix=pid[:2],
                prefix_means=want, door=p.get("door"))

    # 3) 规格限：完整、合法、对称、与目录扭矩一致、角度半宽一致
    specs = jac_dict.spec_points()
    for pid, p in sorted(pts.items()):
        sp = specs.get(pid)
        if sp is None:
            add("spec_missing", point_id=pid)
            continue
        tq = sp.get("torque") or {}
        try:
            target, lsl, usl = float(tq["target"]), float(tq["lsl"]), float(tq["usl"])
        except (KeyError, TypeError, ValueError):
            add("spec_torque_incomplete", point_id=pid)
            continue
        if not (lsl < target < usl):
            add("spec_order", point_id=pid, lsl=lsl, target=target, usl=usl)
        if abs((target - lsl) - (usl - target)) > 1e-6:
            add("spec_asymmetric", point_id=pid, lsl=lsl, target=target, usl=usl)
        if not sp.get("limits_valid", False):
            add("spec_flagged_invalid", point_id=pid)
        for key, val in (("target_torque", target), ("lower_torque", lsl),
                         ("upper_torque", usl)):
            try:
                if abs(float(p.get(key)) - val) > 1e-6:
                    add("spec_vs_catalog", point_id=pid, field=key,
                        catalog=p.get(key), spec=val)
            except (TypeError, ValueError):
                add("catalog_field_not_numeric", point_id=pid, field=key)
        ang = sp.get("angle") or {}
        half = p.get("angle_tolerance")
        try:
            if half is not None and ang.get("target") is not None:
                route_half = float(ang["target"]) - float(ang["lsl"])
                if abs(route_half - float(half)) > 1e-6:
                    add("angle_half_width_mismatch", point_id=pid,
                        route_half=route_half, catalog_half=float(half))
                if ang.get("tolerance") is not None \
                        and abs(float(ang["tolerance"]) - 2 * float(half)) > 1e-6:
                    add("angle_full_vs_half", point_id=pid,
                        full=float(ang["tolerance"]), expected_full=2 * float(half))
        except (KeyError, TypeError, ValueError):
            add("angle_spec_incomplete", point_id=pid)

    # 4) 工具主数据
    equip = jac_dict.equipment()
    for pid, p in sorted(pts.items()):
        tid = p.get("tool_id") or ""
        if not tid.startswith(EXPECTED_TOOL_PREFIX):
            add("tool_prefix", point_id=pid, tool_id=tid)
        elif equip and tid not in equip:
            add("tool_not_in_equipment", point_id=pid, tool_id=tid)

    # 5) 实测快照
    sizes = {p["observed"]["n"] for p in pts.values() if p.get("observed")}
    if len(sizes) > 1:
        add("observed_size_uneven", sizes=sorted(sizes))
    enum_err = set(jac_dict.enum_values("tighten_error"))
    for pid, p in sorted(pts.items()):
        codes = set((p.get("observed") or {}).get("nok_by_error") or {})
        outside = sorted(codes - enum_err) if enum_err else []
        if outside:
            add("nok_error_outside_enum", point_id=pid, outside=outside)

    # 6) 三方点表一致（DB / 图谱）
    try:
        route_ids = {str(r["point_id"]) for r in jac_db.query(
            "SELECT DISTINCT point_id FROM mes_process_route")}
        if route_ids != set(pts):
            add("db_route_mismatch",
                dict_only=sorted(set(pts) - route_ids),
                route_only=sorted(route_ids - set(pts)))
    except Exception as exc:  # noqa: BLE001
        add("db_unreachable", error=f"{type(exc).__name__}: {exc}")
    try:
        import jac_graph
        g = jac_graph.stats()
        n_graph = g["labels"].get("Point")
        if n_graph != len(pts):
            add("graph_point_count", graph=n_graph, dict=len(pts))
    except Exception as exc:  # noqa: BLE001
        add("graph_unreachable", error=f"{type(exc).__name__}: {exc}")

    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "n_points": len(pts),
        "n_doors": len(by_door),
        "doors": {d: len(v) for d, v in sorted(by_door.items())},
        "n_problems": len(problems),
        "problems": problems[:40],
        "rule": "problems 非空时，不要用这些点做能力分析或对外结论",
    })


_HANDLERS = {
    "list": _list, "show": _show, "doors": _doors,
    "specs": _specs, "search": _search, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮尊界 S800 POC 拧紧点主数据目录（56 点）")

    # ⚠ 每个子命令独立取父 parser：复用同一实例会被 set_defaults 串改
    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("list", parents=[common()], help="目录列表（可筛选）")
    p.add_argument("--door", choices=sorted(EXPECTED_DOORS), help="按门筛选")
    p.add_argument("--criticality", choices=["A", "B", "C"], help="按关键度筛选")
    p.add_argument("--strategy", choices=["TC", "TC+TA"], help="按装夹策略筛选")
    p.add_argument("--station", help="按工位筛选，如 LH-MOUNT-01")
    p.add_argument("--tool-id", dest="tool_id", help="按工具筛选，如 TQ-014")

    p = sub.add_parser("show", parents=[common()], help="单点详情")
    p.add_argument("--point-id", dest="point_id", required=True, help="点号，如 LH-09")

    sub.add_parser("doors", parents=[common()], help="4 樘门 × 14 点矩阵")

    p = sub.add_parser("specs", parents=[common()], help="规格限清单")
    p.add_argument("--point-id", dest="point_id", help="只看一个点")
    p.add_argument("--metric", default="torque", choices=["torque", "angle"],
                   help="扭矩(默认) 或 角度")

    p = sub.add_parser("search", parents=[common()], help="模糊搜索点位")
    p.add_argument("--query", required=True,
                   help="关键词：部位名 / 工位 / 工具 / 螺栓 / 关键度")

    sub.add_parser("check", parents=[common()], help="目录自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
