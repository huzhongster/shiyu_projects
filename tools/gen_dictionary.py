#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/gen_dictionary.py —— 从**三个真实数据源**反向抽取元数据字典。

设计原则（与 changcheng_project 的 ``tools/gen_dictionary.py`` 同构）：
**字典不手写，必须从活库探出**。手写的字段名会在数据重灌后悄悄失准，
而探出来的字典自带 ``_meta.probed_at`` 与 sha256 指纹，发生漂移时
``--check`` 能立刻发现。

产出物
------
    dict/point_dictionary.json      56 个拧紧点 + 真实规格限 + 实测统计
    dict/equipment_dictionary.json  37 台设备/工位/工具 + 是否已入图
    dict/ts_dictionary.json         3 个 measurement 的 tag/field/参数清单
    dict/graph_dictionary.json      9 类节点 + 9 类关系 + 各自属性
    dict/enum_dictionary.json       全部业务枚举（从 distinct 值抽取）
    conf/jac_spec_limits.json       规格限单一真相源（jac-spc 唯一可用来源）
每个 .json 旁写一个 .sha256 指纹文件。

用法
----
    python tools/gen_dictionary.py            # 全量重新生成
    python tools/gen_dictionary.py --check    # 只校验指纹，漂移则退出码 1
    python tools/gen_dictionary.py --only point,specs
    python tools/gen_dictionary.py --emit-doc # 附带生成 Markdown 速查表

为什么规格限单独放 conf/
    规格限是**工艺给定**的常量（来自 ``mes_process_route``），不是统计推断结果。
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
def load_env(dotenv: Path | None = None) -> None:
    """把 .env 灌进 os.environ（不覆盖已存在的键）。"""
    path = dotenv or (PROJECT_ROOT / ".env")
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
    """MES 业务库连接（只读用途；本脚本不发任何 DDL）。"""
    import pymysql

    return pymysql.connect(
        host=os.environ.get("JAC_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("JAC_DB_PORT", "3306")),
        user=os.environ.get("JAC_DB_USER", "root"),
        password=os.environ.get("JAC_DB_PASSWORD", ""),
        database=os.environ.get("JAC_DB_NAME", "jac_poc_mes"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
    )


def influx_client():
    from influxdb_client import InfluxDBClient

    return InfluxDBClient(
        url=os.environ.get("JAC_INFLUXDB_URL", "http://localhost:8086"),
        token=os.environ.get("JAC_INFLUXDB_TOKEN", ""),
        org=os.environ.get("JAC_INFLUXDB_ORG", "shiyu"),
        timeout=60_000,
    )


def neo4j_driver():
    from neo4j import GraphDatabase

    return GraphDatabase.driver(
        os.environ.get("JAC_NEO4J_URI", "bolt://127.0.0.1:7687"),
        auth=(
            os.environ.get("JAC_NEO4J_USER", "neo4j"),
            os.environ.get("JAC_NEO4J_PASSWORD", ""),
        ),
    )


# ══════════════════════════════════════════════════════════════════════════
# 1. 拧紧点字典
# ══════════════════════════════════════════════════════════════════════════
_DOOR_OF_PREFIX = {"LH": "左前门", "RH": "右前门", "LR": "左后门", "RR": "右后门"}


def _door_of(point_id: str) -> str:
    return _DOOR_OF_PREFIX.get(point_id.split("-")[0].upper(), "未知")


def gen_point_dictionary(conn) -> dict[str, Any]:
    """56 个拧紧点：工艺参数 + 实测分布 + 真实 Cpk。

    实测统计口径要点：
    * 只用 ``status_code`` 判定，**避免**把 NOK 剔除后再算 σ（会低估波动）
    * Cpk 用 ``mes_process_route`` 的 lower/upper_torque，**绝不用 ±3σ 反推**
    * 样本内混有停机空转（0 值）时不做剔除——这是事实，写在 ``_doc`` 里让分析者自己判断
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT point_id, part_name, station_code, bolt_spec, property_class,
                   strategy, target_torque, lower_torque, upper_torque,
                   target_angle, angle_tolerance, tool_id, criticality, remark
            FROM mes_process_route ORDER BY point_id
        """)
        routes = cur.fetchall()

        cur.execute("""
            SELECT point_id,
                   COUNT(*)                                    AS n,
                   SUM(status_code='OK')                       AS n_ok,
                   SUM(status_code='NOK')                      AS n_nok,
                   AVG(final_torque)                           AS mean_t,
                   STDDEV_SAMP(final_torque)                   AS sigma_t,
                   MIN(final_torque)                           AS min_t,
                   MAX(final_torque)                           AS max_t,
                   AVG(final_angle)                            AS mean_a,
                   COUNT(DISTINCT vin)                         AS n_vin,
                   COUNT(DISTINCT tool_id)                     AS n_tool,
                   COUNT(DISTINCT operator_id)                  AS n_op
            FROM mes_tightening_result GROUP BY point_id
        """)
        stats = {r.pop("point_id"): r for r in cur.fetchall()}

        cur.execute("""
            SELECT point_id, error_code, COUNT(*) AS c
            FROM mes_tightening_result WHERE status_code='NOK'
            GROUP BY point_id, error_code
        """)
        errs: dict[str, dict[str, int]] = {}
        for r in cur.fetchall():
            errs.setdefault(r["point_id"], {})[r["error_code"] or "UNKNOWN"] = r["c"]

    points: dict[str, Any] = {}
    for r in routes:
        pid = r["point_id"]
        st = stats.get(pid, {})
        lsl, usl = float(r["lower_torque"]), float(r["upper_torque"])
        mean, sigma = st.get("mean_t"), st.get("sigma_t")
        cpk = cpl = cpu = None
        if mean is not None and sigma and float(sigma) > 0:
            m, s = float(mean), float(sigma)
            cpl = (m - lsl) / (3 * s)
            cpu = (usl - m) / (3 * s)
            cpk = min(cpl, cpu)
        points[pid] = {
            "point_id": pid,
            "door": _door_of(pid),
            "seq": int(pid.split("-")[1]) if "-" in pid else None,
            "part_name": r["part_name"],
            "station_code": r["station_code"],
            "bolt_spec": r["bolt_spec"],
            "property_class": r["property_class"],
            "strategy": r["strategy"],
            "criticality": r["criticality"],
            "tool_id": r["tool_id"],
            "target_torque": _round(r["target_torque"], 2),
            "lower_torque": _round(lsl, 2),
            "upper_torque": _round(usl, 2),
            "target_angle": _round(r["target_angle"], 1),
            "angle_tolerance": _round(r["angle_tolerance"], 1),
            "remark": r["remark"],
            "observed": {
                "n": st.get("n"),
                "n_ok": int(st["n_ok"]) if st.get("n_ok") is not None else None,
                "n_nok": int(st["n_nok"]) if st.get("n_nok") is not None else None,
                "n_vin": st.get("n_vin"),
                "n_tool": st.get("n_tool"),
                "n_operator": st.get("n_op"),
                "torque_mean": _round(mean, 3),
                "torque_sigma": _round(sigma, 3),
                "torque_min": _round(st.get("min_t"), 2),
                "torque_max": _round(st.get("max_t"), 2),
                "angle_mean": _round(st.get("mean_a"), 1),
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
            "source": "mysql:jac_poc_mes.mes_process_route + mes_tightening_result",
            "points_total": len(points),
            "doors": sorted({p["door"] for p in points.values()}),
            "criticality_hist": _hist(p["criticality"] for p in points.values()),
            "strategy_hist": _hist(p["strategy"] for p in points.values()),
        },
        "_doc": (
            "56 个拧紧点的工艺参数与实测分布。**规格限来自 mes_process_route，"
            "不是统计推断**。observed.cpk 是用全部记录（含 NOK）算出的真实能力指数，"
            "Cpk<1.33 表示工序能力不足；n 含停机空转样本，不代表有效装车数。"
            "door 由点号前缀映射（LH/RH/LR/RR → 左前/右前/左后/右后），"
            "**不是**从 part_name 猜的。"
        ),
        "_doc_observed": (
            "n_ok + n_nok == n。nok_by_error 只有 4 种 error_code："
            "E-LOW(扭矩低于下限) / E-HIGH(高于上限) / E-ANGLE(角度超差) / E-SLIP(打滑)。"
            "**E-SLIP 全库仅 8 条**，是罕见但最重要的失效。"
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
# 2. 设备字典
# ══════════════════════════════════════════════════════════════════════════
def gen_equipment_dictionary(conn, neo4j_codes: set[str] | None = None) -> dict[str, Any]:
    """37 条资源（产线/工位/工具/设备）+ 是否进入知识图谱。

    ⚠ 已知数据质量差异：MySQL 有 37 行，Neo4j 只有 26 个 Equipment 节点。
    字典如实记录 ``in_graph``，**不做补齐**——让调用方知道图谱覆盖不全。
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT resource_code, resource_type, resource_name, line_name,
                   station_code, model, measure_range, commission_date,
                   calib_cycle_days, last_calib_date, status
            FROM mes_equipment ORDER BY resource_type, resource_code
        """)
        rows = cur.fetchall()

        health: dict[str, list[dict[str, Any]]] = {}
        try:
            cur.execute("""
                SELECT equipment_id, health_score, degrade_metric, current_value,
                       threshold_value, failure_window, root_cause_cat,
                       confidence, snapshot_date
                FROM mes_equipment_health ORDER BY equipment_id, snapshot_date
            """)
            for h in cur.fetchall():
                health.setdefault(h["equipment_id"], []).append(h)
        except Exception:  # noqa: BLE001
            pass

    items: dict[str, Any] = {}
    missing_from_graph: list[str] = []
    for r in rows:
        code = r["resource_code"]
        in_graph = None if neo4j_codes is None else (code in neo4j_codes)
        if neo4j_codes is not None and not in_graph:
            missing_from_graph.append(code)
        snaps = health.get(code, [])
        latest = snaps[-1] if snaps else None
        items[code] = {
            "resource_code": code,
            "resource_type": r["resource_type"],
            "resource_name": r["resource_name"],
            "line_name": r["line_name"],
            "station_code": r["station_code"],
            "model": r["model"],
            "measure_range": r["measure_range"],
            "commission_date": r["commission_date"],
            "calib_cycle_days": r["calib_cycle_days"],
            "last_calib_date": r["last_calib_date"],
            "status": r["status"],
            "in_graph": in_graph,
            "health": None if latest is None else {
                "snapshot_date": latest["snapshot_date"],
                "health_score": _round(latest["health_score"], 1),
                "degrade_metric": latest["degrade_metric"],
                "current_value": _round(latest["current_value"], 3),
                "threshold_value": _round(latest["threshold_value"], 3),
                "failure_window": latest["failure_window"],
                "root_cause_cat": latest["root_cause_cat"],
                "confidence": _round(latest["confidence"], 2),
                "n_snapshots": len(snaps),
            },
        }

    return {
        "_meta": {
            "kind": "equipment_dictionary",
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "mysql:jac_poc_mes.mes_equipment + mes_equipment_health",
            "total": len(items),
            "by_type": _hist(i["resource_type"] for i in items.values()),
            "by_line": _hist(i["line_name"] for i in items.values()),
            "in_graph_count": None if neo4j_codes is None else sum(
                1 for i in items.values() if i["in_graph"]
            ),
            "missing_from_graph": missing_from_graph,
        },
        "_doc": (
            "resource_code 前缀即类型：ST-* 工位、TQ-* 拧紧工具、WD-* 焊装设备、PT-* 涂装设备。"
            "**TQ-* 是扭矩数据的主要设备维度**，与 mes_tightening_result.tool_id 可直接关联。"
        ),
        "_doc_missing_from_graph": (
            "in_graph=false 表示该资源在 Neo4j 里没有对应 Equipment 节点。"
            "这是**已知缺口**（MySQL 37 台 vs 图谱 26 台），不是字典错误："
            "做图查询时不能假设「MySQL 有的设备图里一定有」，跨库对账必须显式处理差集。"
        ),
        "items": items,
    }


# ══════════════════════════════════════════════════════════════════════════
# 3. 时序字典
# ══════════════════════════════════════════════════════════════════════════
def _influx_rows(client, bucket: str, query: str) -> list[dict[str, Any]]:
    """执行 Flux 并摊平成 dict 列表。

    ⚠ schema.* 系列查询**没有 _time 列**，此时 ``record.get_time()`` 会抛
    ``KeyError('_time')``。必须容错，否则整段字典生成被一条元数据查询拖垮。
    """
    api = client.query_api()
    tables = api.query(query, org=os.environ.get("JAC_INFLUXDB_ORG", "shiyu"))
    out: list[dict[str, Any]] = []
    for t in tables:
        for rec in t.records:
            item = dict(rec.values)
            try:
                item["_time"] = rec.get_time()
            except Exception:  # noqa: BLE001 —— schema 查询无时间列
                item["_time"] = None
            out.append(item)
    return out


def gen_ts_dictionary(client) -> dict[str, Any]:
    """三个 measurement 的 tag/field/参数清单 + 服务端聚合统计。

    ⚠ ``P-TMP`` 是**双重语义**：TQ-* 工具轴端温度 22–50℃，PT-* 烘炉温度 36–157℃。
    同一个 paramCode 两套量程，**任何温度查询都必须同时按 equipment 过滤**。
    这一次实测把它算作一条 Finding 写进字典，而不是悄悄拆成两条。
    """
    bucket = os.environ.get("JAC_INFLUXDB_BUCKET", "poc_ts")
    measurements: dict[str, Any] = {}

    try:
        rows = _influx_rows(client, bucket,
                            f'import "influxdata/influxdb/schema"\n'
                            f'schema.measurements(bucket: "{bucket}")')
        names = sorted({r["_value"] for r in rows if r.get("_value")})
    except Exception as exc:  # noqa: BLE001
        return {
            "_meta": {"kind": "ts_dictionary", "probe_version": PROBE_VERSION,
                      "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                      "error": f"{type(exc).__name__}: {exc}",
                      "bucket": bucket},
            "measurements": {},
        }

    for name in names:
        info: dict[str, Any] = {"measurement": name}
        try:
            tk = _influx_rows(client, bucket,
                              f'import "influxdata/influxdb/schema"\n'
                              f'schema.measurementTagKeys(bucket: "{bucket}", measurement: "{name}")')
            info["tag_keys"] = sorted({r["_value"] for r in tk if r.get("_value")
                                       and not str(r["_value"]).startswith("_")})
        except Exception:  # noqa: BLE001
            info["tag_keys"] = []
        try:
            fk = _influx_rows(client, bucket,
                              f'import "influxdata/influxdb/schema"\n'
                              f'schema.measurementFieldKeys(bucket: "{bucket}", measurement: "{name}")')
            info["field_keys"] = sorted({r["_value"] for r in fk if r.get("_value")
                                         and not str(r["_value"]).startswith("_")})
        except Exception:  # noqa: BLE001
            info["field_keys"] = []

        # ── 参数维度/数值字段：**自适应探测**，不硬编码 ──
        # 实测本项目用 snake_case：tag=param_code / field=value，
        # 而不是 Flux 文档常见的 paramCode/paramValue。
        tag_keys = info.get("tag_keys", [])
        field_keys = info.get("field_keys", [])
        param_tag = next((t for t in ("param_code", "paramCode", "param_name", "param")
                          if t in tag_keys), None)
        value_field = next((f for f in ("value", "paramValue", "val") if f in field_keys), None)
        info["param_tag"] = param_tag
        info["value_field"] = value_field

        # 各维度实际取值
        for tag in [t for t in (param_tag, "param_name", "equipment", "line",
                                "lineCode", "deviceId", "station") if t and t in tag_keys]:
            try:
                tv = _influx_rows(client, bucket,
                                  f'import "influxdata/influxdb/schema"\n'
                                  f'schema.tagValues(bucket: "{bucket}", tag: "{tag}", '
                                  f'start: -400d)')
                info[f"{tag}_values"] = sorted({str(r["_value"]) for r in tv if r.get("_value")})
            except Exception:  # noqa: BLE001
                pass

        # 服务端聚合：按 维度(+equipment) 分组算 n / mean / min / max
        if param_tag and value_field:
            dims = [param_tag] + (["equipment"] if "equipment" in tag_keys else [])
            group_cols = "[" + ", ".join(f'"{d}"' for d in dims) + "]"
            base = (
                f'from(bucket: "{bucket}")\n'
                f'  |> range(start: -400d)\n'
                f'  |> filter(fn: (r) => r._measurement == "{name}")\n'
                f'  |> filter(fn: (r) => r._field == "{value_field}")\n'
                f'  |> group(columns: {group_cols})\n'
            )
            stats: dict[tuple, dict[str, Any]] = {}
            for agg, label in (("count()", "n"), ("mean()", "mean"),
                               ("min()", "min"), ("max()", "max")):
                try:
                    for r in _influx_rows(client, bucket, base + f'  |> {agg}'):
                        key = tuple(r.get(d) for d in dims)
                        stats.setdefault(key, {})[label] = r.get("_value")
                except Exception:  # noqa: BLE001
                    pass
            info["param_stats"] = [
                {
                    param_tag: k[0],
                    ("equipment" if len(dims) > 1 else None): k[1] if len(dims) > 1 else None,
                    "n": int(v["n"]) if v.get("n") is not None else None,
                    "mean": _round(v.get("mean"), 3),
                    "min": _round(v.get("min"), 3),
                    "max": _round(v.get("max"), 3),
                }
                for k, v in sorted(stats.items(), key=lambda kv: str(kv[0]))
            ]
            # 去掉占位 None 键
            for s in info["param_stats"]:
                s.pop(None, None)

        measurements[name] = info

    # 双重语义检测：同名参数跨设备出现两套不重叠量程
    findings: list[dict[str, Any]] = []
    for name, info in measurements.items():
        ptag = info.get("param_tag")
        if not ptag:
            continue
        by_param: dict[str, list[dict[str, Any]]] = {}
        for s in info.get("param_stats", []):
            by_param.setdefault(str(s.get(ptag)), []).append(s)
        for param, group in by_param.items():
            rows = [g for g in group if g.get("mean") is not None]
            if len(rows) < 2:
                continue
            means = [abs(g["mean"]) for g in rows]
            lo_m, hi_m = min(means), max(means)
            if lo_m <= 0:
                continue
            # 判据：**组均值相差 2 倍以上**才算双重语义。
            # 只比 min/max 极值会误报——宽量程参数（如电流 0.2–3.7A）
            # 各设备极值差异大但均值一致，语义其实相同。
            if hi_m / lo_m < 2.0:
                continue
            findings.append({
                "kind": "dual_semantics",
                "measurement": name,
                "param": param,
                "mean_ratio": round(hi_m / lo_m, 2),
                "ranges": [{"equipment": g.get("equipment"), "mean": g["mean"],
                            "min": g.get("min"), "max": g.get("max"),
                            "n": g.get("n")} for g in rows],
                "impact": (f"同名参数跨 {len(rows)} 台设备，组均值相差 "
                           f"{hi_m / lo_m:.1f} 倍（{lo_m:g} vs {hi_m:g}），"
                           "直接聚合会得到无物理意义的均值；"
                           "查询必须同时按 equipment 过滤，或按量程拆成两条语义。"),
            })

    return {
        "_meta": {
            "kind": "ts_dictionary",
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": f"influxdb:bucket={bucket}",
            "bucket": bucket,
            "measurements": names,
            "n_measurements": len(names),
        },
        "_doc": (
            "三个 measurement 的口径：mes_env_metric=环境（温湿度/洁净度，按 line）；"
            "mes_tool_metric=工具与设备参数（按 param_code+equipment）；"
            "tightening_result=拧紧结果投影（与 MySQL 同源，**不可相加**）。"
        ),
        "_doc_tag_naming": (
            "**实测命名是 snake_case**：维度 tag 叫 `param_code`，数值 field 叫 `value`，"
            "而不是 Flux 教程里常见的 `paramCode`/`paramValue`。"
            "每个 measurement 的真实名字见 `tag_keys`/`field_keys`/`param_tag`/`value_field`，"
            "写 Flux 时照抄，不要凭经验猜。"
        ),
        "_doc_missing_record_id": (
            "`tightening_result` 这个 measurement **没有 record_id**，"
            "与 MySQL 的 mes_tightening_result 无法按主键对齐；"
            "跨库核对只能按 (时间戳, point_id, tool_id) 三元组近似匹配。"
        ),
        "_doc_time_filter": (
            "range(start:) **必须用 RFC3339 字符串**（如 2026-11-01T00:00:00Z）。"
            "用整数纳秒会在 InfluxDB 2.1.1 上静默返回 0 行。"
        ),
        "_doc_idle_samples": (
            "采集窗口 06:00–22:30 全天覆盖，含非生产时段空转样本。"
            "算 min/max/良率前必须按班次过滤（A 06:00–14:00 / B 14:30–22:30，周日停产），"
            "否则极值被空转污染。"
        ),
        "_findings": findings,
        "measurements": measurements,
    }


# ══════════════════════════════════════════════════════════════════════════
# 4. 图谱字典
# ══════════════════════════════════════════════════════════════════════════
def gen_graph_dictionary(driver) -> dict[str, Any]:
    """9 类节点 / 9 类关系，逐类探属性名与基数。

    与 changcheng 的图谱字典关键差异：本项目**关系上不带属性**，
    因此所有语义都压在关系类型名上（``TIGHTENED_BY`` 而不是 ``USED_TOOL{seq:1}``）。
    """
    database = os.environ.get("JAC_NEO4J_DATABASE", "neo4j")
    labels: dict[str, Any] = {}
    rels: dict[str, Any] = {}
    total_nodes = total_rels = 0

    with driver.session(database=database) as s:
        for rec in s.run("CALL db.labels() YIELD label RETURN label ORDER BY label"):
            label = rec["label"]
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
            cnt = s.run(f"MATCH ()-[r:`{rtype}`]->() RETURN count(r) AS c").single()["c"]
            pairs = [f"{r['a']}->{r['b']}" for r in s.run(
                f"MATCH (a)-[r:`{rtype}`]->(b) "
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
            "source": f"neo4j:database={database}",
            "database": database,
            "n_labels": len(labels),
            "n_relationship_types": len(rels),
            "total_nodes": total_nodes,
            "total_relationships": total_rels,
        },
        "_doc": (
            "图谱只有 9 类节点、9 类关系，**关系上无属性**。"
            "所有语义由关系类型表达，所以查路径时不能靠属性过滤，只能靠类型。"
            "遍历深度请限制在 ≤5 跳：VIN→Batch→Supplier 只需 2 跳，"
            "但 Vehicle 上有 4108 个节点，无界遍历会爆炸。"
        ),
        "_doc_of_material": (
            "``OF_MATERIAL`` 是加载脚本按 BOM 推导出来的边（material→material 上下级），"
            "并非 MES 原始记录；用它回答「零部件从属」问题，不要当成装配关系。"
        ),
        "labels": labels,
        "relationships": rels,
    }


def neo4j_equipment_codes(driver) -> set[str]:
    database = os.environ.get("JAC_NEO4J_DATABASE", "neo4j")
    with driver.session(database=database) as s:
        return {r["code"] for r in s.run(
            "MATCH (n:Equipment) RETURN n.code AS code") if r["code"]}


# ══════════════════════════════════════════════════════════════════════════
# 5. 业务枚举字典
# ══════════════════════════════════════════════════════════════════════════
# 每项: (枚举键, 表名, 列名, 说明)
_ENUM_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("point_strategy", "mes_process_route", "strategy", "拧紧策略 TC=扭矩控制 / TC+TA=扭矩+角度"),
    ("point_criticality", "mes_process_route", "criticality", "关键度 A/B/C（A 最严）"),
    ("bolt_spec", "mes_process_route", "bolt_spec", "螺栓规格"),
    ("property_class", "mes_process_route", "property_class", "螺栓性能等级"),
    ("resource_type", "mes_equipment", "resource_type", "资源类型 工位/工具/设备"),
    ("resource_status", "mes_equipment", "status", "资源状态"),
    ("tighten_status", "mes_tightening_result", "status_code", "拧紧判定 OK/NOK"),
    ("tighten_error", "mes_tightening_result", "error_code", "NOK 细分失效码"),
    ("defect_code", "mes_defect_event", "defect_code", "缺陷代码（6 类，无 D-SLIP）"),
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
    ("material_part_category", "mes_supplier_material", "part_category", "供货物料零件类别"),
    ("supplier_chart_type", "mes_supplier_metric_spec", "chart_type", "供应商过程特性控制图类型"),
    ("audit_type", "mes_supplier_audit", "audit_type", "二方审核类型 体系/过程/产品/飞行检查"),
    ("audit_conclusion", "mes_supplier_audit", "conclusion", "审核结论"),
    ("audit_grade", "mes_supplier_audit", "grade", "审核评级 A/B/C"),
    ("rw_owner_type", "mes_rectify_order", "owner_type", "整改责任方 内部/供应商"),
    ("rw_d8_stage", "mes_rectify_order", "d8_stage", "8D 当前阶段 D1-D8"),
    ("delivery_status", "mes_supplier_delivery", "status", "交付状态"),
    ("transport_mode", "mes_supplier_delivery", "transport_mode", "运输方式"),
    ("health_root_cause", "mes_equipment_health", "root_cause_cat", "停机根因分类"),
    ("trace_direction", "mes_trace_link", "direction", "追溯方向 正向/反向"),
    ("spc_chart_type", "mes_spc_event", "chart_type", "SPC 控制图类型"),
    ("spc_alarm_level", "mes_spc_event", "alarm_level", "SPC 报警等级"),
    ("spc_rule_name", "mes_spc_event", "rule_name", "SPC 判异规则名"),
    ("spc_monitor_param", "mes_spc_event", "monitor_param", "SPC 监控参数"),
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
# 6. 规格限（conf/，需评审，不随重生成漂移）
# ══════════════════════════════════════════════════════════════════════════
def gen_spec_limits(conn) -> dict[str, Any]:
    """把 ``mes_process_route`` 的规格限固化成 conf/jac_spec_limits.json。

    这是 jac-spc / jac-anomaly-detection 判定超差的**唯一合法来源**。
    额外附一条硬校验：``lower < target < upper``，破坏则记为 invalid 并列出，
    以便技能层拒绝用坏限值做判定。
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT point_id, part_name, target_torque, lower_torque, upper_torque,
                   target_angle, angle_tolerance, strategy, criticality
            FROM mes_process_route ORDER BY point_id
        """)
        rows = cur.fetchall()

    points: dict[str, Any] = {}
    invalid: list[dict[str, Any]] = []
    for r in rows:
        lo, tg, up = float(r["lower_torque"]), float(r["target_torque"]), float(r["upper_torque"])
        ta, atol = r["target_angle"], r["angle_tolerance"]
        ok = lo < tg < up
        if not ok:
            invalid.append({"point_id": r["point_id"], "lower": lo, "target": tg, "upper": up})
        points[r["point_id"]] = {
            "part_name": r["part_name"],
            "torque": {
                "target": round(tg, 2), "lsl": round(lo, 2), "usl": round(up, 2),
                "tolerance": round(up - lo, 2), "half_width": round((up - lo) / 2, 2),
            },
            "angle": None if ta is None else {
                "target": round(float(ta), 1),
                "lsl": None if atol is None else round(float(ta) - float(atol), 1),
                "usl": None if atol is None else round(float(ta) + float(atol), 1),
                "tolerance": None if atol is None else round(2 * float(atol), 1),
            },
            "strategy": r["strategy"],
            "criticality": r["criticality"],
            "limits_valid": ok,
        }

    return {
        "_meta": {
            "probe_version": PROBE_VERSION,
            "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "mysql:jac_poc_mes.mes_process_route",
            "points_total": len(points),
            "invalid_limits": invalid,
            "reviewed": False,
        },
        "_doc": (
            "拧紧点规格限。**这是工艺给定的常数，不是统计推断结果**。"
            "任何 SPC/Cpk 计算必须直接引用此处的 lsl/usl；"
            "严禁用「均值 ±3σ」反推限值——那会把工序自身波动当成规格，"
            "导致能力指数永远约等于 1，失去诊断意义。"
        ),
        "_doc_angle": (
            "角度限只在 strategy=TC+TA 的点上有效；TC 策略点 angle 为 null，"
            "不要对 null 求差。"
        ),
        "_doc_valid_flag": (
            "limits_valid=false 表示 lower/target/upper 不满足严格递增，"
            "此类点必须从 Cpk 统计中排除并上报，不能静默当成有效限值。"
        ),
        "points": points,
    }


# ══════════════════════════════════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════════════════════════════════
_TARGETS: dict[str, tuple[Path, str]] = {
    "point": (DICT_DIR / "point_dictionary.json", "拧紧点字典"),
    "equipment": (DICT_DIR / "equipment_dictionary.json", "设备字典"),
    "ts": (DICT_DIR / "ts_dictionary.json", "时序字典"),
    "graph": (DICT_DIR / "graph_dictionary.json", "图谱字典"),
    "enum": (DICT_DIR / "enum_dictionary.json", "枚举字典"),
    "specs": (CONF_DIR / "jac_spec_limits.json", "规格限"),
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
    ap = argparse.ArgumentParser(description="从三个真实数据源生成元数据字典")
    ap.add_argument("--only", default="", help="逗号分隔: point,equipment,ts,graph,enum,specs")
    ap.add_argument("--check", action="store_true", help="只校验 sha256 指纹，不连库")
    ap.add_argument("--emit-doc", action="store_true", help="附带生成 Markdown 速查表")
    args = ap.parse_args(argv)

    targets = [t.strip() for t in args.only.split(",") if t.strip()] or list(_TARGETS)
    unknown = [t for t in targets if t not in _TARGETS]
    if unknown:
        print(f"未知目标: {unknown}，可选: {list(_TARGETS)}", file=sys.stderr)
        return 2

    if args.check:
        return _do_check(targets)

    load_env()
    DICT_DIR.mkdir(parents=True, exist_ok=True)
    CONF_DIR.mkdir(parents=True, exist_ok=True)

    conn = mysql_conn()
    influx = None
    neo = None
    n_ok = 0
    try:
        if "equipment" in targets or "graph" in targets:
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

        if "equipment" in targets:
            path, label = _TARGETS["equipment"]
            codes = None
            if neo is not None:
                try:
                    codes = neo4j_equipment_codes(neo)
                except Exception as exc:  # noqa: BLE001
                    print(f"  [WARN] 读取 Neo4j Equipment 失败: {exc}", file=sys.stderr)
            payload = gen_equipment_dictionary(conn, codes)
            write_json(path, payload)
            print(f"  [写] {label:8s} {path.name:34s} "
                  f"total={payload['_meta']['total']} "
                  f"in_graph={payload['_meta']['in_graph_count']}")
            n_ok += 1

        if "enum" in targets:
            path, label = _TARGETS["enum"]
            payload = gen_enum_dictionary(conn)
            write_json(path, payload)
            print(f"  [写] {label:8s} {path.name:34s} "
                  f"enums={payload['_meta']['n_enums']}")
            n_ok += 1

        if "ts" in targets:
            path, label = _TARGETS["ts"]
            influx = influx_client()
            payload = gen_ts_dictionary(influx)
            write_json(path, payload)
            print(f"  [写] {label:8s} {path.name:34s} "
                  f"measurements={payload['_meta'].get('n_measurements', 0)} "
                  f"findings={len(payload.get('_findings', []))}")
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
        if influx is not None:
            influx.close()
        if neo is not None:
            neo.close()

    print(f"\n完成：{n_ok} 个产物写入 {DICT_DIR.name}/ 与 {CONF_DIR.name}/")
    return 0


def _emit_doc() -> None:
    """把字典要点渲染成人读的 Markdown 速查表（不含明细表，避免与 JSON 重复）。"""
    lines = ["# 元数据字典速查（自动生成）", "",
             "> 本文件由 `tools/gen_dictionary.py --emit-doc` 生成，**请勿手工编辑**。",
             "> 权威数据在 `dict/*.json`，各有 `.sha256` 指纹。", ""]
    for key in ("point", "equipment", "ts", "graph", "enum", "specs"):
        path, label = _TARGETS[key]
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        meta = payload.get("_meta", {})
        lines += [f"## {label}", "",
                  f"- 文件：`{path.relative_to(PROJECT_ROOT)}`",
                  f"- 探测时间：{meta.get('probed_at')}",
                  f"- 来源：`{meta.get('source')}`"]
        for k in ("points_total", "total", "n_measurements", "n_labels",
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
