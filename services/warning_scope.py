# -*- coding: utf-8 -*-
"""services.warning_scope —— 涂装预警工单展示范围与真实告警校验。

页面/接口只展示涂装工艺、设备、点位的 5 类真实判异告警；工单必须能追溯到
现存 ``jac_alarm_event`` 来源告警及真实扫描批次（run_id 非空，且不是测试清理批次）。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from services.warning_domains import PAINT_KINDS

SCOPE_FILE = Path(__file__).resolve().parents[1] / "conf" / "warning_scope.json"

_DEFAULT_SCOPE: dict[str, Any] = {
    "paintKinds": list(PAINT_KINDS),
    "excludeTestSources": ["测试通知"],
    "excludeLegacy": True,
    "requireSourceAlarmRun": True,
    "excludeTestRunError": True,
}


@lru_cache(maxsize=1)
def config() -> dict[str, Any]:
    data = dict(_DEFAULT_SCOPE)
    try:
        loaded = json.loads(SCOPE_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data.update(loaded)
    except (OSError, ValueError):
        pass
    return data


def reload_config() -> dict[str, Any]:
    config.cache_clear()
    return config()


def paint_kinds() -> list[str]:
    raw = config().get("paintKinds") or list(PAINT_KINDS)
    out: list[str] = []
    for item in raw:
        key = str(item or "").strip()
        if key in PAINT_KINDS and key not in out:
            out.append(key)
    return out or list(PAINT_KINDS)


def where_clause(alias: str = "t") -> tuple[str, list[Any]]:
    """返回展示范围 SQL（带占位符）与参数；alias 为主工单表别名。"""
    a = str(alias or "t")
    kinds = paint_kinds()
    marks = ", ".join(["%s"] * len(kinds))
    parts = [f"{a}.kind IN ({marks})"]
    params: list[Any] = list(kinds)
    cfg = config()
    if cfg.get("excludeLegacy", True):
        parts.append(f"COALESCE({a}.is_legacy, 0)=0")
    for source in cfg.get("excludeTestSources") or []:
        text = str(source or "").strip()
        if text:
            parts.append(f"COALESCE({a}.source, '')<>%s")
            params.append(text)
    if cfg.get("requireSourceAlarmRun", True):
        run_cond = (
            f"EXISTS (SELECT 1 FROM jac_alarm_event a "
            f"WHERE a.alarm_id={a}.alarm_id "
            "AND a.run_id IS NOT NULL AND a.run_id<>''"
            " AND EXISTS (SELECT 1 FROM jac_inspect_run r WHERE r.run_id=a.run_id"
        )
        if cfg.get("excludeTestRunError", True):
            run_cond += (
                " AND LOWER(COALESCE(r.error_text, '')) NOT LIKE '%%test%%'"
                " AND LOWER(COALESCE(r.error_text, '')) NOT LIKE '%%cleanup%%'"
            )
        run_cond += "))"
        parts.append(run_cond)
    return " AND ".join(parts), params


def sql(alias: str = "t") -> str:
    return where_clause(alias)[0]
