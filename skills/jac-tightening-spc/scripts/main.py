# -*- coding: utf-8 -*-
"""jac-tightening-spc :: 拧紧扭矩/角度实时曲线与过程能力分析。

真源
----
ToolsNet（Atlas Copco，SQL Server，schema ``ACDC``）：
``Result`` / ``ResultTightening`` / ``ResultToTool`` / ``Tool`` 四表联查。

**口径与前端「拧紧质量分析」页面完全共用** ``services/tightening.py``：本脚本
不重新实现统计，只把同一批函数搬到技能入口。这样模型算出来的数字与页面上
看到的数字永远一致——两边各自实现一套 Cpk 是本项目最容易埋的坑。

设计要点
--------
* 时间锚点是 ``MAX(ResultDateTime)``，不是本机 ``now()``（生产库数据排到 2026-12）；
* 规格限四级回落（Program → 指标配置 → Tool.MaxTorque → 无），永不 ±3σ 反推；
* 合格判定只认 ``ResultStatusType.LanguageConstant``，不认数字 ID；
* 采样被 ``maxRawRows`` 截断时如实透传 ``truncated`` 并把能力结论标
  ``provisional``，绝不把截断样本当成整窗结论。

子命令
------
    filters                                   枪清单 / 指标 / 粒度 / 时间锚点
    series     [--serial] [--metric] [--hours|--start/--end] [--bucket] [--status]
    capability [--serial] [--metric] [...]
    chart      [--serial] [--metric] [...]
    stats      [--metric] [--top] [--hours|--start/--end]
    detail     [--serial] [--metric] [--page] [--page-size] [...]
    check                                     连通性与配置自检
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

DESCRIPTION = "拧紧扭矩/角度实时曲线与过程能力分析（ToolsNet / ACDC）"

#: 报结论时必须一起转述的口径说明。放在返回里而不是文档里——
#: 模型读返回，不读文档。
CAVEATS = [
    "时间窗以 MAX(ResultDateTime) 为锚点，不是本机当前时间",
    "合格判定取 ResultStatusType.LanguageConstant，数字 ID 没有业务语义",
    "规格限按 Program 限值 → 指标配置 → Tool.MaxTorque 四级回落，"
    "不会用 ±3σ 反推；报结论时请带上 limits.source",
    "status 保持 all：本库状态随机分布，按 ok 过滤会让九成样本消失",
]


def _win(args: argparse.Namespace) -> dict[str, Any]:
    """统一的区间三参数。``--hours`` 与 ``--start/--end`` 二选一。"""
    return {
        "start": getattr(args, "start", None),
        "end": getattr(args, "end", None),
        "hours": getattr(args, "hours", None),
    }


def _common(args: argparse.Namespace) -> dict[str, Any]:
    body = {"serial": getattr(args, "serial", None),
            "metric": getattr(args, "metric", None),
            **_win(args)}
    body["status"] = getattr(args, "status", None)
    return body


# ============================================================
# 子命令实现
# ============================================================
def _filters(_args: argparse.Namespace) -> dict[str, Any]:
    data = tw.filters()
    data["caveats"] = CAVEATS
    return jac_cli.ok(data)


def _series(args: argparse.Namespace) -> dict[str, Any]:
    data = tw.series(bucket=getattr(args, "bucket", None), **_common(args))
    return jac_cli.ok(data)


def _capability(args: argparse.Namespace) -> dict[str, Any]:
    data = tw.cpk(**_common(args))
    data["caveats"] = CAVEATS
    return jac_cli.ok(data)


def _chart(args: argparse.Namespace) -> dict[str, Any]:
    body = _common(args)
    body.pop("status", None)  # chart 的 status 由服务层固定 all
    data = tw.spc_chart(**body)
    data["caveats"] = CAVEATS
    return jac_cli.ok(data)


def _stats(args: argparse.Namespace) -> dict[str, Any]:
    data = tw.stats(
        metric=getattr(args, "metric", None),
        top=getattr(args, "top", None),
        status=getattr(args, "status", None),
        **_win(args),
    )
    data["caveats"] = CAVEATS
    return jac_cli.ok(data)


def _detail(args: argparse.Namespace) -> dict[str, Any]:
    data = tw.detail(
        page=getattr(args, "page", None),
        page_size=getattr(args, "page_size", None),
        **_common(args),
    )
    return jac_cli.ok(data)


def _safe_archive(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return {"unavailable": f"{type(exc).__name__}: {exc}"}


def _archive_caveats() -> list[str]:
    return [
        "拧紧异常事件/根因缓存/预警工单位于归档库 jac_paint_agent，不是 ToolsNet ACDC 表；本组子命令只读归档库",
        "GET /tightening/rootcause 供应商 BOM 穿透仍为 501；POST /rootcause/analyze + GET /rootcause/analysis 异步根因缓存已可用",
        "只读查询：不触发扫描、不重排/重算根因、不写工单",
    ]


def _alerts(args: argparse.Namespace) -> dict[str, Any]:
    items = jac_ops.tightening_alerts(
        status=getattr(args, "status", None), serial=getattr(args, "serial", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or 50), 300)),
    )
    summary = jac_ops.tightening_alert_summary()
    return jac_cli.ok({
        "summary": summary, "items": items, "n": len(items),
        "caveats": CAVEATS + _archive_caveats(),
    })


def _rootcause(args: argparse.Namespace) -> dict[str, Any]:
    aid = getattr(args, "anomaly_id", None)
    items = jac_ops.tightening_rca(
        anomaly_id=aid, status=getattr(args, "status", None),
        serial=getattr(args, "serial", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or (1 if aid else 50)), 300)),
    )
    if aid and not items:
        return jac_cli.fail(
            f"未找到异常 {aid} 的根因分析缓存",
            kind="not_found",
            hint="缓存按 anomaly_id 存储；可用 alerts 查 anomalyId，或先由页面/接口入队",
        )
    return jac_cli.ok({
        "items": items, "n": len(items),
        "rootcauseNote": "异步根因分析缓存；不调用大模型、不改变缓存状态",
        "caveats": CAVEATS + _archive_caveats(),
    })


def _correlations(args: argparse.Namespace) -> dict[str, Any]:
    items = jac_ops.tightening_correlations(
        anomaly_id=getattr(args, "anomaly_id", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or 100), 300)),
    )
    return jac_cli.ok({
        "items": items, "n": len(items),
        "caveats": CAVEATS + _archive_caveats(),
    })


def _warnings(args: argparse.Namespace) -> dict[str, Any]:
    items = jac_ops.query_tickets(
        "tightening", status=getattr(args, "status", None),
        level=getattr(args, "level", None), keyword=getattr(args, "keyword", None),
        start=getattr(args, "start", None), end=getattr(args, "end", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or 50), 300)),
    )
    return jac_cli.ok({
        "domain": "tightening", "items": items, "n": len(items),
        "caveats": CAVEATS + _archive_caveats(),
    })


def _read_policy() -> dict[str, Any]:
    try:
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        data = json.loads((root / "conf" / "tightening_read_policy.json").read_text(encoding="utf-8"))
        return {k: data.get(k) for k in (
            "snapshotMode", "snapshotDays", "liveFallback", "syncEnabled",
            "maxRows", "maxWindowHours",
        )}
    except Exception:  # noqa: BLE001
        return {}


def _check(_args: argparse.Namespace) -> dict[str, Any]:
    """连通性 + 配置自检：模型动手前的「先看一眼环境」。"""
    win = tw.data_window()
    flt = tw.filters()
    tools = flt.get("tools") or []
    payload = {
        "source": "ToolsNet (Atlas Copco, SQL Server, schema ACDC)",
        "dataWindow": win,
        "toolCount": len(tools),
        "toolsSample": [t.get("serial") for t in tools[:5]],
        "metrics": [m.get("key") for m in (flt.get("metrics") or [])],
        "buckets": [b.get("key") for b in (flt.get("buckets") or [])],
        "limits": flt.get("limits"),
        "readPolicy": _read_policy(),
        "capabilityApi": "services.tightening.cpk / spc_chart",
        "archiveOps": {
            "note": "异常/根因缓存/预警工单查询见 alerts / rootcause / correlations / warnings（归档库只读）",
            "alerts": _safe_archive(lambda: jac_ops.tightening_alert_summary()),
        },
        "caveats": CAVEATS + [
            "数据源默认按 conf/tightening_read_policy.json 的 snapshotMode=auto（快照优先，缺失回退源库）；快照可能滞后",
        ],
    }
    if not tools:
        return jac_cli.fail(
            "ToolsNet 连上了但 Tool 清单为空",
            kind="empty_store",
            hint="确认 ACDC.Tool / ACDC.ResultToTool 是否为空；"
                 "也可能连到了空库（检查 config/db_config.json 的 toolsnet 段）",
        )
    return jac_cli.ok(payload)


_COMMANDS = {
    "filters": _filters,
    "series": _series,
    "capability": _capability,
    "chart": _chart,
    "stats": _stats,
    "detail": _detail,
    "alerts": _alerts,
    "rootcause": _rootcause,
    "correlations": _correlations,
    "warnings": _warnings,
    "check": _check,
}


# ============================================================
# 入口
# ============================================================
def _add_range(sp: argparse.ArgumentParser) -> None:
    """区间参数。``--days`` 已由 ``common_parent()`` 提供，这里不重复定义。"""
    sp.add_argument("--hours", type=int, default=None,
                    help="最近 N 小时（以 MAX(ResultDateTime) 为锚点回溯）")
    sp.add_argument("--start", default=None, help="区间起点 YYYY-MM-DD[THH:MM:SS]")
    sp.add_argument("--end", default=None, help="区间终点 YYYY-MM-DD[THH:MM:SS]")


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser(DESCRIPTION, with_common=False)
    sub = ap.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("filters", parents=[jac_cli.common_parent()],
                        help="枪清单 / 指标 / 粒度 / 数据时间锚点")
    sp.set_defaults(func=_filters)

    sp = sub.add_parser("series", parents=[jac_cli.common_parent()],
                        help="实时曲线（默认近 24h × 三项指标 × 原始点）")
    sp.add_argument("--serial", default=None, help="枪序列号（Tool.SerialNumber）")
    sp.add_argument("--metric", default="all",
                    choices=["torque", "angle", "rundown", "all"],
                    help="torque=终拧扭矩 / angle=终拧角度 / rundown=拧入角度")
    sp.add_argument("--bucket", default="raw",
                    choices=["raw", "1m", "5m", "15m", "1h"], help="抽稀粒度")
    sp.add_argument("--status", default="all", choices=["all", "ok", "nok"],
                    help="合格过滤（默认 all，改 ok 会让样本大量消失）")
    _add_range(sp)
    sp.set_defaults(func=_series)

    for name, func, helptext in (
        ("capability", _capability, "Cpk/Pp/超差率 + 规格限出处"),
        ("chart", _chart, "I-MR 控制图 + Nelson 判异"),
    ):
        sp = sub.add_parser(name, parents=[jac_cli.common_parent()], help=helptext)
        sp.add_argument("--serial", default=None, help="枪序列号")
        sp.add_argument("--metric", default="torque",
                        choices=["torque", "angle", "rundown"],
                        help="单指标（控制图不混指标）")
        sp.add_argument("--status", default="all", choices=["all", "ok", "nok"])
        _add_range(sp)
        sp.set_defaults(func=func)

    sp = sub.add_parser("stats", parents=[jac_cli.common_parent()],
                        help="全车间按枪汇总与横向排名")
    sp.add_argument("--metric", default="torque",
                    choices=["torque", "angle", "rundown", "all"])
    sp.add_argument("--status", default="all", choices=["all", "ok", "nok"])
    sp.add_argument("--top", type=int, default=None, help="只看前 N 把枪（≤200）")
    _add_range(sp)
    sp.set_defaults(func=_stats)

    sp = sub.add_parser("detail", parents=[jac_cli.common_parent()],
                        help="原始结果分页明细（时间倒序）")
    sp.add_argument("--serial", default=None, help="枪序列号")
    sp.add_argument("--metric", default="torque",
                    choices=["torque", "angle", "rundown", "all"])
    sp.add_argument("--status", default="all", choices=["all", "ok", "nok"])
    sp.add_argument("--page", type=int, default=1, help="页码（从 1 开始）")
    sp.add_argument("--page-size", dest="page_size", type=int, default=20,
                    help="每页条数（≤200）")
    _add_range(sp)
    sp.set_defaults(func=_detail)

    sp = sub.add_parser("alerts", parents=[jac_cli.common_parent()],
                        help="拧紧异常事件（归档库只读，含 active/suppressed 统计）")
    sp.add_argument("--status", default=None, help="active / recovered")
    sp.add_argument("--serial", default=None, help="枪序列号")
    sp.set_defaults(func=_alerts)

    sp = sub.add_parser("rootcause", parents=[jac_cli.common_parent()],
                        help="读取拧紧根因分析异步缓存（只读，不触发 LLM）")
    sp.add_argument("--anomaly-id", dest="anomaly_id", default=None, help="异常 ID")
    sp.add_argument("--serial", default=None, help="枪序列号")
    sp.add_argument("--status", default=None, help="pending/running/ready/failed")
    sp.set_defaults(func=_rootcause)

    sp = sub.add_parser("correlations", parents=[jac_cli.common_parent()],
                        help="拧紧异常与根因条目关联")
    sp.add_argument("--anomaly-id", dest="anomaly_id", default=None)
    sp.set_defaults(func=_correlations)

    sp = sub.add_parser("warnings", parents=[jac_cli.common_parent()],
                        help="拧紧域预警工单（只读）")
    sp.add_argument("--status", default=None)
    sp.add_argument("--level", default=None)
    sp.add_argument("--keyword", default=None)
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.set_defaults(func=_warnings)

    sp = sub.add_parser("check", parents=[jac_cli.common_parent()],
                        help="连通性与配置自检")
    sp.set_defaults(func=_check)
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    """分派到子命令，并把 ``ApiError`` 翻成给模型看的结构化错误。"""
    func = getattr(args, "func", None)
    if func is None:  # pragma: no cover - argparse required=True 已挡住
        return jac_cli.fail("缺少子命令", kind="bad_input",
                            hint=f"可用：{sorted(_COMMANDS)}")
    # ``--days`` 是通用参数，服务层只认 hours/start/end，这里统一折算
    if getattr(args, "days", None) and not getattr(args, "hours", None) \
            and not getattr(args, "start", None):
        args.hours = int(args.days) * 24
    try:
        return func(args)
    except ApiError as exc:
        return jac_cli.fail(
            exc.message,
            kind=exc.symbol.lower(),
            hint=exc.hint or "",
            code=exc.code,
        )
    except ValueError as exc:
        return jac_cli.fail(str(exc), kind="bad_input",
                            hint="检查 --serial / --metric / 时间格式")


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
