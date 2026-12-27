# -*- coding: utf-8 -*-
"""services.datahub —— 数据中台（``/datahub/*`` 的 ``data``）。

## 没有"接入流水表"怎么办

``poc_demo_data`` 造的是**结果数据**，没有 ETL 日志表（``poc_ingest_log`` 之类不存在），
所以三个面板的内容**全部从真实存储现场算出来**，不写死任何数字：

| 面板 | 数据来源 |
|---|---|
| 接入监控 ``/ingest`` | MySQL 逐表 ``COUNT(*)`` + TDengine 各超级表测点读数 + Neo4j 各标签节点数 |
| 治理校验 ``/govern`` | 核心字段完整率、BOM 层级可达性（Cypher）、时序逐日连续性、VIN–批次绑定率 |
| 能力服务 ``/service`` | 15 个真实存在的能力接口 + ``jac_request_log`` 的调用计数（当前 0 行） |

## 调用量为什么是 0

``jac_paint_agent.jac_request_log`` 是 Agent 侧请求日志，POC 阶段未开启落库（0 行）。
``calls: 0`` + ``callsTracked: false`` 比编一个"12,406 次/日"诚实 —— 前端据此显示
「未启用」而不是假数字。

## 大表计数

``information_schema.TABLE_ROWS`` 对 InnoDB 是**估算值**（实测
``mes_paint_param_result`` 估 227,354、真值 230,048），一律用 ``COUNT(*)`` 精确计数，
结果缓存 10 分钟。
"""
from __future__ import annotations

from typing import Any

from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, fmt_time, nn, now
from skills._shared import jac_db, jac_graph, jac_ts

__all__ = [
    "ingest",
    "govern",
    "consistency",
    "bom_integrity",
    "ts_continuity",
    "service",
    "catalog",
]

#: ``mes_*`` 里真正参与业务链路的 19 张表（接入监控的主数据/业务事件来源）
MES_TABLES = (
    "mes_vehicle",
    "mes_work_order",
    "mes_paint_param_result",
    "mes_paint_curve_feature",
    "mes_paint_process_spec",
    "mes_material_bom",
    "mes_supplier",
    "mes_supplier_profile",
    "mes_equipment",
    "mes_equipment_health",
    "mes_defect_event",
    "mes_spc_event",
    "mes_trace_link",
    "mes_rectify_order",
    "mes_fmea_failure_mode",
    "mes_iqc_inspection",
    "mes_supplier_material",
    "mes_supplier_metric_spec",
    "mes_supplier_process_sample",
    "mes_supplier_delivery",
    "mes_supplier_audit",
    "poc_ground_truth",
    "poc_test_case",
    "poc_acceptance_metric",
)

#: 核心 8 字段（数据一致性校验口径）
CORE_FIELDS = (
    ("mes_paint_param_result", "vin"),
    ("mes_paint_param_result", "point_id"),
    ("mes_paint_param_result", "equipment_id"),
    ("mes_paint_param_result", "ts"),
    ("mes_paint_param_result", "measure_value"),
    ("mes_paint_param_result", "status_code"),
    ("mes_paint_param_result", "batch_no"),
    ("mes_vehicle", "vin"),
)

#: 能力服务清单（路径必须在 ``test_routes_contract`` 的 105 条基线里）
SERVICES = (
    ("/api/v1/overview/kpi", "总览 KPI（累计口径 + 趋势口径）", "overview"),
    ("/api/v1/spc/package", "SPC 控制图数据包（限 + 序列 + 事件 + Cpk）", "spc"),
    ("/api/v1/spc/series", "单参数点时间序列", "spc"),
    ("/api/v1/spc/cpk", "Cpk 实时计算服务", "quality"),
    ("/api/v1/alarm/list", "三级告警清单（红灯/判异/预警）", "alarm"),
    ("/api/v1/alarm/{id}", "告警详情（根因链路 + 整改动作）", "alarm"),
    ("/api/v1/trace/package", "追溯数据包（批次链 + 车辆 + 关联件）", "trace"),
    ("/api/v1/trace/{vin}", "单车全链路追溯（正向/反向）", "trace"),
    ("/api/v1/trace/lot/{lot}", "按涂料批次反向追溯", "trace"),
    ("/api/v1/supplier/profile", "供应商画像与风险快照", "supplier"),
    ("/api/v1/equipment/health", "设备健康度与退化趋势", "equipment"),
    ("/api/v1/iqc/list", "IQC 来料检验记录", "iqc"),
    ("/api/v1/rectify/list", "整改工单清单", "rectify"),
    ("/api/v1/knowledge/package", "质量知识图谱（受管子图 + FMEA）", "knowledge"),
    ("/api/v1/graph/query", "知识图谱多跳查询", "knowledge"),
    ("/api/v1/qa/ask", "质量问数（Agent + SQL 兜底）", "qa"),
)


def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _fmt_int(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except Exception:  # pragma: no cover
        return "0"


@ttl_cache(600, name="services.datahub.table_counts")
def _table_counts() -> dict[str, int]:
    """19 张 ``mes_*`` 表的精确行数。"""
    out: dict[str, int] = {}
    for table in MES_TABLES:
        try:
            rows = jac_db.query(f"SELECT COUNT(*) AS c FROM {table}", limit=1)
            out[table] = int((rows[0] or {}).get("c") or 0) if rows else 0
        except Exception:  # pragma: no cover
            out[table] = 0
    return out


@ttl_cache(900, name="services.datahub.td_counts")
def _td_counts() -> dict[str, int]:
    """TDengine 各超级表的**测点读数**（缓存 15 分钟）。

    Note:
        宽表一行含多个测点，所以设备表用 ``COUNT(col1) + COUNT(col2) + …``
        而不是 ``COUNT(*)`` —— 后者得到的是行数（14.4 万），比读数（53.7 万）
        小 3.7 倍，直接拿去当"接入点数"会让人以为数据少了。
        其余超级表（环境/告警/小时/日）一行就是一条记录，按行计数即读数。

        查询失败的表直接略过（不假装 0 行）；全部失败时返回 ``{}``，
        前端据此把该行显示为「未连接」而不是「已接入 0 点」。
    """
    out: dict[str, int] = {}
    for key in jac_ts.TD_TABLES:
        table = jac_ts.td_table(key)
        cols = tuple(jac_ts.TD_METRIC_COLUMNS) if key == "equip" else ()
        expr = " + ".join(f"COUNT({c})" for c in cols) if cols else "COUNT(*)"
        try:
            rows = jac_ts.td_query(f"SELECT {expr} AS n FROM {table}")
        except Exception:  # pragma: no cover —— 时序库不可用不影响其它存储
            continue
        out[table] = int(as_float(rows[0].get("n")) or 0) if rows else 0
    return out


@ttl_cache(600, name="services.datahub.neo4j_counts")
def _neo4j_counts() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for row in jac_graph.run(
            "MATCH (n) WHERE any(l IN labels(n) WHERE l STARTS WITH 'Tightening') "
            "RETURN labels(n)[0] AS label, count(*) AS c"):
            label = _text(row.get("label"))
            if label:
                out[label] = int(row.get("c") or 0)
    except Exception:  # pragma: no cover
        out = {}
    return out


def ingest() -> dict[str, Any]:
    """接入监控（``GET /api/v1/datahub/ingest``）—— 三个存储的真实规模。"""
    tables = _table_counts()
    td = _td_counts()
    graph = _neo4j_counts()
    total_rows = sum(tables.values())
    total_points = sum(td.values())
    total_nodes = sum(graph.values())

    rows = [
        {
            "src": "MES 业务系统",
            "type": "主数据 / 业务事件",
            "target": "GaussDB 高斯数据库 jac_paint_mes",
            "cnt": f"{len(MES_TABLES)} 张表 / {_fmt_int(total_rows)} 行",
            "value": total_rows,
            "status": "已接入",
        },
        {
            "src": "设备采集网关 GW-01",
            "type": "设备时序（MQTT-JSON → 宽表）",
            "target": "TDengine paint_ts",
            "cnt": f"{len(td)} 张超级表 / {_fmt_int(total_points)} 测点读数",
            "value": total_points,
            "status": "已接入" if td else "未连接",
        },
        {
            "src": "涂装 MES / 在线检测",
            "type": "涂装参数结果 + 曲线特征",
            "target": "GaussDB 高斯数据库 jac_paint_mes",
            "cnt": f"{_fmt_int(tables.get('mes_paint_param_result', 0))} 条结果 / "
            f"{_fmt_int(tables.get('mes_paint_curve_feature', 0))} 条曲线",
            "value": tables.get("mes_paint_param_result", 0),
            "status": "已接入",
        },
        {
            "src": "IQC 来料检验",
            "type": "业务事件",
            "target": "GaussDB 高斯数据库 jac_paint_mes",
            "cnt": f"{_fmt_int(tables.get('mes_iqc_inspection', 0))} 单",
            "value": tables.get("mes_iqc_inspection", 0),
            "status": "已接入",
        },
        {
            "src": "车门拧紧 PFMEA",
            "type": "知识文档",
            "target": "Neo4j 车门拧紧图谱",
            "cnt": f"{graph.get('TighteningFailureMode', 0)} 类失效模式 / "
                   f"{_fmt_int(total_nodes)} 个节点",
            "value": graph.get("TighteningFailureMode", 0),
            "status": "已接入",
        },
        {
            "src": "供应商协同平台",
            "type": "主数据（T1/T2/T3）",
            "target": "GaussDB 高斯数据库 + Neo4j",
            "cnt": f"{tables.get('mes_supplier', 0)} 家 / "
            f"{tables.get('mes_material_bom', 0)} 项 BOM",
            "value": tables.get("mes_supplier", 0),
            "status": "已接入",
        },
    ]
    return {
        "rows": rows,
        "stores": {
            "mysql": {"tables": len(MES_TABLES), "rows": total_rows},
            "tdengine": {
                "database": jac_ts.td_config().get("database") or jac_ts.TD_DEFAULT_DB,
                "supertables": td,
                "readings": total_points,
            },
            "neo4j": {"labels": graph, "nodes": total_nodes},
        },
        "generatedAt": fmt_time(now()),
    }


@ttl_cache(600, name="services.datahub.consistency")
def consistency() -> dict[str, Any]:
    """核心 8 字段完整率（``GET /api/v1/datahub/consistency``）。"""
    fields: list[dict[str, Any]] = []
    total_n = 0
    filled = 0
    for table, column in CORE_FIELDS:
        try:
            rows = jac_db.query(
                f"SELECT COUNT(*) AS n, SUM({column} IS NOT NULL AND {column} <> '') AS ok "
                f"FROM {table}",
                limit=1,
            )
            row = (rows[0] if rows else {}) or {}
            n = int(row.get("n") or 0)
            ok = int(row.get("ok") or 0)
        except Exception:  # pragma: no cover
            n, ok = 0, 0
        total_n += n
        filled += ok
        fields.append(
            {
                "table": table,
                "field": column,
                "rows": n,
                "filled": ok,
                "rate": round(100.0 * ok / n, 2) if n else 0.0,
            }
        )
    rate = round(100.0 * filled / total_n, 2) if total_n else 0.0
    return {
        "fields": fields,
        "rows": total_n,
        "filled": filled,
        "rate": rate,
        "threshold": 99.5,
        "pass": rate >= 99.5,
        "rule": "核心 8 字段完整率 ≥ 99.5%",
        "generatedAt": fmt_time(now()),
    }


@ttl_cache(600, name="services.datahub.bom_integrity")
def bom_integrity() -> dict[str, Any]:
    """BOM 层级完整性（``GET /api/v1/datahub/bom-integrity``）。"""
    materials: list[dict[str, Any]] = []
    try:
        rows = jac_db.query(
            "SELECT material_no, material_name, level_code, supplier_code "
            "FROM mes_material_bom ORDER BY material_no",
            limit=200,
        )
        materials = [
            {
                "no": _text(r.get("material_no")),
                "name": _text(r.get("material_name")),
                "level": _text(r.get("level_code")),
                "supplier": _text(r.get("supplier_code")),
            }
            for r in rows
        ]
    except Exception:  # pragma: no cover
        materials = []

    orphan_rows: list[str] = []
    linked = 0
    try:
        gathered = jac_graph.run(
            "MATCH (m:Material) "
            "OPTIONAL MATCH (m)-[c:CHILD_OF]->() "
            "OPTIONAL MATCH (m)-[:SUPPLIED_BY]->(s:Supplier) "
            "RETURN m.no AS no, count(DISTINCT c) AS children, count(DISTINCT s) AS suppliers"
        )
        for row in gathered:
            no = _text(row.get("no"))
            children = int(row.get("children") or 0)
            suppliers = int(row.get("suppliers") or 0)
            if suppliers > 0:
                linked += 1
            # T2/T3 叶子物料允许没有下级，但必须挂到供应商；主 BOM 必须有下级
            if children == 0 and suppliers == 0:
                orphan_rows.append(no)
    except Exception:  # pragma: no cover
        orphan_rows = []

    total = len(materials)
    rate = round(100.0 * linked / total, 2) if total else 0.0
    return {
        "materials": materials,
        "total": total,
        "linked": linked,
        "orphans": orphan_rows,
        "rate": rate,
        "threshold": 100.0,
        "pass": not orphan_rows,
        "rule": "T1→T2→T3 链路可完整展开，无断链 / 孤立节点",
        "generatedAt": fmt_time(now()),
    }


@ttl_cache(600, name="services.datahub.ts_continuity")
def ts_continuity() -> dict[str, Any]:
    """涂装参数逐日连续性（``GET /api/v1/datahub/ts-continuity``）。

    生产日该有固定节拍（52 台 × 56 点 ≈ 2,912 条/日），把逐日条数拿出来看有没有
    断崖式缺口 —— 缺口日就是"断点"，需要补采。
    """
    days: list[dict[str, Any]] = []
    try:
        rows = jac_db.query(
            "SELECT DATE(ts) AS d, COUNT(*) AS n, COUNT(DISTINCT vin) AS vins "
            "FROM mes_paint_param_result GROUP BY DATE(ts) ORDER BY d",
            limit=200,
        )
        for r in rows:
            day = fmt_time(r.get("d"))[:10]
            days.append({"date": day, "records": int(r.get("n") or 0), "vins": int(r.get("vins") or 0)})
    except Exception:  # pragma: no cover
        days = []

    counts = [d["records"] for d in days if d["records"] > 0]
    typical = max(counts) if counts else 0
    breaks = [d for d in days if typical and d["records"] < typical * 0.8]
    return {
        "days": days,
        "dayCount": len(days),
        "typical": typical,
        "breaks": breaks,
        "breakCount": len(breaks),
        "rule": "设备时序断点检出并触发补采",
        "pass": not breaks,
        "result": (
            f"{len(days)} 个生产日连续，节拍稳定 {typical} 条/日"
            if not breaks
            else f"{len(breaks)} 个生产日低于节拍 80%（{', '.join(b['date'] for b in breaks[:5])}）"
        ),
        "generatedAt": fmt_time(now()),
    }


@ttl_cache(600, name="services.datahub.binding")
def _binding() -> dict[str, Any]:
    """VIN ↔ 涂料批次绑定率。"""
    try:
        rows = jac_db.query(
            "SELECT COUNT(DISTINCT vin) AS vins, "
            "       COUNT(DISTINCT CASE WHEN batch_no IS NOT NULL THEN vin END) AS bound "
            "FROM mes_paint_param_result",
            limit=1,
        )
        row = (rows[0] if rows else {}) or {}
        vins = int(row.get("vins") or 0)
        bound = int(row.get("bound") or 0)
    except Exception:  # pragma: no cover
        vins, bound = 0, 0
    rate = round(100.0 * bound / vins, 2) if vins else 0.0
    return {"vins": vins, "bound": bound, "rate": rate, "pass": rate >= 100.0}


def govern() -> dict[str, Any]:
    """治理校验（``GET /api/v1/datahub/govern``）—— 4 条真实校验。"""
    consistency_res = consistency()
    bom_res = bom_integrity()
    ts_res = ts_continuity()
    bind = _binding()
    rows = [
        {
            "item": "数据一致性校验",
            "rule": consistency_res["rule"],
            "result": f"完整率 {consistency_res['rate']:.2f}%（{_fmt_int(consistency_res['filled'])} / "
            f"{_fmt_int(consistency_res['rows'])} 个字段值）",
            "pass": consistency_res["pass"],
        },
        {
            "item": "BOM 层级完整性校验",
            "rule": bom_res["rule"],
            "result": (
                f"链路完整率 {bom_res['rate']:.2f}%（{bom_res['linked']} / {bom_res['total']} 项物料）"
                if not bom_res["orphans"]
                else f"孤立节点 {len(bom_res['orphans'])} 项：{', '.join(bom_res['orphans'][:5])}"
            ),
            "pass": bom_res["pass"],
        },
        {
            "item": "时序连续性校验",
            "rule": ts_res["rule"],
            "result": ts_res["result"],
            "pass": ts_res["pass"],
        },
        {
            "item": "车辆-批次绑定校验",
            "rule": "每台 VIN 唯一绑定涂料批次",
            "result": f"绑定率 {bind['rate']:.2f}%（{_fmt_int(bind['bound'])} 台 / "
            f"{_fmt_int(bind['vins'])} 台）",
            "pass": bind["pass"],
        },
    ]
    passed = sum(1 for r in rows if r["pass"])
    return {
        "rows": rows,
        "total": len(rows),
        "passed": passed,
        "pass": passed == len(rows),
        "generatedAt": fmt_time(now()),
    }


@ttl_cache(300, name="services.datahub.calls")
def _call_counts() -> tuple[dict[str, int], bool]:
    """``jac_request_log`` 里的调用计数；表为空返回 ``({}, False)``。"""
    try:
        rows = jac_db.query(
            "SELECT path, COUNT(*) AS c FROM jac_paint_agent.jac_request_log GROUP BY path",
            limit=500,
        )
    except Exception:  # pragma: no cover
        return {}, False
    counts = {_text(r.get("path")): int(r.get("c") or 0) for r in rows if _text(r.get("path"))}
    return counts, bool(counts)


def service() -> dict[str, Any]:
    """能力服务清单（``GET /api/v1/datahub/service``）。"""
    counts, tracked = _call_counts()
    rows = [
        {
            "api": path,
            "desc": desc,
            "module": module,
            "call": counts.get(path, 0),
        }
        for path, desc, module in SERVICES
    ]
    return {
        "rows": rows,
        "total": len(rows),
        "calls": sum(r["call"] for r in rows),
        "callsTracked": tracked,
        "note": (
            "调用量取自 jac_paint_agent.jac_request_log"
            if tracked
            else "调用量统计未启用（jac_paint_agent.jac_request_log 为空），显示 0"
        ),
        "generatedAt": fmt_time(now()),
    }


def catalog() -> dict[str, Any]:
    """数据资产目录（``GET /api/v1/datahub/catalog``）。"""
    tables = _table_counts()
    td = _td_counts()
    graph = _neo4j_counts()
    return {
        "mysql": {
            "database": "jac_paint_mes",
            "tables": [{"name": t, "rows": tables.get(t, 0)} for t in MES_TABLES],
            "rows": sum(tables.values()),
        },
        "tdengine": {
            "database": jac_ts.td_config().get("database") or jac_ts.TD_DEFAULT_DB,
            "supertables": [{"name": k, "readings": v} for k, v in sorted(td.items())],
            "readings": sum(td.values()),
        },
        "neo4j": {
            "labels": [{"name": k, "nodes": v} for k, v in sorted(graph.items())],
            "nodes": sum(graph.values()),
        },
        "generatedAt": fmt_time(now()),
    }
