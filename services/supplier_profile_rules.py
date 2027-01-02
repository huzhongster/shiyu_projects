# -*- coding: utf-8 -*-
"""供应商画像来料维度口径（与 upstream_etl/profile/metrics.py 保持一致）。

Web 侧的实时明细查询需要按与画像快照完全相同的口径重算来料指标：

* 供应商编码 / 名称 / supplier_id 归一顺序与 upstream_etl 一致；
* 合格判定关键词、缺陷等级映射、致命等级、重复不合格分组、AOG 兜底
  全部读取 ``conf/supplier_profile_weights.json`` 的 ``profile.incoming``；
* ``compute_incoming`` / ``analyze_incoming`` 只做纯计算，不访问数据库。

这样前端实时钻取看到的分子/分母/筛选结果才能与画像快照里的
``iqc_pass_rate / iqc_ppm / iqc_critical_cnt / iqc_repeat_rate`` 对得上。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from core.paths import CONF_DIR, PROJECT_ROOT

logger = logging.getLogger("jac_s800.supplier_profile_rules")

WEIGHTS_FILENAME = "supplier_profile_weights.json"

_WS = re.compile(r"\s+")
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


class ProfileConfigError(RuntimeError):
    """画像权重配置文件缺失或格式错误。"""


def _weights_candidates() -> list[Path]:
    out: list[Path] = []
    env_path = (os.environ.get("JAC_SUPPLIER_PROFILE_WEIGHTS") or "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        out.append(p if p.is_absolute() else PROJECT_ROOT / p)
    out.append(CONF_DIR / WEIGHTS_FILENAME)
    # 开发/单测环境兼容：Docker 镜像不拷贝 upstream_etl/，所以上面 conf/ 是首选。
    out.append(PROJECT_ROOT / "upstream_etl" / "conf" / WEIGHTS_FILENAME)
    return out


def resolve_weights_path(path: Path | str | None = None) -> Path:
    if path:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = PROJECT_ROOT / target
        if not target.is_file():
            raise ProfileConfigError(f"画像权重配置不存在：{target}")
        return target
    for candidate in _weights_candidates():
        if candidate.is_file():
            return candidate
    tried = "、".join(str(p) for p in _weights_candidates())
    raise ProfileConfigError(f"画像权重配置不存在，已尝试：{tried}")


@lru_cache(maxsize=8)
def _read_weights_cached(path_text: str, mtime_ns: int, size: int) -> dict[str, Any]:
    del mtime_ns, size  # 仅用于让缓存随文件变化失效
    raw = json.loads(Path(path_text).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw.get("dims"):
        raise ProfileConfigError(f"画像权重配置缺少 dims：{path_text}")
    return raw


def load_weights(path: Path | str | None = None) -> dict[str, Any]:
    """读取画像权重配置（优先 ``conf/supplier_profile_weights.json``）。"""
    target = resolve_weights_path(path)
    stat = target.stat()
    try:
        return _read_weights_cached(str(target), stat.st_mtime_ns, stat.st_size)
    except ProfileConfigError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProfileConfigError(f"画像权重配置解析失败：{target}: {exc}") from exc


def profile_section(weights: dict[str, Any], key: str) -> dict[str, Any]:
    section = (weights or {}).get("profile") or {}
    if not isinstance(section, dict):
        return {}
    value = section.get(key)
    return dict(value) if isinstance(value, dict) else {}


# ============================================================
# 供应商身份归一（逐行对照 upstream_etl/profile/identity.py）
# ============================================================
def norm_code(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper()
    if not s or s in {"NONE", "NULL", "-"}:
        return None
    return s


def norm_name(value: Any) -> str | None:
    if value is None:
        return None
    s = _WS.sub("", str(value).strip())
    return s or None


class SupplierResolver:
    """code↔name、supplier_id→code 学习与解析（first-wins，与上游一致）。"""

    def __init__(self) -> None:
        self._code_by_name: dict[str, str] = {}
        self._name_by_code: dict[str, str] = {}
        self._code_by_sid: dict[str, str] = {}
        self.unresolved: dict[str, int] = {}

    def learn(
        self,
        code: Any = None,
        name: Any = None,
        supplier_id: Any = None,
    ) -> None:
        c = norm_code(code)
        n = norm_name(name)
        sid = str(supplier_id).strip() if supplier_id not in (None, "") else None
        if c and n:
            self._code_by_name.setdefault(n, c)
            self._name_by_code.setdefault(c, str(name).strip())
        if c and sid:
            self._code_by_sid.setdefault(sid, c)

    def learn_rows(self, rows: Iterable[dict[str, Any]]) -> None:
        for row in rows:
            if not isinstance(row, dict):
                continue
            self.learn(
                code=row.get("supplier_code"),
                name=row.get("supplier_name"),
                supplier_id=row.get("supplier_id"),
            )

    def name_for(self, code: Any) -> str | None:
        c = norm_code(code)
        return self._name_by_code.get(c) if c else None

    def resolve(
        self,
        row: dict[str, Any],
        *,
        table: str = "",
    ) -> tuple[str | None, str | None]:
        c = norm_code(row.get("supplier_code"))
        n_raw = row.get("supplier_name")
        n = str(n_raw).strip() if n_raw not in (None, "") else None
        if not c:
            nn = norm_name(n_raw)
            if nn and nn in self._code_by_name:
                c = self._code_by_name[nn]
        if not c and row.get("supplier_id") not in (None, ""):
            c = self._code_by_sid.get(str(row.get("supplier_id")).strip())
        if c:
            return c, self._name_by_code.get(c) or n
        label = n or (
            f"id={row.get('supplier_id')}"
            if row.get("supplier_id") not in (None, "")
            else "unknown"
        )
        key = f"unresolved:{label}"
        self.unresolved[f"{table}:{label}"] = (
            self.unresolved.get(f"{table}:{label}", 0) + 1
        )
        return key, n

    # ── 只读诊断辅助（用于实时明细页面说明解析口径）──
    def summary(self) -> dict[str, Any]:
        return {
            "codeByName": len(self._code_by_name),
            "nameByCode": len(self._name_by_code),
            "codeBySupplierId": len(self._code_by_sid),
            "unresolved": dict(self.unresolved),
        }


# ============================================================
# 值解析 / 合格判定（逐行对照 upstream_etl/profile/metrics.py）
# ============================================================
def to_num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        f = float(value)
        return None if (math.isnan(f) or math.isinf(f)) else f
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        m = _NUM_RE.search(s)
        if not m:
            return None
        try:
            f = float(m.group(0))
        except ValueError:
            return None
    return None if (math.isnan(f) or math.isinf(f)) else f


def _norm_text(value: Any) -> str:
    return "" if value is None else str(value)


def judge_ok(
    value: Any,
    ok_keywords: Iterable[str],
    ng_keywords: Iterable[str],
) -> bool | None:
    s = _norm_text(value).strip()
    if not s:
        return None
    low = s.lower()
    for k in ng_keywords:
        if str(k).lower() in low:
            return False
    for k in ok_keywords:
        if str(k).lower() in low:
            return True
    return None


def incoming_config(weights: dict[str, Any]) -> dict[str, Any]:
    cfg = profile_section(weights, "incoming")
    raw_map = cfg.get("defect_level_map") or {}
    level_map = {
        str(k).upper(): str(v)
        for k, v in raw_map.items()
    } if isinstance(raw_map, dict) else {}
    return {
        "ok_keywords": list(cfg.get("ok_keywords") or ["合格"]),
        "ng_keywords": list(cfg.get("ng_keywords") or ["不合格"]),
        "defect_level_map": level_map,
        "critical_level": str(cfg.get("critical_level") or "致命"),
        "repeat_min_lots": int(cfg.get("repeat_min_lots") or 2),
        "use_aog_when_zero": bool(cfg.get("use_aog_when_zero", True)),
    }


def normalize_defect_level(raw_level: Any, level_map: dict[str, str]) -> str:
    level_raw = _norm_text(raw_level).strip()
    return level_map.get(level_raw.upper(), level_raw)


def defect_type_of(row: dict[str, Any]) -> str:
    return _norm_text(row.get("defect_type")).strip() or "未知"


class IncomingAnalysis:
    """来料维度完整中间结果（画像指标 + 明细筛选所需的全部上下文）。"""

    def __init__(self) -> None:
        self.metrics: dict[str, dict[str, Any]] = {}
        self.names: dict[str, str] = {}
        self.lots: dict[str, dict[str, Any]] = {}
        self.lots_by_supplier: dict[str, list[str]] = defaultdict(list)
        self.insp_to_lot: dict[str, tuple[str, str]] = {}
        # 与输入 inspections 等长：解析出的供应商编码 / 批次聚合键（明细查询复用）
        self.inspection_codes: list[str | None] = []
        self.inspection_lots: list[str | None] = []
        self.badness: list[dict[str, Any]] = []
        # 与输入 badness 等长：匹配成功为命中信息，否则为 None
        self.badness_matches: list[dict[str, Any] | None] = []
        self.bad_diag: dict[str, Any] = {}
        self.badness_present = False
        self.lot_defect_types: dict[str, set[str]] = defaultdict(set)
        self.critical_lots: dict[str, set[str]] = defaultdict(set)
        self.ng_lots: dict[str, set[str]] = defaultdict(set)
        self.repeat_lots: dict[str, set[str]] = defaultdict(set)
        self.group_lots: dict[str, dict[str, set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )
        self.shared_defect_types: dict[str, set[str]] = defaultdict(set)
        self.cfg: dict[str, Any] = {}
        self.lot_facts: dict[str, dict[str, Any]] = {}

    # ── 常用查询辅助 ──
    def is_critical_lot(self, code: str, lot_key: str) -> bool:
        return lot_key in self.critical_lots.get(code, set())

    def is_repeat_lot(self, code: str, lot_key: str) -> bool:
        return lot_key in self.repeat_lots.get(code, set())

    def display_name(self, code: str) -> str | None:
        return self.names.get(code) or None

    def lot_info(self, code: str, lk: str) -> dict[str, Any] | None:
        return self.lots.get(lk)

    def metric_value(self, code: str, key: str) -> Any:
        return (self.metrics.get(code) or {}).get(key)


def analyze_incoming(
    inspections: list[dict[str, Any]],
    badness: list[dict[str, Any]],
    resolver: SupplierResolver,
    weights: dict[str, Any],
) -> IncomingAnalysis:
    """完整复刻 upstream ``compute_incoming``，并保留明细诊断所需中间态。"""
    cfg = incoming_config(weights)
    result = IncomingAnalysis()
    result.cfg = cfg
    ok_kw = cfg["ok_keywords"]
    ng_kw = cfg["ng_keywords"]
    level_map = cfg["defect_level_map"]
    critical_level = cfg["critical_level"]
    repeat_min = cfg["repeat_min_lots"]
    use_aog = cfg["use_aog_when_zero"]

    lots: dict[str, dict[str, Any]] = result.lots
    insp_to_lot: dict[str, tuple[str, str]] = result.insp_to_lot
    lots_by_supplier: dict[str, list[str]] = result.lots_by_supplier

    for row in inspections:
        if not isinstance(row, dict):
            result.inspection_codes.append(None)
            result.inspection_lots.append(None)
            continue
        code, name = resolver.resolve(row, table="ods_qms_incoming_inspection")
        if not code:
            result.inspection_codes.append(None)
            result.inspection_lots.append(None)
            continue
        lot_key = str(row.get("form_no") or row.get("id"))
        lk = f"{code}\u0001{lot_key}"
        result.inspection_codes.append(code)
        result.inspection_lots.append(lk)
        if lk not in lots:
            lots[lk] = {
                "code": code,
                "name": name,
                "lot_key": lot_key,
                "judges": [],
                "poor": 0.0,
                "qualified": 0.0,
                "aog": 0.0,
                "material": str(row.get("code") or row.get("name") or ""),
            }
            lots_by_supplier[code].append(lk)
        info = lots[lk]
        info["judges"].append(row.get("final_judgment"))
        info["poor"] += to_num(row.get("poor_number")) or 0.0
        info["qualified"] += to_num(row.get("qualified_number")) or 0.0
        info["aog"] += to_num(row.get("aog_number")) or 0.0
        if row.get("id") is not None:
            insp_to_lot[str(row["id"])] = (code, lk)

    # 不良明细按 fb_id 关联检验主表；并行记录 badness_matches 供明细查询使用
    bad_diag: dict[str, Any] = {"badness_rows": len(badness), "matched": 0, "unmatched": 0}
    critical_lots: dict[str, set[str]] = result.critical_lots
    lot_defect_types: dict[str, set[str]] = result.lot_defect_types
    bad_matches: list[dict[str, Any] | None] = []

    for row in badness:
        if not isinstance(row, dict):
            bad_matches.append(None)
            bad_diag["unmatched"] += 1
            continue
        fb = row.get("fb_id")
        hit = insp_to_lot.get(str(fb)) if fb is not None else None
        if not hit:
            bad_diag["unmatched"] += 1
            bad_matches.append(None)
            continue
        bad_diag["matched"] += 1
        code, lk = hit
        level = normalize_defect_level(row.get("defect_level"), level_map)
        is_critical = level == critical_level
        if is_critical:
            critical_lots[code].add(lk)
        dtype = defect_type_of(row)
        lot_defect_types[lk].add(dtype)
        bad_matches.append({
            "fb_id": fb,
            "inspection_id": str(fb),
            "supplier_code": code,
            "lot_key": lk,
            "normalized_level": level,
            "is_critical": is_critical,
            "defect_type": dtype,
        })

    result.badness = list(badness)
    result.badness_matches = bad_matches
    result.bad_diag = bad_diag
    result.badness_present = len(badness) > 0

    for code, supplier_lots in lots_by_supplier.items():
        total = len(supplier_lots)
        if total == 0:
            continue
        ok_lots = 0
        ng_lots: list[str] = []
        poor_sum = qual_sum = aog_sum = 0.0
        for lk in supplier_lots:
            info = lots[lk]
            verdicts = [judge_ok(j, ok_kw, ng_kw) for j in info["judges"]]
            known = [v for v in verdicts if v is not None]
            is_ok = bool(known) and all(known) and len(known) == len(verdicts)
            info["verdicts"] = verdicts
            info["is_ok"] = is_ok
            info["is_ng"] = not is_ok
            if is_ok:
                ok_lots += 1
            else:
                ng_lots.append(lk)
            poor_sum += info["poor"]
            qual_sum += info["qualified"]
            aog_sum += info["aog"]

        pass_rate = round(ok_lots / total * 100.0, 2)
        units = qual_sum + poor_sum
        used_aog = False
        if units <= 0 and use_aog and aog_sum > 0:
            units = aog_sum + poor_sum
            used_aog = True
        ppm = round(poor_sum / units * 1_000_000.0, 2) if units > 0 else None

        repeated: set[str] = set()
        groups: dict[str, set[str]] = defaultdict(set)
        shared_types: set[str] = set()
        if result.badness_present:
            critical_cnt: float | None = float(len(critical_lots.get(code, set())))
            if ng_lots:
                for lk in ng_lots:
                    info = lots[lk]
                    dtypes = lot_defect_types.get(lk) or {"未知"}
                    for dtype in dtypes:
                        key = f"{info['material']}\u0001{dtype}"
                        groups[key].add(lk)
                for key, ls in groups.items():
                    if len(ls) >= repeat_min:
                        repeated |= ls
                        # 记录重复组的缺陷类型（\u0001 后一段）用于上下文展示
                        for lk in ls:
                            shared_types |= (
                                lot_defect_types.get(lk) or {"未知"}
                            )
                repeat_rate: float | None = round(
                    len(repeated) / len(ng_lots) * 100.0, 2
                )
            else:
                repeat_rate = 0.0
        else:
            critical_cnt = None
            repeat_rate = None

        result.ng_lots[code] = set(ng_lots)
        result.repeat_lots[code] = repeated
        result.group_lots[code] = dict(groups)
        result.shared_defect_types[code] = shared_types
        result.lot_facts[code] = {
            "okLots": ok_lots,
            "ngLots": len(ng_lots),
            "totalLots": total,
            "poorSum": poor_sum,
            "qualifiedSum": qual_sum,
            "aogSum": aog_sum,
            "units": units,
            "usedAog": used_aog,
            "criticalLots": len(critical_lots.get(code, set())),
            "repeatLots": len(repeated),
            "repeatMinLots": repeat_min,
        }
        display_name = lots[supplier_lots[0]].get("name")
        if display_name and code not in result.names:
            result.names[code] = str(display_name)
        result.metrics[code] = {
            "iqc_pass_rate": pass_rate,
            "iqc_ppm": ppm,
            "iqc_critical_cnt": critical_cnt,
            "iqc_repeat_rate": repeat_rate,
        }
    return result


def compute_incoming(
    inspections: list[dict[str, Any]],
    badness: list[dict[str, Any]],
    resolver: SupplierResolver,
    weights: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """上游同签名入口：返回 ``({code: indicators}, {diag, names})``。"""
    analysis = analyze_incoming(inspections, badness, resolver, weights)
    diag = {
        "badness": analysis.bad_diag,
        "suppliers": len(analysis.lots_by_supplier),
    }
    return analysis.metrics, {"diag": diag, "names": analysis.names}


def incoming_definitions(weights: dict[str, Any]) -> dict[str, Any]:
    """返回前端“口径说明”直接可渲染的规则（全部来自配置，不写死阈值）。"""
    cfg = incoming_config(weights)
    dim = next(
        (d for d in (weights.get("dims") or []) if isinstance(d, dict)
         and d.get("code") == "incoming"),
        {},
    )
    indicators = []
    for ind in dim.get("indicators") or []:
        if not isinstance(ind, dict):
            continue
        indicators.append({
            "key": ind.get("key"),
            "name": ind.get("name"),
            "unit": ind.get("unit"),
            "weight": ind.get("weight"),
        })
    return {
        "weightsVersion": (weights or {}).get("version"),
        "snapshotDays": ((weights or {}).get("window") or {}).get("snapshot_days"),
        "okKeywords": cfg["ok_keywords"],
        "ngKeywords": cfg["ng_keywords"],
        "defectLevelMap": cfg["defect_level_map"],
        "criticalLevel": cfg["critical_level"],
        "repeatMinLots": cfg["repeat_min_lots"],
        "useAogWhenZero": cfg["use_aog_when_zero"],
        "indicators": indicators,
        "formulas": [
            {
                "key": "iqc_pass_rate",
                "name": "批次合格率",
                "formula": "合格批次数 / 总批次数 × 100",
                "rule": "同一 form_no（缺失用 id）聚合批次；批次内所有检验判定都明确且全部合格才算合格，含空/未知判定按不合格处理。",
            },
            {
                "key": "iqc_ppm",
                "name": "不合格 PPM",
                "formula": "不合格数量合计 / (合格数量合计 + 不合格数量合计) × 1,000,000",
                "rule": "当合格+不合格数量合计≤0 时，若配置允许且 AOG 数量>0，分母改用 AOG+不合格数量；分母≤0 时指标为空。",
            },
            {
                "key": "iqc_critical_cnt",
                "name": "致命缺陷数",
                "formula": "缺陷等级归一后等于致命等级的批次数量",
                "rule": "不良明细按 fb_id 关联检验主表；仅当窗口内存在不良明细时计算，否则为空。",
            },
            {
                "key": "iqc_repeat_rate",
                "name": "重复不合格率",
                "formula": "重复不合格批次数 / 不合格批次数 × 100",
                "rule": "不合格批次按（物料编码或名称, 缺陷类型）分组，组内批次数≥重复阈值的批次记为重复；无不良明细时为空。",
            },
        ],
    }


__all__ = [
    "ProfileConfigError",
    "WEIGHTS_FILENAME",
    "resolve_weights_path",
    "load_weights",
    "profile_section",
    "norm_code",
    "norm_name",
    "SupplierResolver",
    "to_num",
    "judge_ok",
    "incoming_config",
    "normalize_defect_level",
    "defect_type_of",
    "IncomingAnalysis",
    "analyze_incoming",
    "compute_incoming",
    "incoming_definitions",
]
