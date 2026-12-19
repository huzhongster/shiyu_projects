# -*- coding: utf-8 -*-
"""jac-neo4j-skill :: scripts/main.py —— 涂装知识图谱（Neo4j ``Paint*``）追溯查询。

设计原则
--------
1. **只查 ``Paint*`` 标签**。同一个 Neo4j 库里还留着非涂装图谱
   （``Vehicle`` / ``Point`` / ``TIGHTENED_BY`` 等），本技能的所有查询
   都显式带 ``Paint`` 前缀，``stats`` 也只统计 ``Paint*``。
2. **关系类型必须显式**：``PaintVehicle`` 有 4,108 个节点共用 5 个涂料批次，
   写 ``[*1..2]`` 通配路径会把同批次几百台车一起拉出来。
3. **``PRODUCED_BY`` ≠ ``SUPPLIED_BY``**：前者是 PaintBatch→PaintSupplier（5 条），
   后者是 PaintMaterial→PaintSupplier（56 条）。搞错会静默返回 0 行。
4. **设备主键是 ``PaintEquipment.uid``**（区域/系统/设备），不是 device_code
   —— 15 个设备码跨区域复用，拿 code 查会命中多台设备。

子命令
------
    stats                       Paint* 标签/关系规模
    trace   --vin ...           VIN 全链路（1~4 跳）
    lot     --lot ...           涂料批次 → 供应商 / 物料
    point   --point-id ...      参数点 → 责任设备 → 工位
    equipment --uid ...         设备 → FMEA 失效模式
    stations                    工位清单与挂载点数
    defects                     缺陷最多的 VIN
    cypher  "<cypher>"          只读 Cypher 直查（仅 Paint*）
    check                       口径自检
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

#: 12 类 Paint* 节点（2026-11-12 活库实测）。
EXPECTED_LABELS = {
    "PaintArea": 17, "PaintBatch": 5, "PaintDefect": 190,
    "PaintEquipment": 100, "PaintFailureMode": 12, "PaintMaterial": 56,
    "PaintPoint": 56, "PaintProcess": 10, "PaintStation": 13,
    "PaintSupplier": 14, "PaintSystem": 40, "PaintVehicle": 4108,
}
#: 13 类涂装关系；关系上无属性，语义全由类型名承载。
PAINT_RELS = {
    "SUPPLIED_BY", "PRODUCED_BY", "OF_MATERIAL", "CHILD_OF", "AFFECTS",
    "HAS_SYSTEM", "HAS_EQUIPMENT", "SUPPORTS_PROCESS", "HAS_STATION",
    "MEASURED_AT", "MONITORED_BY", "PAINTED_WITH", "OCCURRED_ON",
}
EXPECTED_RELS = {
    "SUPPLIED_BY": 56, "PRODUCED_BY": 5, "OF_MATERIAL": 5, "CHILD_OF": 55,
    "AFFECTS": 12, "HAS_SYSTEM": 40, "HAS_EQUIPMENT": 100,
    "SUPPORTS_PROCESS": 100, "HAS_STATION": 13, "MEASURED_AT": 56,
    "MONITORED_BY": 49, "PAINTED_WITH": 4108, "OCCURRED_ON": 190,
}
#: 旧域关系类型：显式拒绝，避免 ``cypher`` 子命令绕过 Paint* 约束。
LEGACY_RELS = {"ASSEMBLED_WITH", "TIGHTENED_BY", "INSTALLED_AT"}


def _paint_condition(var: str) -> str:
    return " OR ".join(f"{var}:{name}" for name in EXPECTED_LABELS)


def _paint_labels() -> dict[str, int]:
    """逐标签 count；只访问 Paint* 标签。"""
    out: dict[str, int] = {}
    for name in EXPECTED_LABELS:
        row = jac_graph.run(f"MATCH (n:`{name}`) RETURN count(n) AS n")
        out[name] = int(row[0]["n"]) if row else 0
    return out


def _paint_relationships() -> dict[str, int]:
    """只统计两端都是 Paint* 的关系。"""
    out: dict[str, int] = {}
    cond_a, cond_b = _paint_condition("a"), _paint_condition("b")
    for rel in PAINT_RELS:
        row = jac_graph.run(
            f"MATCH (a)-[r:`{rel}`]->(b) WHERE ({cond_a}) AND ({cond_b}) "
            "RETURN count(r) AS n")
        out[rel] = int(row[0]["n"]) if row else 0
    return out


def _guard_paint(query_text: str) -> None:
    """``cypher`` 直查只允许 Paint* 标签与 13 类涂装关系。"""
    tokens = re.findall(r":\s*([A-Za-z_][A-Za-z0-9_]*)", query_text)
    if not tokens:
        raise PermissionError(
            "只读直查必须显式使用 Paint* 标签（例如 :PaintVehicle），"
            "禁止无标签扫描把旧域节点一起算进来。")
    bad = [t for t in tokens
           if not t.startswith("Paint") and t not in PAINT_RELS
           and t not in LEGACY_RELS]
    if bad:
        raise PermissionError(
            f"检测到非涂装图谱标识 {sorted(set(bad))}；"
            "本技能只允许 Paint* 标签与 13 类涂装关系。")
    if set(tokens) & LEGACY_RELS:
        raise PermissionError(
            f"检测到旧域关系 {sorted(set(tokens) & LEGACY_RELS)}，禁止查询。")
    if not any(t.startswith("Paint") for t in tokens):
        raise PermissionError("查询里至少需要一个 Paint* 标签，例如 :PaintVehicle。")


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def _stats(args: argparse.Namespace) -> dict[str, Any]:
    """涂装图谱规模摘要，并标出与基线不符的项。"""
    labels = _paint_labels()
    rels = _paint_relationships()
    drift = []
    for kind, got, want in (("labels", labels, EXPECTED_LABELS),
                            ("relationships", rels, EXPECTED_RELS)):
        for name, expected in want.items():
            if got.get(name) != expected:
                drift.append({"kind": kind, "name": name,
                              "expected": expected, "actual": got.get(name)})
    return jac_cli.ok({
        "labels": labels,
        "relationships": rels,
        "total_nodes": sum(labels.values()),
        "total_relationships": sum(rels.values()),
        "n_labels": len(labels),
        "n_relationship_types": len(rels),
        "drift_vs_baseline": drift,
        "scope": "只统计 Paint* 标签与两端均为 Paint* 的关系；旧域图谱不计入",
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
            f"VIN {vin} 不在涂装图谱中",
            kind="not_found",
            hint="先到 MySQL mes_vehicle 核对 VIN 拼写；"
                 "图谱只收录 4,108 台涂装车身",
            vin=vin,
        )
    counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
    data["linked_counts"] = counts
    data["is_empty"] = not any(counts.values())
    data["caveats"] = [
        "图谱是关系视图：数量口径以 MySQL 为准，图谱只回答『谁和谁连着』",
        "同批次共用几十台车，因此『同批次其他车』不能直接当成同缺陷车",
    ]
    return jac_cli.ok(data)


def _lot(args: argparse.Namespace) -> dict[str, Any]:
    """涂料批次 → 供应商（PRODUCED_BY）+ 物料（OF_MATERIAL）。"""
    lot = (args.lot or "").strip()
    if not lot:
        raise ValueError("--lot 不能为空")
    suppliers = jac_graph.batch_supplier(lot)
    materials = jac_graph.batch_material(lot)
    if not suppliers and not materials:
        known = jac_graph.run(
            "MATCH (b:PaintBatch) RETURN b.lot AS lot ORDER BY b.lot")
        return jac_cli.fail(
            f"涂料批次 {lot} 不在图谱中",
            kind="not_found",
            hint="已知批次见 candidates；涂装图谱只有 5 个涂料批次",
            candidates=[r["lot"] for r in known],
        )
    return jac_cli.ok({
        "lot": lot,
        "suppliers": suppliers,
        "materials": materials,
        "relationship_used": "PRODUCED_BY（PaintBatch→PaintSupplier）。"
                             "SUPPLIED_BY 是 PaintMaterial→PaintSupplier，不可混用",
        "caveats": ["PRODUCED_BY 只有 5 条，只覆盖 5 个关键涂料批次"],
    })


def _point(args: argparse.Namespace) -> dict[str, Any]:
    """涂装参数点 → 责任设备 → 所在工位。"""
    point_id = (args.point_id or "").strip().upper()
    if not point_id:
        raise ValueError("--point-id 不能为空")
    rows = jac_graph.point_equipment(point_id)
    if not rows:
        known = jac_graph.run(
            "MATCH (p:PaintPoint) RETURN p.id AS id ORDER BY p.id")
        return jac_cli.fail(
            f"参数点 {point_id} 不在图谱中",
            kind="not_found",
            hint="点号形如 MQ-03 / ZT-08 / PT-07；共 56 个点，见 candidates",
            candidates=[r["id"] for r in known][:60],
        )
    return jac_cli.ok({
        "point_id": point_id,
        "rows": rows,
        "caveats": ["station_code 是图谱 PaintStation.code（如 MQ-BOOTH-01），"
                    "与 MySQL mes_paint_process_spec.station_code 同口径"],
    })


def _equipment(args: argparse.Namespace) -> dict[str, Any]:
    """设备 → 可能失效模式（PaintFailureMode -AFFECTS-> PaintEquipment）。"""
    uid = (args.uid or "").strip()
    if not uid:
        raise ValueError("--uid 不能为空（形如 区域/系统/设备）")
    modes = jac_graph.equipment_failure_modes(uid)
    monitored = jac_graph.run(
        "MATCH (p:PaintPoint)-[:MONITORED_BY]->(e:PaintEquipment {uid: $uid}) "
        "RETURN p.id AS point_id, p.param AS param ORDER BY p.id", uid=uid)
    exists = jac_graph.run(
        "MATCH (e:PaintEquipment {uid: $uid}) "
        "RETURN e.uid AS uid, e.code AS code, e.name AS name, "
        "e.area_code AS area_code, e.type AS type, e.class AS class", uid=uid)
    if not exists:
        known = jac_graph.run(
            "MATCH (e:PaintEquipment) RETURN e.uid AS uid ORDER BY e.uid LIMIT 10")
        return jac_cli.fail(
            f"设备 {uid} 不在涂装图谱中",
            kind="not_found",
            hint="设备主键是 PaintEquipment.uid = 区域/系统/设备；"
                 "不要用 device_code（跨区域复用）。候选见 candidates",
            candidates=[r["uid"] for r in known],
        )
    return jac_cli.ok({
        "equipment_uid": uid,
        "equipment": exists[0],
        "failure_modes": modes,
        "n_failure_modes": len(modes),
        "monitored_points": monitored,
        "n_points": len(monitored),
        "caveats": ["FMEA 只有 12 条 AFFECTS 关系，覆盖不到全部 100 台设备；"
                    "『没查到失效模式』不等于『没有失效风险』"] if not modes else [],
    })


def _stations(args: argparse.Namespace) -> dict[str, Any]:
    """工位清单与挂载点数（含键名映射说明）。"""
    return jac_cli.ok(jac_graph.stations_in_graph())


def _defects(args: argparse.Namespace) -> dict[str, Any]:
    """缺陷最多的 VIN（图谱口径，用于与 MySQL 交叉核对）。"""
    rows = jac_graph.defect_summary_by_vin(limit=int(args.limit or 50))
    total = jac_graph.run("MATCH (d:PaintDefect) RETURN count(d) AS n")
    by_code = jac_graph.run(
        "MATCH (d:PaintDefect) RETURN d.code AS code, count(*) AS n "
        "ORDER BY n DESC")
    return jac_cli.ok({
        "top_vins": rows,
        "defect_total_in_graph": int(total[0]["n"]) if total else 0,
        "by_code": by_code,
        "caveats": ["PaintDefect 190 个 = MySQL mes_defect_event 190 条；"
                    "两边可对齐，但不要与 SPC 事件数相加"],
    })


def _cypher(args: argparse.Namespace) -> dict[str, Any]:
    """只读 Cypher 直查（仅 Paint*）。"""
    query_text = (args.query or "").strip()
    if not query_text:
        raise ValueError("Cypher 为空")
    hit = _WRITE.search(query_text)
    if hit:
        raise PermissionError(
            f"检测到写操作 {hit.group(0)!r}，本技能只读，拒绝执行。")
    _guard_paint(query_text)
    jac_graph.validate(query_text)  # 无上限变长路径守卫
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
        labels = _paint_labels()
        rels = _paint_relationships()
        checks["labels"] = labels
        checks["relationships"] = rels
        for name, expected in EXPECTED_LABELS.items():
            if labels.get(name) != expected:
                problems.append(
                    f"Paint* 标签 {name} 节点数 {labels.get(name)} ≠ 基线 {expected}")
        expected_rels = {"SUPPLIED_BY": 56, "PRODUCED_BY": 5, "OF_MATERIAL": 5,
                         "CHILD_OF": 55, "AFFECTS": 12, "HAS_SYSTEM": 40,
                         "HAS_EQUIPMENT": 100, "SUPPORTS_PROCESS": 100,
                         "HAS_STATION": 13, "MEASURED_AT": 56,
                         "MONITORED_BY": 49, "PAINTED_WITH": 4108,
                         "OCCURRED_ON": 190}
        for name, expected in expected_rels.items():
            if rels.get(name) != expected:
                problems.append(
                    f"Paint* 关系 {name} 数量 {rels.get(name)} ≠ 基线 {expected}")
    except Exception as exc:  # noqa: BLE001 —— 自检不能把整条命令打挂
        problems.append(f"Paint* 规模查询失败：{type(exc).__name__}: {exc}")

    # PRODUCED_BY / SUPPLIED_BY 的语义方向必须如口径所述
    try:
        produced = jac_graph.run(
            "MATCH (a:PaintBatch)-[:PRODUCED_BY]->(b:PaintSupplier) "
            "RETURN DISTINCT labels(a)[0] AS from_label, labels(b)[0] AS to_label")
        supplied = jac_graph.run(
            "MATCH (a:PaintMaterial)-[:SUPPLIED_BY]->(b:PaintSupplier) "
            "RETURN DISTINCT labels(a)[0] AS from_label, labels(b)[0] AS to_label")
        checks["relationship_direction"] = {
            "PRODUCED_BY": produced, "SUPPLIED_BY": supplied}
        if not produced:
            problems.append("PaintBatch-[:PRODUCED_BY]->PaintSupplier 没有结果")
        if not supplied:
            problems.append("PaintMaterial-[:SUPPLIED_BY]->PaintSupplier 没有结果")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"关系方向校验失败：{exc}")

    # 无上限路径必须被拦下
    try:
        jac_graph.validate("MATCH p=(a)-[*]-(b) RETURN p")
        problems.append("无上限路径 [*] 没有被拦下 —— 守卫失效，可能拖垮数据库")
        checks["unbounded_path_guard"] = "FAIL"
    except ValueError:
        checks["unbounded_path_guard"] = "ok"

    # 旧域标签/关系必须被 cypher 守卫拒绝
    for bad in ("MATCH (n:Vehicle) RETURN n",
                "MATCH (p:Point)-[:TIGHTENED_BY]->(e:Equipment) RETURN p"):
        try:
            _guard_paint(bad)
        except PermissionError:
            continue
        problems.append(f"旧域标识未被拦截：{bad}")
    checks["legacy_guard"] = "ok"

    # 工位键名：图谱工位 13 个，且不是 ST-* 这种 MySQL 风格编码
    try:
        st = jac_graph.stations_in_graph()
        codes = [s["code"] for s in st["stations"]]
        checks["stations"] = {"n": len(codes), "codes": codes}
        bad = [c for c in codes if str(c).startswith("ST-")]
        if bad:
            problems.append(f"PaintStation.code 出现了非涂装工位编码：{bad}")
        if len(codes) != 13:
            problems.append(f"PaintStation 应为 13 个，实际 {len(codes)} 个")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"PaintStation 校验失败：{exc}")

    # 参数点 56 个
    try:
        n_points = jac_graph.run("MATCH (p:PaintPoint) RETURN count(p) AS n")
        checks["points_in_graph"] = int(n_points[0]["n"]) if n_points else 0
        if checks["points_in_graph"] != 56:
            problems.append(
                f"PaintPoint 应为 56 个，实际 {checks['points_in_graph']} 个")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"PaintPoint 计数失败：{exc}")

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
    ap = jac_cli.build_parser("江淮涂装知识图谱（Neo4j Paint*）追溯查询")

    # ⚠ 每个子命令独立取一个父 parser：复用同一实例会被 set_defaults 串改
    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    sub.add_parser("stats", parents=[common()], help="Paint* 标签/关系规模")
    sub.add_parser("stations", parents=[common()], help="工位清单与挂载点数")
    sub.add_parser("check", parents=[common()], help="口径自检")

    p = sub.add_parser("trace", parents=[common()], help="VIN 全链路追溯")
    p.add_argument("--vin", required=True)
    p.add_argument("--hops", type=int, default=2,
                   help="1=仅批次；2=+供应商/物料；3=+物料供应商；上限 4")

    p = sub.add_parser("lot", parents=[common()], help="涂料批次→供应商/物料")
    p.add_argument("--lot", required=True, help="如 LOT-MQ-2610-B")

    p = sub.add_parser("point", parents=[common()], help="参数点→设备→工位")
    p.add_argument("--point-id", required=True, help="如 MQ-03")

    p = sub.add_parser("equipment", parents=[common()],
                       help="设备→FMEA 失效模式（主键是 uid）")
    p.add_argument("--uid", required=True,
                   help="PaintEquipment.uid，形如 SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1")

    p = sub.add_parser("defects", parents=[common()], help="缺陷最多的 VIN")
    p.set_defaults(limit=50)

    p = sub.add_parser("cypher", parents=[common()], help="只读 Cypher 直查（仅 Paint*）")
    p.add_argument("query", help="完整 Cypher；必须显式使用 Paint* 标签")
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
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
