# -*- coding: utf-8 -*-
"""services.health_snapshot —— health-v1 日评分快照归档。

运行时 ``/equipment/health`` 仍以 MES 日快照为源；本模块把同一份评分结果
按日幂等归档到 ``jac_health_score_snapshot``，供页面优先读取、审计与日任务使用。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from core.cache import clear_prefix
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now

logger = logging.getLogger("jac_s800.health_snapshot")

__all__ = ["write_latest", "write_date", "count", "write_all", "clear_date"]

VERSION = "health-v1"

#: 进程内已经告警过的「陈旧快照日」，避免 10 分钟一轮把日志刷满
_STALE_WARNED: set[str] = set()


def _json(value: Any) -> str | None:
    return json.dumps(value, ensure_ascii=False, default=str) if value is not None else None


def _rows_from_health(
    data: dict[str, Any],
    mask_meta: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    snapshot_date = data.get("snapshotDate")
    rows = []
    for row in data.get("latest") or []:
        b = dict(row.get("scoreBreakdown") or {})
        code = row.get("equipment") or ""
        extra_mask = (mask_meta or {}).get(code)
        if extra_mask:
            b = {**b, "mask": dict(extra_mask)}
            if extra_mask.get("evaluationVersion"):
                b["evaluationVersion"] = extra_mask.get("evaluationVersion")
        rows.append({
            "snapshot_date": snapshot_date,
            "equipment_id": row.get("equipment") or "",
            "health_score": row.get("score"),
            "score_margin": (b.get("margin") or {}).get("score"),
            "score_trend": (b.get("trend") or {}).get("score"),
            "score_window": (b.get("window") or {}).get("score"),
            "score_legacy": row.get("scoreLegacy"),
            "score_version": row.get("scoreVersion") or VERSION,
            "degrade_metric": row.get("metric") or None,
            "current_value": row.get("current"),
            "threshold_value": row.get("threshold"),
            "failure_window": row.get("window") or None,
            "maintain_window": row.get("maintain") or None,
            "root_cause_cat": row.get("cause") or None,
            "confidence": row.get("confidence"),
            "breakdown": _json(b) if b else None,
            "source_snapshot_date": snapshot_date,
            "source": "mes",
            "run_id": None,
            "computed_at": fmt_time(now()),
        })
    return rows


def _insert_rows(
    rows: list[dict[str, Any]],
    run_id: str | None = None,
    *,
    replace_date: str | None = None,
) -> int:
    if not rows and not replace_date:
        return 0
    for row in rows:
        row["run_id"] = run_id
    cols = [
        "snapshot_date", "equipment_id", "health_score", "score_margin", "score_trend",
        "score_window", "score_legacy", "score_version", "degrade_metric", "current_value",
        "threshold_value", "failure_window", "maintain_window", "root_cause_cat", "confidence",
        "breakdown", "source_snapshot_date", "source", "run_id", "computed_at",
    ]
    sql = (
        "INSERT INTO jac_health_score_snapshot (" + ", ".join(cols) + ") VALUES ("
        + ", ".join(["%s"] * len(cols)) +
        ") ON DUPLICATE KEY UPDATE health_score=VALUES(health_score), "
        "score_margin=VALUES(score_margin), score_trend=VALUES(score_trend), "
        "score_window=VALUES(score_window), score_legacy=VALUES(score_legacy), "
        "score_version=VALUES(score_version), degrade_metric=VALUES(degrade_metric), "
        "current_value=VALUES(current_value), threshold_value=VALUES(threshold_value), "
        "failure_window=VALUES(failure_window), maintain_window=VALUES(maintain_window), "
        "root_cause_cat=VALUES(root_cause_cat), confidence=VALUES(confidence), "
        "breakdown=VALUES(breakdown), source_snapshot_date=VALUES(source_snapshot_date), "
        "run_id=VALUES(run_id), computed_at=VALUES(computed_at)"
    )
    with dao_base.transaction() as cur:
        if replace_date:
            cur.execute(
                "DELETE FROM jac_health_score_snapshot WHERE snapshot_date=%s",
                [str(replace_date)[:10]],
            )
        if rows:
            cur.executemany(sql, [[row.get(c) for c in cols] for row in rows])
    return len(rows)


def clear_date(snapshot_date: str) -> dict[str, Any]:
    """清理指定日期的健康快照归档（显式重算为空结果时使用）。"""
    day = str(snapshot_date or "")[:10]
    deleted = 0
    with dao_base.transaction() as cur:
        cur.execute(
            "DELETE FROM jac_health_score_snapshot WHERE snapshot_date=%s",
            [day],
        )
        deleted = int(getattr(cur, "rowcount", 0) or 0)
    clear_prefix("services.equipment.rows")
    logger.info("设备健康快照归档清理完成 | date=%s deleted=%d", day, deleted)
    return {"written": 0, "deleted": deleted, "date": day, "version": VERSION}


def count(snapshot_date: str | None = None) -> int:
    if snapshot_date:
        row = dao_base.query_one(
            "SELECT COUNT(*) AS n FROM jac_health_score_snapshot WHERE snapshot_date=%s",
            [snapshot_date],
        ) or {}
    else:
        row = dao_base.query_one("SELECT COUNT(*) AS n FROM jac_health_score_snapshot") or {}
    return int(row.get("n") or 0)


def write_latest(*, run_id: str | None = None) -> dict[str, Any]:
    """写最新 MES 健康快照；已存在同日/同版本时跳过。

    归档日 = MES ``mes_equipment_health`` 里最新的一天，**不是**今天。MES 停更时
    这里会一直跳过同一个旧日期，所以返回值与日志都带上 ``stale``/``ageDays``，
    否则调度器只会安静地报 ok，没人知道上游断了一个月。
    """
    from services import equipment as equipment_service

    data = equipment_service.health(prefer_archive=False, include_calendar=False)
    day = data.get("snapshotDate") or ""
    freshness = data.get("freshness") or {}
    age_days = freshness.get("ageDays")
    stale = bool(freshness.get("stale"))
    version = VERSION
    if stale and day not in _STALE_WARNED:
        _STALE_WARNED.add(day)
        logger.warning(
            "设备健康快照源数据陈旧 | MES 最新快照日=%s 距今 %s 天，"
            "归档将停在旧日期；请检查上游 mes_equipment_health 写入",
            day, age_days,
        )
    existing = dao_base.query_one(
        "SELECT COUNT(*) AS n FROM jac_health_score_snapshot "
        "WHERE snapshot_date=%s AND score_version=%s", [day, version],
    ) or {}
    if int(existing.get("n") or 0) >= len(data.get("latest") or []):
        logger.info(
            "设备健康快照跳过（同日/同版本已存在）| date=%s version=%s existing=%s stale=%s age_days=%s",
            day, version, existing.get("n"), stale, age_days,
        )
        return {"written": 0, "skipped": True, "date": day, "version": version,
                "ageDays": age_days, "stale": stale}
    rows = _rows_from_health(data)
    written = _insert_rows(rows, run_id=run_id)
    clear_prefix("services.equipment.rows")
    logger.info(
        "设备健康快照写入完成 | date=%s version=%s rows=%d run_id=%s stale=%s age_days=%s",
        day, version, written, run_id or "-", stale, age_days,
    )
    return {"written": written, "skipped": False, "date": day, "version": version,
            "ageDays": age_days, "stale": stale}


def write_date(
    snapshot_date: str,
    *,
    run_id: str | None = None,
    mask_meta: dict[str, dict[str, Any]] | None = None,
    replace: bool = False,
) -> dict[str, Any]:
    """写指定 MES 快照日（用于回填/ETL 归档）；mask_meta 进入 breakdown JSON。

    ``replace=True`` 时先删除该日期旧归档再写入（仅用于显式重算目标日）。
    """
    from services import equipment as equipment_service

    data = equipment_service.health(
        snapshot_date=snapshot_date, prefer_archive=False, include_calendar=False,
    )
    rows = _rows_from_health(data, mask_meta=mask_meta)
    written = _insert_rows(
        rows, run_id=run_id,
        replace_date=snapshot_date if replace else None,
    )
    clear_prefix("services.equipment.rows")
    logger.info(
        "设备健康快照写入完成 | date=%s version=%s rows=%d run_id=%s replace=%s",
        snapshot_date, VERSION, written, run_id or "-", replace,
    )
    return {"written": written, "date": snapshot_date, "version": VERSION}


def write_all(*, run_id: str | None = None) -> dict[str, Any]:
    """回填 MES 中全部 79 个快照日。"""
    from services import equipment as equipment_service

    # 回填必须从 MES 取全部 79 个日期；snapshot_map 在归档有数据后会只返回归档日期
    dates = list(equipment_service._rows_by_date_mes())
    total = 0
    for day in dates:
        data = equipment_service.health(
            snapshot_date=day, prefer_archive=False, include_calendar=False,
        )
        total += _insert_rows(_rows_from_health(data), run_id=run_id)
    clear_prefix("services.equipment.rows")
    logger.info(
        "设备健康快照全量回填完成 | dates=%d rows=%d run_id=%s",
        len(dates), total, run_id or "-",
    )
    return {"dates": len(dates), "written": total}
