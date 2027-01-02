#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 jac_warning_ticket 中的非涂装工单迁移到各自业务域独立表。

- 涂装（spc/cpk/equipment/ts_limit/ts_anomaly）保留在 jac_warning_ticket；
- tightening_spc → jac_tightening_warning_ticket / _action；
- supplier/supplier_spc → jac_supplier_warning_ticket / _action；
- rectify → jac_rectify_warning_ticket / _action。

执行前把旧表相关行导出为 JSON 备份；迁移在单事务内完成并校验，失败自动回滚。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dao import base as dao_base  # noqa: E402
from services import warning_domains as wd  # noqa: E402

BACKUP_DIR = ROOT / "out" / "warning_domain_migration"
TICKET_COLS = [
    "id", "ticket_no", "alarm_id", "alarm_fingerprint", "kind", "level", "source",
    "title", "detail", "rule_code", "rule_name", "device_code", "device_name",
    "area_name", "entity", "point_key", "param", "metric", "value", "threshold",
    "occurred_at", "window_start_at", "window_end_at", "signal_recovered_at",
    "status", "assignee_uid", "assignee_name", "assignee_dept", "assign_source",
    "owner_rule_id", "backup_assignee_uid", "backup_assignee_name", "claimed_at",
    "handle_due_at", "return_count", "last_return_at", "rw_no", "dispatched_by",
    "dispatched_at", "close_type", "close_reason_code", "close_note",
    "closed_by_uid", "closed_by_name", "closed_at", "is_legacy",
    "suppressed_silence_id", "suppressed_at", "payload", "version",
    "created_at", "updated_at",
]
ACTION_COLS = [
    "id", "ticket_id", "action", "from_status", "to_status", "actor_uid",
    "actor_name", "at", "reason_code", "note", "request_id",
    "related_action_id", "voided_by_action_id", "snapshot",
]
MIGRATIONS = [
    ("tightening", wd.DOMAINS["tightening"]),
    ("supplier", wd.DOMAINS["supplier"]),
    ("rectify", wd.DOMAINS["rectify"]),
]


def _log(msg: str) -> None:
    print(f"[warning-domain-migrate] {msg}", flush=True)


def _marks(kinds: Sequence[str]) -> str:
    return ", ".join(["%s"] * len(kinds))


def _counts() -> dict[str, Any]:
    out: dict[str, Any] = {"paint": {}, "domains": {}}
    rows = dao_base.query(
        "SELECT kind, COUNT(*) AS n FROM jac_warning_ticket GROUP BY kind ORDER BY kind"
    )
    out["paint"] = {str(r["kind"]): int(r["n"]) for r in rows}
    for name, cfg in MIGRATIONS:
        kinds = list(cfg["kinds"])
        old_n = int(dao_base.scalar(
            f"SELECT COUNT(*) FROM jac_warning_ticket WHERE kind IN ({_marks(kinds)})",
            kinds, 0,
        ) or 0)
        old_a = int(dao_base.scalar(
            "SELECT COUNT(*) FROM jac_warning_action a JOIN jac_warning_ticket t "
            f"ON t.id=a.ticket_id WHERE t.kind IN ({_marks(kinds)})",
            kinds, 0,
        ) or 0)
        new_n = int(dao_base.scalar(
            f"SELECT COUNT(*) FROM {cfg['ticket_table']}", [], 0
        ) or 0)
        new_a = int(dao_base.scalar(
            f"SELECT COUNT(*) FROM {cfg['action_table']}", [], 0
        ) or 0)
        out["domains"][name] = {
            "kinds": kinds, "oldTickets": old_n, "oldActions": old_a,
            "targetTickets": new_n, "targetActions": new_a,
            "ticketTable": cfg["ticket_table"], "actionTable": cfg["action_table"],
        }
    out["alarmCount"] = int(dao_base.scalar("SELECT COUNT(*) FROM jac_alarm_event", [], 0) or 0)
    return out


def _backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = BACKUP_DIR / f"warning_domains_before_{stamp}.json"
    kinds = [k for _, cfg in MIGRATIONS for k in cfg["kinds"]]
    ticket_rows = dao_base.query(
        f"SELECT {', '.join(TICKET_COLS)} FROM jac_warning_ticket "
        f"WHERE kind IN ({_marks(kinds)})", kinds,
    )
    action_rows = dao_base.query(
        "SELECT " + ", ".join(f"a.{c}" for c in ACTION_COLS) +
        " FROM jac_warning_action a JOIN jac_warning_ticket t ON t.id=a.ticket_id "
        f"WHERE t.kind IN ({_marks(kinds)})", kinds,
    )
    payload = {
        "createdAt": stamp,
        "tickets": ticket_rows,
        "actions": action_rows,
        "counts": {"tickets": len(ticket_rows), "actions": len(action_rows)},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, default=str, indent=2),
                    encoding="utf-8")
    _log(f"备份已写入 {path}（tickets={len(ticket_rows)} actions={len(action_rows)}）")
    return path


def _verify_targets(cur) -> list[str]:
    problems: list[str] = []
    for name, cfg in MIGRATIONS:
        kinds = list(cfg["kinds"])
        ticket_table = dao_base.assert_table(cfg["ticket_table"])
        action_table = dao_base.assert_table(cfg["action_table"])
        cur.execute(
            "SELECT COUNT(*) AS n FROM jac_warning_ticket o "
            f"LEFT JOIN {ticket_table} n ON n.id=o.id AND n.ticket_no=o.ticket_no "
            f"WHERE o.kind IN ({_marks(kinds)}) AND n.id IS NULL",
            kinds,
        )
        missing = int((cur.fetchone() or {}).get("n") or 0)
        if missing:
            problems.append(f"{name}: {missing} 张工单未复制到 {ticket_table}")
        cur.execute(
            "SELECT COUNT(*) AS n FROM jac_warning_action a "
            "JOIN jac_warning_ticket t ON t.id=a.ticket_id "
            f"LEFT JOIN {action_table} na ON na.id=a.id "
            f"WHERE t.kind IN ({_marks(kinds)}) AND na.id IS NULL",
            kinds,
        )
        missing_a = int((cur.fetchone() or {}).get("n") or 0)
        if missing_a:
            problems.append(f"{name}: {missing_a} 条动作流水未复制到 {action_table}")
    return problems


def _anomaly_refs() -> dict[str, Any]:
    try:
        total = int(dao_base.scalar(
            "SELECT COUNT(*) FROM jac_tightening_anomaly WHERE status='active' "
            "AND ticket_no IS NOT NULL AND ticket_no<>''", [], 0
        ) or 0)
        missing = int(dao_base.scalar(
            "SELECT COUNT(*) FROM jac_tightening_anomaly a "
            "LEFT JOIN jac_tightening_warning_ticket t ON t.ticket_no=a.ticket_no "
            "WHERE a.status='active' AND a.ticket_no IS NOT NULL AND a.ticket_no<>'' "
            "AND t.id IS NULL", [], 0
        ) or 0)
        return {"activeWithTicket": total, "missingInTighteningTable": missing}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _dry_run() -> int:
    counts = _counts()
    _log(f"旧表分布：{counts['paint']}")
    for name, info in counts["domains"].items():
        _log(
            f"{name}: 待迁移工单 {info['oldTickets']} / 动作 {info['oldActions']} → "
            f"{info['ticketTable']}（当前 {info['targetTickets']}）/ "
            f"{info['actionTable']}（当前 {info['targetActions']}）"
        )
    _log("干跑完成：未写入任何数据。执行请加 --execute --yes")
    return 0


def _execute() -> int:
    backup = _backup()
    with dao_base.transaction() as cur:
        for name, cfg in MIGRATIONS:
            kinds = list(cfg["kinds"])
            ticket_table = dao_base.assert_table(cfg["ticket_table"])
            action_table = dao_base.assert_table(cfg["action_table"])
            marks = _marks(kinds)
            cur.execute(
                f"INSERT INTO {ticket_table} ({', '.join(TICKET_COLS)}) "
                f"SELECT {', '.join('o.' + c for c in TICKET_COLS)} "
                "FROM jac_warning_ticket o "
                f"LEFT JOIN {ticket_table} n ON n.ticket_no=o.ticket_no "
                f"WHERE o.kind IN ({marks}) AND n.id IS NULL",
                kinds,
            )
            inserted_t = int(cur.rowcount or 0)
            cur.execute(
                f"INSERT INTO {action_table} ({', '.join(ACTION_COLS)}) "
                f"SELECT {', '.join('a.' + c for c in ACTION_COLS)} "
                "FROM jac_warning_action a JOIN jac_warning_ticket t ON t.id=a.ticket_id "
                f"LEFT JOIN {action_table} na ON na.id=a.id "
                f"WHERE t.kind IN ({marks}) AND na.id IS NULL",
                kinds,
            )
            inserted_a = int(cur.rowcount or 0)
            _log(f"{name}: 复制工单 {inserted_t} / 动作 {inserted_a}")
        problems = _verify_targets(cur)
        if problems:
            raise RuntimeError("；".join(problems))
        for name, cfg in MIGRATIONS:
            kinds = list(cfg["kinds"])
            marks = _marks(kinds)
            cur.execute(
                "DELETE FROM jac_warning_action WHERE ticket_id IN "
                f"(SELECT id FROM jac_warning_ticket WHERE kind IN ({marks}))",
                kinds,
            )
            deleted_a = int(cur.rowcount or 0)
            cur.execute(
                f"DELETE FROM jac_warning_ticket WHERE kind IN ({marks})", kinds,
            )
            deleted_t = int(cur.rowcount or 0)
            _log(f"{name}: 删除旧工单 {deleted_t} / 旧动作 {deleted_a}")
        cur.execute(
            f"SELECT COUNT(*) AS n FROM jac_warning_ticket WHERE kind IN "
            f"({', '.join(['%s'] * sum(len(c['kinds']) for _, c in MIGRATIONS))})",
            [k for _, c in MIGRATIONS for k in c["kinds"]],
        )
        remaining = int((cur.fetchone() or {}).get("n") or 0)
        if remaining:
            raise RuntimeError(f"旧表仍有 {remaining} 条非涂装工单")
    _log(f"迁移完成；备份={backup}")
    _log(f"迁移后分布：{_counts()['paint']}")
    refs = _anomaly_refs()
    _log(f"拧紧异常工单引用校验：{refs}")
    return 0 if not refs.get("missingInTighteningTable") else 1


def _verify_only() -> int:
    counts = _counts()
    ok = True
    for name, info in counts["domains"].items():
        if info["oldTickets"] or info["oldActions"]:
            _log(f"FAIL {name}: 旧表仍残留 {info['oldTickets']} 工单 / {info['oldActions']} 动作")
            ok = False
        else:
            _log(f"OK {name}: 已迁移 {info['targetTickets']} 工单 / {info['targetActions']} 动作")
    refs = _anomaly_refs()
    _log(f"拧紧异常工单引用：{refs}")
    if refs.get("missingInTighteningTable"):
        ok = False
    bad_kinds = sorted(set(counts["paint"]) - set(wd.PAINT_KINDS))
    if bad_kinds:
        _log(f"FAIL 旧表仍有非涂装 kind：{bad_kinds}")
        ok = False
    _log("校验通过" if ok else "校验未通过")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="预警工单按业务域迁移到独立表")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只读演练（默认）")
    mode.add_argument("--execute", action="store_true", help="执行迁移（需 --yes）")
    mode.add_argument("--verify-only", action="store_true", help="只读校验迁移结果")
    p.add_argument("--yes", action="store_true", help="确认执行")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.verify_only:
            return _verify_only()
        if args.execute:
            if not args.yes:
                _log("--execute 会移动工单数据，必须同时加 --yes。已中止。")
                return 2
            return _execute()
        return _dry_run()
    except Exception as exc:  # noqa: BLE001
        _log(f"失败：{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
