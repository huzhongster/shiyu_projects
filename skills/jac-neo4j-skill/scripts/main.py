# -*- coding: utf-8 -*-
"""jac-neo4j-skill :: scripts/main.py —— Neo4j 车门拧紧知识图谱（Tightening*）查询。

图谱形状：8 类 Tightening 标签 / 10 类关系。涂装 Paint* 与旧无前缀业务域
已清理下线，旧子命令（trace --vin / lot / point / equipment / stations / defects）
保留为兼容入口并返回明确弃用提示，不再查询 Paint 图。

子命令
------
    stats                          Tightening* 标签/关系规模
    trace --tool-serial ...        拧紧枪 → 关联拧紧点/程序/失效模式/控制措施
    trace --failure-mode ...       失效模式 → 工序/拧紧枪/控制措施
    trace --process-code ...       工序 → 工位/失效模式
    cypher  "<cypher>"             只读 Cypher 直查（仅 Tightening*）
    check                          口径自检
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

_WRITE = re.compile(
    r"\b(?:CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD\s+CSV)\b|"
    r"\bCALL\s+\{|\bCALL\s+apoc\.(?!meta\.|coll\.|map\.|text\.|periodic\.iterate)",
    re.IGNORECASE,
)

#: 8 类车门拧紧标签与 10 类关系。
EXPECTED_LABELS = {
    "TighteningProcess", "TighteningStation", "TighteningPoint", "TighteningTool",
    "TighteningProgram", "TighteningParameter", "TighteningFailureMode",
    "TighteningControl",
}
EXPECTED_RELS = {
    "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
    "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
    "OCCURS_IN", "MITIGATED_BY",
}
LEGACY_DOMAIN = {"Paint", "Vehicle", "Batch", "Defect", "Equipment", "FailureMode",
                 "Material", "Point", "Station", "Supplier"}


def _labels() -> dict[str, int]:
    return jac_graph.labels()


def _relationships() -> dict[str, int]:
    return jac_graph.relationship_types()


def _guard_tightening(query_text: str) -> None:
    """``cypher`` 直查只允许 Tightening* 标签与白名单关系。"""
    tokens = re.findall(r":\s*([A-Za-z_][A-Za-z0-9_]*)", query_text)
    if not tokens:
        raise PermissionError(
            "只读直查必须显式使用 Tightening* 标签，例如 :TighteningTool，"
            "禁止无标签扫描。")
    bad = [t for t in tokens
           if not t.startswith("Tightening") and t not in EXPECTED_RELS]
    if bad:
        raise PermissionError(
            f"检测到非车门拧紧图谱标识 {sorted(set(bad))}；"
            "本技能只允许 Tightening* 标签与 10 类车门拧紧关系。")
    if not any(t.startswith("Tightening") for t in tokens):
        raise PermissionError("查询里至少需要一个 Tightening* 标签，例如 :TighteningTool。")


def _deprecated(old_cmd: str) -> dict[str, Any]:
    return jac_cli.fail(
        f"涂装 Paint* 图谱已清理下线，旧命令 {old_cmd} 不再可用",
        kind="deprecated",
        hint="请使用 trace --tool-serial / --failure-mode / --process-code，"
             "或打开 /knowledge/graph 查看车门拧紧图谱。",
    )


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def _stats(args: argparse.Namespace) -> dict[str, Any]:
    """车门拧紧图谱规模摘要。"""
    labels = _labels()
    rels = _relationships()
    expected = EXPECTED_LABELS
    missing = sorted(expected - set(labels))
    extra = sorted(set(labels) - expected)
    return jac_cli.ok({
        "labels": labels,
        "relationships": rels,
        "total_nodes": sum(labels.values()),
        "total_relationships": sum(rels.values()),
        "n_labels": len(labels),
        "n_relationship_types": len(rels),
        "missing_labels": missing,
        "unexpected_labels": extra,
        "scope": "只统计 Neo4j 车门拧紧 Tightening* 图谱；Paint*/旧域已清理",
    })


def _trace(args: argparse.Namespace) -> dict[str, Any]:
    if (getattr(args, "vin", "") or "").strip():
        return _deprecated("trace --vin")
    given = {
        k: (getattr(args, k) or "").strip()
        for k in ("tool_serial", "failure_mode", "process_code")
        if (getattr(args, k) or "").strip()
    }
    if not given:
        raise ValueError("必须提供 --tool-serial / --failure-mode / --process-code 之一")
    if len(given) > 1:
        raise ValueError(f"一次只能追溯一种对象，收到 {list(given)}")
    key, value = next(iter(given.items()))
    if key == "tool_serial":
        data = jac_graph.trace_tool(value)
    elif key == "failure_mode":
        data = jac_graph.failure_mode_chain(value.upper())
    else:
        data = jac_graph.process_overview(value.upper())
    if not data.get("found"):
        return jac_cli.fail(
            f"车门拧紧图谱中没有 {key}={value!r}",
            kind="not_found",
            hint="可先运行 stats / check，或打开 /knowledge/graph 查看已有节点。",
        )
    return jac_cli.ok(data)


def _legacy(args: argparse.Namespace) -> dict[str, Any]:
    return _deprecated(getattr(args, "cmd", "legacy"))


def _cypher(args: argparse.Namespace) -> dict[str, Any]:
    """只读 Cypher 直查（仅 Tightening*）。"""
    query_text = (args.query or "").strip()
    if not query_text:
        raise ValueError("Cypher 为空")
    hit = _WRITE.search(query_text)
    if hit:
        raise PermissionError(f"检测到写操作 {hit.group(0)!r}，本技能只读，拒绝执行。")
    _guard_tightening(query_text)
    jac_graph.validate(query_text)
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
    """口径自检：仅 Tightening 标签、无 Paint/旧域残留、FMEA 数量对齐。"""
    problems: list[str] = []
    checks: dict[str, Any] = {}
    try:
        labels = _labels()
        rels = _relationships()
        checks["labels"] = labels
        checks["relationships"] = rels
        extra_labels = sorted(set(labels) - EXPECTED_LABELS)
        if extra_labels:
            problems.append(f"发现非车门拧紧标签或 Paint 残留：{extra_labels}")
        missing = sorted(EXPECTED_LABELS - set(labels))
        if missing:
            problems.append(f"缺少车门拧紧标签：{missing}")
        extra_rels = sorted(set(rels) - EXPECTED_RELS)
        if extra_rels:
            problems.append(f"发现不允许的关系类型：{extra_rels}")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"图谱规模查询失败：{type(exc).__name__}: {exc}")

    try:
        from services import knowledge  # noqa: PLC0415

        logical = knowledge.stats()
        checks["logical"] = logical
        labels = checks.get("labels") or {}
        if labels.get("TighteningFailureMode") != logical.get("失效模式"):
            problems.append(
                "TighteningFailureMode 数量与当前 PFMEA 不一致："
                f"{labels.get('TighteningFailureMode')} ≠ {logical.get('失效模式')}"
            )
    except Exception as exc:  # noqa: BLE001
        problems.append(f"逻辑图谱对照失败：{type(exc).__name__}: {exc}")

    try:
        jac_graph.validate("MATCH p=(a)-[*]-(b) RETURN p")
        problems.append("无上限路径 [*] 没有被拦下")
        checks["unbounded_path_guard"] = "FAIL"
    except ValueError:
        checks["unbounded_path_guard"] = "ok"

    for bad in ("MATCH (n:Vehicle) RETURN n",
                "MATCH (p:PaintPoint) RETURN p"):
        try:
            _guard_tightening(bad)
        except PermissionError:
            continue
        problems.append(f"旧涂装/旧域标识未被拦截：{bad}")
    checks["legacy_guard"] = "ok"

    return jac_cli.ok({"checks": checks, "problems": problems,
                       "status": "ok" if not problems else "warn"})


_HANDLERS = {
    "stats": _stats,
    "trace": _trace,
    "lot": _legacy,
    "point": _legacy,
    "equipment": _legacy,
    "stations": _legacy,
    "defects": _legacy,
    "cypher": _cypher,
    "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    """子命令行解析器。"""
    ap = jac_cli.build_parser("江淮车门拧紧知识图谱（Neo4j Tightening*）查询")

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")
    sub.add_parser("stats", parents=[common()], help="Tightening* 标签/关系规模")
    sub.add_parser("check", parents=[common()], help="口径自检")

    p = sub.add_parser("trace", parents=[common()], help="车门拧紧图谱追溯")
    p.add_argument("--tool-serial", dest="tool_serial", default="")
    p.add_argument("--failure-mode", dest="failure_mode", default="")
    p.add_argument("--process-code", dest="process_code", default="")
    p.add_argument("--vin", default="", help="已弃用：旧涂装图谱参数")

    p = sub.add_parser("lot", parents=[common()], help="已弃用（旧涂装图谱）")
    p.add_argument("--lot", required=False, default="")
    p = sub.add_parser("point", parents=[common()], help="已弃用（旧涂装图谱）")
    p.add_argument("--point-id", required=False, default="")
    p = sub.add_parser("equipment", parents=[common()], help="已弃用（旧涂装图谱）")
    p.add_argument("--uid", required=False, default="")
    sub.add_parser("stations", parents=[common()], help="已弃用（旧涂装图谱）")
    p = sub.add_parser("defects", parents=[common()], help="已弃用（旧涂装图谱）")
    p.set_defaults(limit=50)

    p = sub.add_parser("cypher", parents=[common()], help="只读 Cypher 直查（仅 Tightening*）")
    p.add_argument("query", help="完整 Cypher；必须显式使用 Tightening* 标签")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
