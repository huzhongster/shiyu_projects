"""轻量迁移器。

不引入 Alembic 的运行时依赖，用带版本号的 SQL 脚本自己管。
每个脚本在独立事务里执行，失败即回滚且不推进版本号。

用法：
    python -m app.migrate          # 升级到最新
    python -m app.migrate --status # 只看当前版本
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from sqlalchemy import text

from app.core.database import engine
from app.core.logging import configure_logging, get_logger

logger = get_logger("skillhub.migrate")

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
FILENAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")

_BOOTSTRAP = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    applied_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _discover() -> list[tuple[int, str, Path]]:
    if not MIGRATIONS_DIR.exists():
        return []
    found: list[tuple[int, str, Path]] = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        m = FILENAME_RE.match(path.name)
        if not m:
            logger.warning("迁移文件命名不合规，已忽略", extra={"extra_fields": {"file": path.name}})
            continue
        found.append((int(m.group(1)), m.group(2), path))
    versions = [v for v, _, _ in found]
    if len(versions) != len(set(versions)):
        raise RuntimeError(f"迁移版本号重复：{versions}")
    return found


def current_version() -> int:
    with engine.begin() as conn:
        conn.execute(text(_BOOTSTRAP))
        row = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).one()
    return int(row[0])


def upgrade() -> tuple[int, int]:
    """返回 (起始版本, 结束版本)。"""
    with engine.begin() as conn:
        conn.execute(text(_BOOTSTRAP))

    start = current_version()
    applied = 0

    for version, name, path in _discover():
        if version <= start:
            continue
        sql = path.read_text(encoding="utf-8")
        statements = [s.strip() for s in sql.split(";") if s.strip()]
        try:
            # DDL 在 SQLite 里不能完全回滚，但把语句包在事务里仍能保证
            # 出错时版本号不推进，便于人工修数据后重跑
            with engine.begin() as conn:
                for stmt in statements:
                    conn.execute(text(stmt))
                conn.execute(
                    text("INSERT INTO schema_migrations (version, name) VALUES (:v, :n)"),
                    {"v": version, "n": name},
                )
        except Exception as exc:
            logger.error(
                "迁移失败，已停止",
                extra={"extra_fields": {"version": version, "name": name, "reason": str(exc)}},
            )
            raise
        logger.info("迁移已应用", extra={"extra_fields": {"version": version, "name": name}})
        applied += 1

    end = current_version()
    logger.info(
        "迁移完成", extra={"extra_fields": {"from": start, "to": end, "applied": applied}}
    )
    return start, end


def main(argv: list[str] | None = None) -> int:
    configure_logging("INFO")
    parser = argparse.ArgumentParser(description="SkillHub 数据库迁移")
    parser.add_argument("--status", action="store_true", help="只打印当前版本")
    args = parser.parse_args(argv)

    version = current_version()
    if args.status:
        print(f"当前数据库版本：{version}")
        for v, name, _ in _discover():
            print(f"  [{'x' if v <= version else ' '}] {v:04d} {name}")
        return 0

    start, end = upgrade()
    print(f"迁移完成：{start} -> {end}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
