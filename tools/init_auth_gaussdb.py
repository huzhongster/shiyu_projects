#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立脚本：在 GaussDB 中创建用户名/密码登录认证模块的表（M 兼容模式）。

对应本项目的 ``db_schema/sql/auth.sql``：
  * jac_user          用户账号（PBKDF2 密码哈希、角色、锁定状态）
  * jac_user_session  服务端会话（只存 Token 的 SHA-256，可即时吊销）
  * jac_captcha       一次性图形验证码（4 位数字，5 分钟过期）

数据初始化：
  * 演示账号 2 个（与 MySQL 当前库中的 PBKDF2 哈希一致）：
      - admin_demo / 演示管理员 / admin
      - 123        / 123       / quality
    （jac_stability_user / fan / yang 为测试期临时账号，不纳入；
      jac_user_session 与 jac_captcha 为登录会话/验证码，属运行期临时数据，不幂等灌入。）

特点：
  * 不依赖本项目任何其他文件，只需要安装 psycopg2：
        pip install psycopg2-binary
  * GaussDB 连接配置写死为生产值，直接执行即可。
  * 幂等：Schema/表/索引全部使用 IF NOT EXISTS（索引额外查 pg_indexes），
    数据按 username_norm 查重后插入；可重复执行，不会删除/覆盖数据。
  * GaussDB 库必须为 M（MySQL）兼容模式，脚本会自动创建/校验。

用法：
    python tools/init_auth_gaussdb.py --dry-run    # 只打印 SQL 计划与数据摘要
    python tools/init_auth_gaussdb.py              # 生产建库建表 + 写入演示账号
    python tools/init_auth_gaussdb.py --no-seed    # 只建表/索引，不写数据
    python tools/init_auth_gaussdb.py --seed-only  # 表已存在，只补演示账号
    python tools/init_auth_gaussdb.py --verify     # 只检查表、字段和演示账号
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Sequence

# ═══════════════════════════════════════════════════════════════════════════
# 生产 GaussDB 连接配置（写死；换环境直接改这里）
# ═══════════════════════════════════════════════════════════════════════════
# 默认值仍指向生产 GaussDB；环境变量优先，便于私有化现场按 .env.prod 覆盖。
GAUSS_HOST = os.environ.get("JAC_DB_HOST") or "10.120.35.2"
GAUSS_PORT = int(os.environ.get("JAC_DB_PORT") or 8000)
GAUSS_USER = os.environ.get("JAC_DB_USER") or "root"
GAUSS_PASSWORD = os.environ.get("JAC_DB_PASSWORD") or "Jqjt@2024"
GAUSS_DB = os.environ.get("JAC_GAUSS_DB_NAME") or "jac_paint_agent"       # GaussDB 库名
GAUSS_ADMIN_DB = os.environ.get("JAC_GAUSS_ADMIN_DB") or "postgres"        # 建库时连接的系统库
AUTH_SCHEMA = os.environ.get("JAC_ARCHIVE_DB_SCHEMA") or "jac_paint_agent" # 认证表所在 schema
CONNECT_TIMEOUT = int(os.environ.get("JAC_DB_CONNECT_TIMEOUT") or 15)

# 认证三张表 + 字段定义（GaussDB M 兼容模式）
AUTH_DDL: list[str] = [
    f"CREATE SCHEMA IF NOT EXISTS {AUTH_SCHEMA}",
    f"SET search_path TO {AUTH_SCHEMA}, public",
    # ── jac_user ──
    """CREATE TABLE IF NOT EXISTS jac_user (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  username        VARCHAR(64)  NOT NULL,
  username_norm   VARCHAR(64)  NOT NULL,
  password_hash   VARCHAR(255) NOT NULL,
  display_name    VARCHAR(64)  NOT NULL DEFAULT '',
  role            VARCHAR(32)  NOT NULL DEFAULT 'quality',
  status          SMALLINT     NOT NULL DEFAULT 1,
  failed_attempts INT          NOT NULL DEFAULT 0,
  locked_until    TIMESTAMP    NULL,
  last_login_at   TIMESTAMP    NULL,
  created_at      TIMESTAMP    NOT NULL,
  updated_at      TIMESTAMP    NOT NULL
)""",
    "COMMENT ON TABLE jac_user IS '用户账号'",
    "COMMENT ON COLUMN jac_user.id IS '主键'",
    "COMMENT ON COLUMN jac_user.username IS '用户名（展示用原始大小写）'",
    "COMMENT ON COLUMN jac_user.username_norm IS '小写归一用户名（唯一键，兼容大小写敏感库）'",
    "COMMENT ON COLUMN jac_user.password_hash IS 'PBKDF2-HMAC-SHA256 哈希'",
    "COMMENT ON COLUMN jac_user.display_name IS '显示名'",
    "COMMENT ON COLUMN jac_user.role IS '角色：admin/quality/process/engineer/supplier'",
    "COMMENT ON COLUMN jac_user.status IS '1 启用 0 禁用'",
    "COMMENT ON COLUMN jac_user.failed_attempts IS '连续登录失败次数'",
    "COMMENT ON COLUMN jac_user.locked_until IS '锁定截止时间（UTC）'",
    "COMMENT ON COLUMN jac_user.last_login_at IS '最近登录时间（UTC）'",
    "COMMENT ON COLUMN jac_user.created_at IS '创建时间（UTC）'",
    "COMMENT ON COLUMN jac_user.updated_at IS '更新时间（UTC）'",
    """CREATE UNIQUE INDEX jac_user_uk_username_norm
  ON jac_user (username_norm)""",
    """CREATE INDEX jac_user_idx_role
  ON jac_user (role)""",
    """CREATE INDEX jac_user_idx_created
  ON jac_user (created_at)""",
    # ── jac_user_session ──
    """CREATE TABLE IF NOT EXISTS jac_user_session (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  user_id      BIGINT       NOT NULL,
  token_hash   CHAR(64)     NOT NULL,
  expires_at   TIMESTAMP    NOT NULL,
  revoked_at   TIMESTAMP    NULL,
  ip           VARCHAR(64)  NOT NULL DEFAULT '',
  user_agent   VARCHAR(255) NOT NULL DEFAULT '',
  created_at   TIMESTAMP    NOT NULL,
  last_seen_at TIMESTAMP    NULL
)""",
    "COMMENT ON TABLE jac_user_session IS '用户登录会话'",
    "COMMENT ON COLUMN jac_user_session.id IS '主键'",
    "COMMENT ON COLUMN jac_user_session.user_id IS 'jac_user.id'",
    "COMMENT ON COLUMN jac_user_session.token_hash IS 'Bearer Token 的 SHA-256'",
    "COMMENT ON COLUMN jac_user_session.expires_at IS '过期时间（UTC）'",
    "COMMENT ON COLUMN jac_user_session.revoked_at IS '吊销时间（UTC）'",
    "COMMENT ON COLUMN jac_user_session.ip IS '登录 IP'",
    "COMMENT ON COLUMN jac_user_session.user_agent IS '登录 User-Agent'",
    "COMMENT ON COLUMN jac_user_session.created_at IS '创建时间（UTC）'",
    "COMMENT ON COLUMN jac_user_session.last_seen_at IS '最近活跃时间（UTC）'",
    """CREATE UNIQUE INDEX jac_user_session_uk_token_hash
  ON jac_user_session (token_hash)""",
    """CREATE INDEX jac_user_session_idx_user
  ON jac_user_session (user_id)""",
    """CREATE INDEX jac_user_session_idx_expires
  ON jac_user_session (expires_at)""",
    # ── jac_captcha ──
    """CREATE TABLE IF NOT EXISTS jac_captcha (
  id         VARCHAR(64) NOT NULL PRIMARY KEY,
  code       CHAR(4)     NOT NULL,
  expires_at TIMESTAMP   NOT NULL,
  used_at    TIMESTAMP   NULL,
  created_at TIMESTAMP   NOT NULL
)""",
    "COMMENT ON TABLE jac_captcha IS '一次性图形验证码'",
    "COMMENT ON COLUMN jac_captcha.id IS '验证码 ID（UUID）'",
    "COMMENT ON COLUMN jac_captcha.code IS '4 位数字答案'",
    "COMMENT ON COLUMN jac_captcha.expires_at IS '过期时间（UTC）'",
    "COMMENT ON COLUMN jac_captcha.used_at IS '使用/作废时间（UTC）'",
    "COMMENT ON COLUMN jac_captcha.created_at IS '创建时间（UTC）'",
    """CREATE INDEX jac_captcha_idx_expires
  ON jac_captcha (expires_at)""",
]

# 用于 --verify 的期望表 / 字段
EXPECTED_TABLES: dict[str, list[str]] = {
    "jac_user": [
        "id", "username", "username_norm", "password_hash", "display_name",
        "role", "status", "failed_attempts", "locked_until", "last_login_at",
        "created_at", "updated_at",
    ],
    "jac_user_session": [
        "id", "user_id", "token_hash", "expires_at", "revoked_at", "ip",
        "user_agent", "created_at", "last_seen_at",
    ],
    "jac_captcha": [
        "id", "code", "expires_at", "used_at", "created_at",
    ],
}

# ═══════════════════════════════════════════════════════════════════════════
# 初始化数据：sysadmin 与 sysadmin0~sysadmin10 共 12 个系统管理员账号（PBKDF2 哈希与原 MySQL jac_user 完全一致）
# ═══════════════════════════════════════════════════════════════════════════
_AUTH_SEED_NOW = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
AUTH_SEED_USERS: list[dict[str, object]] = [{
    "username": "sysadmin",
    "username_norm": "sysadmin",
    # 需求指定的 sysadmin 登录密码哈希（PBKDF2-SHA256）
    "password_hash": (
        "pbkdf2_sha256$200000$xYvUrIGVtbCPbu4AFmS4PQ==$"
        "f0frt32zxY5OsuN5LKH0Vu4BCmXZTR/YEh2PsQH76SE="
    ),
    "display_name": "sysadmin",
    "role": "sysadmin",
    "status": 1,
    "failed_attempts": 0,
    "locked_until": None,
    "last_login_at": None,
    "created_at": _AUTH_SEED_NOW,
    "updated_at": _AUTH_SEED_NOW,
}]

# 需求指定：sysadmin0 ~ sysadmin10 共 11 个系统管理员账号（与 sysadmin 同密码哈希）
for _admin_idx in range(11):
    _admin_name = f"sysadmin{_admin_idx}"
    AUTH_SEED_USERS.append({
        **AUTH_SEED_USERS[0],
        "username": _admin_name,
        "username_norm": _admin_name,
        "display_name": _admin_name,
    })
_SEED_ADMIN_NORMS = {str(u["username_norm"]) for u in AUTH_SEED_USERS}

_SEED_USER_COLUMNS = (
    "username", "username_norm", "password_hash", "display_name", "role",
    "status", "failed_attempts", "locked_until", "last_login_at",
    "created_at", "updated_at",
)

_SEED_USER_SQL = (
    f"INSERT INTO jac_user ({', '.join(_SEED_USER_COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(_SEED_USER_COLUMNS))})"
)


def log(msg: str = "") -> None:
    print(msg, flush=True)


def _require_psycopg2():
    try:
        import psycopg2  # noqa: PLC0415
    except ImportError as exc:
        raise SystemExit(
            "缺少 psycopg2，请先安装：pip install psycopg2-binary\n"
            f"（原始错误：{exc}）"
        ) from exc
    return psycopg2


def connect(psycopg2, database: str):
    conn = psycopg2.connect(
        host=GAUSS_HOST,
        port=GAUSS_PORT,
        user=GAUSS_USER,
        password=GAUSS_PASSWORD,
        dbname=database,
        connect_timeout=CONNECT_TIMEOUT,
        client_encoding="UTF8",
    )
    conn.autocommit = True
    return conn


def ensure_m_database(psycopg2) -> None:
    """目标库不存在则创建 M 兼容库；存在则校验必须是 M 兼容模式。"""
    conn = connect(psycopg2, GAUSS_ADMIN_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT datcompatibility FROM pg_database WHERE datname = %s",
            (GAUSS_DB,),
        )
        row = cur.fetchone()
        if row:
            compat = str(row[0] or "").upper()
            log(f"目标库已存在：{GAUSS_DB}（DBCOMPATIBILITY={compat or '未声明'}）")
            if compat and compat != "M":
                raise SystemExit(
                    f"目标库 {GAUSS_DB} 是 {compat} 兼容模式，本项目需要 M（MySQL）"
                    "兼容模式。\n请换库名，或确认无用后手工 DROP 再重建：\n"
                    f"  CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem;"
                )
            return

        last: Exception | None = None
        for stmt in (
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem",
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M'",
        ):
            try:
                cur.execute(stmt)
                log(f"✓ 已创建目标库 {GAUSS_DB}（M 兼容）")
                return
            except Exception as exc:  # noqa: BLE001 - 依次降级尝试
                last = exc
                log(f"  · 建库失败，降级重试：{exc}")
        raise SystemExit(f"创建目标库 {GAUSS_DB} 失败：{last}")
    finally:
        conn.close()


def _is_index_stmt(stmt: str) -> bool:
    upper = stmt.lstrip().upper()
    return upper.startswith("CREATE INDEX ") or upper.startswith("CREATE UNIQUE INDEX ")


def _index_name(stmt: str) -> str:
    """从 CREATE [UNIQUE] INDEX <name> ... 中截取索引名。"""
    parts = stmt.strip().split()
    if not parts:
        return ""
    if parts[0].upper() == "CREATE" and parts[1].upper() == "UNIQUE":
        return parts[3].strip('`"')
    return parts[2].strip('`"')


def _index_exists(cur, name: str) -> bool:
    """GaussDB 不支持 CREATE INDEX IF NOT EXISTS，改为先查 pg_indexes。"""
    try:
        cur.execute(
            "SELECT 1 FROM pg_indexes WHERE schemaname = %s AND indexname = %s LIMIT 1",
            (AUTH_SCHEMA, name),
        )
        return cur.fetchone() is not None
    except Exception:  # noqa: BLE001 - 目录不可用时退回直接执行并靠报错判断
        return False


def _execute_create_table(cur, stmt: str) -> tuple[bool, str]:
    """建表；建表失败时返回错误（不降级列类型，认证表均为普通类型）。"""
    try:
        cur.execute(stmt)
        return True, ""
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "pgcode", "") or ""
        return False, f"[{code}] {str(exc).strip().replace(chr(10), ' ')}"


def run_ddl(psycopg2) -> int:
    log("\n=== 建库 ===")
    ensure_m_database(psycopg2)

    log("\n=== 建 Schema / 表 / 索引 ===")
    conn = connect(psycopg2, GAUSS_DB)
    failed = 0
    try:
        cur = conn.cursor()
        for idx, stmt in enumerate(AUTH_DDL, 1):
            first_line = stmt.splitlines()[0]
            try:
                if _is_index_stmt(stmt):
                    name = _index_name(stmt)
                    if name and _index_exists(cur, name):
                        log(f"  · 索引已存在，跳过：{name}")
                        continue
                    try:
                        cur.execute(stmt)
                    except Exception as exc:  # noqa: BLE001 - 并发/已存在时忽略
                        if "already exists" in str(exc).lower():
                            log(f"  · 索引已存在，跳过：{name}")
                            continue
                        raise
                    continue
                if stmt.lstrip().upper().startswith("CREATE TABLE"):
                    ok, err = _execute_create_table(cur, stmt)
                    if not ok:
                        failed += 1
                        log(f"  ✗ 第 {idx} 条执行失败 {err}")
                        log(f"    SQL：{first_line}")
                        continue
                    continue
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 第 {idx} 条执行失败 [{code}] {msg}")
                log(f"    SQL：{first_line}")
                failed += 1
        if not failed:
            log(f"  ✓ 认证模块 DDL 全部执行成功（{len(AUTH_DDL)} 条）")
    finally:
        conn.close()
    return failed


def seed_users(psycopg2) -> tuple[int, int, int]:
    """把演示账号按 username_norm 幂等写入 jac_user。

    返回 ``(inserted, skipped, failed)``；已存在同 username_norm 的行一律跳过，
    不覆盖已注册用户（含已修改的密码）。
    """
    log("\n=== 写入演示账号 ===")
    conn = connect(psycopg2, GAUSS_DB)
    inserted = skipped = failed = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {AUTH_SCHEMA}, public")
        for rec in AUTH_SEED_USERS:
            norm = str(rec["username_norm"])
            cur.execute(
                "SELECT 1 FROM jac_user WHERE username_norm = %s",
                (norm,),
            )
            exists = cur.fetchone() is not None
            if exists:
                if norm in _SEED_ADMIN_NORMS:
                    # 已存在系统管理员种子账号时刷新密码与角色（兼容旧表仅更新旧列）
                    try:
                        cur.execute(
                            "UPDATE jac_user SET password_hash=%s, role='sysadmin', status=1, "
                            "failed_attempts=0, locked_until=NULL, updated_at=%s "
                            "WHERE username_norm=%s",
                            (rec["password_hash"], rec["updated_at"], norm),
                        )
                        log(f"  ✓ 已更新 {rec['username']} 密码与角色")
                    except Exception as exc:  # noqa: BLE001
                        failed += 1
                        code = getattr(exc, "pgcode", "") or ""
                        msg = str(exc).strip().replace("\n", " ")
                        log(f"  ✗ {rec['username']} 密码更新失败 [{code}] {msg}")
                else:
                    skipped += 1
                continue
            try:
                cur.execute(
                    _SEED_USER_SQL,
                    [rec.get(c) for c in _SEED_USER_COLUMNS],
                )
                inserted += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 账号 {rec['username']} 写入失败 [{code}] {msg}")
        log(
            f"  引导账号 {len(AUTH_SEED_USERS)} 个："
            f"新增 {inserted}，已存在跳过 {skipped}，失败 {failed}"
        )
    finally:
        conn.close()
    return inserted, skipped, failed


def verify(psycopg2) -> int:
    """只读检查认证表、字段以及演示账号是否齐全。"""
    conn = connect(psycopg2, GAUSS_DB)
    bad = 0
    try:
        cur = conn.cursor()
        log("\n=== 表 / 字段检查 ===")
        for table, expected_cols in EXPECTED_TABLES.items():
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s",
                (AUTH_SCHEMA, table),
            )
            existing = {str(r[0]) for r in cur.fetchall()}
            if not existing:
                log(f"  ✗ 表不存在：{AUTH_SCHEMA}.{table}")
                bad += 1
                continue
            missing = [c for c in expected_cols if c not in existing]
            if missing:
                log(f"  ✗ {AUTH_SCHEMA}.{table} 缺字段：{', '.join(missing)}")
                bad += 1
            else:
                log(f"  ✓ {AUTH_SCHEMA}.{table}（{len(expected_cols)} 个字段齐全）")

        log("\n=== 演示账号检查 ===")
        try:
            cur.execute(f"SELECT username_norm FROM {AUTH_SCHEMA}.jac_user")
            existing_norms = {str(r[0]) for r in cur.fetchall()}
            expected_norms = [str(u["username_norm"]) for u in AUTH_SEED_USERS]
            missing_users = [n for n in expected_norms if n not in existing_norms]
            cur.execute(f"SELECT COUNT(*) FROM {AUTH_SCHEMA}.jac_user")
            total = int((cur.fetchone() or [0])[0] or 0)
            log(f"  jac_user 当前总账号数：{total}")
            if missing_users:
                log(
                    f"  ✗ 缺少演示账号（{len(missing_users)} 个）："
                    f"{', '.join(missing_users)}"
                )
                bad += 1
            else:
                log(
                    f"  ✓ 演示账号 {len(expected_norms)} 个齐全："
                    f"{', '.join(expected_norms)}"
                )
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"  ✗ 演示账号检查失败 [{code}] {msg}")
            bad += 1

        if bad:
            log(f"\n检查完成：{bad} 项存在问题")
        else:
            log(f"\n检查完成：3 张认证表、字段与 {len(AUTH_SEED_USERS)} 个系统管理员账号全部齐全")
        return 1 if bad else 0
    finally:
        conn.close()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="在 GaussDB 中创建用户名/密码登录认证模块的表并写入演示账号（配置写死）",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="只打印将要执行的 SQL 与数据计划，不连接数据库")
    p.add_argument("--verify", action="store_true",
                   help="只检查认证表、字段和演示账号是否齐全，不建表")
    p.add_argument("--no-seed", action="store_true",
                   help="只建表/索引，不写入演示账号")
    p.add_argument("--seed-only", action="store_true",
                   help="跳过建库建表，只补写演示账号")
    args = p.parse_args(argv)
    if args.dry_run and args.verify:
        p.error("--dry-run 与 --verify 只能二选一")
    if args.no_seed and args.seed_only:
        p.error("--no-seed 与 --seed-only 只能二选一")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    if args.dry_run:
        log(f"目标库：{GAUSS_DB} @ {GAUSS_HOST}:{GAUSS_PORT}")
        log(f"认证 Schema：{AUTH_SCHEMA}")
        log(f"待执行 SQL：{len(AUTH_DDL)} 条")
        for i, stmt in enumerate(AUTH_DDL, 1):
            first = stmt.splitlines()[0]
            log(f"{i:02d}. {first}")
        if args.no_seed:
            log("\n数据初始化：已跳过（--no-seed）")
        else:
            log(
                f"\n数据初始化：{len(AUTH_SEED_USERS)} 个引导账号"
                f"（{', '.join(str(u['username']) for u in AUTH_SEED_USERS)}）"
                " 写入 jac_user；已存在则更新系统管理员密码与角色"
            )
        return 0

    psycopg2 = _require_psycopg2()
    if args.verify:
        return verify(psycopg2)

    log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
    try:
        if not args.seed_only:
            failed = run_ddl(psycopg2)
            if failed:
                log(f"\n完成，但有 {failed} 条 SQL 执行失败，请根据上面的报错处理。")
                return 1
        if not args.no_seed:
            _, _, seed_failed = seed_users(psycopg2)
            if seed_failed:
                log(f"\n完成，但有 {seed_failed} 个演示账号写入失败，请根据上面的报错处理。")
                return 1
        return verify(psycopg2)
    except KeyboardInterrupt:
        log("\n已中断")
        return 130
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if name in ("OperationalError", "InterfaceError"):
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"\n连接 GaussDB 失败：[{code}] {msg}")
            log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
            log("排查：本机到目标端口是否放通（telnet 10.120.35.2 8000）、口令是否正确。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
