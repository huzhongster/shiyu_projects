"""五维展示口径：把现有六维画像的 change + claim 合并为「变更与索赔」。

底层 `profile.engine` 仍保留六维计算与 JSON/CSV 输出，Web 落库和展示使用五维：
incoming / process / delivery / rectify / change_claim。

合并规则保证总分不漂移：
- 维度贡献 = 原 change、claim 两个维度贡献之和；
- 维度权重 = 原 change、claim 两个维度权重之和（默认 10 + 10 = 20）；
- 维度得分由贡献倒推，保证 ``score * weight / 100 == contribution``；
- 指标权重按来源维度权重占比归一（70/30 -> 35/15，60/40 -> 30/20）。
"""
from __future__ import annotations

from typing import Any, Mapping

FIVE_DIM_ORDER = ("incoming", "process", "delivery", "rectify", "change_claim")
CHANGE_CLAIM_CODE = "change_claim"
CHANGE_CLAIM_NAME = "变更与索赔"
DEFAULT_CHANGE_CLAIM_WEIGHT = 20.0


def _num(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _copy_dim(dim: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(dim)
    out["indicators"] = [dict(i) for i in (dim.get("indicators") or []) if isinstance(i, Mapping)]
    return out


def _merge_change_claim(dims_by_code: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    sources = [dims_by_code[c] for c in ("change", "claim") if c in dims_by_code]
    if not sources:
        return None

    total_weight = sum(_num(d.get("weight")) for d in sources)
    if total_weight <= 0:
        total_weight = DEFAULT_CHANGE_CLAIM_WEIGHT
    contribution = round(
        sum(_num(d.get("contribution")) for d in sources), 2
    )
    score = round(contribution * 100.0 / total_weight, 2) if total_weight else None

    indicators: list[dict[str, Any]] = []
    for src in sources:
        src_code = str(src.get("code") or "")
        src_weight = _num(src.get("weight"))
        ratio = (src_weight / total_weight) if total_weight > 0 else 1.0 / len(sources)
        for ind in src.get("indicators") or []:
            if not isinstance(ind, Mapping):
                continue
            node = dict(ind)
            source_weight = _num(ind.get("weight"))
            node["weight"] = round(source_weight * ratio, 2)
            node["sourceDim"] = src_code
            node["sourceWeight"] = source_weight
            indicators.append(node)

    missing_parts = [str(d.get("code") or "") for d in sources if d.get("missing")]
    missing = len(missing_parts) == len(sources) and bool(sources)
    return {
        "code": CHANGE_CLAIM_CODE,
        "name": CHANGE_CLAIM_NAME,
        "weight": round(total_weight, 2),
        "score": score,
        "contribution": contribution,
        "missing": missing,
        "missingParts": missing_parts,
        "indicators": indicators,
    }


def to_five_dims(supplier: Mapping[str, Any]) -> list[dict[str, Any]]:
    """六维供应商画像 → 五维展示维度（保持稳定顺序）。"""
    raw_dims = [d for d in (supplier.get("dims") or []) if isinstance(d, Mapping)]
    by_code: dict[str, Mapping[str, Any]] = {}
    for dim in raw_dims:
        code = str(dim.get("code") or "")
        if code and code not in by_code:
            by_code[code] = dim

    out: list[dict[str, Any]] = []
    for code in FIVE_DIM_ORDER:
        if code == CHANGE_CLAIM_CODE:
            merged = _merge_change_claim(by_code)
            if merged is not None:
                out.append(merged)
            continue
        dim = by_code.get(code)
        if dim is not None:
            out.append(_copy_dim(dim))

    # 兼容未来新增的非标准维度：按原顺序附加，避免静默丢失
    known = set(FIVE_DIM_ORDER) | {"change", "claim"}
    for dim in raw_dims:
        code = str(dim.get("code") or "")
        if code and code not in known:
            out.append(_copy_dim(dim))
    return out


def five_missing_dims(dims: list[dict[str, Any]]) -> list[str]:
    """五维口径下的缺失维度 code 列表。"""
    return [str(d.get("code")) for d in dims if d.get("missing")]
