# -*- coding: utf-8 -*-
"""jac-neo4j-skill :: scripts/main.py —— 全链路图谱（Neo4j）的追溯查询。

设计原则
--------
1. **关系类型必须显式**：本项目 ``Vehicle`` 有 4108 个节点共用 5 个批次，
   写 ``[*1..2]`` 通配路径会把同批次几百台车一起拉出来，把真正的链路淹没。
2. **``PRODUCED_BY`` ≠ ``SUPPLIED_BY``**：前者是 Batch→Supplier（5 条），
   后者是 Material→Supplier（56 条）。搞错会静默返回 0 行。
3. **只读**：拒绝 CREATE/MERGE/DELETE/SET/REMOVE/DROP/CALL apoc.*（写过程），
   并复用 ``jac_graph.validate`` 拦无上限变长路径。

子命令
------
    stats                     标签/关系规模
    trace   --vin ...          VIN 全链路（1~4 跳）
    lot     --lot ...          批次 → 供应商 / 物料
    point   --point-id ...     拧紧点 → 设备 → 工位
    equipment --code ...       设备 → FMEA 失效模式
    stations                   工位清单与设备数
    defects                    缺陷最多的 VIN
    cypher  "<qt>"             只读 Cypher 直查
    check                      口径自检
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
import re  # noqa: E402
from typing import Any  # noqa: E402

import jac_cli  # noqa: E402
import jac_graph  # noqa: E402

# 只读闸：先拦显式写语句，再交给 jac_graph.validate 拦无上限路径。
_WRITE = re.compile(
    r"\b(?:CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD\s+CSV)\b|"
    r"\bCALL\s+\{|\bCALL\s+apoc\.(?!meta\.|coll\.|map\.|text\.|periodic\.iterate)",
    re.IGNORECASE,
)

# 实测规模（jac_graph.stats() 复核用）
EXPECTED = {
    "labels": {"Vehicle": 4108, "Defect": 190, "Material": 56, "Point": 56,
               "Equipment": 26, "Supplier": 14, "FailureMode": 12,
               "Station": 11, "Batch": 5},
    "relationships": {"ASSEMBLED_WITH": 4108, "OCCURRED_ON": 190,
                      "SUPPLIED_BY": 56, "TIGHTENED_BY": 56, "CHILD_OF": 52,
                      "INSTALLED_AT": 24, "AFFECTS": 12, "PRODUCED_BY": 5,
                      "OF_MATERIAL": 5},
}


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def _stats(args: argparse.Namespace) -> dict[str, Any]:
    """图谱规模摘要，并标出与基线不符的项。"""
    data = jac_graph.stats()
    drift = []
    for kind in ("labels", "relationships"):
        for name, expected in EXPECTED[kind].items():
            actual = data[kind].get(name)
            if actual != expected:
                drift.append({"kind": kind, "name": name,
                              "expected": expected, "actual": actual})
    return jac_cli.ok({
        "labels": data["labels"],
        "relationships": data["relationships"],
        "total_nodes": sum(data["labels"].values()),
        "total_relationships": sum(data["relationships"].values()),
        "n_labels": len(data["labels"]),
        "n_relationship_types": len(data["relationships"]),
        "drift_vs_baseline": drift,
        "reload_hint": ("用 python poc_demo_data/scripts/load_neo4j.py 重新导入"
                        if drift else ""),
    })


def _trace(args: argparse.Namespace) -> dict[str, Any]:
    """VIN 全链路追溯（显式关系类型，不用通配路径）。"""
    vin = (args.vin or "").strip()
    if not vin:
        raise ValueError("--vin 不能为空")
    hops = max(1, min(int(args.hops or 2), 4))
    data = jac_graph.trace_vin(vin, hops=hops)
    if not data.get("found"):
        return jac_cli.fail(
            f"VIN {vin} 不在图谱中",
            kind="not_found",
            hint="先到 MySQL mes_vehicle 核对 VIN 拼写；"
                 "图谱只收录 4108 台整车，未入库的车查不到是正常的",
            vin=vin,
        )
    # 链路统计：让"追溯到了几跳、命中几种关系"可被引用
    counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
    data["linked_counts"] = counts
    data["is_empty"] = not any(counts.values())
    data["caveats"] = [
        "图谱是关系视图：数量口径以 MySQL 为准，图谱只回答『谁和谁连着』",
        "同批次共用几百台车，因此『同批次其他车』不能直接当成同缺陷车",
    ]
    return jac_cli.ok(data)


def _lot(args: argparse.Namespace) -> dict[str, Any]:
    """批次 → 供应商（PRODUCED_BY）+ 物料（OF_MATERIAL）。"""
    lot = (args.lot or "").strip()
    if not lot:
        raise ValueError("--lot 不能为空")
    suppliers = jac_graph.batch_supplier(lot)
    materials = jac_graph.batch_material(lot)
    if not suppliers and not materials:
        known = jac_graph.run(
            "MATCH (b:Batch) RETURN b.lot AS lot ORDER BY b.lot")
        return jac_cli.fail(
            f"批次 {lot} 不在图谱中",
            kind="not_found",
            hint="已知批次见 candidates；注意图谱只有 5 个关键件批次",
            candidates=[r["lot"] for r in known],
        )
    return jac_cli.ok({
        "lot": lot,
        "suppliers": suppliers,
        "materials": materials,
        "relationship_used": "PRODUCED_BY（Batch→Supplier）。"
                             "SUPPLIED_BY 是 Material→Supplier，不可混用",
        "caveats": ["PRODUCED_BY 只有 5 条，只覆盖关键件批次；"
                    "非关键件批次查不到供应商属正常"],
    })


def _point(args: argparse.Namespace) -> dict[str, Any]:
    """拧紧点 → 所用设备 → 所在工位。"""
    point_id = (args.point_id or "").strip().upper()
    if not point_id:
        raise ValueError("--point-id 不能为空")
    rows = jac_graph.point_equipment(point_id)
    if not rows:
        known = jac_graph.run("MATCH (p:Point) RETURN p.id AS id ORDER BY p.id")
        return jac_cli.fail(
            f"拧紧点 {point_id} 不在图谱中",
            kind="not_found",
            hint="点号形如 LH-09 / RH-14；共 56 个点，见 candidates",
            candidates=[r["id"] for r in known][:60],
        )
    return jac_cli.ok({
        "point_id": point_id,
        "rows": rows,
        "caveats": ["station_code 是图谱 Station.code（如 LH-MOUNT-01），"
                    "不是 MySQL 的 resource_code（如 ST-LH-01）"],
    })


def _equipment(args: argparse.Namespace) -> dict[str, Any]:
    """设备 → 可能失效模式（FailureMode -AFFECTS-> Equipment）。"""
    code = (args.code or "").strip().upper()
    if not code:
        raise ValueError("--code 不能为空")
    modes = jac_graph.equipment_failure_modes(code)
    used_by = jac_graph.run(
        "MATCH (p:Point)-[:TIGHTENED_BY]->(e:Equipment {code: $code}) "
        "RETURN p.id AS point_id, p.part AS part ORDER BY p.id", code=code)
    if not modes and not used_by:
        known = jac_graph.run(
            "MATCH (e:Equipment) RETURN e.code AS code ORDER BY e.code")
        return jac_cli.fail(
            f"设备 {code} 不在图谱中",
            kind="not_found",
            hint="设备代码形如 TQ-014 / PT-011 / WD-011；共 26 台，见 candidates",
            candidates=[r["code"] for r in known],
        )
    return jac_cli.ok({
        "equipment_code": code,
        "failure_modes": modes,
        "n_failure_modes": len(modes),
        "points_using_it": used_by,
        "n_points": len(used_by),
        "caveats": ["FMEA 只有 12 条 AFFECTS 关系，覆盖不到全部 26 台设备；"
                    "『没查到失效模式』不等于『没有失效风险』"] if not modes else [],
    })


def _stations(args: argparse.Namespace) -> dict[str, Any]:
    """工位清单与挂载设备数（含键名映射说明）。"""
    return jac_cli.ok(jac_graph.stations_in_graph())


def _defects(args: argparse.Namespace) -> dict[str, Any]:
    """缺陷最多的 VIN（图谱口径，用于与 MySQL 交叉核对）。"""
    rows = jac_graph.defect_summary_by_vin(limit=int(args.limit or 50))
    total = jac_graph.run("MATCH (d:Defect) RETURN count(d) AS n")
    by_code = jac_graph.run(
        "MATCH (d:Defect) RETURN d.code AS code, count(*) AS n "
        "ORDER BY n DESC")
    return jac_cli.ok({
        "top_vins": rows,
        "defect_total_in_graph": int(total[0]["n"]) if total else 0,
        "by_code": by_code,
        "caveats": ["图谱 Defect 190 个 = MySQL mes_defect_event 190 条；"
                    "两边可对齐，但不要与 SPC 事件数相加"],
    })


def _cypher(args: argparse.Namespace) -> dict[str, Any]:
    """只读 Cypher 直查。"""
    query_text = (args.query or "").strip()
    if not query_text:
        raise ValueError("Cypher 为空")
    hit = _WRITE.search(query_text)
    if hit:
        raise PermissionError(
            f"检测到写操作 {hit.group(0)!r}，本技能只读，拒绝执行。")
    try:
        jac_graph.validate(query_text)  # 无上限变长路径守卫
    except ValueError as exc:
        raise ValueError(f"{exc}") from exc
    rows = jac_graph.run(query_text)
    limit = int(args.limit or 50)
    return jac_cli.ok({
        "cypher": query_text,
        "row_count": len(rows),
        "returned": min(len(rows), limit),
        "rows": rows[:limit],
        "truncated": len(rows) > limit,
    })


def _check(args: argparse.Namespace) -> dict[str, Any]:
    """口径自检：把提示词里的红线变成机器断言。"""
    problems: list[str] = []
    checks: dict[str, Any] = {}

    try:
        data = jac_graph.stats()
        checks["labels"] = data["labels"]
        checks["relationships"] = data["relationships"]
        for name, expected in EXPECTED["labels"].items():
            if data["labels"].get(name) != expected:
                problems.append(
                    f"标签 {name} 节点数 {data['labels'].get(name)} ≠ 基线 {expected}")
        for name, expected in EXPECTED["relationships"].items():
            if data["relationships"].get(name) != expected:
                problems.append(
                    f"关系 {name} 数量 {data['relationships'].get(name)} ≠ 基线 {expected}")
    except Exception as exc:  # noqa: BLE001 —— 自检不能把整条命令打挂
        problems.append(f"stats 查询失败：{type(exc).__name__}: {exc}")

    # PRODUCED_BY / SUPPLIED_BY 的语义方向必须如口径所述
    try:
        produced = jac_graph.run(
            "MATCH (a)-[r:PRODUCED_BY]->(b) "
            "RETURN DISTINCT labels(a)[0] AS from_label, labels(b)[0] AS to_label")
        supplied = jac_graph.run(
            "MATCH (a)-[r:SUPPLIED_BY]->(b) "
            "RETURN DISTINCT labels(a)[0] AS from_label, labels(b)[0] AS to_label")
        checks["relationship_direction"] = {
            "PRODUCED_BY": produced, "SUPPLIED_BY": supplied}
        if produced and not any(r["from_label"] == "Batch"
                                and r["to_label"] == "Supplier" for r in produced):
            problems.append("PRODUCED_BY 不是 Batch→Supplier，口径说明已失效")
        if supplied and not any(r["from_label"] == "Material"
                                and r["to_label"] == "Supplier" for r in supplied):
            problems.append("SUPPLIED_BY 不是 Material→Supplier，口径说明已失效")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"关系方向校验失败：{exc}")

    # 无上限路径必须被拦下
    try:
        jac_graph.validate("MATCH p=(a)-[*]-(b) RETURN p")
        problems.append("无上限路径 [*] 没有被拦下 —— 守卫失效，可能拖垮数据库")
        checks["unbounded_path_guard"] = "FAIL"
    except ValueError:
        checks["unbounded_path_guard"] = "ok"

    # Station 键名：resource_code 形如 ST-*，图里应该一个都没有
    try:
        st = jac_graph.stations_in_graph()
        codes = [s["code"] for s in st["stations"]]
        checks["stations"] = {"n": len(codes), "codes": codes}
        bad = [c for c in codes if str(c).startswith("ST-")]
        if bad:
            problems.append(f"Station.code 出现了 MySQL 风格的 resource_code：{bad}")
        if len(codes) != 11:
            problems.append(f"Station 应为 11 个，实际 {len(codes)} 个")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"Station 校验失败：{exc}")

    # 点表与 MySQL 的 56 点应一致（图谱侧）
    try:
        n_points = jac_graph.run("MATCH (p:Point) RETURN count(p) AS n")
        checks["points_in_graph"] = int(n_points[0]["n"]) if n_points else 0
        if checks["points_in_graph"] != 56:
            problems.append(
                f"图谱 Point 应为 56 个，实际 {checks['points_in_graph']} 个")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"Point 计数失败：{exc}")

    return jac_cli.ok({"checks": checks, "problems": problems,
                       "status": "ok" if not problems else "warn"})


_HANDLERS = {
    "stats": _stats,
    "trace": _trace,
    "lot": _lot,
    "point": _point,
    "equipment": _equipment,
    "stations": _stations,
    "defects": _defects,
    "cypher": _cypher,
    "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    """子命令行解析器。"""
    ap = jac_cli.build_parser("江淮尊界 S800 全链路图谱（Neo4j）追溯查询")

    # ⚠ 每个子命令独立取一个父 parser：复用同一实例会被 set_defaults 串改
    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    sub.add_parser("stats", parents=[common()], help="标签/关系规模")
    sub.add_parser("stations", parents=[common()], help="工位清单与设备数")
    sub.add_parser("check", parents=[common()], help="口径自检")

    p = sub.add_parser("trace", parents=[common()], help="VIN 全链路追溯")
    p.add_argument("--vin", required=True)
    p.add_argument("--hops", type=int, default=2,
                   help="1=仅批次；2=+供应商/物料；3=+物料供应商；上限 4")

    p = sub.add_parser("lot", parents=[common()], help="批次→供应商/物料")
    p.add_argument("--lot", required=True, help="如 LOT-2610-B")

    p = sub.add_parser("point", parents=[common()], help="拧紧点→设备→工位")
    p.add_argument("--point-id", required=True, help="如 LH-09")

    p = sub.add_parser("equipment", parents=[common()], help="设备→FMEA 失效模式")
    p.add_argument("--code", required=True, help="如 TQ-014")

    p = sub.add_parser("defects", parents=[common()], help="缺陷最多的 VIN")
    p.set_defaults(limit=50)

    p = sub.add_parser("cypher", parents=[common()], help="只读 Cypher 直查")
    p.add_argument("query", help="完整 Cypher 语句")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    """按子命令分派。"""
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
