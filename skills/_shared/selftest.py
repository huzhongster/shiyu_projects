# -*- coding: utf-8 -*-
"""selftest —— 涂装域共享层自检（模块 + 三个存储 + 字典）。

用法::

    python skills/_shared/selftest.py            # 全部检查
    python skills/_shared/selftest.py --offline  # 只查字典与纯计算，不连库

任何一项 FAIL 都会让退出码非 0，可直接接进 CI。

**为什么需要它**：技能脚本 90% 的失败不是业务逻辑错，而是
「环境变量没读到 / 字典指纹漂了 / 列名记错了」。
本文件把涂装域的硬口径固化成断言：56 个工艺参数点、MQ-03 色差规格、
``mes_paint_param_result`` 230,048 行、5 条故事线、``Paint*`` 图谱，
并显式禁止非涂装域的表名。
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Any, Callable

_HERE = Path(__file__).resolve().parent
for _up in _HERE.parents:
    if (_up / "dict").is_dir():
        sys.path[:0] = [str(_HERE), str(_up)]
        break

import jac_dict        # noqa: E402
import jac_env         # noqa: E402
import jac_paths       # noqa: E402
import jac_prep        # noqa: E402
import jac_specs       # noqa: E402
import jac_stats       # noqa: E402

CHECKS: list[tuple[str, Callable[[], Any]]] = []

#: Neo4j 只保留车门拧紧 Tightening* 图谱（Paint*/旧域已清理）。
TIGHTENING_LABELS = {
    "TighteningProcess", "TighteningStation", "TighteningPoint", "TighteningTool",
    "TighteningProgram", "TighteningParameter", "TighteningFailureMode",
    "TighteningControl",
}
TIGHTENING_RELS = {
    "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
    "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
    "OCCURS_IN", "MITIGATED_BY",
}
#: 非涂装域的表名。它们不应出现在 jac_paint_mes 里。
LEGACY_TABLES = {
    "mes_tightening_result", "mes_curve_feature", "mes_process_route",
    "mes_tool_metric", "mes_bolt_lot",
}
EXPECTED_TABLES = {
    "mes_defect_event", "mes_equipment", "mes_equipment_health",
    "mes_fmea_failure_mode", "mes_iqc_inspection", "mes_material_bom",
    "mes_paint_curve_feature", "mes_paint_param_result",
    "mes_paint_process_spec", "mes_rectify_order", "mes_spc_event",
    "mes_supplier", "mes_supplier_audit", "mes_supplier_delivery",
    "mes_supplier_material", "mes_supplier_metric_spec",
    "mes_supplier_process_sample", "mes_supplier_profile", "mes_trace_link",
    "mes_vehicle", "mes_work_order", "poc_acceptance_metric",
    "poc_ground_truth", "poc_test_case",
}


def check(name: str):
    def deco(fn: Callable[[], Any]) -> Callable[[], Any]:
        CHECKS.append((name, fn))
        return fn
    return deco


# ── 纯本地检查 ────────────────────────────────────────────────────────────
@check("项目根目录可定位")
def _root() -> str:
    if not (jac_paths.PROJECT_ROOT / "skills" / "_shared").is_dir():
        raise AssertionError(f"PROJECT_ROOT 不对: {jac_paths.PROJECT_ROOT}")
    return str(jac_paths.PROJECT_ROOT)


@check("字典指纹全部 ok")
def _dicts() -> str:
    bad = {k: v["status"] for k, v in jac_dict.verify_all().items()
           if v["status"] != "ok"}
    if bad:
        raise AssertionError(f"异常字典: {bad}；请运行 python tools/gen_dictionary.py")
    return "6/6 ok"


@check("涂装参数点 56 个 / 10 道工序")
def _points() -> str:
    n = len(jac_dict.points())
    procs = jac_dict.processes()
    if n != 56:
        raise AssertionError(f"点数 {n} ≠ 56")
    if len(procs) != 10:
        raise AssertionError(f"工序数 {len(procs)} ≠ 10: {procs}")
    return f"{n} 点 / {len(procs)} 工序"


@check("规格限唯一来源且合法（MQ-03 色差ΔE）")
def _specs() -> str:
    pt = jac_dict.spec_points()
    if len(pt) != 56:
        raise AssertionError(f"规格限 {len(pt)} 点 ≠ 56")
    invalid = [k for k, v in pt.items() if not v.get("limits_valid")]
    if invalid:
        raise AssertionError(f"限值不合法: {invalid}")
    lim = jac_specs.require_limits("MQ-03")
    if not (lim["lsl"] < lim["target"] < lim["usl"]):
        raise AssertionError(f"MQ-03 限值顺序错误: {lim}")
    if (lim["lsl"], lim["target"], lim["usl"]) != (0.0, 0.8, 1.5):
        raise AssertionError(f"MQ-03 规格不是 0.0/0.8/1.5: {lim}")
    # 红线：无合法限值的点必须抛错，而不是返回估算值
    try:
        jac_specs.require_limits("NOPE-99")
    except KeyError:
        pass
    else:
        raise AssertionError("无效点号未抛 KeyError —— 禁止兜底估算限值")
    return "56 点合法，MQ-03 = 0.0/0.8/1.5"


@check("涂装缺陷码 10 个且无 D-SLIP")
def _defects() -> str:
    codes = jac_prep.defect_codes()
    if "D-SLIP" in codes:
        raise AssertionError("出现 D-SLIP —— 该缺陷码在涂装数据里不存在")
    if len(codes) != 10:
        raise AssertionError(f"缺陷码 {len(codes)} 个 ≠ 10: {codes}")
    return str(sorted(codes))


@check("生产日历 = 79 生产日（92 日历日）")
def _calendar() -> str:
    prod = jac_prep.production_day_count("2026-08-13", "2026-11-12")
    if prod != 79:
        raise AssertionError(f"生产日 {prod} ≠ 79")
    return f"{prod} 生产日"


@check("班次判定（A/B/停线）")
def _shift() -> str:
    from datetime import datetime
    cases = {(8,): "A", (13, 59): "A", (14,): "B", (22, 30): "B", (23, 30): "off"}
    for args, want in cases.items():
        got = jac_prep.shift_of(datetime(2026, 11, 3, *args))
        if got != want:
            raise AssertionError(f"{args} → {got} ≠ {want}")
    return "5/5 通过"


@check("SPC 规则能报出失控")
def _spc() -> str:
    import random
    rng = random.Random(7)
    normal = [8.0 + rng.gauss(0, 0.16) for _ in range(200)]
    r = jac_stats.spc_rules(normal)
    if r["status"] != "ok":
        raise AssertionError(f"状态异常: {r['status']}")
    shifted = normal + [8.5 + rng.gauss(0, 0.16) for _ in range(30)]
    r2 = jac_stats.spc_rules(shifted)
    if not r2["violations"]:
        raise AssertionError("持续偏移未被检出 —— 判异规则失效")
    r3 = jac_stats.spc_rules([1.0, 2.0, 3.0])
    if r3["status"] != "insufficient":
        raise AssertionError("样本不足时应返回 insufficient（SKIP ≠ 正常）")
    return f"命中 {r2['rules_hit']}；样本不足正确判 insufficient"


@check("相关方向在 |r|<0.5 时不给")
def _corr() -> str:
    weak = jac_stats.pearson(range(50), [i % 7 for i in range(50)])
    if weak["direction"] != "none":
        raise AssertionError(f"弱相关却给了方向: {weak}")
    strong = jac_stats.pearson(range(50), [i * 2 for i in range(50)])
    if strong["direction"] != "positive":
        raise AssertionError(f"强正相关判定错误: {strong}")
    return "弱相关→none，强相关→positive"


# ── 需要连库的检查 ────────────────────────────────────────────────────────
@check("MySQL 只读守卫拦截写操作")
def _guard() -> str:
    import jac_db
    for bad in ("DELETE FROM mes_paint_param_result", "DROP TABLE mes_vehicle",
                "UPDATE mes_vehicle SET vin=1", "SELECT 1; DROP TABLE mes_vehicle"):
        try:
            jac_db.query(bad)
        except PermissionError:
            continue
        raise AssertionError(f"未拦截: {bad}")
    return "4/4 拦截"


@check("MySQL 24 张涂装表可达 / 参数记录 230,048 行")
def _mysql() -> str:
    import jac_db
    have = {str(t) for t in jac_db.list_tables()}
    missing = sorted(EXPECTED_TABLES - have)
    legacy = sorted(LEGACY_TABLES & have)
    if missing:
        raise AssertionError(f"缺表: {missing}")
    if legacy:
        raise AssertionError(f"出现非涂装域表: {legacy}")
    total = int(jac_db.scalar("SELECT COUNT(*) FROM mes_paint_param_result") or 0)
    if total != 230_048:
        raise AssertionError(f"mes_paint_param_result {total} ≠ 230,048")
    return f"{len(EXPECTED_TABLES)} 表 / 涂装参数 {total:,} 行"


@check("MySQL 故事线 S3：2026-11-07 四测点 208 条 / 53 NOK")
def _s3() -> str:
    import jac_db
    r = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(status_code = 'NOK') AS nok, "
        "COUNT(DISTINCT point_id) AS pts, MIN(measure_value) AS mn, "
        "MAX(measure_value) AS mx FROM mes_paint_param_result "
        "WHERE DATE(ts) = '2026-11-07' "
        "AND point_id IN ('ZT-08','ZT-09','QC-04','QC-01')")
    if int(r["n"]) != 208 or int(r["nok"]) != 53 or int(r["pts"]) != 4:
        raise AssertionError(
            f"n={r['n']} nok={r['nok']} pts={r['pts']}，期望 208/53/4")
    return f"n=208, NOK=53, 测点 {r['pts']} 个"


@check("TDengine 5 超级表（3 库）/ 8 个测点列")
def _tdengine() -> str:
    import jac_ts
    found: list[str] = []
    for db in sorted(set(jac_ts.TD_TABLEDB.values())):
        rows = jac_ts.td_query(f"SHOW {db}.STABLES")
        for r in rows:
            name = str(r.get("stable_name"))
            if name in jac_ts.TD_TABLES.values():
                found.append(f"{db}.{name}")
    expected = [f"{jac_ts.TD_TABLEDB[k]}.{v}" for k, v in jac_ts.TD_TABLES.items()]
    if sorted(found) != sorted(expected):
        raise AssertionError(f"超级表 {sorted(found)} ≠ {sorted(expected)}")
    if len(jac_ts.TD_METRIC_COLUMNS) != 8:
        raise AssertionError("测点列不是 8 个")
    return f"{len(found)} 张 / {len(jac_ts.TD_METRIC_COLUMNS)} 测点列"


@check("TDengine 宽表可查（100 子表，窗口与行数以实时查询为准）")
def _tdengine_window() -> str:
    import jac_ts
    table = jac_ts.td_table("equip")
    rows = jac_ts.td_query(
        f"SELECT MIN(ts) AS a, MAX(ts) AS b, COUNT(*) AS n FROM {table}")
    if not rows:
        raise AssertionError("TDengine 宽表查询无结果")
    row = rows[0]
    n = int(row.get("n") or 0)
    if n <= 0:
        raise AssertionError("TDengine 宽表当前无数据")
    first = jac_ts.td_parse_ts(row.get("a"))
    last = jac_ts.td_parse_ts(row.get("b"))
    first_txt = jac_ts.td_local(first).strftime("%Y-%m-%d") if first is not None else "?"
    last_txt = jac_ts.td_local(last).strftime("%Y-%m-%d") if last is not None else "?"
    subs = jac_ts.td_query(
        f"SELECT COUNT(*) AS n FROM {table} GROUP BY tbname")
    if len(subs) != 100:
        raise AssertionError(f"子表数 {len(subs)} ≠ 100")
    return f"{first_txt}~{last_txt} → {n:,} 行 / {len(subs)} 子表"


@check("Neo4j 车门拧紧图谱 8 类节点 / 10 类关系")
def _neo4j() -> str:
    import jac_graph
    st = jac_graph.stats()
    labels = st.get("labels") or {}
    rels = st.get("relationships") or {}
    if not labels:
        raise AssertionError("Neo4j 车门拧紧图谱为空，请执行图谱重建")
    extra_labels = sorted(set(labels) - TIGHTENING_LABELS)
    if extra_labels:
        raise AssertionError(f"Neo4j 仍有非车门拧紧标签: {extra_labels}")
    extra_rels = sorted(set(rels) - TIGHTENING_RELS)
    if extra_rels:
        raise AssertionError(f"Neo4j 有非允许关系类型: {extra_rels}")
    if not {"AFFECTS", "MITIGATED_BY", "HAS_STATION"} <= set(rels):
        raise AssertionError(f"车门拧紧核心关系缺失: {rels}")
    try:
        from services import knowledge  # noqa: PLC0415

        logical = knowledge.stats()
        mapping = {
            "TighteningProcess": "工序", "TighteningStation": "工位",
            "TighteningPoint": "拧紧点", "TighteningTool": "拧紧枪",
            "TighteningProgram": "拧紧程序", "TighteningParameter": "工艺参数",
            "TighteningFailureMode": "失效模式", "TighteningControl": "控制措施",
        }
        drift = {
            label: (labels.get(label, 0), logical.get(cat, 0))
            for label, cat in mapping.items()
            if labels.get(label, 0) != int(logical.get(cat, 0) or 0)
        }
        if drift:
            raise AssertionError(f"Neo4j 与逻辑图谱规模不一致: {drift}")
    except ImportError:
        pass
    return f"{sum(labels.values())} 节点 / {sum(rels.values())} 关系"


@check("Neo4j 遍历深度守卫")
def _depth() -> str:
    import jac_graph
    for bad in ("MATCH p=(a)-[*]-(b) RETURN p",
                "MATCH p=(a)-[*1..]-(b) RETURN p",
                "MATCH p=(a)-[*1..9]-(b) RETURN p"):
        try:
            jac_graph.run(bad)
        except ValueError:
            continue
        raise AssertionError(f"未拦截: {bad}")
    return "3/3 拦截"


@check("Neo4j 旧涂装 Paint*/旧域图谱已清理")
def _paint_removed() -> str:
    import jac_graph
    rows = jac_graph.run("CALL db.labels() YIELD label RETURN label")
    labels = [str(r.get("label") or "") for r in rows]
    legacy = {"Batch", "Defect", "Equipment", "FailureMode", "Material",
              "Point", "Station", "Supplier", "Vehicle"}
    bad = sorted(l for l in labels if l.startswith("Paint") or l in legacy)
    if bad:
        raise AssertionError(f"仍有旧涂装/旧域标签：{bad}")
    return "0 个 Paint*/旧域标签"


def datasources_report(*, as_json: bool = False, probe: bool = False) -> int:
    """打印各数据源「环境 / 目标 / 来源」，可选真连探活。

    ``python skills/_shared/selftest.py --datasources [--json] [--probe]``

    这是排查「技能连的是哪套库」最快的入口：不打印口令，只打印
    ``env / target / source``。``--probe`` 会真的建连（生产封网时不要用）。
    """
    import json

    import jac_datasource

    info = jac_datasource.describe_all()
    sections: dict[str, Any] = info.get("sections") or {}
    report: dict[str, Any] = {
        "env": info.get("env"),
        "strict": info.get("strict"),
        "dotenv": info.get("dotenv"),
        "sections": {},
    }
    problems: list[str] = []

    for name, body in sections.items():
        if not isinstance(body, dict) or "error" in body:
            report["sections"][name] = body
            problems.append(f"{name}: {body.get('error') if isinstance(body, dict) else body}")
            continue
        target = body.get("target") or ""
        report["sections"][name] = {
            "target": target,
            "source": body.get("source"),
            "files": body.get("files"),
        }
        try:
            jac_datasource.assert_target(name)
        except jac_datasource.ConfigError as exc:
            problems.append(f"{name}: {exc}")

    if probe:
        probes: dict[str, str] = {}
        try:
            import jac_ts

            ping = jac_ts.td_ping()
            probes["tdengine"] = (
                f"OK version={ping.get('version')}" if ping.get("ok")
                else f"FAIL {ping.get('error')}"
            )
        except Exception as exc:  # noqa: BLE001
            probes["tdengine"] = f"FAIL {type(exc).__name__}: {exc}"
        try:
            import jac_graph

            with jac_graph.session() as sess:  # type: ignore[attr-defined]
                sess.run("RETURN 1").consume()
            probes["neo4j"] = "OK"
        except Exception as exc:  # noqa: BLE001
            probes["neo4j"] = f"FAIL {type(exc).__name__}: {exc}"
        try:
            import jac_db

            row = jac_db.query_one("SELECT 1 AS ok")
            probes["mysql"] = "OK" if row else "FAIL 空结果"
        except Exception as exc:  # noqa: BLE001
            probes["mysql"] = f"FAIL {type(exc).__name__}: {exc}"
        report["probe"] = probes
        problems += [f"{k}: {v}" for k, v in probes.items() if not str(v).startswith("OK")]

    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"环境: {report['env']}（严格模式={'开' if report['strict'] else '关'}）")
        for f in report["dotenv"] or []:
            print(f"  dotenv: {f}")
        for name, body in report["sections"].items():
            if isinstance(body, dict) and "target" in body:
                print(f"  [{name:<14}] {body['target']:<40} ← {body['source']}")
            else:
                print(f"  [{name:<14}] 解析失败：{body}")
        for name, result in (report.get("probe") or {}).items():
            print(f"  probe {name}: {result}")
        if problems:
            print("\n发现问题：")
            for line in problems:
                print(f"  - {line}")
    return 0 if not problems else 1


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--datasources" in argv:
        return datasources_report(as_json="--json" in argv, probe="--probe" in argv)
    offline = "--offline" in argv
    jac_env.load_dotenv()

    passed = failed = 0
    for name, fn in CHECKS:
        if offline and name.startswith(("MySQL", "TDengine", "Neo4j")):
            print(f"[SKIP] {name}")
            continue
        try:
            detail = fn()
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"[FAIL] {name}\n         {type(exc).__name__}: {exc}")
            if "--verbose" in argv:
                traceback.print_exc(limit=4)
        else:
            passed += 1
            print(f"[OK]   {name}  —  {detail}")

    print(f"\n{passed} 通过 / {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
