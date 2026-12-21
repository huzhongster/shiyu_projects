#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""账号安全迁移：随机 user_uid、角色收敛、有效期、强制改密、默认账号禁用。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dao import base as db  # noqa: E402
from services import accounts  # noqa: E402
from services import auth as auth_service  # noqa: E402
from services import password_policy  # noqa: E402


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def backfill_uids() -> int:
    rows = db.query("SELECT id FROM jac_user WHERE user_uid IS NULL OR user_uid=''")
    for row in rows:
        for _ in range(5):
            uid = auth_service.new_user_uid()
            try:
                db.execute("UPDATE jac_user SET user_uid=%s WHERE id=%s", (uid, int(row["id"])))
                break
            except Exception as exc:  # noqa: BLE001
                if "duplicate" in str(exc).lower():
                    continue
                raise
    return len(rows)


def ensure_uid_index() -> bool:
    try:
        row = db.query_one(
            "SELECT 1 AS n FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='jac_user' "
            "AND index_name='jac_user_uk_user_uid' LIMIT 1"
        )
    except Exception:
        row = None
    if row:
        return True
    from core import db_driver
    from core.config_manager import get_db_config

    conn = db_driver.connect(get_db_config("archive_mysql"), autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("CREATE UNIQUE INDEX jac_user_uk_user_uid ON jac_user (user_uid)")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"创建 user_uid 唯一索引失败：{exc}")
        return False
    finally:
        conn.close()

def normalize_accounts() -> int:
    now = _now()
    rows = db.query("SELECT id, role, must_change_password, password_expires_at FROM jac_user")
    changed = 0
    for row in rows:
        role = str(row.get("role") or "supplier").lower()
        new_role = "sysadmin" if role == "admin" else role
        if new_role not in ("sysadmin", "ops", "quality", "process", "engineer", "supplier"):
            new_role = "supplier"
        days = password_policy.expire_days_for(new_role)
        acc_exp = now + timedelta(days=days)
        pw_exp = now + timedelta(days=days)
        # 仅对没有密码有效期历史字段的旧账号强制改密；重复执行不打扰已迁移账号
        force_change = 1 if row.get("password_expires_at") is None else int(row.get("must_change_password") or 0)
        db.execute(
            "UPDATE jac_user SET role=%s, "
            "account_expires_at=COALESCE(account_expires_at, %s), "
            "password_changed_at=COALESCE(password_changed_at, %s), "
            "password_expires_at=COALESCE(password_expires_at, %s), "
            "must_change_password=%s, updated_at=%s WHERE id=%s",
            (new_role, acc_exp.strftime("%Y-%m-%d %H:%M:%S"),
             now.strftime("%Y-%m-%d %H:%M:%S"), pw_exp.strftime("%Y-%m-%d %H:%M:%S"),
             force_change, now.strftime("%Y-%m-%d %H:%M:%S"), int(row["id"])),
        )
        changed += 1
    return changed


def main() -> int:
    n = backfill_uids()
    idx = ensure_uid_index()
    m = normalize_accounts()
    defaults = accounts.disable_legacy_defaults()
    print({"uid_backfilled": n, "uid_unique_index": idx, "normalized": m,
           "legacy_defaults": defaults})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
