# -*- coding: utf-8 -*-
"""services.knowledge —— 车门拧紧知识图谱 / PFMEA（``/knowledge/package`` 的 ``data``）。

数据域已从涂装切换为**车门拧紧**：
* 基础本体来自 ``conf/door_tightening_graph.json``（工序 / 工位 / 拧紧点 / 拧紧枪 /
  拧紧程序 / 工艺参数）；
* 失效模式与控制措施节点由 ``services.fmea.list_records()`` 动态派生，因此 PFMEA
  新增、编辑、删除后知识图谱同步变化；
* 涂装 ``Paint*`` Neo4j 图谱不再进入知识库接口。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from core.api_errors import bad_param
from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, clamp_int, flag, fmt_time, nn, now, round_or_none

__all__ = ["package", "CATEGORIES", "DIMS"]

ROOT = Path(__file__).resolve().parent.parent
GRAPH_FILE = ROOT / "conf" / "door_tightening_graph.json"

#: 图例分类（顺序 = 渲染顺序；``nodes[].category`` 必须落在其中）
CATEGORIES = ("工序", "工位", "拧紧点", "拧紧枪", "拧紧程序", "工艺参数", "失效模式", "控制措施")

#: 动态派生类别：来自 PFMEA 事实表，不在基础图谱 JSON 中固化
_DYNAMIC_CATEGORIES = frozenset({"失效模式", "控制措施"})

#: FMEA 四维（``dim_category`` 清洗后的取值域）
DIMS = ("工况层", "运维层", "参数层", "硬件层")

MAX_NODES = 600

_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")


def _clean(value: Any) -> str:
    """去 ``\\N``、折叠两个汉字之间的多余空格。"""
    text = str(nn(value) or "").strip()
    return _CJK_GAP.sub("", text)


def _node_id(category: str, key: str) -> str:
    return f"{category}:{key}"


@ttl_cache(300, name="services.knowledge.base")
def _base_graph() -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """读取车门拧紧基础本体（排除失效模式/控制措施动态节点）。"""
    try:
        data = json.loads(GRAPH_FILE.read_text(encoding="utf-8"))
    except Exception:  # pragma: no cover - 配置文件缺失/损坏时返回空图
        return [], [], []
    categories = [str(c) for c in (data.get("categories") or []) if str(c).strip()]
    if not categories:
        categories = list(CATEGORIES)
    nodes = [n for n in (data.get("nodes") or []) if isinstance(n, dict)
             and n.get("category") not in _DYNAMIC_CATEGORIES]
    base_ids = {str(n.get("id")) for n in nodes if n.get("id")}
    links = [
        l for l in (data.get("links") or [])
        if isinstance(l, dict) and l.get("source") in base_ids and l.get("target") in base_ids
    ]
    return categories, nodes, links


@ttl_cache(300, name="services.knowledge.graph")
def _graph() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """基础本体 + 当前 PFMEA 失效模式/控制措施，返回 ``(nodes, links)``。"""
    categories, base_nodes, base_links = _base_graph()
    if not base_nodes:
        return [], []

    nodes: list[dict[str, Any]] = []
    index: dict[str, str] = {}
    process_by_name: dict[str, str] = {}
    for raw in base_nodes:
        node = dict(raw)
        category = _clean(node.get("category"))
        key = _clean(node.get("key") or node.get("id"))
        if not key or not category:
            continue
        node["category"] = category
        node["id"] = _node_id(category, key)
        node["name"] = _clean(node.get("name")) or key
        node.setdefault("symbolSize", 16)
        node.setdefault("key", key)
        if node["id"] in index:
            continue
        index[node["id"]] = key
        nodes.append(node)
        if category == "工序":
            process_by_name[node["name"]] = node["id"]

    links: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in base_links:
        src = str(raw.get("source") or "")
        dst = str(raw.get("target") or "")
        typ = str(raw.get("type") or "")
        if src in index and dst in index and (src, dst, typ) not in seen:
            seen.add((src, dst, typ))
            links.append({"source": src, "target": dst, "type": typ})

    # 失效模式 / 控制措施从当前 FMEA 记录动态派生
    try:
        from services import fmea as fmea_service

        fmea_rows = fmea_service.list_records()
    except Exception:  # pragma: no cover - FMEA 不可用时仍返回基础本体
        fmea_rows = []

    for row in fmea_rows:
        fm_id = _clean(row.get("id") or row.get("fmId"))
        if not fm_id:
            continue
        fm_node_id = _node_id("失效模式", fm_id)
        mode = _clean(row.get("mode") or row.get("failureMode")) or fm_id
        rpn = int(row.get("rpn") or 0)
        if fm_node_id not in index:
            index[fm_node_id] = fm_id
            nodes.append({
                "id": fm_node_id,
                "name": mode,
                "category": "失效模式",
                "symbolSize": 22 if rpn >= 200 else 18,
                "key": fm_id,
                "dim": _clean(row.get("dim") or row.get("dimCategory")),
                "rpn": rpn,
            })

        proc_name = _clean(row.get("process") or row.get("processName"))
        proc_node = process_by_name.get(proc_name)
        if proc_node:
            edge = (fm_node_id, proc_node, "OCCURS_IN")
            if edge not in seen:
                seen.add(edge)
                links.append({"source": edge[0], "target": edge[1], "type": edge[2]})

        tool_serial = _clean(row.get("equipment") or row.get("equipmentId"))
        tool_node = _node_id("拧紧枪", tool_serial) if tool_serial else ""
        if tool_node in index:
            edge = (fm_node_id, tool_node, "AFFECTS")
            if edge not in seen:
                seen.add(edge)
                links.append({"source": edge[0], "target": edge[1], "type": edge[2]})

        control = _clean(row.get("control") or row.get("controlMeasure"))
        if control:
            ctrl_id = _node_id("控制措施", fm_id)
            if ctrl_id not in index:
                index[ctrl_id] = fm_id
                nodes.append({
                    "id": ctrl_id,
                    "name": control,
                    "category": "控制措施",
                    "symbolSize": 14,
                    "key": fm_id,
                })
            edge = (fm_node_id, ctrl_id, "MITIGATED_BY")
            if edge not in seen:
                seen.add(edge)
                links.append({"source": edge[0], "target": edge[1], "type": edge[2]})

    # 只保留分类在 categories 内的节点与两端有效的边，保证前端图例/连线一致
    allowed = set(categories)
    nodes = [n for n in nodes if n["category"] in allowed]
    keep = {n["id"] for n in nodes}
    links = [l for l in links if l["source"] in keep and l["target"] in keep]
    return nodes, links


@ttl_cache(300, name="services.knowledge.stats")
def stats() -> dict[str, int]:
    """各分类节点数 + 节点/关系合计。"""
    nodes, links = _graph()
    out = {c: sum(1 for n in nodes if n.get("category") == c) for c in CATEGORIES}
    out["节点合计"] = len(nodes)
    out["关系合计"] = len(links)
    return out


@ttl_cache(300, name="services.knowledge.rel_total")
def _rel_total() -> int:
    _, links = _graph()
    return len(links)


@ttl_cache(300, name="services.knowledge.fmea")
def fmea() -> list[dict[str, Any]]:
    """PFMEA 合并清单（车门拧紧基线 + 归档覆盖）。"""
    from services import fmea as fmea_service

    try:
        return fmea_service.list_records()
    except Exception:  # pragma: no cover - 不可用时返回空表
        return []


def package(
    *,
    category: str | None = None,
    include_fmea: int = 1,
    limit_nodes: int = 600,
) -> dict[str, Any]:
    """知识图谱首屏（``GET /api/v1/knowledge/package``）。

    Args:
        category: 只看某一类节点（工序/工位/拧紧点/拧紧枪/拧紧程序/工艺参数/失效模式/控制措施）。
        include_fmea: ``0`` 时 ``fmea`` 返回空数组（图谱页不要表格时省带宽）。
        limit_nodes: 节点上限，默认/上限 600。
    """
    nodes, links = _graph()
    if not nodes:
        raise bad_param("知识图谱不可用", hint="确认 conf/door_tightening_graph.json 已配置")

    categories = list(CATEGORIES)
    want = _clean(category) or None
    if want and want not in categories:
        raise bad_param(f"未知节点类别 {want}", detail={"known": categories})

    cap = clamp_int(limit_nodes, MAX_NODES, lo=1, hi=MAX_NODES)
    picked = nodes
    if want:
        seeds = {n["id"] for n in nodes if n["category"] == want}
        neighbours = {
            end
            for src, end in ((lk["source"], lk["target"]) for lk in links)
            if src in seeds
        } | {
            src
            for src, end in ((lk["source"], lk["target"]) for lk in links)
            if end in seeds
        }
        keep_set = seeds | neighbours
        picked = [n for n in nodes if n["id"] in keep_set]
    if len(picked) > cap:
        picked = picked[:cap]

    keep = {n["id"] for n in picked}
    kept_links = [lk for lk in links if lk["source"] in keep and lk["target"] in keep]

    per_category = {c: sum(1 for n in picked if n["category"] == c) for c in categories}
    return {
        "stats": stats(),
        "categories": categories,
        "nodes": picked,
        "links": kept_links,
        "fmea": fmea() if flag(include_fmea, True) else [],
        "dims": list(DIMS),
        "counts": {"nodes": len(picked), "links": len(kept_links), "byCategory": per_category},
        "filters": {"category": want, "limitNodes": cap, "includeFmea": flag(include_fmea, True)},
        "generatedAt": fmt_time(now()),
    }
