# -*- coding: utf-8 -*-
"""jac-tightening-tool :: 拧紧枪与拧紧程序的横向体检。

真源
----
ToolsNet（Atlas Copco，SQL Server，schema ``ACDC``）。所有数字都来自
``services/tightening.py``（与前端「拧紧质量分析」页面同源），本脚本只做
**横截面组织**：多枪并排、Program 限值覆盖、短板排序。

为什么单独开一个技能
--------------------
``jac-tightening-spc`` 回答「这把枪这段时间稳不稳」，本技能回答
「这么多枪里先修哪个 / 为什么这把枪总 NOK / 程序限值配没配」。
两者的取数口径必须一致，所以共用同一个服务层，不另写 SQL 统计。

子命令
------
    stats      [--metric] [--serial ...] [--top] [--hours|--start/--end]
    compare    --serial A [--serial B ...] [--metric] [区间]
    programs   --serial SERIAL [区间]
    gap        [--metric] [--cpk-threshold] [--nok-rate-threshold] [区间]
    check
"""
from __future__ import annotations

import argparse
import pathlib
import sys
from typing import Any

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import jac_cli  # noqa: E402
import jac_ops  # noqa: E402

from core.api_errors import ApiError  # noqa: E402
from services import tightening as tw  # noqa: E402

DESCRIPTION = "拧紧枪与拧紧程序横向体检（ToolsNet / ACDC）"

METRIC_CHOICES = ["torque", "angle", "rundown"]

#: 样本量下限：低于它 Cpk 只能当参考（置信区间宽到没意义）。
MIN_N_FOR_RANKING = 30

#: 扭矩均值 / Tool.MaxTorque 超过这个比例视为「工艺窗口已贴到物理上限」。
HEADROOM_WARN_RATIO = 0.8

CAVEATS = [
    "时间窗以 MAX(ResultDateTime) 为锚点，不是本机当前时间",
    "合格判定取 ResultStatusType.LanguageConstant，数字 ID 没有业务语义",
    "ProgramParameter 可能是随机种子（角度限宽 7.96~592 这类），"
    "被合理性校验拒绝后回落到指标级配置，请看 program.plausible",
    "Tool.MaxTorque 是物理额定上限，不是规格上限",
    f"n < {MIN_N_FOR_RANKING} 的枪不参与能力排名",
]


def _win(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "start": getattr(args, "start", None),
        "end": getattr(args, "end", None),
        "hours": getattr(args, "hours", None),
    }


def _metric(args: argparse.Namespace, *, default: str = "torque") -> str:
    value = getattr(args, "metric", None) or default
    return "torque" if value == "all" else value


def _range_span(args: argparse.Namespace) -> dict[str, Any]:
    return tw.resolve_range(getattr(args, "start", None),
                            getattr(args, "end", None),
                            getattr(args, "hours", None))


def _index_of(item: dict[str, Any]) -> float | None:
    cap = item.get("capability") or {}
    value = cap.get("index")
    return None if value is None else float(value)


# ============================================================
# stats
# ============================================================
def _stats(args: argparse.Namespace) -> dict[str, Any]:
    serials = [s.strip() for s in (getattr(args, "serial", None) or []) if s.strip()]
    # 传了 --serial 就把扫描范围拉到上限，否则目标枪可能压根不在 top-N 里，
    # 用户会看到"查不到"而不是"样本不足"，这是两回事。
    top = 200 if serials else getattr(args, "top", None)
    data = tw.stats(
        metric=getattr(args, "metric", None),
        top=top,
        status="all",
        **_win(args),
    )
    items = data.get("tools") or []
    if serials:
        wanted = {s.upper() for s in serials}
        hit = [it for it in items if str(it.get("serial", "")).upper() in wanted]
        seen = {str(it.get("serial", "")).upper() for it in hit}
        data["requestedSerials"] = serials
        data["missingSerials"] = sorted(wanted - seen)
        data["scope"] = "filtered"
        items = hit
        data["tools"] = items
    for it in items:
        it["rankable"] = int(it.get("n") or 0) >= MIN_N_FOR_RANKING
        it["headroomRatio"] = _headroom(it)
    data["minNForRanking"] = MIN_N_FOR_RANKING
    data["ranked"] = sorted(
        [it for it in items if it["rankable"] and _index_of(it) is not None],
        key=lambda it: _index_of(it) or 0.0,
    )
    data["unrankable"] = [
        {"serial": it["serial"], "n": it.get("n"),
         "why": f"n < {MIN_N_FOR_RANKING}，Cpk 只能当参考"}
        for it in items if not it["rankable"]
    ]
    data["caveats"] = CAVEATS
    return jac_cli.ok(data)


def _headroom(item: dict[str, Any]) -> float | None:
    """扭矩均值 / 枪额定扭矩。只有扭矩指标才有物理意义。"""
    max_torque = item.get("maxTorque")
    mean = (item.get("stats") or {}).get("mean")
    if not max_torque or mean is None:
        return None
    try:
        return round(float(mean) / float(max_torque), 4)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


# ============================================================
# compare
# ============================================================
def _compare(args: argparse.Namespace) -> dict[str, Any]:
    serials = [s for s in (getattr(args, "serial", None) or []) if s]
    if len(serials) < 2:
        return jac_cli.fail(
            "compare 至少需要两把枪",
            kind="bad_input",
            hint="写法：--serial C6460834 --serial A6550165（可重复多次）",
        )
    metric = _metric(args)
    pool = tw.stats(metric=metric, top=200, status="all", **_win(args))
    by_serial = {it["serial"]: it for it in (pool.get("tools") or [])}
    span = _range_span(args)

    rows: list[dict[str, Any]] = []
    missing: list[str] = []
    for serial in serials:
        it = by_serial.get(serial)
        if not it:
            missing.append(serial)
            continue
        limits = tw.limits_of(serial, metric, span["start"], span["end"],
                              mean=(it.get("stats") or {}).get("mean"),
                              sd_within=(it.get("stats") or {}).get("sdWithin"))
        prog = limits.get("program") or {}
        rows.append({
            "serial": serial,
            "name": it.get("name"),
            "n": it.get("n"),
            "nOk": it.get("nOk"),
            "nNok": it.get("nNok"),
            "nokRate": it.get("nokRate"),
            "mean": (it.get("stats") or {}).get("mean"),
            "sd": (it.get("stats") or {}).get("sd"),
            "sdWithin": (it.get("stats") or {}).get("sdWithin"),
            "min": (it.get("stats") or {}).get("min"),
            "max": (it.get("stats") or {}).get("max"),
            "capability": it.get("capability"),
            "rankable": int(it.get("n") or 0) >= MIN_N_FOR_RANKING,
            "maxTorque": it.get("maxTorque"),
            "headroomRatio": _headroom(it),
            "limits": {"lsl": limits.get("lsl"), "usl": limits.get("usl"),
                       "target": limits.get("target"),
                       "source": limits.get("source"),
                       "programCoverage": prog.get("coverage"),
                       "programPlausible": prog.get("plausible")},
        })

    ranked = sorted([r for r in rows if r["rankable"] and _index_of(r) is not None],
                    key=lambda r: _index_of(r) or 0.0)
    payload = {
        "metric": metric,
        "range": span,
        "tools": rows,
        "missing": missing,
        "worst": ranked[0]["serial"] if ranked else None,
        "best": ranked[-1]["serial"] if ranked else None,
        "deltas": _deltas(rows),
        "caveats": CAVEATS,
    }
    return jac_cli.ok(payload)


def _deltas(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """两两均值差（多重比较时只给相邻最强的两把，避免 O(n²) 噪音）。"""
    usable = [r for r in rows if _index_of(r) is not None and r["rankable"]]
    if len(usable) < 2:
        return {}
    ordered = sorted(usable, key=lambda r: _index_of(r) or 0.0)
    low, high = ordered[0], ordered[-1]
    mean_low, mean_high = low.get("mean"), high.get("mean")
    diff = None
    if mean_low is not None and mean_high is not None:
        diff = round(float(mean_high) - float(mean_low), 4)
    return {
        "cpkGap": None if _index_of(high) is None or _index_of(low) is None
        else round((_index_of(high) or 0) - (_index_of(low) or 0), 4),
        "meanDiff": diff,
        "between": [low["serial"], high["serial"]],
        "note": "只比较组内/整体 σ 更保守的 index；均值差要看方向是否与规格窗口一致",
    }


# ============================================================
# programs
# ============================================================
def _programs(args: argparse.Namespace) -> dict[str, Any]:
    serial = (getattr(args, "serial", None) or [None])[0]
    if not serial:
        return jac_cli.fail("programs 需要 --serial",
                            kind="bad_input",
                            hint="枪序列号见 jac-tightening-spc 的 filters 子命令")
    span = _range_span(args)
    blocks: dict[str, Any] = {}
    for metric in METRIC_CHOICES:
        resolved = tw.limits_of(serial, metric, span["start"], span["end"])
        prog = resolved.get("program") or {}
        blocks[metric] = {
            "source": resolved.get("source"),
            "lsl": resolved.get("lsl"),
            "usl": resolved.get("usl"),
            "target": resolved.get("target"),
            "program": prog,
        }
    gaps = [
        {"metric": m, "why": b["program"].get("note") or "窗口内 Program 未配置该指标限值"}
        for m, b in blocks.items()
        if not (b["program"] or {}).get("plausible")
    ]
    return jac_cli.ok({
        "serial": serial,
        "range": span,
        "metrics": blocks,
        "gaps": gaps,
        "readingGuide": [
            "program.coverage < 1：部分结果所属 Program 没配该指标限值，"
            "限值来自指标级配置",
            "program.plausible = false：Program 限值被合理性校验拒绝（限宽离谱），"
            "已回落到下一级，报结论时必须说明",
            "lsl/usl 全为 null：四级回落到底也没限值，此时**不能**给出超差率结论",
        ],
        "caveats": CAVEATS,
    })


# ============================================================
# gap
# ============================================================
def _gap(args: argparse.Namespace) -> dict[str, Any]:
    metric = _metric(args)
    cpk_threshold = float(getattr(args, "cpk_threshold", None) or 1.33)
    nok_threshold = float(getattr(args, "nok_rate_threshold", None) or 0.05)
    pool = tw.stats(metric=metric, top=getattr(args, "top", None), status="all",
                    **_win(args))
    items = pool.get("tools") or []
    span = _range_span(args)

    findings: list[dict[str, Any]] = []
    for it in items:
        serial = it.get("serial")
        n = int(it.get("n") or 0)
        index = _index_of(it)
        nok_rate = it.get("nokRate")
        headroom = _headroom(it) if metric == "torque" else None
        flags: list[dict[str, Any]] = []
        if n < MIN_N_FOR_RANKING:
            flags.append({"kind": "low_sample", "value": n,
                          "why": f"n < {MIN_N_FOR_RANKING}，能力结论只当参考"})
        if index is not None and index < cpk_threshold:
            flags.append({"kind": "low_cpk", "value": index,
                          "why": f"Cpk {index} < {cpk_threshold}"})
        if nok_rate is not None and float(nok_rate) > nok_threshold:
            flags.append({"kind": "high_nok", "value": nok_rate,
                          "why": f"不合格率 {nok_rate} > {nok_threshold}"})
        if headroom is not None and headroom > HEADROOM_WARN_RATIO:
            flags.append({"kind": "torque_headroom", "value": headroom,
                          "why": f"扭矩均值已达额定 {headroom * 100:.0f}%，"
                                 "工艺窗口贴到物理上限"})
        if flags:
            findings.append({"serial": serial, "name": it.get("name"), "n": n,
                             "nokRate": nok_rate, "cpk": index,
                             "headroomRatio": headroom, "flags": flags})

    # 只对最严重的几把枪去查 Program 限值覆盖（一次 limits_of 是三张表联查，
    # 全枪跑会打满数据库；前 5 把足够回答"先修哪个"）
    check_n = max(1, min(int(getattr(args, "program_check", None) or 5), 20))
    ordered = sorted(
        findings,
        key=lambda f: (f["cpk"] if f["cpk"] is not None else 9.9,
                       -(f["nokRate"] or 0)),
    )
    for f in ordered[:check_n]:
        resolved = tw.limits_of(f["serial"], metric, span["start"], span["end"])
        prog = resolved.get("program") or {}
        f["limits"] = {"source": resolved.get("source"),
                       "lsl": resolved.get("lsl"), "usl": resolved.get("usl"),
                       "programCoverage": prog.get("coverage"),
                       "programPlausible": prog.get("plausible"),
                       "programNote": prog.get("note")}
        if not prog.get("plausible"):
            f["flags"].append({"kind": "program_limit_gap",
                               "value": prog.get("coverage"),
                               "why": prog.get("note")
                               or "窗口内 Program 未配置该指标限值"})

    severity = {
        "program_limit_gap": 0, "low_cpk": 1, "high_nok": 2,
        "torque_headroom": 3, "low_sample": 4,
    }
    ordered.sort(key=lambda f: min(severity.get(x["kind"], 9)
                                   for x in f["flags"]))
    return jac_cli.ok({
        "metric": metric,
        "range": span,
        "thresholds": {"cpk": cpk_threshold, "nokRate": nok_threshold,
                       "headroomRatio": HEADROOM_WARN_RATIO,
                       "minN": MIN_N_FOR_RANKING},
        "toolCount": len(items),
        "flaggedCount": len(findings),
        "findings": ordered,
        "programChecked": min(check_n, len(findings)),
        "fix_priority": [
            "① program_limit_gap —— 限值本身没配/不可信，先修数据再看能力",
            "② low_cpk —— 过程能力不足，看分布是偏移（Cpk<Cp）还是离散",
            "③ high_nok —— 合格率低，去 detail 子命令看具体超差行",
            "④ torque_headroom —— 工艺窗口贴到物理上限，可能需要换枪型",
            "⑤ low_sample —— 样本不够，先放宽时间窗再下结论",
        ],
        "caveats": CAVEATS,
    })


def _safe_archive(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return {"unavailable": f"{type(exc).__name__}: {exc}"}


def _alerts(args: argparse.Namespace) -> dict[str, Any]:
    items = jac_ops.tightening_alerts(
        status=getattr(args, "status", None), serial=getattr(args, "serial", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or 50), 300)),
    )
    return jac_cli.ok({
        "summary": jac_ops.tightening_alert_summary(),
        "items": items, "n": len(items),
        "caveats": CAVEATS + [
            "异常事件/根因缓存/预警工单位于归档库 jac_paint_agent；本子命令只读",
            "只读统计；不触发异常扫描、不重算根因、不写工单",
        ],
    })


# ============================================================
# check
# ============================================================
def _check(_args: argparse.Namespace) -> dict[str, Any]:
    win = tw.data_window()
    flt = tw.filters()
    tools = flt.get("tools") or []
    if not tools:
        return jac_cli.fail(
            "ToolsNet 连上了但 Tool 清单为空",
            kind="empty_store",
            hint="确认 ACDC.Tool 与 ACDC.ResultToTool 是否有数据",
        )
    return jac_cli.ok({
        "source": "ToolsNet (Atlas Copco, SQL Server, schema ACDC)",
        "dataWindow": win,
        "toolCount": len(tools),
        "thresholds": {"cpk": 1.33, "nokRate": 0.05,
                       "headroomRatio": HEADROOM_WARN_RATIO,
                       "minN": MIN_N_FOR_RANKING},
        "capabilityApi": "services.tightening.stats / limits_of",
        "archiveOps": {
            "alerts": _safe_archive(lambda: jac_ops.tightening_alert_summary()),
            "note": "拧紧异常事件/根因缓存/预警工单查询见 jac-tightening-spc 的 alerts/rootcause/correlations 或 jac-warning-ops --domain tightening",
        },
        "caveats": CAVEATS,
    })


# ============================================================
# 入口
# ============================================================
def _add_range(sp: argparse.ArgumentParser) -> None:
    """区间参数（``--days`` 由 ``common_parent()`` 提供）。"""
    sp.add_argument("--hours", type=int, default=None,
                    help="最近 N 小时（以 MAX(ResultDateTime) 为锚点）")
    sp.add_argument("--start", default=None, help="区间起点 YYYY-MM-DD[THH:MM:SS]")
    sp.add_argument("--end", default=None, help="区间终点 YYYY-MM-DD[THH:MM:SS]")


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser(DESCRIPTION, with_common=False)
    sub = ap.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("stats", parents=[jac_cli.common_parent()],
                        help="全车间按枪汇总与能力排名")
    sp.add_argument("--metric", default="torque",
                    choices=["torque", "angle", "rundown", "all"])
    sp.add_argument("--serial", action="append", default=None,
                    help="只统计指定枪序列号（可重复多次）")
    sp.add_argument("--top", type=int, default=None, help="只看前 N 把枪（≤200）")
    _add_range(sp)
    sp.set_defaults(func=_stats)

    sp = sub.add_parser("compare", parents=[jac_cli.common_parent()],
                        help="多枪并排比较（--serial 可重复）")
    sp.add_argument("--serial", action="append", default=None,
                    help="枪序列号，可重复多次")
    sp.add_argument("--metric", default="torque",
                    choices=["torque", "angle", "rundown", "all"])
    _add_range(sp)
    sp.set_defaults(func=_compare)

    sp = sub.add_parser("programs", parents=[jac_cli.common_parent()],
                        help="Program 限值覆盖率与合理性")
    sp.add_argument("--serial", action="append", default=None,
                    help="枪序列号（取第一个）")
    _add_range(sp)
    sp.set_defaults(func=_programs)

    sp = sub.add_parser("gap", parents=[jac_cli.common_parent()],
                        help="短板清单与修复优先级")
    sp.add_argument("--metric", default="torque",
                    choices=["torque", "angle", "rundown", "all"])
    sp.add_argument("--cpk-threshold", dest="cpk_threshold", type=float,
                    default=1.33, help="Cpk 预警阈值（默认 1.33）")
    sp.add_argument("--nok-rate-threshold", dest="nok_rate_threshold",
                    type=float, default=0.05, help="不合格率预警阈值（默认 0.05）")
    sp.add_argument("--program-check", dest="program_check", type=int, default=5,
                    help="对最严重的前 N 把枪追查 Program 限值（≤20）")
    sp.add_argument("--top", type=int, default=None, help="只看前 N 把枪（≤200）")
    _add_range(sp)
    sp.set_defaults(func=_gap)

    sp = sub.add_parser("alerts", parents=[jac_cli.common_parent()],
                        help="拧紧异常事件（归档库只读统计）")
    sp.add_argument("--status", default=None, help="active / recovered")
    sp.add_argument("--serial", default=None, help="枪序列号")
    sp.set_defaults(func=_alerts)

    sp = sub.add_parser("check", parents=[jac_cli.common_parent()],
                        help="连通性与阈值自检")
    sp.set_defaults(func=_check)
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    func = getattr(args, "func", None)
    if func is None:  # pragma: no cover
        return jac_cli.fail("缺少子命令", kind="bad_input",
                            hint="可用：stats / compare / programs / gap / alerts / check")
    if getattr(args, "days", None) and not getattr(args, "hours", None) \
            and not getattr(args, "start", None):
        args.hours = int(args.days) * 24
    try:
        return func(args)
    except ApiError as exc:
        return jac_cli.fail(exc.message, kind=exc.symbol.lower(),
                            hint=exc.hint or "", code=exc.code)
    except ValueError as exc:
        return jac_cli.fail(str(exc), kind="bad_input",
                            hint="检查 --serial / --metric / 时间格式")


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
