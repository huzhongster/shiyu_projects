"""画像口径配置加载（conf/supplier_profile_weights.json）。"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("upstream_etl.profile.config")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_WEIGHTS_PATH = ROOT_DIR / "conf" / "supplier_profile_weights.json"


class ProfileConfigError(RuntimeError):
    pass


def load_weights(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path else DEFAULT_WEIGHTS_PATH
    if not target.is_file():
        raise ProfileConfigError(f"画像权重配置不存在：{target}")
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not raw.get("dims"):
        raise ProfileConfigError(f"画像权重配置缺少 dims：{target}")
    logger.info(
        "[画像配置] 加载 path=%s version=%s 维度数=%d 窗口天数=%s",
        target, raw.get("version"), len(raw["dims"]),
        raw.get("window", {}).get("snapshot_days"),
    )
    return raw


def profile_section(weights: dict[str, Any], key: str) -> dict[str, Any]:
    return (weights.get("profile") or {}).get(key) or {}


def indicator_keys(weights: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for dim in weights.get("dims", []):
        for ind in dim.get("indicators", []):
            out.append(ind["key"])
    return out
