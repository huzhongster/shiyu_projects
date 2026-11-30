#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据质量检查的共享实现（dq_report.py / invariant_check.py 共用）。

判定级别
--------
``PASS``  符合预期
``WARN``  偏离但可继续分析（结论必须带告警）
``FAIL``  结构性错误，**下游必须拒绝给出结论**
``INFO``  口径缺口（如单位未确认），不是链路问题
``SKIP``  缺数据无法判定

阈值全部来自 ``conf/cc_thresholds.json`` 的 ``data_quality`` 段，
脚本内不写死任何判定线。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_db as db                                              # noqa: E402
import cc_dict as cd                                            # noqa: E402

PASS, WARN, FAIL, INFO, SKIP = "PASS", "WARN", "FAIL", "INFO", "SKIP"
ORDER = {FAIL: 0, WARN: 1, PASS: 2, INFO: 3, SKIP: 4}


def _ck(cid: str, name: str, level: str, observed: Any, expected: Any,
        hint: str = "") -> Dict[str, Any]:
    return {"id": cid, "name": name, "level": level,
            "observed": observed, "expected": expected, "hint": hint}


def dq_cfg() -> Dict[str, Any]:
    return (cd.thresholds() or {}).get("data_quality") or {}


def verdict(checks: Sequence[Dict[str, Any]]) -> str:
    levels = {c["level"] for c in checks}
    if FAIL in levels:
        return FAIL
    if WARN in levels:
        return WARN
    return PASS


# ---------------------------------------------------------------------------
# 单项检查
# ---------------------------------------------------------------------------
def check_connect(cl) -> Dict[str, Any]:
    try:
        b = db.time_bounds(cl)
        return _ck("C01", "连通性与数据可读", PASS, f"{b['bucket']}/{b['measurement']}",
                   "可查询", "")
    except Exception as exc:  # noqa: BLE001
        return _ck("C01", "连通性与数据可读", FAIL, f"异常：{exc}", "可查询")


def check_schema(cl) -> Dict[str, Any]:
    inv = dq_cfg().get("invariants") or {}
    exp_tags = set(inv.get("expected_tags") or [])
    exp_fields = set(inv.get("expected_fields") or [])
    info = db.measurement_tags_and_fields(cl)
    got_tags, got_fields = set(info["tags"]), set(info["fields"])
    problems = []
    if got_tags != exp_tags:
        problems.append(f"tag 差异：多 {sorted(got_tags - exp_tags)} 缺 {sorted(exp_tags - got_tags)}")
    if got_fields != exp_fields:
        problems.append(f"field 差异：多 {sorted(got_fields - exp_fields)} 缺 {sorted(exp_fields - got_fields)}")
    if inv.get("shift_must_be_field") and "shift" in got_tags:
        problems.append("shift 变成了 tag（会让 series 数翻倍）")
    if problems:
        return _ck("C02", "存储模型（tag/field 集合）", FAIL, "；".join(problems),
                   f"tags={sorted(exp_tags)} fields={sorted(exp_fields)}",
                   "schema 漂移，下游分析全部作废")
    return _ck("C02", "存储模型（tag/field 集合）", PASS,
               f"tags={sorted(got_tags)} fields={sorted(got_fields)}",
               f"tags={sorted(exp_tags)} fields={sorted(exp_fields)}")


def check_reserved(cl) -> Dict[str, Any]:
    inv = dq_cfg().get("invariants") or {}
    names = inv.get("reserved_measurements_empty") or []
    if not names:
        return _ck("C03", "预留 measurement 为空", SKIP, "未配置", "—")
    st = db.influx_settings()
    found = set(db.list_measurements(cl, st.bucket))
    occupied = []
    for m in names:
        if m not in found:
            continue
        series = db.list_series(cl, st.bucket, m)
        if series:
            occupied.append(f"{m}({len(series)} series)")
    if occupied:
        return _ck("C03", "预留 measurement 为空", WARN, "、".join(occupied), "0 行",
                   "状态/报警流已开始写入，OEE 可用性分析可重新评估")
    return _ck("C03", "预留 measurement 为空", PASS,
               f"{', '.join(names)} 均无数据", "0 行")


def check_reconcile(cl) -> Dict[str, Any]:
    st = cd.summary()
    exp_rows = int(st["rowCount"])
    got_rows = db.count_rows(cl=cl)
    got_rej = db.count_rejects(cl=cl)
    total = got_rows + got_rej
    if total != exp_rows:
        diff = total - exp_rows
        level = FAIL if abs(diff) > max(10, exp_rows * 0.001) else WARN
        return _ck("C04", "行数对账（主表 + 拒收表）", level,
                   f"{got_rows} + {got_rej} = {total}", f"{exp_rows}",
                   f"差 {diff:+d} 行；字典 rowCount={exp_rows} 是 CSV 快照口径")
    return _ck("C04", "行数对账（主表 + 拒收表）", PASS,
               f"{got_rows} + {got_rej} = {total}", f"{exp_rows}")


def check_series(cl) -> Dict[str, Any]:
    matrix = db.device_point_matrix(cl)
    got = {(d, p) for d, ps in matrix.items() for p in ps}
    points = list(cd.iter_points())
    dict_pts = {(p["deviceId"], p["paramCode"]) for p in points}
    invalid = {(p["deviceId"], p["paramCode"]) for p in points
               if p.get("valueMode") == "all_invalid"}
    expect = dict_pts - invalid
    missing, extra = expect - got, got - expect
    if extra & invalid:
        # 全无效点位出现在库里，说明拒收没生效
        return _ck("C05", "series 覆盖（应有 vs 实有）", FAIL,
                   f"全无效点位竟有数据：{sorted(extra & invalid)}",
                   f"{len(expect)} series", "核查 ingest 的 invalidValues 过滤")
    if missing or extra:
        return _ck("C05", "series 覆盖（应有 vs 实有）", FAIL,
                   f"缺 {len(missing)} 多 {len(extra)}：缺{sorted(missing)[:3]}",
                   f"{len(expect)} series")
    return _ck("C05", "series 覆盖（应有 vs 实有）", PASS,
               f"{len(got)} series（另 {len(invalid)} 个全无效点位已正确拒收）",
               f"{len(expect)} series")


def check_timebox(cl) -> Dict[str, Any]:
    st = cd.summary()["timeRange"]
    got = db.time_bounds(cl)
    exp_first, exp_last = st.get("minLocal"), st.get("maxLocal")
    span_h = got.get("spanHours")
    level = PASS
    note = ""
    if span_h is None:
        return _ck("C06", "时间范围与跨度", FAIL, "查不到首末时间", f"{exp_first} → {exp_last}")
    if abs((span_h or 0) - 24) > 1:
        level = WARN
        note = "跨度不是 24h，数据可能不完整"
    return _ck("C06", "时间范围与跨度", level,
               f"{got['first']} → {got['last']}（{span_h}h）",
               f"{exp_first} → {exp_last}（24h）", note)


def check_hours(cl, start=None, stop=None) -> Dict[str, Any]:
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    # 注意：distinct 之后 `_value` 是 time 类型，`count()` 不支持聚合 time 列，
    # 所以这里只取出去重后的窗口起点，在 Python 侧数个数。
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.measurement}" '
        'and r._field == "paramValue") '
        '|> group(columns: ["deviceId", "paramCode"]) '
        '|> aggregateWindow(every: 1h, fn: count, createEmpty: false, timeSrc: "_start") '
        '|> keep(columns: ["_time"]) |> group() |> distinct(column: "_time")'
    )
    hours = len(db.query_records(cl, flux))
    level = PASS if hours >= 24 else (WARN if hours >= 20 else FAIL)
    return _ck("C07", "逐小时覆盖", level, f"{hours} 个非空小时桶", "24",
               "" if hours >= 24 else "有整小时无数据，注意排除停机与采集中断")


def check_coverage(cl) -> Dict[str, Any]:
    """逐 series 行数对账：库内实测 vs 字典应有（count - invalidRows）。

    为什么不用「时长 ÷ 采样间隔」推算理论值：现场采样是**非均匀**的
    （值变化才上报）。同一批数据里 ``RE_S_I_A`` 名义 p50=3s，24h 只有 6,019 点
    （理论 28,800，比值 20.9%），而 ``B_AXIS_LOAD`` 比值 99.8%——比值能跨
    21%~100%，用 90% 当线会把 7 条完全正常的 series 全判成丢数据。
    行数对账是**精确**的，能真正抓出入库丢数据；
    采样均匀性属于另一件事，交给 ``coverage_check.py`` 描述。
    """
    cfg = (dq_cfg().get("coverage") or {})
    min_ratio = float(cfg.get("min_ratio") or 0.9)
    warn_ratio = float(cfg.get("warn_ratio") or 0.95)
    matrix = db.device_point_matrix(cl)
    got = {(d, p): n for d, ps in matrix.items() for p, n in ps.items()}
    total_exp = total_got = 0
    problems: List[str] = []
    for pt in cd.iter_points():
        key = (pt["deviceId"], pt["paramCode"])
        s = pt.get("stats") or {}
        exp = int(s.get("count") or 0) - int(pt.get("invalidRows") or 0)
        act = int(got.get(key, 0))
        total_exp += max(0, exp)
        total_got += act
        if act != exp:
            ratio = act / exp if exp else (1.0 if act == 0 else 99.0)
            if ratio < min_ratio:
                problems.append(f"{key[1]} {act}/{exp}={ratio:.0%}")
    if problems:
        return _ck("C08", "逐 series 行数对账", FAIL,
                   f"{len(problems)} 个点位严重缺失：{', '.join(problems[:4])}",
                   "每个点位实测行数 = 字典 count - invalidRows",
                   "入库丢数据，下游分析前必须重放并核对")
    if total_got != total_exp:
        return _ck("C08", "逐 series 行数对账", WARN,
                   f"合计 {total_got} / {total_exp}（差 {total_got - total_exp:+d}）",
                   f"合计 {total_exp}", f"允许 < {warn_ratio:.0%} 的零星偏差")
    return _ck("C08", "逐 series 行数对账", PASS,
               f"{len(got)} 条 series 合计 {total_got} 行，与字典一致",
               f"合计 {total_exp}")


def check_lag(cl, start=None, stop=None) -> Dict[str, Any]:
    cfg = dq_cfg().get("arrive_lag") or {}
    p95_warn = int(cfg.get("p95_warn_ms") or 5000)
    max_fail = int(cfg.get("max_fail_ms") or 60000)
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    # arriveLagMs 是 integer，quantile 不接受 int 列，必须先 toFloat()
    base = (f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
            f'|> filter(fn: (r) => r._measurement == "{st.measurement}" '
            'and r._field == "arriveLagMs") '
            '|> toFloat() ')
    p95 = db.scalar(cl, base + '|> group(columns: ["deviceId", "paramCode"]) '
                              '|> quantile(q: 0.95, method: "estimate_tdigest") '
                              '|> group() |> max() |> keep(columns: ["_value"])')
    mx = db.scalar(cl, base + '|> group() |> max() |> keep(columns: ["_value"])')
    if p95 is None:
        return _ck("C09", "采集延迟 arriveLagMs", SKIP, "无数据", "—")
    p95, mx = float(p95), float(mx or 0)
    if mx > max_fail:
        level, hint = WARN, f"存在单点延迟 > {max_fail/1000:.0f}s，属迟到数据"
    elif p95 > p95_warn:
        level, hint = WARN, f"p95 > {p95_warn/1000:.0f}s，采集链路偏慢"
    else:
        level, hint = PASS, ""
    return _ck("C09", "采集延迟 arriveLagMs", level,
               f"p95={p95:.0f}ms max={mx:.0f}ms",
               f"p95≤{p95_warn}ms max≤{max_fail}ms", hint)


def check_reject(cl, start=None, stop=None) -> Dict[str, Any]:
    cfg = dq_cfg().get("reject_ratio") or {}
    known = set((dq_cfg().get("known_rejects") or {}).get("points") or [])
    warn_r = float(cfg.get("warn") or 0.02)
    fail_r = float(cfg.get("fail") or 0.05)
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    # 按 paramCode 统计拒收行，扣掉已知的上游未接信号点位
    flux = (f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
            f'|> filter(fn: (r) => r._measurement == "{st.reject_measurement}" '
            'and r._field == "rawValue") '
            '|> group(columns: ["paramCode"]) |> count() '
            '|> keep(columns: ["paramCode", "_value"])')
    per_point = {str(r.get("paramCode")): int(r.get("_value") or 0)
                 for r in db.query_records(cl, flux)}
    total_rej = sum(per_point.values())
    known_rej = sum(v for k, v in per_point.items() if k in known)
    main = db.count_rows(cl=cl, start=start, stop=stop)
    ratio_all = (total_rej / (total_rej + main)) if (total_rej + main) else 0.0
    ratio_net = ((total_rej - known_rej) / (total_rej + main)) if (total_rej + main) else 0.0
    hint = (f"已知 3 个上游未接信号点位（{', '.join(sorted(known))}）贡献 "
            f"{known_rej} 行，扣除后净拒收率 {ratio_net:.2%}")
    if ratio_net >= fail_r:
        level = FAIL
    elif ratio_net >= warn_r:
        level = WARN
    else:
        level = PASS
    return _ck("C10", "拒收率（扣除已知点位）", level,
               f"总 {total_rej} 行 = {ratio_all:.2%}；净 {ratio_net:.2%}",
               f"净 < {warn_r:.0%}（≥{fail_r:.0%} 判 FAIL）", hint)


def check_rollup(cl) -> Dict[str, Any]:
    """C11：1 分钟降采样表是否与「计划里那几条 series」完全一致。

    判据来自 ``tmp/downsample_plan.json``（``create_downsample_tasks.py`` 生成）
    的 ``tasks[*].points``，**不是**拍脑袋的「行数要占原始表一半」。

    踩过的坑：早先写成 ``if rows < raw * 0.5: WARN``。降采样表天生只有原始表
    的 ~11%（12,942 / 208,527），这条规则必然永远 WARN，等于没有判据。
    真正会出事的是 **表里混进了计划外的 series**——比如任务白名单改过之后，
    旧回补留下的行还躺在里面，分析时会被一起算进去（本项目实测残留过
    960 行 ``PW_V_MA_I``，已用 ``delete_data.py`` 清掉）。
    """
    import json

    from cc_paths import paths as _paths

    st = db.influx_settings()
    rb = f"{st.bucket}_1m"
    rm = f"{st.measurement}_1m"
    plan_file = _paths().tmp / "downsample_plan.json"

    try:
        info = db.time_bounds(cl, bucket=rb, measurement=rm, field="paramMean")
    except Exception as exc:  # noqa: BLE001
        return _ck("C11", "1 分钟降采样", WARN, f"读取失败：{exc}", "可查询")
    if not info.get("rows"):
        return _ck("C11", "1 分钟降采样", WARN, "降采样桶为空", "有数据",
                   "检查 cc_diecast_rollup_1m_mean 任务是否 active，"
                   "必要时 create_downsample_tasks.py --apply 回补历史")

    series = db.list_series(cl, rb, rm, field="paramMean")
    actual = {(s["deviceId"], s["paramCode"]) for s in series}
    rows = int(info["rows"])
    span = f"{info['first']} → {info['last']}（{info.get('spanHours')}h）"
    observed = f"{rows} 行 / {len(actual)} series / {span}"

    if not plan_file.exists():
        return _ck("C11", "1 分钟降采样", WARN, observed, "计划可核对",
                   f"缺少 {plan_file}，无法核对白名单；先跑 "
                   f"create_downsample_tasks.py --list")
    try:
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        planned = {(p["deviceId"], p["paramCode"])
                   for t in plan.get("tasks") or []
                   for p in t.get("points") or []}
    except Exception as exc:  # noqa: BLE001
        return _ck("C11", "1 分钟降采样", WARN, observed, "计划可核对",
                   f"计划文件解析失败：{exc}")

    extra = sorted(actual - planned)
    missing = sorted(planned - actual)
    if extra:
        names = ", ".join(f"{d}|{p}" for d, p in extra[:6])
        return _ck("C11", "1 分钟降采样", FAIL,
                   f"{observed}；计划外 {len(extra)} 条：{names}",
                   f"只允许计划内 {len(planned)} 条 series",
                   "旧白名单回补的残留行会污染分析：用 "
                   "cc-influxdb-skill/scripts/delete_data.py "
                   "--bucket <bucket>_1m --measurement <m>_1m --param <P> "
                   "--start ... --stop ... --yes 清掉")
    if missing:
        names = ", ".join(f"{d}|{p}" for d, p in missing[:6])
        return _ck("C11", "1 分钟降采样", WARN,
                   f"{observed}；计划内缺 {len(missing)} 条：{names}",
                   f"计划 {len(planned)} 条 series 都应有数据",
                   "缺的那几条多半是该时段没有高频采样，或回补区间没覆盖到")
    raw = db.count_rows(cl=cl)
    ratio = (rows / raw * 100.0) if raw else 0.0
    return _ck("C11", "1 分钟降采样", PASS, observed,
               f"与计划一致（{len(planned)} 条 series）",
               f"压缩到原始表的 {ratio:.1f}%；低采样点位仍走原始表 agg --window")


def check_freeze(cl) -> Dict[str, Any]:
    """C13：冻结前缀（寄存器长时间不刷新）。

    只看**开头**的恒定段：中后段长时间恒定通常是设备待机/倍率保持，
    属于工艺事实而不是采集问题。若多条 series 的冻结前缀在同一时刻结束，
    说明是采集链路整体停摆，下游必须裁掉这段再统计。
    """
    import cc_stats as st

    cfg = dq_cfg().get("freeze") or {}
    min_sec = float(cfg.get("min_run_sec", 1800))
    min_n = int(cfg.get("min_run_samples", 30))
    tol_ms = float(cfg.get("sync_tolerance_sec", 300)) * 1000.0

    scoped = [p for p in cd.iter_points()
              if str(p.get("valueMode") or "") != "constant"
              and int((p.get("stats") or {}).get("count") or 0) >= min_n]
    if not scoped:
        return _ck("C13", "冻结前缀（寄存器不刷新）", SKIP, "无可判定 series", "—")

    devices = sorted({p["deviceId"] for p in scoped})
    params = sorted({p["paramCode"] for p in scoped})
    try:
        many = db.fetch_many(None, None, devices=devices, params=params, cl=cl)
    except Exception as exc:  # noqa: BLE001
        return _ck("C13", "冻结前缀（寄存器不刷新）", SKIP,
                   f"读取失败：{type(exc).__name__}", "可查询")

    frozen = []
    for p in scoped:
        key = (p["deviceId"], p["paramCode"])
        pairs = many.get(key) or []
        if len(pairs) < min_n:
            continue
        kept, info = st.trim_leading_frozen(pairs, min_run_sec=min_sec)
        if info.get("trimmed"):
            frozen.append({"deviceId": key[0], "paramCode": key[1],
                           "n": info["n"], "spanSec": info["spanSec"],
                           "value": info["value"], "cutMs": info["cutMs"]})

    if not frozen:
        return _ck("C13", "冻结前缀（寄存器不刷新）", PASS,
                   f"{len(scoped)} 条 series 均无常量前缀", "无常量前缀")

    import datetime as _dt

    def _hms(ms: int) -> str:
        return _dt.datetime.utcfromtimestamp(ms / 1000 + 8 * 3600).strftime("%H:%M:%S")

    frozen.sort(key=lambda f: f["cutMs"])
    clusters: List[List[Dict[str, Any]]] = []
    for f in frozen:
        if clusters and f["cutMs"] - clusters[-1][-1]["cutMs"] <= tol_ms:
            clusters[-1].append(f)
        else:
            clusters.append([f])
    clusters.sort(key=len, reverse=True)
    top = clusters[0]
    worst = max(frozen, key=lambda f: f["spanSec"])
    devs = sorted({f["deviceId"] for f in top})
    if top[-1]["cutMs"] - top[0]["cutMs"] <= 60_000:
        when = _hms(top[0]["cutMs"])
    else:
        when = f"{_hms(top[0]['cutMs'])}–{_hms(top[-1]['cutMs'])}"
    detail = (f"{len(frozen)}/{len(scoped)} 条 series 存在冻结前缀；"
              f"最大同批 {len(top)} 条在 {when} 解冻"
              f"（{', '.join(devs)}，缺失 ≈{max(f['spanSec'] for f in top) / 3600:.2f} h）；"
              f"单条最长 {worst['paramCode']} {worst['spanSec'] / 3600:.2f} h")
    if len(top) >= 2:
        return _ck("C13", "冻结前缀（寄存器不刷新）", WARN,
                   detail + " → 采集链路整体停摆",
                   "无冻结前缀",
                   "统计前必须裁掉该前缀（cc_stats.trim_leading_frozen，"
                   "rca_diagnose / cycle_report 已内置），否则均值、相关系数与"
                   "样本量全部失真")
    return _ck("C13", "冻结前缀（寄存器不刷新）", WARN, detail, "无冻结前缀",
               "统计前裁掉该前缀")


def check_caliber() -> Dict[str, Any]:
    s = cd.summary()
    p = s.get("pending") or {}
    total = int(s.get("pointCount") or 0)
    unit, lim, mean = (p.get("unit") or 0), (p.get("limits") or 0), (p.get("meaningUnconfirmed") or 0)
    return _ck("C12", "口径缺口（单位/规范限/含义）", INFO,
               f"单位未确认 {unit}/{total}，规范限缺失 {lim}/{total}，含义未确认 {mean}/{total}",
               "由现场 MES 补齐",
               "缺口存在时：禁止出现单位符号、禁止判超标、禁止算 Cpk")


CHECKS = [check_connect, check_schema, check_reserved, check_reconcile, check_series,
          check_timebox, check_hours, check_coverage, check_lag, check_reject,
          check_freeze, check_rollup]


# ---------------------------------------------------------------------------
def run(cl, *, start: Optional[str] = None, stop: Optional[str] = None,
        only: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """依次执行全部检查，返回结果列表。单项异常不会中断整体。"""
    out: List[Dict[str, Any]] = []
    for fn in CHECKS:
        import inspect
        kwargs: Dict[str, Any] = {}
        params = inspect.signature(fn).parameters
        if "start" in params:
            kwargs["start"] = start
            kwargs["stop"] = stop
        try:
            out.append(fn(cl, **kwargs))
        except Exception as exc:  # noqa: BLE001
            out.append(_ck(fn.__name__, fn.__name__, FAIL,
                           f"检查本身异常：{type(exc).__name__}: {exc}", "正常执行"))
    out.append(check_caliber())
    if only:
        keep = {str(x).upper() for x in only}
        out = [c for c in out if str(c["id"]).upper() in keep]
    return out


def summary_line(checks: Sequence[Dict[str, Any]]) -> str:
    from collections import Counter
    cnt = Counter(c["level"] for c in checks)
    return " | ".join(f"{k} {cnt.get(k, 0)}" for k in (FAIL, WARN, PASS, INFO, SKIP)
                      if cnt.get(k, 0))
