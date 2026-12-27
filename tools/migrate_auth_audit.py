#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把旧 jac_auth_audit 迁移为脱敏审计事件并删除含用户名/IP 的旧行。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import audit_log  # noqa: E402
from dao import base as db  # noqa: E402

SUCCESS = {
    "login_pending", "login_success", "device_activated", "auto_login", "logout",
    "bootstrap_admin_created", "password_changed", "password_self_reset",
    "password_admin_reset", "account_created", "account_updated",
    "account_unlocked", "registration_pending",
}
BLOCKED = {"login_blocked", "captcha_locked", "legacy_default_disabled"}


def main() -> int:
    uids = {int(r["id"]): r.get("user_uid") for r in db.query("SELECT id, user_uid FROM jac_user")}
    rows = db.query("SELECT user_id, event, created_at FROM jac_auth_audit ORDER BY id")
    for row in rows:
        event = str(row.get("event") or "audit")
        outcome = "success" if event in SUCCESS else ("blocked" if event in BLOCKED else "failure")
        audit_log.emit(
            f"auth.{event}", outcome, actor=uids.get(int(row.get("user_id") or 0)),
            reason=event,
        )
    db.execute("DELETE FROM jac_auth_audit")
    print({"migrated": len(rows)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
