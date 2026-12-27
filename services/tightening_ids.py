# -*- coding: utf-8 -*-
"""services.tightening_ids —— 拧紧异常稳定 ID 约定（TS-05 共用）。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from routes.api_v1.envelope import parse_time

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = ROOT / "conf" / "tightening_alert_rules.json"

__all__ = ["alert_config", "aggregate_minutes", "bucket_start", "dedupe_key_for", "anomaly_id_for"]


def alert_config() -> dict[str, Any]:
    try:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def aggregate_minutes() -> int:
    try:
        return max(1, int(alert_config().get("aggregateMinutes") or 60))
    except (TypeError, ValueError):
        return 60


def bucket_start(value: Any) -> datetime | None:
    dt = value if isinstance(value, datetime) else parse_time(value)
    if not dt:
        return None
    total = aggregate_minutes()
    minute = (dt.minute // total) * total
    return dt.replace(minute=minute, second=0, microsecond=0)


def dedupe_key_for(serial: str, metric: str, rule_key: str, start: Any) -> str:
    bucket = bucket_start(start)
    btext = bucket.strftime("%Y-%m-%d %H:%M") if bucket else "unknown"
    return f"{serial}|{metric}|{rule_key}|{btext}"


def anomaly_id_for(dedupe_key: str) -> str:
    digest = hashlib.sha1(dedupe_key.encode("utf-8"), usedforsecurity=False).hexdigest()[:16].upper()
    return f"ANM-TS-{digest}"
