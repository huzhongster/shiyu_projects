# -*- coding: utf-8 -*-
"""backfill_health_scores.py —— 把 mes_equipment_health 升级为 health-v1。

默认 dry-run，只打印分布和前 10 台对比；确认后执行::

    python poc_demo_data/scripts/backfill_health_scores.py --apply

脚本会：
1. 缺列时补 score_margin/score_trend/score_window/score_legacy/score_version；
2. 按设备按日期顺序重算 7,900 条快照；
3. 保留旧 health_score 到 score_legacy，写入健康分与三项分；
4. 已标记 health-v1 的行跳过，可重复执行。

注意：这是显式的运维回填，不使用只读的 jac_db；连接参数来自 .env。
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "skills" / "_shared")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import jac_health_score as H  # noqa: E402


COLUMNS = {
    "score_margin": "DECIMAL(5,1) DEFAULT NULL COMMENT '阈值余量分（0-100，权重0.60）'",
    "score_trend": "DECIMAL(5,1) DEFAULT NULL COMMENT '趋势分（0-100，权重0.25）'",
    "score_window": "DECIMAL(5,1) DEFAULT NULL COMMENT '故障窗口分（0-100，权重0.15）'",
    "score_legacy": "DECIMAL(5,1) DEFAULT NULL COMMENT 'health-v1 之前的旧分（审计用）'",
    "score_version": "VARCHAR(16) DEFAULT NULL COMMENT '评分模型版本，如 health-v1'",
}


def bootstrap_env(explicit: str | None = None) -> str:
    """加载运行环境（``.env.{env}`` + ``config/env/{env}/db_config.json``）。"""
    from core.config_env import bootstrap_environment

    return str(bootstrap_environment(explicit)["env"])


def connect():
    """MES 业务库连接（方言由 ``JAC_DB_DIALECT`` 决定，见 ``core.db_driver``）。"""
    from core import db_driver
    from core.config_manager import get_db_config

    return db_driver.connect(get_db_config(), autocommit=False)


def missing_columns(conn) -> set[str]:
    from core import db_driver
    from core.config_manager import get_db_config

    cfg = get_db_config()
    namespace = cfg.schema or cfg.database
    with conn.cursor() as cur:
        cur.execute(
            db_driver.sql_columns(cfg.dialect),
            (namespace, "mes_equipment_health"),
        )
        existing = {row["name"] for row in cur.fetchall()}
    return set(COLUMNS) - existing


def ensure_columns(conn, apply: bool) -> set[str]:
    """补列（方言无关）。

    GaussDB（PG 系）不支持内联 ``COMMENT '...'``，所以注释拆成
    ``COMMENT ON COLUMN`` 单独发；MySQL 保持一条 ALTER 搞定。
    """
    import re

    from core import db_driver

    missing = missing_columns(conn)
    if not missing:
        return set()
    print("[schema] 缺少列：" + ", ".join(sorted(missing)))
    if not apply:
        print("[schema] dry-run 不执行 ALTER；加 --apply 后自动补齐")
        return missing
    gauss = db_driver.resolve_dialect(getattr(conn, "dialect", None)) == db_driver.GAUSS
    for name in sorted(missing):
        ddl = COLUMNS[name]
        comment = None
        if gauss:
            m = re.search(r"\s+COMMENT\s+'((?:[^']|'')*)'\s*$", ddl, re.IGNORECASE)
            if m:
                ddl, comment = ddl[: m.start()].strip(), m.group(1).replace("''", "'")
        stmt = f"ALTER TABLE mes_equipment_health ADD COLUMN {name} {ddl}"
        print("[schema] " + stmt)
        with conn.cursor() as cur:
            cur.execute(stmt)
            if gauss and comment:
                cur.execute(
                    "COMMENT ON COLUMN mes_equipment_health."
                    f"{name} IS '{comment.replace(chr(39), chr(39) * 2)}'"
                )
    conn.commit()
    return missing


def load_rows(conn):
    # SELECT * 兼容“尚未加列”的 dry-run：缺列时 row.get() 自然为 None
    sql = "SELECT * FROM mes_equipment_health ORDER BY equipment_id, snapshot_date, id"
    with conn.cursor() as cur:
        cur.execute(sql)
        return list(cur.fetchall())


def build_updates(rows, skip_version=True):
    history: dict[str, list[float]] = defaultdict(list)
    updates = []
    preview = []
    skipped = 0
    for row in rows:
        equipment = str(row.get("equipment_id") or "")
        asof = row.get("snapshot_date")
        if isinstance(asof, date):
            asof_text = asof.isoformat()
        else:
            asof_text = str(asof or "")[:10]
        ratio = H.threshold_ratio(row.get("current_value"), row.get("threshold_value"))
        if ratio is not None:
            history[equipment].append(ratio)
        if skip_version and str(row.get("score_version") or "") == H.MODEL_VERSION:
            skipped += 1
            continue
        result = H.score_snapshot(
            current=row.get("current_value"),
            threshold=row.get("threshold_value"),
            ratio_history=history[equipment],
            failure_window=row.get("failure_window"),
            asof=asof_text,
        )
        legacy = row.get("health_score") if row.get("score_legacy") is None else row.get("score_legacy")
        # 若旧列为空（历史上没有分），把新分当作 legacy 的兜底值，避免审计字段为空
        if legacy is None:
            legacy = result["total"]
        updates.append((
            result["margin"]["score"], result["trend"]["score"], result["window"]["score"],
            result["total"], legacy, H.MODEL_VERSION, row["id"],
        ))
        if len(preview) < 10:
            preview.append({
                "equipment": equipment,
                "date": asof_text,
                "legacy": legacy,
                "score": result["total"],
                "band": result["band"],
                "margin": result["margin"]["score"],
                "trend": result["trend"]["score"],
                "window": result["window"]["score"],
            })
    return updates, preview, skipped


def main() -> int:
    ap = argparse.ArgumentParser(description="把设备健康快照回填为 health-v1")
    ap.add_argument("--apply", action="store_true", help="真正写库；缺省只 dry-run")
    ap.add_argument("--force", action="store_true", help="已 health-v1 的行也重算")
    ap.add_argument("--env", "-e", default=None,
                    help="运行环境 test / prod（默认取 JAC_ENV，否则 test）")
    args = ap.parse_args()

    print(f"[env ] {bootstrap_env(args.env)}")
    conn = connect()
    try:
        missing = ensure_columns(conn, args.apply)
        rows = load_rows(conn)
        if not rows:
            print("mes_equipment_health 为空，退出")
            return 0
        updates, preview, skipped = build_updates(rows, skip_version=not args.force)
        dist = Counter()
        for row in updates:
            dist[H.band_of(row[3])] += 1
        print(f"rows={len(rows)} pending={len(updates)} skipped_health_v1={skipped}")
        print("new band distribution:", dict(dist))
        print("first 10:")
        for row in preview:
            print("  {date} {equipment} legacy={legacy} -> score={score} ({band}) "
                  "[margin={margin} trend={trend} window={window}]".format(**row))
        if missing and not args.apply:
            return 0
        if not args.apply:
            print("dry-run：未写库。确认后加 --apply")
            return 0
        if not updates:
            print("没有需要更新的行")
            return 0
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE mes_equipment_health SET score_margin=%s, score_trend=%s, "
                "score_window=%s, health_score=%s, score_legacy=%s, score_version=%s "
                "WHERE id=%s",
                updates,
            )
        conn.commit()
        print(f"已回填 {len(updates)} 行")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
