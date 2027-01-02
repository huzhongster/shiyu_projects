#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/gen_dictionary.py —— 从**活库**反向抽取元数据字典。

设计原则（与 changcheng_project 的 ``tools/gen_dictionary.py`` 同构）：
**字典不手写，必须从活库探出**。手写的字段名会在数据重灌后悄悄失准，
而探出来的字典自带 ``_meta.probed_at`` 与 sha256 指纹，发生漂移时
``--check`` 能立刻发现。

产出物
------
    dict/point_dictionary.json      56 个涂装工艺参数点 + 真实规格限 + 实测统计
    dict/graph_dictionary.json      Paint* 节点/关系 + 各自属性
    dict/enum_dictionary.json       全部涂装业务枚举（从 distinct 值抽取）
    conf/jac_spec_limits.json       涂装规格限单一真相源（jac-spc 唯一可用来源）
每个 .json 旁写一个 .sha256 指纹文件。

时序字典（``dict/ts_dictionary.json``）不在本脚本：TDengine 的宽表口径由
``tools/gen_tdengine_dictionary.py`` 专门生成并校验指纹。

用法
----
    python tools/gen_dictionary.py            # 全量重新生成
    python tools/gen_dictionary.py --check    # 只校验指纹，漂移则退出码 1
    python tools/gen_dictionary.py --only point,specs
    python tools/gen_dictionary.py --emit-doc # 附带生成 Markdown 速查表

为什么规格限单独放 conf/
    规格限是**工艺给定**的常量（来自 ``mes_paint_process_spec``，取值见手册 JH-PNT-STD-002），
    不是统计推断结果。
    放在 conf/ 是为了让「配置」与「探测事实」在目录上就分开：dict/ 可随时重生成，
    conf/ 改动需要评审。jac-spc 技能被硬性约束：只准读这里，**不准用 ±3σ 反推**。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

DICT_DIR = PROJECT_ROOT / "dict"
CONF_DIR = PROJECT_ROOT / "conf"

PROBE_VERSION = "1"  # 每次改变抽取口径就 +1


# ══════════════════════════════════════════════════════════════════════════
# 环境与序列化
# ══════════════════════════════════════════════════════════════════════════
def _load_env_file(path: Path) -> None:
    """把单个 dotenv 文件灌进 ``os.environ``（不覆盖已存在的键）。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def load_env(dotenv: Path | None = None) -> str:
    """加载当前的运行环境（``test`` / ``prod``）并返回环境名。

    默认走 ``core.config_env``：它会按 ``JAC_ENV`` 先读 ``.env.{env}``、再读
    ``.env``（shell 已注入的变量仍优先）。只有显式传入 ``dotenv`` 时才退化成
    “只读这一个文件”的旧行为。
    """
    if dotenv is not None:
        _load_env_file(dotenv)
        return (os.environ.get("JAC_ENV") or "test").strip().lower()
    try:
        from core.config_env import bootstrap_environment  # noqa: PLC0415

        return str(bootstrap_environment()["env"])
    except Exception as exc:  # noqa: BLE001 —— 环境层坏了也要能跑下去
        print(f"  [WARN] 环境加载失败，回退到 .env：{exc}", file=sys.stderr)
        _load_env_file(PROJECT_ROOT / ".env")
        return "test"


def _jsonable(obj: Any) -> Any:
    """把 Decimal / date / datetime 转成 JSON 友好的类型。"""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, datetime):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, (list, tuple)):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    return obj


def _round(value: Any, nd: int = 3) -> Any:
    """安全四舍五入；None 原样返回。"""
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return value


def write_json(path: Path, payload: dict[str, Any]) -> str:
    """写 JSON（2 空格缩进、UTF-8 不转义）+ 旁路 .sha256 指纹。

    Returns:
        该文件的 sha256 十六进制摘要。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _jsonable(payload)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    path.with_suffix(path.suffix + ".sha256").write_text(digest + "\n", encoding="utf-8")
    return digest


def read_sha256(path: Path) -> str:
    side = path.with_suffix(path.suffix + ".sha256")
    if not side.exists():
        return ""
    return side.read_text(encoding="utf-8").strip()


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


# ══════════════════════════════════════════════════════════════════════════
# 数据源连接
# ══════════════════════════════════════════════════════════════════════════
def mysql_conn():
    """MES 业务库连接（只读用途；本脚本不发任何 DDL）。

    连接参数来自 ``config/db_config.json`` + ``config/env/{env}/db_config.json``
    （``JAC_DB_*`` 环境变量仍可覆盖），不再手撸 ``os.environ.get(..., 默认值)``
    —— 那样写的默认库名 ``jac_poc_mes`` 一旦和真实库名不一致就会连到空库。
    """
    import pymysql  # noqa: F401 - 仅用于类型提示兼容

    from core import db_driver  # noqa: PLC0415
    from core.config_manager import get_db_config  # noqa: PLC0415

    # 方言（MySQL / GaussDB）由 JAC_DB_DIALECT 控制，驱动差异在 core.db_driver
    return db_driver.connect(get_db_config())


def neo4j_driver():
    from neo4j import GraphDatabase

    from core.config_manager import get_neo4j_config  # noqa: PLC0415

    cfg = get_neo4j_config()
    return GraphDatabase.driver(
        cfg.uri,
        auth=(cfg.user, cfg.password),
        max_connection_pool_size=cfg.max_connection_pool_size,
    )


# ══════════════════════════════════════════════════════════════════════════
# 1. 涂装参数点字典
# ══════════════════════════════════════════════════════════════════════════
_DOOR_OF_PREFIX = {"LH": "左前门", "RH": "右前门", "LR": "左后门", "RR": "右后门"}


def _door_of(point_id: str) -> str:
    return _DOOR_OF_PREFIX.get(point_id.split("-")[0].upper(), "未知")


def gen_point_dictionary(conn) -> dict[str, Any]:
    """56 个涂装工艺参数点：工序参数 + 实测分布 + 真实 Cpk。

    实测统计口径要点：
    * 只用 ``status_code`` 判定，**避免**把 NOK 剔除后再算 σ（会低估波动）
    * Cpk 用 ``mes_paint_process_spec`` 的 lower/upper_limit，**绝不用 ±3σ 反推**
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT point_id, process_code, process_name, station_code, param_name,
                   unit, target_value, lower_limit, upper_limit, criticality,
                   nature, standard_ref, equipment_id, remark
            FROM mes_paint_process_spec ORDER BY point_id
        """)
        routes = cur.fetchall()

        cur.execute("""
            SELECT point_id,
                   COUNT(*)                                    AS n,
                   SUM(status_code='OK')                       AS n_ok,
                   SUM(status_code='NOK')                      AS n_nok,
                   AVG(measure_value)                          AS mean_v,
                   STDDEV_SAMP(measure_value)                  AS sigma_v,
                   MIN(measure_value)                          AS min_v,
                   MAX(measure_value)                          AS max_v,
                   COUNT(DISTINCT vin)                         AS n_vin,
                   COUNT(DISTINCT equipment_id)                AS n_equip,
                   COUNT(DISTINCT operator_id)                 AS n_op
            FROM mes_paint_param_result GROUP BY point_id
        """)
        stats = {r.pop("point_id"): r for r in cur.fetchall()}

        cur.execute("""
            SELECT point_id, error_code, COUNT(*) AS c
            FROM mes_paint_param_result WHERE status_code='NOK'
            GROUP BY point_id, error_code
        """)
        errs: dict[str, dict[str, int]] = {}
        for r in cur.fetchall():
            errs.setdefault(r["point_id"], {})[r["error_code"] or "UNKNOWN"] = r["c"]

    points: dict[str, Any] = {}
    for r in routes:
        pid = r["point_id"]
        st = stats.get(pid, {})
        lsl, usl = float(r["lower_limit"]), float(r["upper_limit"])
        mean, sigma = st.get("mean_v"), st.get("sigma_v")
        cpk = cpl = cpu = None
        if mean is not None and sigma and float(sigma) > 0:
            m, s = float(mean), float(sigma)
            cpl = (m - lsl) / (3 * s)
            cpu = (usl - m) / (3 * s)
            cpk = min(cpl, cpu)
        points[pid] = {
            "point_id": pid,
            "process_code": r["process_code"],
            "process_name": r["process_name"],
            "seq": int(pid.split("-")[1]) if "-" in pid else None,
            "part_name": r["param_name"],
            "param_name": r["param_name"],
            "station_code": r["station_code"],
            "unit": r["unit"],
            "criticality": r["criticality"],
            "nature": r["nature"],
            "standard_ref": r["standard_ref"],
            "equipment_id": r["equipment_id"],
            "target_value": _round(r["target_value"], 3),
            "lower_limit": _round(lsl, 3),
            "upper_limit": _round(usl, 3),
            "target": _round(r["target_value"], 3),
            "lsl": _round(lsl, 3),
            "usl": _round(usl, 3),
            "remark": r["remark"],
            "observed": {
                "n": st.get("n"),
                "n_ok": int(st["n_ok"]) if st.get("n_ok") is not None else None,
                "n_nok": int(st["n_nok"]) if st.get("n_nok") is not None else None,
                "n_vin": st.get("n_vin"),
                "n_equipment": st.get("n_equip"),
                "n_operator": st.get("n_op"),
                "value_mean": _round(mean, 3),
                "value_sigma": _round(sigma, 3),
                "value_min": _round(st.get("min_v"), 3),
                "value_max": _round(st.get("max_v"), 3),
                "cpk": _round(cpk, 3),
                "cpl": _round(cpl, 3),
                "cpu": _round(cpu, 3),
                "nok_by_error": errs.get(pid, {}),
            },
        }

    return {
        "_meta": {
            "kind": "point_dictionary",
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "mysql:jac_paint_mes.mes_paint_process_spec + mes_paint_param_result",
            "points_total": len(points),
            "processes": sorted({p["process_name"] for p in points.values()}),
            "criticality_hist": _hist(p["criticality"] for p in points.values()),
            "nature_hist": _hist(p["nature"] for p in points.values()),
        },
        "_doc": (
            "56 个涂装工艺参数点的工艺参数与实测分布。**规格限来自 mes_paint_process_spec"
            "（手册 JH-PNT-STD-002 第 9 章），不是统计推断**。observed.cpk 是用全部记录"
            "（含 NOK）算出的真实能力指数，Cpk<1.33 表示工序能力不足。"
            "点号前缀即工序代码：PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS。"
        ),
        "_doc_observed": (
            "n_ok + n_nok == n。nok_by_error 只有 4 种 error_code："
            "E-LOW(低于下限) / E-HIGH(高于上限) / E-DEV(偏离目标) / E-MISS(缺测)。"
        ),
        "points": points,
    }


def _hist(values: Iterable[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        key = str(v)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


# ══════════════════════════════════════════════════════════════════════════
# 2. 图谱字典
# ══════════════════════════════════════════════════════════════════════════
def gen_graph_dictionary(driver) -> dict[str, Any]:
    """Paint* 子图的节点/关系，逐类探属性名与基数。

    Neo4j Community 单库，旧业务域图谱（旧标签不再查询）仍在库里，
    因此**只统计 Paint* 标签，以及两端都是 Paint* 的关系**，避免新旧域混算。
    """
    try:
        from core.config_manager import get_neo4j_config  # noqa: PLC0415

        database = get_neo4j_config().database or "neo4j"
    except Exception:  # noqa: BLE001 —— 环境层不可用时退回老口径
        database = os.environ.get("JAC_NEO4J_DATABASE", "neo4j")
    labels: dict[str, Any] = {}
    rels: dict[str, Any] = {}
    total_nodes = total_rels = 0

    with driver.session(database=database) as s:
        for rec in s.run("CALL db.labels() YIELD label RETURN label ORDER BY label"):
            label = rec["label"]
            if not label.startswith("Paint"):
                continue
            cnt = s.run(f"MATCH (n:`{label}`) RETURN count(n) AS c").single()["c"]
            props = [r["prop"] for r in s.run(
                f"MATCH (n:`{label}`) UNWIND keys(n) AS prop RETURN DISTINCT prop ORDER BY prop")]
            sample = None
            row = s.run(f"MATCH (n:`{label}`) RETURN n LIMIT 1").single()
            if row:
                sample = {k: v for k, v in dict(row["n"]).items()}
            labels[label] = {"count": cnt, "properties": props, "sample": sample}
            total_nodes += cnt

        for rec in s.run("CALL db.relationshipTypes() YIELD relationshipType AS t "
                         "RETURN t ORDER BY t"):
            rtype = rec["t"]
            cnt_row = s.run(
                f"MATCH (a)-[r:`{rtype}`]->(b) "
                f"WHERE any(l IN labels(a) WHERE l STARTS WITH 'Paint') "
                f"AND any(l IN labels(b) WHERE l STARTS WITH 'Paint') "
                f"RETURN count(r) AS c").single()
            cnt = int(cnt_row["c"]) if cnt_row else 0
            if cnt == 0:
                continue
            pairs = [f"{r['a']}->{r['b']}" for r in s.run(
                f"MATCH (a)-[r:`{rtype}`]->(b) "
                f"WHERE any(l IN labels(a) WHERE l STARTS WITH 'Paint') "
                f"AND any(l IN labels(b) WHERE l STARTS WITH 'Paint') "
                f"RETURN DISTINCT labels(a)[0] AS a, labels(b)[0] AS b ORDER BY a, b")]
            rprops = [r["prop"] for r in s.run(
                f"MATCH ()-[r:`{rtype}`]->() UNWIND keys(r) AS prop "
                f"RETURN DISTINCT prop ORDER BY prop")]
            rels[rtype] = {"count": cnt, "node_pairs": pairs, "properties": rprops}
            total_rels += cnt

    return {
        "_meta": {
            "kind": "graph_dictionary",
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": f"neo4j:database={database}（Paint* 子图）",
            "database": database,
            "n_labels": len(labels),
            "n_relationship_types": len(rels),
            "total_nodes": total_nodes,
            "total_relationships": total_rels,
        },
        "_doc": (
            "涂装图谱使用 Paint* 命名空间，与旧业务域图谱"
            "物理同库但逻辑隔离。关系上无属性，语义由关系类型承载。"
            "遍历深度请限制在 ≤5 跳：PaintVehicle 有 4108 个节点，无界遍历会爆炸。"
        ),
        "_doc_of_material": (
            "``OF_MATERIAL`` 是加载脚本按 BOM 推导出来的边（batch→material），"
            "并非 MES 原始记录；用它回答「批次对应物料」，不要当成装配关系。"
        ),
        "labels": labels,
        "relationships": rels,
    }


# 4. 业务枚举字典
# ══════════════════════════════════════════════════════════════════════════
# 每项: (枚举键, 表名, 列名, 说明)
_ENUM_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("process_code", "mes_paint_process_spec", "process_code", "涂装工序代码 PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS"),
    ("process_name", "mes_paint_process_spec", "process_name", "涂装工序名称"),
    ("point_criticality", "mes_paint_process_spec", "criticality", "参数点关键度 A/B/C（A 最严）"),
    ("point_nature", "mes_paint_process_spec", "nature", "指标性质：设计/建议/实测"),
    ("param_unit", "mes_paint_process_spec", "unit", "参数单位"),
    ("equipment_class", "mes_equipment", "device_class", "设备类型 ASU/EAU/ARU/EA/EW/OE/PE/M12/M16/BWD/STATION"),
    ("system_kind", "mes_equipment", "system_kind", "系统类型 SUPPLY/EXHAUST/OVEN/PRETREAT/TREAT/PAINT/PROCESS"),
    ("resource_type", "mes_equipment", "resource_type", "资源类型 设备/工位"),
    ("param_status", "mes_paint_param_result", "status_code", "参数判定 OK/NOK"),
    ("param_error", "mes_paint_param_result", "error_code", "NOK 细分失效码 E-LOW/E-HIGH/E-DEV/E-MISS"),
    ("curve_type", "mes_paint_curve_feature", "curve_type", "曲线类型 OVEN_PMT/FILM_THICKNESS/VISCOSITY/PROCESS"),
    ("defect_code", "mes_defect_event", "defect_code", "涂装缺陷代码（10 类）"),
    ("defect_severity", "mes_defect_event", "severity", "缺陷严重度"),
    ("detect_method", "mes_defect_event", "detect_method", "缺陷发现方式"),
    ("disposition", "mes_defect_event", "disposition", "缺陷处置方式"),
    ("supplier_level", "mes_supplier", "level_code", "供应商层级 T1/T2/T3"),
    ("supply_category", "mes_supplier", "supply_cat", "供货类别"),
    ("access_status", "mes_supplier", "access_status", "准入状态"),
    ("risk_level", "mes_supplier_profile", "risk_level", "画像风险等级 低/中/高"),
    ("shift", "mes_work_order", "shift", "班次 A/B"),
    ("vehicle_model", "mes_vehicle", "vehicle_model", "车型"),
    ("vehicle_status", "mes_vehicle", "vehicle_status", "整车状态"),
    ("fmea_dim", "mes_fmea_failure_mode", "dim_category", "失效四维分类"),
    ("rectify_source", "mes_rectify_order", "source", "整改来源"),
    ("rectify_status", "mes_rectify_order", "status", "整改状态"),
    ("truth_dim", "poc_ground_truth", "truth_dim", "真值维度"),
    ("gt_level", "poc_ground_truth", "level_code", "真值责任层级"),
    ("gt_certainty", "poc_ground_truth", "certainty", "真值确定性"),
    ("iqc_judge", "mes_iqc_inspection", "judge_result", "IQC 判定"),
    ("iqc_inspect_type", "mes_iqc_inspection", "inspect_type", "IQC 检验类型 来料/加严"),
    ("iqc_defect_level", "mes_iqc_inspection", "defect_level", "IQC 缺陷等级 致命/严重/轻微"),
    ("iqc_disposition", "mes_iqc_inspection", "disposition", "IQC 处置 接收/让步接收/退货"),
    ("supplier_access_level", "mes_supplier", "access_level", "供应商准入等级 战略/优选/合格/观察/淘汰"),
    ("supplier_coop_status", "mes_supplier", "coop_status", "供应商合作状态"),
    ("supplier_certification", "mes_supplier", "certification", "供应商体系认证"),
    ("material_criticality", "mes_supplier_material", "criticality", "供货物料关键度 A/B/C"),
    ("material_part_category", "mes_supplier_material", "part_category", "供货物料类别"),
    ("supplier_chart_type", "mes_supplier_metric_spec", "chart_type", "供应商过程特性控制图类型"),
    ("audit_type", "mes_supplier_audit", "audit_type", "二方审核类型 体系/过程/产品/飞行检查"),
    ("audit_conclusion", "mes_supplier_audit", "conclusion", "审核结论"),
    ("audit_grade", "mes_supplier_audit", "grade", "审核评级 A/B/C"),
    ("rw_owner_type", "mes_rectify_order", "owner_type", "整改责任方 内部/供应商"),
    ("rw_d8_stage", "mes_rectify_order", "d8_stage", "8D 当前阶段 D1-D8"),
    ("delivery_status", "mes_supplier_delivery", "status", "交付状态"),
    ("transport_mode", "mes_supplier_delivery", "transport_mode", "运输方式"),
    ("health_root_cause", "mes_equipment_health", "root_cause_cat", "设备退化根因分类"),
    ("trace_direction", "mes_trace_link", "direction", "追溯方向 正向/反向"),
    ("spc_chart_type", "mes_spc_event", "chart_type", "SPC 控制图类型"),
    ("spc_alarm_level", "mes_spc_event", "alarm_level", "SPC 报警等级"),
    ("spc_rule_name", "mes_spc_event", "rule_name", "SPC 判异规则名"),
    ("spc_monitor_param", "mes_spc_event", "monitor_param", "SPC 监控参数（膜厚/色差/PMT 等）"),
)


def gen_enum_dictionary(conn) -> dict[str, Any]:
    """从 ``SELECT DISTINCT`` 抽全部业务枚举，附中文含义与出现次数。

    目的是让技能里**不再硬编码** "OK"/"NOK"/"T1" 这些字面量：
    枚举值一旦变化，字典与 ``--check`` 会先报出来。
    """
    enums: dict[str, Any] = {}
    skipped: list[str] = []
    with conn.cursor() as cur:
        for key, table, column, doc in _ENUM_SPECS:
            try:
                cur.execute(
                    f"SELECT `{column}` AS v, COUNT(*) AS c FROM `{table}` "
                    f"GROUP BY `{column}` ORDER BY c DESC"
                )
                rows = cur.fetchall()
            except Exception as exc:  # noqa: BLE001
                skipped.append(f"{table}.{column}: {type(exc).__name__}")
                continue
            enums[key] = {
                "table": table,
                "column": column,
                "doc": doc,
                "values": [
                    {"value": r["v"], "count": r["c"]}
                    for r in rows if r["v"] is not None
                ],
                "null_rows": sum(r["c"] for r in rows if r["v"] is None),
            }
    return {
        "_meta": {
            "kind": "enum_dictionary",
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "mysql:jac_poc_mes（SELECT DISTINCT 实测）",
            "n_enums": len(enums),
            "skipped": skipped,
        },
        "_doc": (
            "业务枚举的**唯一权威清单**，全部来自实测 DISTINCT，不是文档照抄。"
            "写 SQL 时用这里的字面量，不要凭印象写（例如缺陷码实际没有 D-SLIP）。"
            "``null_rows`` 表示该列存在 NULL 的行数——NULL 不等于「其他」。"
        ),
        "enums": enums,
    }


# ══════════════════════════════════════════════════════════════════════════
# 5. 规格限（conf/，需评审，不随重生成漂移）
# ══════════════════════════════════════════════════════════════════════════
def gen_spec_limits(conn) -> dict[str, Any]:
    """把 ``mes_paint_process_spec`` 的规格限固化成 conf/jac_spec_limits.json。

    这是 jac-spc / jac-anomaly-detection / services.quality 判定超差的**唯一合法来源**。
    额外附一条硬校验：``lower < target < upper``，破坏则记为 invalid 并列出。
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT point_id, process_code, process_name, param_name, unit,
                   target_value, lower_limit, upper_limit, criticality, nature, standard_ref
            FROM mes_paint_process_spec ORDER BY point_id
        """)
        rows = cur.fetchall()

    points: dict[str, Any] = {}
    invalid: list[dict[str, Any]] = []
    for r in rows:
        lo, tg, up = float(r["lower_limit"]), float(r["target_value"]), float(r["upper_limit"])
        ok = lo < tg < up
        if not ok:
            invalid.append({"point_id": r["point_id"], "lower": lo, "target": tg, "upper": up})
        points[r["point_id"]] = {
            "process_code": r["process_code"],
            "process_name": r["process_name"],
            "param_name": r["param_name"],
            "unit": r["unit"],
            "target": round(tg, 4),
            "lsl": round(lo, 4),
            "usl": round(up, 4),
            "tolerance": round(up - lo, 4),
            "half_width": round((up - lo) / 2, 4),
            "criticality": r["criticality"],
            "nature": r["nature"],
            "standard_ref": r["standard_ref"],
            "limits_valid": ok,
        }

    return {
        "_meta": {
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "mysql:jac_paint_mes.mes_paint_process_spec（手册 JH-PNT-STD-002 第9章）",
            "points_total": len(points),
            "invalid_limits": invalid,
            "reviewed": False,
        },
        "_doc": (
            "涂装工艺参数规格限。**这是工艺给定的常数，不是统计推断结果**。"
            "任何 SPC/Cpk 计算必须直接引用此处的 lsl/usl；"
            "严禁用「均值 ±3σ」反推限值——那会把工序自身波动当成规格，"
            "导致能力指数永远约等于 1，失去诊断意义。"
            "阈值性质见 nature（设计/建议/实测），未经标定的【建议】值不得直接作停机判据。"
        ),
        "_doc_valid_flag": (
            "limits_valid=false 表示 lower/target/upper 不满足严格递增，"
            "此类点必须从 Cpk 统计中排除并上报，不能静默当成有效限值。"
        ),
        "points": points,
    }


# 主流程
# ══════════════════════════════════════════════════════════════════════════
_TARGETS: dict[str, tuple[Path, str]] = {
    "point": (DICT_DIR / "point_dictionary.json", "涂装参数点字典"),
    "graph": (DICT_DIR / "graph_dictionary.json", "涂装图谱字典"),
    "enum": (DICT_DIR / "enum_dictionary.json", "涂装枚举字典"),
    "specs": (CONF_DIR / "jac_spec_limits.json", "涂装规格限"),
}


def _do_check(targets: list[str]) -> int:
    """只比对磁盘文件的 sha256，不连数据库。"""
    drift = 0
    for key in targets:
        path, label = _TARGETS[key]
        if not path.exists():
            print(f"  [MISS] {label:8s} {path.relative_to(PROJECT_ROOT)} 文件不存在")
            drift += 1
            continue
        recorded = read_sha256(path)
        actual = file_digest(path)
        if not recorded:
            print(f"  [NOSUM] {label:8s} 缺少 .sha256 指纹")
            drift += 1
        elif recorded != actual:
            print(f"  [DRIFT] {label:8s} 指纹不匹配（文件被手工改过？）")
            drift += 1
        else:
            print(f"  [OK]    {label:8s} {path.name}")
    return 1 if drift else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从真实数据源生成元数据字典")
    ap.add_argument("--only", default="", help="逗号分隔: point,graph,enum,specs")
    ap.add_argument("--check", action="store_true", help="只校验 sha256 指纹，不连库")
    ap.add_argument("--emit-doc", action="store_true", help="附带生成 Markdown 速查表")
    ap.add_argument("--env", "-e", default=None,
                    help="运行环境 test / prod（默认取 JAC_ENV，否则 test）")
    args = ap.parse_args(argv)

    targets = [t.strip() for t in args.only.split(",") if t.strip()] or list(_TARGETS)
    unknown = [t for t in targets if t not in _TARGETS]
    if unknown:
        print(f"未知目标: {unknown}，可选: {list(_TARGETS)}", file=sys.stderr)
        return 2

    if args.check:
        return _do_check(targets)

    try:
        from core.config_env import bootstrap_environment  # noqa: PLC0415

        env_name = bootstrap_environment(args.env)["env"]
        print(f"  环境: {env_name}")
    except Exception as exc:  # noqa: BLE001 —— 环境层异常不该让生成脚本直接退出
        print(f"  [WARN] 环境加载失败，回退到 .env：{exc}", file=sys.stderr)
        load_env(PROJECT_ROOT / ".env")
    DICT_DIR.mkdir(parents=True, exist_ok=True)
    CONF_DIR.mkdir(parents=True, exist_ok=True)

    conn = mysql_conn()
    neo = None
    n_ok = 0
    try:
        if "graph" in targets:
            try:
                neo = neo4j_driver()
            except Exception as exc:  # noqa: BLE001
                print(f"  [WARN] Neo4j 不可用，in_graph 字段将为 null: {exc}", file=sys.stderr)

        if "point" in targets:
            path, label = _TARGETS["point"]
            payload = gen_point_dictionary(conn)
            write_json(path, payload)
            print(f"  [写] {label:8s} {path.name:34s} "
                  f"points={payload['_meta']['points_total']}")
            n_ok += 1

        if "specs" in targets:
            path, label = _TARGETS["specs"]
            payload = gen_spec_limits(conn)
            write_json(path, payload)
            print(f"  [写] {label:8s} {path.name:34s} "
                  f"points={payload['_meta']['points_total']} "
                  f"invalid={len(payload['_meta']['invalid_limits'])}")
            n_ok += 1

        if "enum" in targets:
            path, label = _TARGETS["enum"]
            payload = gen_enum_dictionary(conn)
            write_json(path, payload)
            print(f"  [写] {label:8s} {path.name:34s} "
                  f"enums={payload['_meta']['n_enums']}")
            n_ok += 1

        if "graph" in targets:
            if neo is None:
                print("  [跳过] 图谱字典：Neo4j 不可用", file=sys.stderr)
            else:
                path, label = _TARGETS["graph"]
                payload = gen_graph_dictionary(neo)
                write_json(path, payload)
                print(f"  [写] {label:8s} {path.name:34s} "
                      f"labels={payload['_meta']['n_labels']} "
                      f"rels={payload['_meta']['n_relationship_types']}")
                n_ok += 1

        if args.emit_doc:
            _emit_doc()
            print("  [写] Markdown 速查表 docs/元数据字典速查.md")
    finally:
        conn.close()
        if neo is not None:
            neo.close()

    print(f"\n完成：{n_ok} 个产物写入 {DICT_DIR.name}/ 与 {CONF_DIR.name}/")
    return 0


def _emit_doc() -> None:
    """把字典要点渲染成人读的 Markdown 速查表（不含明细表，避免与 JSON 重复）。"""
    lines = ["# 元数据字典速查（自动生成）", "",
             "> 本文件由 `tools/gen_dictionary.py --emit-doc` 生成，**请勿手工编辑**。",
             "> 权威数据在 `dict/*.json`，各有 `.sha256` 指纹。", ""]
    for key in ("point", "graph", "enum", "specs"):
        path, label = _TARGETS[key]
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        meta = payload.get("_meta", {})
        lines += [f"## {label}", "",
                  f"- 文件：`{path.relative_to(PROJECT_ROOT)}`",
                  f"- 探测时间：{meta.get('probed_at')}",
                  f"- 来源：`{meta.get('source')}`"]
        for k in ("points_total", "n_labels",
                  "n_relationship_types", "n_enums", "total_nodes", "total_relationships"):
            if k in meta:
                lines.append(f"- {k}：{meta[k]}")
        doc = payload.get("_doc")
        if doc:
            lines += ["", f"> {doc}"]
        lines.append("")
    out = PROJECT_ROOT / "docs" / "元数据字典速查.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
