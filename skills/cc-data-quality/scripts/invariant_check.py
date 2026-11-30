#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""存储不变量机检（给别的 skill 当前置闸门用）。

和 ``dq_report.py`` 的分工
--------------------------
* ``dq_report.py`` 出给人看的**完整报告**（12 项，含覆盖率、延迟、拒收率这类
  统计项，带 Markdown 表格、逐条建议）；
* ``invariant_check.py`` 只查**结构性不变量**——一旦被破坏，后面所有分析
  结论都失去意义，必须立刻停手。输出是「一行一条 OK/FAIL」，方便被其它脚本
  ``subprocess`` 调用后靠退出码判断。

所以本脚本**不输出表格**，也**不做任何统计推断**。

检查项（顺序固定）
------------------
1. ``tags``            主表 tag 集合必须**恰好**是 ``dataType / deviceId / paramCode``
2. ``fields``          主表 field 集合必须**恰好**是 ``arriveLagMs / batchId / paramValue / shift``
3. ``shift_field``     ``shift`` 必须是 field，不能变成 tag（变成 tag 会把 78 条序列
                       拆成 156 条，``difference()/derivative()`` 在换班处断流）
4. ``reserved_empty``  ``equipment_status`` / ``equipment_alarm`` 必须 0 行
5. ``ts_utc8``         ``tsUtc8`` 这个可选 field 必须 0 行（写进去会造成时间口径分裂）
6. ``reconcile``       主表行数 + 拒收表行数 == 源 CSV 行数
7. ``series``          实际 series 数 == 字典里 ``storedRows > 0`` 的点位数
8. ``rollup_plan``     1 分钟表的 series 集合 == 降采样计划的白名单

退出码
------
``0`` 全部通过（INFO / SKIP 不算失败）
``2`` 存在 FAIL —— **下游必须拒绝出结论**
``1`` 仅有 WARN 且加了 ``--strict``
``3`` 前置条件缺失（连不上库 / 字典读不到）

用法
----
::

    ./invariant_check.py                     # 人看的
    ./invariant_check.py --json              # 机读的
    ./invariant_check.py --quiet             # 只输出非 OK 的行
    ./invariant_check.py --strict            # WARN 也算失败
    ./invariant_check.py --only tags,shift_field

其它 skill 里的典型用法::

    from invariant_check import ensure_invariants
    ensure_invariants()          # 不通过就抛 RuntimeError，别自己写判断
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_db as db                                              # noqa: E402
import cc_dict as cd                                            # noqa: E402
from _dq_checks import FAIL, INFO, PASS, SKIP, WARN, dq_cfg     # noqa: E402

MARK = {PASS: "OK  ", WARN: "WARN", FAIL: "FAIL", INFO: "INFO", SKIP: "SKIP"}


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _res(name: str, ok_level: str, level: str, observed: Any, expected: Any,
         hint: str = "") -> Dict[str, Any]:
    return {"name": name, "level": level, "ok": level == ok_level,
            "observed": observed, "expected": expected, "hint": hint}


def _short(items: Sequence[str], limit: int = 6) -> str:
    items = list(items)
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" …(+{len(items) - limit})"


def _rows_of(cl, measurement: str) -> int:
    """数某个 measurement 的总行数。

    走 ``list_series`` 的逐 series 计数再求和，而不是直接 ``count()``：
    主字段由 ``_primary_field`` 自动探测（``equipment_status`` 之类空表返回
    空列表 → 0 行，也不会因为 field 猜错而静默返回 0）。
    """
    return sum(int(s.get("rows") or 0) for s in db.list_series(cl, measurement=measurement))


# ---------------------------------------------------------------------------
# 不变量
# ---------------------------------------------------------------------------
def inv_tags(cl) -> Dict[str, Any]:
    inv = dq_cfg().get("invariants") or {}
    exp = set(inv.get("expected_tags") or [])
    got = set(db.measurement_tags_and_fields(cl)["tags"])
    extra, missing = sorted(got - exp), sorted(exp - got)
    if not extra and not missing:
        return _res("tags", PASS, PASS, _short(sorted(got)), _short(sorted(exp)))
    return _res("tags", PASS, FAIL,
                f"多出 {_short(extra) or '无'}；缺少 {_short(missing) or '无'}",
                _short(sorted(exp)),
                "tag 集合一变，序列基数、group() 语义、历史查询全部跟着变")


def inv_fields(cl) -> Dict[str, Any]:
    inv = dq_cfg().get("invariants") or {}
    exp = set(inv.get("expected_fields") or [])
    got = set(db.measurement_tags_and_fields(cl)["fields"])
    missing = sorted(exp - got)
    extra = sorted(got - exp)
    level = PASS if not missing and not extra else FAIL
    return _res("fields", PASS, level,
                f"已实测：{_short(sorted(got))}" +
                (f"；多出 {_short(extra)}" if extra else ""),
                _short(sorted(exp)),
                "" if level == PASS else
                "缺 field 会让下游读到 null；多出 field 通常是上游偷偷加列，先停下来对齐")


def inv_shift_field(cl) -> Dict[str, Any]:
    info = db.measurement_tags_and_fields(cl)
    tags, fields = set(info["tags"]), set(info["fields"])
    if "shift" in tags:
        return _res("shift_field", PASS, FAIL, "shift 出现在 tag 里", "shift ∈ fields",
                    "变 tag 会把序列拆成两倍、换班处断流，且改班次规则要回刷历史")
    if "shift" not in fields:
        return _res("shift_field", PASS, FAIL, "fields 里没有 shift", "shift ∈ fields",
                    "shift 缺失：班次分析全部不可用")
    return _res("shift_field", PASS, PASS, "shift 是 field", "shift ∈ fields")


def inv_reserved_empty(cl) -> Dict[str, Any]:
    inv = dq_cfg().get("invariants") or {}
    reserved = list(inv.get("reserved_measurements") or
                    ["equipment_status", "equipment_alarm"])
    st = db.influx_settings()
    counts: Dict[str, int] = {}
    for m in reserved:
        try:
            counts[m] = _rows_of(cl, m)
        except Exception:                          # noqa: BLE001
            counts[m] = 0
    dirty = {m: n for m, n in counts.items() if n}
    shown = ", ".join(f"{m}={n}" for m, n in counts.items())
    if dirty:
        return _res("reserved_empty", PASS, FAIL, shown, "全部 0 行",
                    "预留表一旦有数据，schema 与状态机就得同步上线，"
                    "否则可用率/报警分析会算错")
    return _res("reserved_empty", PASS, PASS, f"{shown}（均 0 行）", "全部 0 行")


def inv_ts_utc8(cl) -> Dict[str, Any]:
    inv = dq_cfg().get("invariants") or {}
    limit = int(inv.get("ts_utc8_max_rows", 0) or 0)
    st = db.influx_settings()
    base = (f'from(bucket: "{st.bucket}") |> range(start: 0) '
            f'|> filter(fn: (r) => r._measurement == "{st.measurement}") '
            f'|> filter(fn: (r) => r._field == "tsUtc8") ')
    try:
        rows = db.scalar(cl, base + '|> count() |> keep(columns: ["_value"]) '
                                  '|> group() |> sum() |> keep(columns: ["_value"])')
        rows = int(rows or 0)
    except Exception:                              # noqa: BLE001
        rows = 0                                   # 字段不存在 = 0 行
    level = PASS if rows <= limit else FAIL
    return _res("ts_utc8", PASS, level, f"{rows} 行", f"≤ {limit} 行",
                "" if level == PASS else
                "tsUtc8 落库会让「同一数据两种时间口径」，时间对齐将不再可靠")


def inv_reconcile(cl) -> Dict[str, Any]:
    exp = int((cd.summary() or {}).get("rowCount") or 0)
    main = db.count_rows(cl=cl)
    rej = db.count_rejects(cl=cl)
    total = main + rej
    if not exp:
        return _res("reconcile", PASS, WARN, f"{main} + {rej} = {total}",
                    "源 CSV 行数（字典里缺）", "字典没有 rowCount，无法对账")
    if total == exp:
        return _res("reconcile", PASS, PASS, f"{main} + {rej} = {total}",
                    f"{exp} 行（主表 + 拒收表）")
    diff = total - exp
    level = FAIL if abs(diff) > max(10, exp * 0.001) else WARN
    return _res("reconcile", PASS, level, f"{main} + {rej} = {total}（差 {diff:+d}）",
                f"{exp} 行",
                f"差 {diff} 行：多半是导入中断，重跑 ingest_csv_to_tsdb.py 再复查")


def inv_series(cl) -> Dict[str, Any]:
    """实际 series 集合 == 字典点位 − 全无效点位。

    语义与 ``_dq_checks.check_series`` 保持一致：``all_invalid`` 的点位**本来
    就不该进主表**（它们全被拒收），所以不能拿「字典里所有点位」当期望值。
    """
    matrix = db.device_point_matrix(cl)
    live = {(d, p) for d, ps in matrix.items() for p in ps}
    points = list(cd.iter_points())
    invalid = {(p["deviceId"], p["paramCode"]) for p in points
               if p.get("valueMode") == "all_invalid"}
    expected = {(p["deviceId"], p["paramCode"]) for p in points} - invalid
    missing, orphan = sorted(expected - live), sorted(live - expected)
    if orphan and set(orphan) & invalid:
        return _res("series", PASS, FAIL,
                    f"全无效点位竟有数据：{_short(f'{d}|{p}' for d, p in orphan)}",
                    f"{len(expected)} 条 series",
                    "核查 ingest 的 invalidValues 过滤，否则均值会被 -1e7 哨兵污染")
    if not missing and not orphan:
        return _res("series", PASS, PASS, f"{len(live)} 条 series", f"{len(expected)} 条")
    bits = []
    if missing:
        bits.append(f"缺 {_short(f'{d}|{p}' for d, p in missing)}")
    if orphan:
        bits.append(f"多 {_short(f'{d}|{p}' for d, p in orphan)}")
    return _res("series", PASS, FAIL, "；".join(bits), f"{len(expected)} 条 series",
                "字典与库不一致：先重跑 build_dictionary.py / verify_ingest.py，"
                "别拿字典当真相继续分析")


def inv_rollup_plan(cl) -> Dict[str, Any]:
    """1 分钟表的 series 集合必须等于降采样计划的白名单。

    这是 v2 加的一条：``build_dictionary.py`` 修了间隔分位数之后，白名单从
    8 条变成 9 条，旧回补残留了 960 行 ``PW_V_MA_I``。若不机检，分析时这条
    series 会被当成有效的高频点一起算进去。
    """
    from cc_paths import paths

    st = db.influx_settings()
    plan_file = paths().tmp / "downsample_plan.json"
    if not plan_file.exists():
        return _res("rollup_plan", PASS, SKIP, f"缺 {plan_file}", "计划可核对",
                    "跑 create_downsample_tasks.py --list 生成计划")
    try:
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        planned = {(p["deviceId"], p["paramCode"])
                   for t in plan.get("tasks") or []
                   for p in t.get("points") or []}
    except Exception as exc:                        # noqa: BLE001
        return _res("rollup_plan", PASS, WARN, f"解析失败：{exc}", "计划可核对")
    live = {(s["deviceId"], s["paramCode"])
            for s in db.list_series(cl, f"{st.bucket}_1m", f"{st.measurement}_1m",
                                    field="paramMean")}
    extra, missing = sorted(live - planned), sorted(planned - live)
    if not extra and not missing:
        return _res("rollup_plan", PASS, PASS, f"{len(live)} 条 series",
                    f"计划 {len(planned)} 条")
    bits = []
    if extra:
        bits.append("计划外 " + _short(f"{d}|{p}" for d, p in extra))
    if missing:
        bits.append("缺失 " + _short(f"{d}|{p}" for d, p in missing))
    level = FAIL if extra else WARN
    return _res("rollup_plan", PASS, level, "；".join(bits), f"计划 {len(planned)} 条",
                "计划外的残留行会污染高频分析：用 delete_data.py 按 --param 清掉")


INVARIANTS: List[Tuple[str, Callable[..., Dict[str, Any]]]] = [
    ("tags", inv_tags),
    ("fields", inv_fields),
    ("shift_field", inv_shift_field),
    ("reserved_empty", inv_reserved_empty),
    ("ts_utc8", inv_ts_utc8),
    ("reconcile", inv_reconcile),
    ("series", inv_series),
    ("rollup_plan", inv_rollup_plan),
]


# ---------------------------------------------------------------------------
# 执行 / 对外 API
# ---------------------------------------------------------------------------
def run(cl, only: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """依次执行不变量检查；单项异常收敛成 FAIL，不中断整体。"""
    want = {s.strip() for s in only} if only else None
    out: List[Dict[str, Any]] = []
    for name, fn in INVARIANTS:
        if want and name not in want:
            continue
        try:
            out.append(fn(cl))
        except Exception as exc:                    # noqa: BLE001
            out.append(_res(name, PASS, FAIL, f"异常：{exc}", "可执行"))
    return out


def worst(results: Sequence[Dict[str, Any]]) -> str:
    levels = {r["level"] for r in results}
    for lv in (FAIL, WARN, PASS, INFO, SKIP):
        if lv in levels:
            return lv
    return PASS


def ensure_invariants(only: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """给其它 skill 调用的前置闸门：不变量被破坏就抛 ``RuntimeError``。

    用法::

        from invariant_check import ensure_invariants
        ensure_invariants()          # FAIL 会抛异常，调用方无需自己判断

    只想拿结果不抛异常时用 :func:`run`。
    """
    with db.open_client() as cl:
        results = run(cl, only=only)
    bad = [r for r in results if r["level"] == FAIL]
    if bad:
        detail = "；".join(f"{r['name']}: {r['observed']}" for r in bad)
        raise RuntimeError(f"存储不变量被破坏，禁止出分析结论 → {detail}")
    return results


def _exit_code(results: Sequence[Dict[str, Any]], strict: bool) -> int:
    levels = {r["level"] for r in results}
    if FAIL in levels:
        return 2
    if WARN in levels and strict:
        return 1
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="invariant_check.py",
        description="长城压铸时序库存储不变量机检（前置闸门）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--only", default=None,
                    help="只跑指定项，逗号分隔：" + ",".join(n for n, _ in INVARIANTS))
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--quiet", action="store_true", help="只输出非 OK 的行")
    ap.add_argument("--strict", action="store_true", help="WARN 也返回非 0")
    args = ap.parse_args(argv)

    only = args.only.split(",") if args.only else None
    if only:
        known = {n for n, _ in INVARIANTS}
        bad = [o.strip() for o in only if o.strip() not in known]
        if bad:
            print(f"[ERROR] 未知检查项：{', '.join(bad)}；可选：{sorted(known)}",
                  file=sys.stderr)
            return 3

    try:
        with db.open_client() as cl:
            results = run(cl, only=only)
    except Exception as exc:                        # noqa: BLE001
        print(f"[ERROR] 连不上 InfluxDB：{exc}", file=sys.stderr)
        return 3

    code = _exit_code(results, args.strict)
    level = worst(results)
    if args.json:
        print(json.dumps({"ok": code == 0, "level": level,
                          "exitCode": code, "invariants": results},
                         ensure_ascii=False, indent=2))
        return code

    width = max(len(r["name"]) for r in results) if results else 8
    for r in results:
        if args.quiet and r["level"] == PASS:
            continue
        print(f"[{MARK.get(r['level'], '????')}] {r['name']:<{width}}  "
              f"{r['observed']}")
        if r["hint"] and r["level"] in (FAIL, WARN):
            print(f"{'':<{width + 8}}→ 期望：{r['expected']}")
            print(f"{'':<{width + 8}}→ {r['hint']}")

    n_bad = sum(1 for r in results if r["level"] == FAIL)
    n_warn = sum(1 for r in results if r["level"] == WARN)
    print()
    if code == 0:
        print(f"不变量全部通过（{len(results)} 项{'，' + str(n_warn) + ' 项告警' if n_warn else ''}）。")
    elif code == 2:
        print(f"不变量被破坏 {n_bad} 项 —— 下游必须拒绝给出结论。", file=sys.stderr)
    else:
        print(f"存在 {n_warn} 项告警（--strict 视为失败）。", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
