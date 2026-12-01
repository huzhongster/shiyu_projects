# -*- coding: utf-8 -*-
"""services.knowledge —— 质量知识图谱 / FMEA（``/knowledge/package`` 的 ``data``）。

## 为什么要"受管子图"

Neo4j 里有 **4,478 个节点**（``Vehicle 4108`` 占了 92%）。直接把
``MATCH (n) RETURN n LIMIT 500`` 丢给 ECharts，画面上会全是互不相连的车，
既看不清结构又卡顿。本模块按**本体结构**取子图，显式白名单 7 类：

| 类别 | 标签 | 数量 | 取哪个属性当 id |
|---|---|---|---|
| 供应商 | ``Supplier`` | 14 | ``code`` |
| 批次 | ``Batch`` | 5 | ``lot`` |
| 物料 | ``Material`` | 56 | ``no`` |
| 失效模式 | ``FailureMode`` | 12 | ``id`` |
| 设备 | ``Equipment`` | 26 | ``code`` |
| 工位 | ``Station`` | 11 | ``code`` |
| 点位 | ``Point`` | 56 | ``id`` |

合计 **180 节点 / 210 关系**（``SUPPLIED_BY 56`` + ``CHILD_OF 52`` +
``TIGHTENED_BY 56`` + ``INSTALLED_AT 24`` + ``AFFECTS 12`` + ``OF_MATERIAL 5``
+ ``PRODUCED_BY 5``）。``车辆 4108`` / ``缺陷 190`` 只计入 ``stats`` 规模，不进图。

节点 id 一律加类别前缀（``"物料:BOM-LF-203"``），因为 ``Material.no`` 与
``Point.id`` 都是裸字符串，不加前缀会撞。

## 断链保护

``contract_check`` 断言 **每条 link 的 source/target 都必须在 nodes 里**。
``limit_nodes`` 截断时按下面的 ``SPECS`` 顺序取，取完再过滤 link 两端 ——
所以任何 ``limit_nodes`` 都不会产生悬空边。

## 脏数据

``mes_fmea_failure_mode.dim_category`` 里有一条 ``'运 维层'``（中间多了空格），
统一按「两个汉字之间的空格一律删掉」清洗后再归类。
"""
from __future__ import annotations

import re
from typing import Any

from core.api_errors import bad_param
from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, clamp_int, flag, fmt_time, nn, now, round_or_none
from skills._shared import jac_db, jac_graph

__all__ = ["package", "CATEGORIES", "DIMS"]

#: 图例分类（顺序 = 渲染顺序；``nodes[].category`` 必须落在其中）
CATEGORIES = ("供应商", "批次", "物料", "失效模式", "设备", "工位", "点位")

#: FMEA 四维（``dim_category`` 清洗后的取值域）
DIMS = ("工况层", "运维层", "参数层", "硬件层")

#: ``(标签, 类别, id 属性, 名称属性, 其余属性, 点大小)`` —— 顺序即截断优先级
SPECS = (
    ("Supplier", "供应商", "code", "name", ("level",), 30),
    ("Batch", "批次", "lot", "lot", ("material_no", "supplier_code", "quality_flag"), 24),
    ("Material", "物料", "no", "name", ("level",), 14),
    ("FailureMode", "失效模式", "id", "mode", ("dim", "rpn"), 22),
    ("Equipment", "设备", "code", "name", ("line", "type"), 18),
    ("Station", "工位", "code", "code", ("line",), 16),
    ("Point", "点位", "id", "id", ("part", "target_torque", "criticality"), 11),
)

#: ``(关系类型, 起点标签, 终点标签)``
REL_SPECS = (
    ("SUPPLIED_BY", "Material", "Supplier"),
    ("PRODUCED_BY", "Batch", "Supplier"),
    ("OF_MATERIAL", "Batch", "Material"),
    ("CHILD_OF", "Material", "Material"),
    ("AFFECTS", "FailureMode", "Equipment"),
    ("INSTALLED_AT", "Equipment", "Station"),
    ("TIGHTENED_BY", "Point", "Equipment"),
)

#: 只统计规模、不进子图的标签
SCALE_LABELS = ("车辆", "缺陷")

MAX_NODES = 400

_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")


def _clean(value: Any) -> str:
    """去 ``\\N``、折叠两个汉字之间的多余空格（``'运 维层'`` → ``'运维层'``）。"""
    text = str(nn(value) or "").strip()
    return _CJK_GAP.sub("", text)


def _node_id(category: str, key: str) -> str:
    return f"{category}:{key}"


@ttl_cache(300, name="services.knowledge.stats")
def stats() -> dict[str, int]:
    """各标签的节点数（中文键，值 = Neo4j ``count(*)``）。"""
    out: dict[str, int] = {}
    try:
        for row in jac_graph.run("MATCH (n) RETURN labels(n)[0] AS label, count(*) AS c"):
            label = str(row.get("label") or "")
            if label:
                out[label] = int(row.get("c") or 0)
    except Exception:  # pragma: no cover
        out = {}
    named = {
        "车辆": out.get("Vehicle", 0),
        "缺陷": out.get("Defect", 0),
        "物料": out.get("Material", 0),
        "供应商": out.get("Supplier", 0),
        "批次": out.get("Batch", 0),
        "设备": out.get("Equipment", 0),
        "工位": out.get("Station", 0),
        "点位": out.get("Point", 0),
        "失效模式": out.get("FailureMode", 0),
    }
    named["节点合计"] = sum(out.values())
    named["关系合计"] = _rel_total()
    return named


@ttl_cache(300, name="services.knowledge.rel_total")
def _rel_total() -> int:
    try:
        rows = list(jac_graph.run("MATCH ()-[r]->() RETURN count(r) AS c"))
        return int((rows[0] or {}).get("c") or 0) if rows else 0
    except Exception:  # pragma: no cover
        return 0


@ttl_cache(300, name="services.knowledge.graph")
def _graph() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """全量本体子图（180 节点 / 210 关系），一次读回后按需裁剪。"""
    nodes: list[dict[str, Any]] = []
    index: dict[str, str] = {}
    try:
        for label, category, id_prop, name_prop, extras, size in SPECS:
            cypher = (
                f"MATCH (n:{label}) RETURN n.{id_prop} AS id, n.{name_prop} AS name, "
                + ", ".join(f"n.{p} AS {p}" for p in extras)
                + f" ORDER BY n.{id_prop}"
            )
            for row in jac_graph.run(cypher):
                key = _clean(row.get("id")) or _clean(row.get("name"))
                if not key:
                    continue
                node_id = _node_id(category, key)
                if node_id in index:
                    continue
                index[node_id] = key
                node = {
                    "id": node_id,
                    "name": _clean(row.get("name")) or key,
                    "category": category,
                    "symbolSize": size,
                    "label": f"{label}:{key}",
                    "key": key,
                }
                for prop in extras:
                    value = row.get(prop)
                    node[prop] = round_or_none(as_float(value), 2) if prop in {"rpn", "target_torque"} else _clean(value)
                nodes.append(node)
    except Exception:  # pragma: no cover - 图库不可用返回空图，页面显示「暂无数据」
        return [], []

    category_of = {spec[0]: spec[1] for spec in SPECS}
    links: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for rel, start_label, end_label in REL_SPECS:
        start_cat, end_cat = category_of[start_label], category_of[end_label]
        cypher = (
            f"MATCH (a:{start_label})-[:{rel}]->(b:{end_label}) "
            "RETURN a AS start, b AS end"
        )
        try:
            rows = list(jac_graph.run(cypher))
        except Exception:  # pragma: no cover
            continue
        start_prop = next(s[2] for s in SPECS if s[0] == start_label)
        end_prop = next(s[2] for s in SPECS if s[0] == end_label)
        for row in rows:
            src = _node_id(start_cat, _clean((row.get("start") or {}).get(start_prop)))
            dst = _node_id(end_cat, _clean((row.get("end") or {}).get(end_prop)))
            key = (src, dst, rel)
            if src in index and dst in index and key not in seen:
                seen.add(key)
                links.append({"source": src, "target": dst, "type": rel})
    return nodes, links


@ttl_cache(300, name="services.knowledge.fmea")
def fmea() -> list[dict[str, Any]]:
    """``mes_fmea_failure_mode`` 12 行（``rpn`` 直接用表里的值，并附自检字段）。"""
    rows = jac_db.query(
        "SELECT fm_id, process_name, equipment_id, failure_mode, failure_cause, dim_category, "
        "       effect, severity_s, occurrence_o, detection_d, rpn, detect_method, "
        "       control_measure, history_freq "
        "FROM mes_fmea_failure_mode ORDER BY rpn DESC, fm_id",
        limit=50,
    )
    out: list[dict[str, Any]] = []
    for raw in rows:
        s = int(raw.get("severity_s") or 0)
        o = int(raw.get("occurrence_o") or 0)
        d = int(raw.get("detection_d") or 0)
        out.append(
            {
                "id": _clean(raw.get("fm_id")),
                "process": _clean(raw.get("process_name")),
                "equipment": _clean(raw.get("equipment_id")),
                "mode": _clean(raw.get("failure_mode")),
                "cause": _clean(raw.get("failure_cause")),
                "dim": _clean(raw.get("dim_category")),
                "effect": _clean(raw.get("effect")),
                "s": s,
                "o": o,
                "d": d,
                "rpn": int(raw.get("rpn") or 0),
                "rpnCheck": s * o * d,
                "detect": _clean(raw.get("detect_method")),
                "control": _clean(raw.get("control_measure")),
                "history": _clean(raw.get("history_freq")),
            }
        )
    return out


def package(
    *,
    category: str | None = None,
    include_fmea: int = 1,
    limit_nodes: int = 500,
) -> dict[str, Any]:
    """知识图谱首屏（``GET /api/v1/knowledge/package``）。

    Args:
        category: 只看某一类节点（``供应商/批次/物料/失效模式/设备/工位/点位``）。
        include_fmea: ``0`` 时 ``fmea`` 返回空数组（图谱页不要表格时省带宽）。
        limit_nodes: 节点上限，默认 500、上限 400（子图固定 180，实际不会触发截断）。
    """
    nodes, links = _graph()
    if not nodes:
        raise bad_param("知识图谱不可用", hint="确认 Neo4j 已启动且已导入节点")

    want = _clean(category) or None
    if want and want not in CATEGORIES:
        raise bad_param(f"未知节点类别 {want}", detail={"known": list(CATEGORIES)})

    cap = clamp_int(limit_nodes, MAX_NODES, lo=1, hi=MAX_NODES)
    picked = nodes
    if want:
        # 只留某一类节点会让所有边都被过滤掉（如"设备"节点的邻居是工位/点位），
        # 所以按类别筛选时**连带一跳邻居**，图上才有连线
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
    # ``_graph()`` 已按 SPECS 顺序（供应商→批次→物料→…→点位）产出，
    # 直接前缀截断即可保证每次刷新截掉的都是同一批尾部节点
    if len(picked) > cap:
        picked = picked[:cap]

    keep = {n["id"] for n in picked}
    kept_links = [lk for lk in links if lk["source"] in keep and lk["target"] in keep]

    per_category = {c: sum(1 for n in picked if n["category"] == c) for c in CATEGORIES}
    return {
        "stats": stats(),
        "categories": list(CATEGORIES),
        "nodes": picked,
        "links": kept_links,
        "fmea": fmea() if flag(include_fmea, True) else [],
        "dims": list(DIMS),
        "counts": {"nodes": len(picked), "links": len(kept_links), "byCategory": per_category},
        "filters": {"category": want, "limitNodes": cap, "includeFmea": flag(include_fmea, True)},
        "generatedAt": fmt_time(now()),
    }
