# -*- coding: utf-8 -*-
"""jac-warning-ops :: 预警工单/运维闭环只读查询技能。

数据来源：归档库 jac_paint_agent；只执行只读查询（SELECT），不提供任何写动作。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import jac_archive  # noqa: E402
import jac_cli  # noqa: E402
import jac_ops  # noqa: E402

DESCRIPTION = "预警工单/通知/静默/生产日历/非生产/健康掩码/拧紧根因缓存只读查询"

CAVEATS = [
    "只读查询：不执行确认/派单/闭环/回撤/静默/保存日历/重算/通知发送等写操作",
    "涂装域默认应用真实告警范围过滤（5类kind、非legacy、排除测试来源、要求真实巡检批次）",
    "非涂装域按各自分表查询，不套用涂装范围",
    "通知 outbox 只返回脱敏 target，不返回正文与密钥",
]

REQUIRED_TABLES = (
    "jac_warning_ticket", "jac_warning_action", "jac_warning_owner_rule",
    "jac_area_silence", "jac_notify_outbox", "jac_alarm_event", "jac_inspect_run",
    "jac_tightening_warning_ticket", "jac_supplier_warning_ticket",
    "jac_rectify_warning_ticket", "jac_production_calendar_override",
    "jac_equipment_nonprod_window", "jac_health_score_snapshot",
    "jac_tightening_rootcause_analysis", "jac_tightening_correlation",
)


def _fmt(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat(sep=" ", timespec="seconds")
        except TypeError:
            return value.isoformat()
    return str(value)


def _ok(data, *, tables, window=None, caveats=None):
    body = dict(data)
    body.setdefault("sourceTables", list(tables))
    if window is not None:
        body.setdefault("dataRange", window)
    body.setdefault("n", data.get("n", len(data.get("items", [])) if isinstance(data.get("items"), list) else None))
    body.setdefault("caveats", list(CAVEATS) + list(caveats or []))
    return jac_cli.ok(body)


def _limit(args, default=50, cap=500):
    return max(1, min(int(getattr(args, "limit", None) or default), cap))


def _window(args):
    return {"start": getattr(args, "start", None), "end": getattr(args, "end", None),
            "days": getattr(args, "days", None)}


def _cmd_tickets(args):
    dom = jac_cli_require_domain(args.domain)
    items = jac_ops.query_tickets(
        dom, status=args.status, level=args.level, kind=args.kind,
        area=args.area, device=args.device, assignee=args.assignee,
        overdue=bool(args.overdue), suppressed=args.suppressed or "exclude",
        keyword=args.keyword, start=args.start, end=args.end, limit=_limit(args),
    )
    return _ok({
        "domain": dom, "domainLabel": jac_ops.domain_label(dom),
        "items": items, "n": len(items),
    }, tables=[jac_ops.ticket_table(dom)], window=_window(args))


def _cmd_ticket(args):
    dom = jac_cli_require_domain(args.domain)
    row = jac_ops.get_ticket(dom, args.ticket_no, ticket_id=args.id)
    if not row:
        return jac_cli.fail(
            f"未找到 {dom} 域工单 {args.ticket_no or args.id}",
            kind="not_found", hint="先跑 tickets 查询工单号/ID",
        )
    return _ok({"domain": dom, "item": row, "n": 1},
               tables=[jac_ops.ticket_table(dom)])


def _cmd_timeline(args):
    dom = jac_cli_require_domain(args.domain)
    items = jac_ops.get_timeline(dom, args.ticket_no, ticket_id=args.id)
    return _ok({"domain": dom, "items": items, "n": len(items)},
               tables=[jac_ops.action_table(dom)])


def _cmd_dispositions(args):
    dom = jac_cli_require_domain(args.domain)
    items = jac_ops.list_dispositions(
        dom, limit=_limit(args, 200, 1000),
        close_type=args.close_type, reason_code=args.reason_code,
    )
    return _ok({"domain": dom, "items": items, "n": len(items),
                "closeTypes": _disposition_dict()},
               tables=[jac_ops.ticket_table(dom), jac_ops.action_table(dom)])


def _disposition_dict():
    try:
        data = json.loads((jac_ops.ROOT / "conf" / "warning_disposition.json").read_text(encoding="utf-8"))
        return data.get("closeTypes") or []
    except Exception:  # noqa: BLE001
        return []


def _cmd_owner_rules(args):
    items = jac_ops.list_owner_rules(limit=_limit(args, 100, 500))
    return _ok({"items": items, "n": len(items)}, tables=["jac_warning_owner_rule"])


def _cmd_notifications(args):
    dom = args.domain or None
    if dom:
        dom = jac_cli_require_domain(dom)
    items = jac_ops.list_notifications(
        domain=dom, ticket_no=args.ticket_no, status=args.status,
        limit=_limit(args, 100, 500),
    )
    return _ok({"domain": dom or "all", "items": items, "n": len(items)},
               tables=["jac_notify_outbox"], window=_window(args))


def _cmd_notifications_health(args):
    dom = args.domain or None
    if dom:
        dom = jac_cli_require_domain(dom)
    data = jac_ops.notification_health(domain=dom)
    data["n"] = data.get("total", 0)
    return _ok(data, tables=["jac_notify_outbox"])


def _cmd_silences(args):
    dom = jac_cli_require_domain(args.domain or "paint")
    items = jac_ops.list_silences(
        domain=dom, area_name=args.area, status=args.status,
        limit=_limit(args, 100, 500),
    )
    return _ok({"domain": dom, "items": items, "n": len(items)},
               tables=["jac_area_silence"], window=_window(args))


def _cmd_alarms(args):
    kinds = [k.strip() for k in (args.kinds or "").split(",") if k.strip()] or None
    items = jac_ops.list_alarms(
        kinds=kinds, status=args.status, level=args.level, keyword=args.keyword,
        start=args.start, end=args.end, limit=_limit(args, 100, 500),
        paint_real_scope=not args.all_kinds,
    )
    return _ok({
        "scope": "all_kinds" if args.all_kinds else "paint_real",
        "paintKinds": list(jac_ops.PAINT_KINDS),
        "items": items, "n": len(items),
    }, tables=["jac_alarm_event", "jac_inspect_run"], window=_window(args))


def _cmd_calendar(args):
    items = jac_ops.list_calendar_overrides(
        start=args.start, end=args.end, status=args.status or "active",
        scope=args.scope, limit=_limit(args, 200, 500),
    )
    return _ok({
        "items": items, "n": len(items),
        "priority": "区域静默/设备窗口 > 手动覆盖(设备>区域>产线>全厂) > MES 排产日历",
    }, tables=["jac_production_calendar_override"], window=_window(args))


def _cmd_nonprod(args):
    items = jac_ops.list_nonprod_windows(
        status=args.status, scope=args.scope, area=args.area,
        equipment=args.equipment, start=args.start, end=args.end,
        limit=_limit(args, 200, 500),
    )
    return _ok({"items": items, "n": len(items)},
               tables=["jac_equipment_nonprod_window"], window=_window(args))


def _cmd_health_mask(args):
    data = jac_ops.health_mask_summary(
        start=args.start, end=args.end, equipment=args.equipment,
        production_status=args.production_status, limit=_limit(args, 200, 2000),
    )
    data["n"] = len(data.get("items") or [])
    caveats = ["旧健康快照可能没有 breakdown.mask 字段；totalWithMask 仅统计含掩码元数据的行"]
    return _ok(data, tables=["jac_health_score_snapshot"], window=_window(args), caveats=caveats)


def _cmd_tightening_rca(args):
    items = jac_ops.tightening_rca(
        anomaly_id=args.anomaly_id, status=args.status, serial=args.serial,
        limit=_limit(args, 100, 300),
    )
    return _ok({"items": items, "n": len(items)},
               tables=["jac_tightening_rootcause_analysis"],
               caveats=["根因分析为异步缓存；GET /tightening/rootcause 供应商 BOM 穿透仍为 501"])


def _cmd_tightening_correlations(args):
    items = jac_ops.tightening_correlations(
        anomaly_id=args.anomaly_id, limit=_limit(args, 100, 300),
    )
    return _ok({"items": items, "n": len(items)},
               tables=["jac_tightening_correlation"])


def _cmd_types(_args):
    return _ok({
        "domains": {k: {"label": v["label"], "ticketTable": v["ticket_table"],
                        "actionTable": v["action_table"], "bizType": v["biz_type"],
                        "kinds": list(v["kinds"])}
                    for k, v in jac_ops.DOMAINS.items()},
        "warningStatuses": ["待处理", "处理中", "已派单", "已闭环"],
        "outboxStatuses": ["pending", "sending", "sent", "failed", "dead", "blocked",
                           "cancelled", "unknown", "skipped"],
        "closeTypes": _disposition_dict(),
        "calendarScopes": ["global", "line", "area", "device"],
        "nonprodStatuses": ["open", "confirmed", "rejected", "expired", "revoked"],
        "rootcauseStatuses": ["pending", "running", "ready", "failed"],
        "paintKinds": list(jac_ops.PAINT_KINDS),
    }, tables=["conf/warning_disposition.json + jac_paint_agent"])


def _cmd_check(_args):
    available = jac_archive.available()
    if not available:
        return jac_cli.fail(
            "归档库 jac_paint_agent 不可用", kind="store_unavailable",
            hint="检查 .env / config/db_config.json 的归档库配置与数据库连通性",
        )
    tables: dict[str, Any] = {}
    problems: list[str] = []
    for table in REQUIRED_TABLES:
        try:
            row = jac_archive.readonly_query_one(f"SELECT COUNT(*) AS n FROM `{table}`")
            tables[table] = int((row or {}).get("n") or 0)
        except Exception as exc:  # noqa: BLE001
            tables[table] = None
            problems.append(f"{table}: {type(exc).__name__}: {exc}")
    scope_sql, scope_args = jac_ops.warning_scope_clause("t")
    data = {
        "status": "ok" if not problems else "degraded",
        "archiveAvailable": True,
        "tableCounts": tables,
        "problems": problems,
        "paintScopeSql": scope_sql,
        "paintScopeParams": len(scope_args),
        "readonly": True,
        "n": len(tables),
    }
    if problems:
        return jac_cli.fail("部分归档运维表不可读", kind="degraded", data=data)
    return _ok(data, tables=REQUIRED_TABLES)


def jac_cli_require_domain(value):
    try:
        return value if value in jac_ops.DOMAINS else jac_ops._domain(value)
    except ValueError:
        raise


_HANDLERS = {
    "tickets": _cmd_tickets,
    "ticket": _cmd_ticket,
    "timeline": _cmd_timeline,
    "dispositions": _cmd_dispositions,
    "owner-rules": _cmd_owner_rules,
    "notifications": _cmd_notifications,
    "notifications-health": _cmd_notifications_health,
    "silences": _cmd_silences,
    "alarms": _cmd_alarms,
    "calendar": _cmd_calendar,
    "nonprod": _cmd_nonprod,
    "health-mask": _cmd_health_mask,
    "tightening-rca": _cmd_tightening_rca,
    "tightening-correlations": _cmd_tightening_correlations,
    "types": _cmd_types,
    "check": _cmd_check,
}


def _add_window(p):
    p.add_argument("--start", default=None, help="开始时间 YYYY-MM-DD[ HH:MM:SS]")
    p.add_argument("--end", default=None, help="结束时间 YYYY-MM-DD[ HH:MM:SS]")


def _add_domain(p, *, default="paint"):
    p.add_argument("--domain", default=default,
                   help="业务域 paint / tightening / supplier / rectify")


def build_parser():
    ap = jac_cli.build_parser(DESCRIPTION, with_common=False)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("tickets", parents=[jac_cli.common_parent()], help="预警工单列表")
    _add_domain(p)
    p.add_argument("--status", default=None, help="状态，支持逗号分隔或 active")
    p.add_argument("--level", default=None, help="等级：红灯/判异/预警")
    p.add_argument("--kind", default=None, help="异常类型")
    p.add_argument("--area", default=None, help="区域名")
    p.add_argument("--device", default=None, help="设备编码/实体")
    p.add_argument("--assignee", default=None, help="处理人 UID 或姓名")
    p.add_argument("--overdue", action="store_true", help="只看已超时处理中工单")
    p.add_argument("--suppressed", default="exclude", choices=["exclude", "include", "only"])
    p.add_argument("--keyword", default=None, help="关键词模糊搜索")
    _add_window(p)
    p.set_defaults(func=_cmd_tickets)

    p = sub.add_parser("ticket", parents=[jac_cli.common_parent()], help="单工单详情")
    _add_domain(p)
    p.add_argument("--ticket-no", dest="ticket_no", default=None)
    p.add_argument("--id", type=int, default=None)
    p.set_defaults(func=_cmd_ticket)

    p = sub.add_parser("timeline", parents=[jac_cli.common_parent()], help="工单操作流水")
    _add_domain(p)
    p.add_argument("--ticket-no", dest="ticket_no", default=None)
    p.add_argument("--id", type=int, default=None)
    p.set_defaults(func=_cmd_timeline)

    p = sub.add_parser("dispositions", parents=[jac_cli.common_parent()], help="闭环反馈样本")
    _add_domain(p)
    p.add_argument("--close-type", dest="close_type", default=None)
    p.add_argument("--reason-code", dest="reason_code", default=None)
    p.set_defaults(func=_cmd_dispositions)

    sub.add_parser("owner-rules", parents=[jac_cli.common_parent()], help="责任人规则").set_defaults(func=_cmd_owner_rules)

    p = sub.add_parser("notifications", parents=[jac_cli.common_parent()], help="通知 outbox")
    _add_domain(p, default=None)
    p.add_argument("--ticket-no", dest="ticket_no", default=None)
    p.add_argument("--status", default=None)
    _add_window(p)
    p.set_defaults(func=_cmd_notifications)

    p = sub.add_parser("notifications-health", parents=[jac_cli.common_parent()], help="通知健康汇总")
    _add_domain(p, default=None)
    p.set_defaults(func=_cmd_notifications_health)

    p = sub.add_parser("silences", parents=[jac_cli.common_parent()], help="区域静默")
    _add_domain(p)
    p.add_argument("--area", default=None)
    p.add_argument("--status", default=None)
    _add_window(p)
    p.set_defaults(func=_cmd_silences)

    p = sub.add_parser("alarms", parents=[jac_cli.common_parent()], help="运行期告警")
    p.add_argument("--kinds", default=None, help="kind 列表，逗号分隔")
    p.add_argument("--status", default=None)
    p.add_argument("--level", default=None)
    p.add_argument("--keyword", default=None)
    p.add_argument("--all-kinds", dest="all_kinds", action="store_true",
                   help="不套涂装真实范围（仅调试）")
    _add_window(p)
    p.set_defaults(func=_cmd_alarms)

    p = sub.add_parser("calendar", parents=[jac_cli.common_parent()], help="生产日历手动覆盖")
    p.add_argument("--status", default="active", choices=["active", "revoked", "all"])
    p.add_argument("--scope", default=None, choices=["global", "line", "area", "device"])
    _add_window(p)
    p.set_defaults(func=_cmd_calendar)

    p = sub.add_parser("nonprod", parents=[jac_cli.common_parent()], help="非生产窗口/候选")
    p.add_argument("--status", default=None)
    p.add_argument("--scope", default=None)
    p.add_argument("--area", default=None)
    p.add_argument("--equipment", default=None)
    _add_window(p)
    p.set_defaults(func=_cmd_nonprod)

    p = sub.add_parser("health-mask", parents=[jac_cli.common_parent()], help="健康快照掩码")
    p.add_argument("--equipment", default=None)
    p.add_argument("--production-status", dest="production_status", default=None)
    _add_window(p)
    p.set_defaults(func=_cmd_health_mask)

    p = sub.add_parser("tightening-rca", parents=[jac_cli.common_parent()], help="拧紧根因缓存")
    p.add_argument("--anomaly-id", dest="anomaly_id", default=None)
    p.add_argument("--serial", default=None)
    p.add_argument("--status", default=None)
    p.set_defaults(func=_cmd_tightening_rca)

    p = sub.add_parser("tightening-correlations", parents=[jac_cli.common_parent()], help="拧紧根因关联")
    p.add_argument("--anomaly-id", dest="anomaly_id", default=None)
    p.set_defaults(func=_cmd_tightening_correlations)

    sub.add_parser("types", parents=[jac_cli.common_parent()], help="字典").set_defaults(func=_cmd_types)
    sub.add_parser("check", parents=[jac_cli.common_parent()], help="只读自检").set_defaults(func=_cmd_check)
    return ap


def run(args):
    handler = _HANDLERS.get(args.cmd)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {args.cmd!r}", kind="bad_input",
                            hint="可选：" + ", ".join(_HANDLERS))
    try:
        return handler(args)
    except ValueError as exc:
        return jac_cli.fail(str(exc), kind="bad_input")
    except Exception as exc:  # noqa: BLE001
        return jac_cli.fail(
            f"归档运维查询失败：{exc}", kind="store_unavailable",
            hint="确认归档库 jac_paint_agent 可连接且近期预警/运维表已初始化；本技能只读",
        )


def _main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(x in ("-h", "--help") for x in argv) or not argv:
        build_parser().parse_args(argv)
        return 0
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    sys.exit(_main())
