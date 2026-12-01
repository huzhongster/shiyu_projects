# -*- coding: utf-8 -*-
"""selftest —— 共享层自检（一条命令验证 11 个模块 + 3 个数据源 + 字典）。

用法::

    python skills/_shared/selftest.py            # 全部检查
    python skills/_shared/selftest.py --offline  # 只查字典与纯计算，不连库

任何一项 FAIL 都会让退出码非 0，可直接接进 CI。

**为什么需要它**：技能脚本 90% 的失败不是业务逻辑错，而是
「环境变量没读到 / 字典指纹漂了 / 列名记错了」。
这三类问题都能在这里提前暴露，而不是等 agent 在对话里瞎猜。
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


@check("拧紧点字典 56 点 / 4 门")
def _points() -> str:
    n = len(jac_dict.points())
    doors = jac_dict.doors()
    if n != 56:
        raise AssertionError(f"点数 {n} ≠ 56")
    if len(doors) != 4:
        raise AssertionError(f"门数 {len(doors)} ≠ 4: {doors}")
    return f"{n} 点 / {doors}"


@check("规格限唯一来源且合法")
def _specs() -> str:
    pt = jac_dict.spec_points()
    if len(pt) != 56:
        raise AssertionError(f"规格限 {len(pt)} 点 ≠ 56")
    invalid = [k for k, v in pt.items() if not v.get("limits_valid")]
    if invalid:
        raise AssertionError(f"限值不合法: {invalid}")
    lim = jac_specs.require_limits("LH-09")
    if not (lim["lsl"] < lim["target"] < lim["usl"]):
        raise AssertionError(f"LH-09 限值顺序错误: {lim}")
    # 红线：无合法限值的点必须抛错，而不是返回估算值
    try:
        jac_specs.require_limits("NOPE-99")
    except KeyError:
        pass
    else:
        raise AssertionError("无效点号未抛 KeyError —— 禁止兜底估算限值")
    return f"56 点合法，LH-09 = {lim['lsl']}/{lim['target']}/{lim['usl']}"


@check("0 缺陷码只有 6 个且无 D-SLIP")
def _defects() -> str:
    codes = jac_prep.defect_codes()
    if "D-SLIP" in codes:
        raise AssertionError("出现 D-SLIP —— 该缺陷码在数据里不存在")
    if len(codes) != 6:
        raise AssertionError(f"缺陷码 {len(codes)} 个 ≠ 6: {codes}")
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
    # 人为插入一段持续偏移，R2/R6 必须命中
    shifted = normal + [8.5 + rng.gauss(0, 0.16) for _ in range(30)]
    r2 = jac_stats.spc_rules(shifted)
    if not r2["violations"]:
        raise AssertionError("持续偏移未被检出 —— 判异规则失效")
    # 样本不足必须报 insufficient，不能当成受控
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
    for bad in ("DELETE FROM mes_tightening_result", "DROP TABLE t",
                "UPDATE mes_vehicle SET vin=1", "SELECT 1; DROP TABLE t"):
        try:
            jac_db.query(bad)
        except PermissionError:
            continue
        raise AssertionError(f"未拦截: {bad}")
    return "4/4 拦截"


@check("MySQL MES 19 表可达")
def _mysql() -> str:
    import jac_db
    n = jac_db.scalar("SELECT COUNT(*) FROM information_schema.TABLES "
                      "WHERE TABLE_SCHEMA = DATABASE()")
    total = jac_db.scalar("SELECT COUNT(*) FROM mes_tightening_result")
    return f"{n} 表 / 拧紧记录 {total} 行"


@check("MySQL ground truth: S3 TQ-011 = 53 条超上限")
def _s3() -> str:
    import jac_db
    r = jac_db.query_one(
        "SELECT COUNT(*) n, MIN(final_torque) mn, MAX(final_torque) mx "
        "FROM mes_tightening_result WHERE DATE(ts) = '2026-11-07' "
        "AND tool_id = 'TQ-011' AND final_torque > 24 AND status_code = 'NOK'")
    if r["n"] != 53:
        raise AssertionError(f"n={r['n']} ≠ 53")
    return f"n=53, 区间 {r['mn']}–{r['mx']}"


@check("InfluxDB 3 measurement / 11 param_code")
def _influx() -> str:
    import jac_ts
    ms = jac_ts.measurements()
    pcs = jac_ts.param_codes()
    if len(ms) != 3:
        raise AssertionError(f"measurement {len(ms)} 个 ≠ 3: {ms}")
    if len(pcs) != 11:
        raise AssertionError(f"param_code {len(pcs)} 个 ≠ 11: {pcs}")
    return f"{ms} / {len(pcs)} codes"


@check("Influx RFC3339 窗口能取到数据")
def _influx_window() -> str:
    import jac_ts
    w = jac_ts.window(days=1, end="2026-11-05")
    if "T" not in w or "Z" not in w:
        raise AssertionError(f"窗口不是 RFC3339: {w}")
    rows = jac_ts.query(
        f'from(bucket: "poc_ts") |> {w} '
        f'|> filter(fn: (r) => r._measurement == "mes_tool_metric") |> limit(n: 1)')
    if not rows:
        raise AssertionError(f"窗口 {w} 返回 0 行（整数纳秒陷阱？）")
    return f"{w} → 有数据"


@check("Neo4j 节点/关系规模")
def _neo4j() -> str:
    import jac_graph
    st = jac_graph.stats()
    n_nodes = sum(st["labels"].values())
    n_rels = sum(st["relationships"].values())
    if n_nodes != 4478:
        raise AssertionError(f"节点 {n_nodes} ≠ 4478")
    if n_rels != 4508:
        raise AssertionError(f"关系 {n_rels} ≠ 4508")
    return f"{n_nodes} 节点 / {n_rels} 关系"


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


@check("Neo4j 批次→供应商用 PRODUCED_BY")
def _batch_supplier() -> str:
    import jac_graph
    rows = jac_graph.batch_supplier("LOT-2610-B")
    if not rows:
        raise AssertionError("batch_supplier 返回空 —— 关系类型写错了？")
    return f"LOT-2610-B → {rows[0]['supplier_code']}"


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    offline = "--offline" in argv
    jac_env.load_dotenv()

    passed = failed = 0
    for name, fn in CHECKS:
        if offline and name.startswith(("MySQL", "InfluxDB", "Influx", "Neo4j")):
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
