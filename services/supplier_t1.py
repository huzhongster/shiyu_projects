# -*- coding: utf-8 -*-
"""T1 级供应商质量画像 —— 六维建模（来料合格率 / 过程能力 / 交付履约 /
整改及时率 / 变更频次 / 索赔），输出红/黄/绿风险等级。

设计要点
--------
1. **复用既有算分内核**：加权、锚点插值、评级、一票否决全在
   ``skills/_shared/jac_supplier_score.py``。本模块只做两件事：
   ① 换一份配置（``conf/supplier_t1_weights.json``，六维权重按 T1 口径重排）；
   ② 补两个既有画像没有的维度 —— ``change``（变更频次）与 ``claim``（索赔）。
   前四维（incoming / process / delivery / rectify）的指标与 anchors 与既有
   ``conf/supplier_score_weights.json`` **逐字一致**，只有维度权重不同，
   所以两个页面的「来料合格率 92 分」是同一个口径，不会打架。
2. **不新增 MES 表**：变更/索赔从既有只读事实推导 ——
   - 变更：``mes_iqc_inspection`` 中判定不合格但处置为「让步接收」的批次
     （已批准的规格偏离）+ ``mes_rectify_order`` 中来源为工程变更类的工单；
   - 索赔：``mes_iqc_inspection`` 中判定不合格且处置为「退货」的批次，
     金额 = Σ 不良件数 × 缺陷等级单价（单价见配置 ``derivation.claim``）。
   口径写在配置里，改配置就能改推导方式，不用动代码。
3. **结果落归档库**：``jac_supplier_t1_profile`` + 两张事件明细表，
   同一 ``(snapshot_date, supplier_code)`` 复算覆盖（DELETE + INSERT）。
4. **band 与 risk_level 并存**：``band``（红/黄/绿）按评级映射且一票否决强制红，
   只用于展示与过滤；``risk_level``（高/中/低）沿用既有 scorecard 口径，不互相回写。
5. **无数据不能算优秀**：窗口内既无 IQC 也无整改单时，变更/索赔两维返回 ``None``，
   由内核按剩余权重归一（其它维度照常计分），而不是给 100 分冤枉供应商。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Sequence

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from core.paths import CONF_DIR
from dao import base as dao
from routes.api_v1.envelope import as_float, now, round_or_none
from skills._shared import jac_db, jac_supplier_score as engine
from services import supplier_score as score

logger = logging.getLogger("jac_s800.supplier_t1")

__all__ = [
    "WINDOW_DAYS",
    "load_config",
    "band_of",
    "band_code",
    "dimensions",
    "recompute",
    "profiles",
    "profile",
    "trend",
    "summary",
    "ensure",
]

#: 画像只覆盖 T1 级（T2/T3 用既有 scorecard 的穿透分体现）
TARGET_LEVEL = "T1"
#: 指标统计窗口（天）。必须与 conf/supplier_t1_weights.json::window.snapshot_days、
#: services/supplier_score.py::WINDOW_DAYS 一致。
WINDOW_DAYS = 28
#: 红黄绿展示顺序（红在前，先看坏的）
BAND_ORDER = {"红": 0, "黄": 1, "绿": 2}

_CFG_PATH = CONF_DIR / "supplier_t1_weights.json"


# ══════════════════════════════════════════════════════════════════════
# 配置
# ══════════════════════════════════════════════════════════════════════
@ttl_cache(300, name="services.supplier_t1.config")
def load_config() -> dict[str, Any]:
    """T1 配置。文件缺失/损坏时降级到既有六维配置并打警告（不 500）。"""
    try:
        return engine.load_config(str(_CFG_PATH))
    except Exception as exc:  # noqa: BLE001
        logger.error("T1 评分配置不可用，降级到通用配置: %s", exc)
        return engine.load_config()


def _cfg() -> dict[str, Any]:
    return load_config()


def dimensions() -> list[dict[str, Any]]:
    """T1 六维定义（含权重、指标清单与锚点），前端雷达图/明细表直接用。"""
    out: list[dict[str, Any]] = []
    for dim in _cfg().get("dims", []):
        out.append({
            "code": dim["code"],
            "name": dim["name"],
            "weight": float(dim.get("weight", 0)),
            "indicators": [
                {
                    "key": ind["key"],
                    "name": ind["name"],
                    "weight": float(ind.get("weight", 0)),
                    "unit": ind.get("unit", ""),
                    "anchors": ind.get("anchors") or [],
                }
                for ind in dim.get("indicators", [])
            ],
        })
    return out


def band_of(grade: str | None, *, veto: bool = False,
            cfg: dict[str, Any] | None = None) -> str:
    """评级 → 红/黄/绿。一票否决强制红。"""
    bands = (_cfg() if cfg is None else cfg).get("bands") or {}
    if veto:
        return str(bands.get("veto_band") or "红")
    mapping = bands.get("by_grade") or {"A": "绿", "B": "绿", "C": "黄", "D": "红", "E": "红"}
    return str(mapping.get(str(grade or "").strip(), "红"))


def band_code(band: str | None) -> str:
    """红/黄/绿 → red/yellow/green（前端上色用）。"""
    codes = (_cfg().get("bands") or {}).get("codes") or {}
    return str(codes.get(str(band or "").strip(), "red"))


# ══════════════════════════════════════════════════════════════════════
# 变更 / 索赔：从既有 MES 事实推导
# ══════════════════════════════════════════════════════════════════════
def _derivation() -> dict[str, Any]:
    return _cfg().get("derivation") or {}


def _has_window_data(code: str, lo: date, hi: date) -> bool:
    """窗口内是否存在任何 IQC 或整改单 —— 没有就说明「无数据」，不是「无问题」。"""
    try:
        row = jac_db.query_one(
            "SELECT COUNT(*) AS n FROM mes_iqc_inspection "
            "WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s",
            (code, lo, hi),
        )
        if row and int(row.get("n") or 0) > 0:
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("变更/索赔取数失败（IQC）%s: %s", code, exc)
        return False
    try:
        row = jac_db.query_one(
            "SELECT COUNT(*) AS n FROM mes_rectify_order "
            "WHERE supplier_code=%s AND DATE(create_time) BETWEEN %s AND %s",
            (code, lo, hi),
        )
        return bool(row and int(row.get("n") or 0) > 0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("整改单不可用（变更来源判空跳过）: %s", exc)
        return False


def _change_events(code: str, lo: date, hi: date) -> tuple[list[dict[str, Any]], set[str]]:
    """变更事件：让步接收批次（IQC）+ 工程变更类整改单。返回 ``(事件, 涉及物料集合)``。"""
    rule = _derivation().get("change") or {}
    dispositions = [str(x) for x in (rule.get("iqc_dispositions") or ["让步接收"])]
    sources = [str(x) for x in (rule.get("rectify_sources") or ["变更", "工程变更", "ECN"])]
    events: list[dict[str, Any]] = []

    marks = ", ".join(["%s"] * len(dispositions))
    try:
        rows = jac_db.query(
            "SELECT batch_no, material_no, material_name, MIN(inspect_date) AS occurred_on, "
            "       SUM(defect_qty) AS qty "
            "FROM mes_iqc_inspection "
            f"WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s "
            f"  AND judge_result='不合格' AND disposition IN ({marks}) "
            "GROUP BY batch_no, material_no, material_name",
            tuple([code, lo, hi] + dispositions), limit=500,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取变更（让步接收）失败 %s: %s", code, exc)
        rows = []
    # 一张批次单会拆成多条检验项记录：按批次归并成一条变更事件，
    # 物料取不良件数最多的那一项（明细里不必把同一批次的每个检验项都列一遍）。
    batches: dict[str, dict[str, Any]] = {}
    for r in rows:
        batch = (r.get("batch_no") or "").strip()
        if not batch:
            continue
        qty = as_float(r.get("qty")) or 0.0
        item = batches.setdefault(batch, {
            "batch": batch,
            "occurredOn": str(r.get("occurred_on") or "")[:10],
            "qty": 0.0,
            "materials": set(),
            "materialNo": "",
            "materialName": "",
            "best": -1.0,
        })
        item["qty"] += qty
        mat = (r.get("material_no") or "").strip()
        if mat:
            item["materials"].add(mat)
        if qty > item["best"]:
            item["best"] = qty
            item["materialNo"] = mat
            item["materialName"] = (r.get("material_name") or "").strip()
    for item in batches.values():
        events.append({
            "eventNo": f"iqc:{item['batch']}",
            "source": "iqc",
            "refNo": item["batch"],
            "materialNo": item["materialNo"],
            "materialName": item["materialName"],
            "occurredOn": item["occurredOn"],
            "qty": round(item["qty"], 2),
            "reason": (f"判定不合格但让步接收（涉及 {len(item['materials'])} 种物料）"
                       if len(item["materials"]) > 1
                       else "判定不合格但让步接收（已批准的规格偏离）"),
        })

    if sources:
        marks = ", ".join(["%s"] * len(sources))
        try:
            rows = jac_db.query(
                "SELECT rw_no, problem_desc, create_time FROM mes_rectify_order "
                f"WHERE supplier_code=%s AND source IN ({marks}) "
                "  AND DATE(create_time) BETWEEN %s AND %s",
                tuple([code] + sources + [lo, hi]), limit=200,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("整改单变更来源不可用 %s: %s", code, exc)
            rows = []
        for r in rows:
            rw = (r.get("rw_no") or "").strip()
            events.append({
                "eventNo": f"rw:{rw}",
                "source": "rectify",
                "refNo": rw,
                "materialNo": "",
                "materialName": "",
                "occurredOn": str(r.get("create_time") or "")[:10],
                "qty": 0.0,
                "reason": (r.get("problem_desc") or "").strip()[:255],
            })
    materials = {m for item in batches.values() for m in item["materials"] if m}
    return events, materials


def _claim_events(code: str, lo: date, hi: date) -> list[dict[str, Any]]:
    """索赔事件：退货批次 × 缺陷等级单价。"""
    rule = _derivation().get("claim") or {}
    dispositions = [str(x) for x in (rule.get("iqc_dispositions") or ["退货"])]
    unit_map = {str(k): float(v) for k, v in (rule.get("unit_amount_by_level") or {}).items()}
    default_amount = float(rule.get("default_unit_amount") or 50)

    marks = ", ".join(["%s"] * len(dispositions))
    try:
        rows = jac_db.query(
            "SELECT batch_no, material_no, material_name, defect_level, "
            "       MIN(inspect_date) AS occurred_on, SUM(defect_qty) AS qty "
            "FROM mes_iqc_inspection "
            f"WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s "
            f"  AND judge_result='不合格' AND disposition IN ({marks}) "
            "GROUP BY batch_no, material_no, material_name, defect_level",
            tuple([code, lo, hi] + dispositions), limit=500,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取索赔（退货）失败 %s: %s", code, exc)
        return []

    events: list[dict[str, Any]] = []
    for r in rows:
        level = (r.get("defect_level") or "").strip()
        qty = as_float(r.get("qty")) or 0.0
        # 退货批次里「本检验项合格」的行 defect_qty 为 0，不构成索赔明细，剔除
        if qty <= 0:
            continue
        unit = unit_map.get(level, default_amount)
        batch = (r.get("batch_no") or "").strip()
        mat = (r.get("material_no") or "").strip()
        events.append({
            "eventNo": f"rt:{batch}:{mat}:{level or '未分级'}",
            "batchNo": batch,
            "materialNo": mat,
            "materialName": (r.get("material_name") or "").strip(),
            "defectLevel": level,
            "defectQty": round(qty, 2),
            "unitAmount": round(unit, 2),
            "amount": round(qty * unit, 2),
            "occurredOn": str(r.get("occurred_on") or "")[:10],
        })
    return events


def change_metrics(code: str, lo: date, hi: date) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """变更频次维度的指标与事件明细。无任何数据 → ``({}, [])``。"""
    if not _has_window_data(code, lo, hi):
        return {}, []
    events, materials = _change_events(code, lo, hi)
    batches = {e["refNo"] for e in events if e.get("source") == "iqc"}
    return {
        "chg_cnt": float(len(batches)),
        "chg_material_cnt": float(len(materials)),
    }, events


def claim_metrics(code: str, lo: date, hi: date) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """索赔维度的指标与事件明细。无任何数据 → ``({}, [])``。"""
    if not _has_window_data(code, lo, hi):
        return {}, []
    events = _claim_events(code, lo, hi)
    batches = {e["batchNo"] for e in events if e.get("batchNo")}
    total = sum(float(e.get("amount") or 0) for e in events)
    return {
        "claim_cnt": float(len(batches)),
        "claim_amount": round(total / 10000.0, 4),  # 元 → 万元
    }, events


# ══════════════════════════════════════════════════════════════════════
# 算分
# ══════════════════════════════════════════════════════════════════════
def _t1_master() -> dict[str, dict[str, Any]]:
    return {c: r for c, r in score._master().items()
            if (r.get("level_code") or "").strip() == TARGET_LEVEL}


def _child_scores(snap: date) -> dict[str, float]:
    """直接下级的自身分（取既有 scorecard，T2/T3 无下级，total 即自身分）。"""
    try:
        rows = dao.query(
            "SELECT supplier_code, total_score FROM jac_supplier_scorecard "
            "WHERE snapshot_date=%s", (snap,), limit=2000,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("既有算分卡不可读（穿透降级）: %s", exc)
        return {}
    out: dict[str, float] = {}
    for r in rows:
        code = (r.get("supplier_code") or "").strip()
        val = as_float(r.get("total_score"))
        if code and val is not None:
            out[code] = float(val)
    return out


def _metrics_of(code: str, snap: date) -> dict[str, float]:
    """28 天窗口内的全部指标（前四维直接复用既有聚合函数，口径零偏差）。"""
    lo = snap - timedelta(days=WINDOW_DAYS - 1)
    m: dict[str, float] = {}
    for fn in (score._iqc_metrics, score._process_metrics, score._delivery_metrics):
        try:
            m.update(fn(code, lo, snap))
        except Exception as exc:  # noqa: BLE001
            logger.warning("指标聚合中断 %s/%s: %s", code, getattr(fn, "__name__", fn), exc)
    try:
        m.update(score._rectify_metrics(code, snap))
    except Exception as exc:  # noqa: BLE001
        logger.warning("整改指标聚合中断 %s: %s", code, exc)
    return m


def _compute_all(snap: date) -> list[dict[str, Any]]:
    cfg = _cfg()
    master = _t1_master()
    if not master:
        return []
    kids = score._children_map(score._master())
    child_scores = _child_scores(snap)
    lo = snap - timedelta(days=WINDOW_DAYS - 1)

    out: list[dict[str, Any]] = []
    for code, row in master.items():
        if not (row.get("coop_status") in (None, "", "在供", "试供")):
            continue
        metrics = _metrics_of(code, snap)
        try:
            chg_m, chg_events = change_metrics(code, lo, snap)
            claim_m, claim_events = claim_metrics(code, lo, snap)
            metrics.update(chg_m)
            metrics.update(claim_m)
        except Exception as exc:  # noqa: BLE001
            logger.warning("变更/索赔推导失败 %s: %s", code, exc)
            chg_events, claim_events = [], []
        veto = score.veto_reason(code, snap, row)
        children = [child_scores[c] for c in kids.get(code, []) if c in child_scores]
        res = engine.compute(metrics, veto_reason=veto, children=children,
                             level=TARGET_LEVEL, cfg=cfg)
        band = band_of(res["grade"], veto=bool(veto), cfg=cfg)
        out.append({
            "code": code,
            "name": (row.get("supplier_name") or "").strip(),
            "level_code": (row.get("level_code") or TARGET_LEVEL).strip(),
            "metrics": metrics,
            "result": res,
            "band": band,
            "change_events": chg_events,
            "claim_events": claim_events,
            "children": [c for c in kids.get(code, [])],
        })
    out.sort(key=lambda x: (BAND_ORDER.get(x["band"], 9),
                            -(x["result"]["risk_score"] or 0),
                            x["result"]["total_score"]))
    return out


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _insert_sql(table: str, data: dict[str, Any]) -> str:
    cols = ", ".join(f"`{k}`" for k in data)
    marks = ", ".join(["%s"] * len(data))
    return f"INSERT INTO `{dao.assert_table(table)}` ({cols}) VALUES ({marks})"


def recompute(snapshot: Any = None) -> dict[str, Any]:
    """重算并覆盖某快照的 T1 画像（幂等，只算 T1 级）。"""
    snap = score._resolve_snapshot(snapshot)
    cards = _compute_all(snap)
    if not cards:
        return {"snapshot": snap.isoformat(), "suppliers": 0, "written": 0,
                "reason": "mes_supplier 中无 T1 供应商或不可读"}
    cfg_version = str(_cfg().get("version", "1.0"))

    try:
        with dao.transaction() as cur:
            for table in ("jac_supplier_t1_change_event", "jac_supplier_t1_claim_event",
                          "jac_supplier_t1_profile"):
                cur.execute(f"DELETE FROM `{dao.assert_table(table)}` WHERE snapshot_date=%s", (snap,))
    except Exception as exc:  # noqa: BLE001
        logger.error("清理旧 T1 画像失败 snapshot=%s: %s", snap, exc)
        raise

    written = 0
    for card in cards:
        res = card["result"]
        payload = {
            "snapshot_date": snap.isoformat(),
            "supplier_code": card["code"],
            "supplier_name": card["name"],
            "level_code": card["level_code"],
            "total_score": res["total_score"],
            "grade": res["grade"],
            "grade_label": res["grade_label"],
            "band": card["band"],
            "risk_level": res["risk_level"],
            "risk_score": res["risk_score"],
            "veto_flag": res["veto_flag"],
            "veto_reason": res["veto_reason"],
            "dims": _json(res["dims"]),
            "metrics": _json(card["metrics"]),
            "engine_version": cfg_version,
        }
        try:
            dao.execute(_insert_sql("jac_supplier_t1_profile", payload), list(payload.values()))
        except Exception as exc:  # noqa: BLE001
            logger.error("写入 T1 画像失败 %s: %s", card["code"], exc)
            continue
        written += 1

        for ev in card["change_events"]:
            data = {
                "snapshot_date": snap.isoformat(),
                "supplier_code": card["code"],
                "event_no": ev["eventNo"],
                "source": ev["source"],
                "ref_no": ev["refNo"],
                "material_no": ev["materialNo"],
                "material_name": ev["materialName"],
                "occurred_on": ev.get("occurredOn") or None,
                "qty": ev.get("qty") or 0,
                "reason": ev.get("reason") or "",
            }
            try:
                dao.execute(_insert_sql("jac_supplier_t1_change_event", data), list(data.values()))
            except Exception as exc:  # noqa: BLE001
                logger.warning("写入变更事件失败 %s/%s: %s", card["code"], ev["eventNo"], exc)

        for ev in card["claim_events"]:
            data = {
                "snapshot_date": snap.isoformat(),
                "supplier_code": card["code"],
                "event_no": ev["eventNo"],
                "batch_no": ev["batchNo"],
                "material_no": ev["materialNo"],
                "material_name": ev["materialName"],
                "defect_level": ev["defectLevel"],
                "defect_qty": ev["defectQty"],
                "unit_amount": ev["unitAmount"],
                "amount": ev["amount"],
                "occurred_on": ev.get("occurredOn") or None,
            }
            try:
                dao.execute(_insert_sql("jac_supplier_t1_claim_event", data), list(data.values()))
            except Exception as exc:  # noqa: BLE001
                logger.warning("写入索赔事件失败 %s/%s: %s", card["code"], ev["eventNo"], exc)

    logger.info("T1 画像重算完成 snapshot=%s suppliers=%d", snap, written)
    return {"snapshot": snap.isoformat(), "suppliers": len(cards), "written": written,
            "computedAt": now()}


# ══════════════════════════════════════════════════════════════════════
# 读取
# ══════════════════════════════════════════════════════════════════════
_PROFILE_COLS = (
    "id, snapshot_date, supplier_code, supplier_name, level_code, total_score, grade, "
    "grade_label, band, risk_level, risk_score, veto_flag, veto_reason, dims, metrics, "
    "engine_version, computed_at"
)


def ensure(snapshot: Any = None) -> date:
    """确保某快照已有 T1 画像，没有就地重算一次。"""
    snap = score._resolve_snapshot(snapshot)
    try:
        n = dao.count("jac_supplier_t1_profile", "snapshot_date=%s", (snap,))
    except Exception as exc:  # noqa: BLE001
        logger.warning("T1 画像不可读（首次启动？）: %s", exc)
        n = 0
    if not n:
        recompute(snap)
    return snap


def _dims(raw: Any) -> list[dict[str, Any]]:
    dims = dao.payload_of(raw, []) or []
    if not isinstance(dims, list):
        return []
    order = {d["code"]: i for i, d in enumerate(dimensions())}
    out = [{**d} for d in dims if isinstance(d, dict)]
    out.sort(key=lambda d: order.get(d.get("code"), 99))
    return out


def _process_of(metrics: dict[str, Any]) -> dict[str, Any]:
    """过程质量快照（T1 卡片上「结合过程质量分析」的那几个数）。"""
    return {
        "cpkMin": round_or_none(as_float(metrics.get("cpk_min")), 3),
        "cpkOkPct": round_or_none(as_float(metrics.get("cpk_ok_pct")), 2),
        "spcRed": int(as_float(metrics.get("spc_red")) or 0),
        "spcJudge": int(as_float(metrics.get("spc_judge")) or 0),
    }


def _row_out(raw: dict[str, Any]) -> dict[str, Any]:
    metrics = dao.payload_of(raw.get("metrics"), {}) or {}
    if not isinstance(metrics, dict):
        metrics = {}
    veto = bool(raw.get("veto_flag"))
    band = (raw.get("band") or "").strip() or band_of(raw.get("grade"), veto=veto)
    return {
        "code": (raw.get("supplier_code") or "").strip(),
        "name": (raw.get("supplier_name") or "").strip(),
        "level": (raw.get("level_code") or TARGET_LEVEL).strip(),
        "snapshotDate": str(raw.get("snapshot_date"))[:10],
        "score": round_or_none(as_float(raw.get("total_score")), 2),
        "grade": (raw.get("grade") or "").strip(),
        "gradeLabel": (raw.get("grade_label") or "").strip(),
        "band": band,
        "bandCode": band_code(band),
        "risk": (raw.get("risk_level") or "低").strip(),
        "riskScore": round_or_none(as_float(raw.get("risk_score")), 2),
        "veto": veto,
        "vetoReason": (raw.get("veto_reason") or "").strip(),
        "dims": [
            {
                "code": d.get("code"),
                "name": d.get("name"),
                "weight": d.get("weight"),
                "score": d.get("score"),
                "contribution": d.get("contribution"),
                "indicators": d.get("indicators") or [],
            }
            for d in _dims(raw.get("dims"))
        ],
        "metrics": {k: (round_or_none(as_float(v), 4) if isinstance(v, (int, float)) else v)
                    for k, v in metrics.items()},
        "process": _process_of(metrics),
        "computedAt": str(raw.get("computed_at") or "")[:19],
        "engineVersion": (raw.get("engine_version") or "").strip(),
    }


def summary(snap: date | None = None,
            items: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """红/黄/绿分布 + 评级分布 + 六维均分 + 最差三家。"""
    if snap is None:
        snap = ensure(None)
    rows = list(items) if items is not None else [
        _row_out(r) for r in dao.query(
            f"SELECT {_PROFILE_COLS} FROM jac_supplier_t1_profile WHERE snapshot_date=%s ORDER BY "
            "risk_score DESC", (snap,), limit=2000,
        )
    ]
    bands = {"红": 0, "黄": 0, "绿": 0}
    grades = {"A": 0, "B": 0, "C": 0, "D": 0, "E": 0}
    dim_keys = [d["code"] for d in dimensions()]
    dim_sum: dict[str, list[float]] = {k: [] for k in dim_keys}
    scores: list[float] = []
    for r in rows:
        key = r["band"] if r["band"] in bands else "红"
        bands[key] += 1
        if r["grade"] in grades:
            grades[r["grade"]] += 1
        if r["score"] is not None:
            scores.append(float(r["score"]))
        for d in r.get("dims") or []:
            if d.get("code") in dim_sum and d.get("score") is not None:
                dim_sum[d["code"]].append(float(d["score"]))
    worst = sorted(rows, key=lambda r: (r["score"] if r["score"] is not None else 0))[:3]
    return {
        "snapshotDate": snap.isoformat(),
        "total": len(rows),
        "bands": bands,
        "grades": grades,
        "veto": sum(1 for r in rows if r["veto"]),
        "avgScore": round(sum(scores) / len(scores), 2) if scores else None,
        "dimAvg": {
            k: (round(sum(v) / len(v), 2) if v else None) for k, v in dim_sum.items()
        },
        "worst": [
            {"code": r["code"], "name": r["name"], "score": r["score"],
             "band": r["band"], "grade": r["grade"], "risk": r["risk"]}
            for r in worst
        ],
    }


def profiles(snapshot: Any = None, *, band: str | None = None, risk: str | None = None,
             keyword: str | None = None, veto_only: bool = False,
             page: int = 1, page_size: int = 20) -> dict[str, Any]:
    """T1 画像列表（红在前、风险分高的在前）。"""
    snap = ensure(snapshot)
    where = "WHERE snapshot_date=%s"
    params: list[Any] = [snap]
    if band:
        b = str(band).strip()
        if b not in BAND_ORDER:
            raise bad_param(f"band 只能是 红/黄/绿，收到 {band!r}")
        where += " AND band=%s"
        params.append(b)
    if risk:
        where += " AND risk_level=%s"
        params.append(str(risk).strip())
    if veto_only:
        where += " AND veto_flag=1"
    if keyword:
        where += " AND (supplier_code LIKE %s OR supplier_name LIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql = f"SELECT {_PROFILE_COLS} FROM jac_supplier_t1_profile {where} "
    # 红在前 → 风险分高的在前 → 总分低的在前
    sql += ("ORDER BY FIELD(band, '红', '黄', '绿'), risk_score DESC, total_score ASC")
    rows, total = dao.paginate(sql, params, page=page, page_size=page_size)
    items = [_row_out(r) for r in rows]
    return {
        "snapshotDate": snap.isoformat(),
        "rows": items,
        "total": total,
        "stats": summary(snap),
        "page": max(1, int(page or 1)),
        "pageSize": max(1, min(500, int(page_size or 20))),
    }


def _events(table: str, code: str, snap: date, cols: str) -> list[dict[str, Any]]:
    try:
        return dao.query(
            f"SELECT {cols} FROM `{dao.assert_table(table)}` "
            "WHERE snapshot_date=%s AND supplier_code=%s ORDER BY occurred_on DESC, id DESC",
            (snap, code), limit=500,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("事件明细不可读 %s/%s: %s", table, code, exc)
        return []


def _change_events_of(code: str, snap: date) -> list[dict[str, Any]]:
    rows = _events("jac_supplier_t1_change_event", code, snap,
                   "event_no, source, ref_no, material_no, material_name, occurred_on, qty, reason")
    return [{
        "eventNo": (r.get("event_no") or "").strip(),
        "source": (r.get("source") or "").strip(),
        "refNo": (r.get("ref_no") or "").strip(),
        "materialNo": (r.get("material_no") or "").strip(),
        "materialName": (r.get("material_name") or "").strip(),
        "occurredOn": str(r.get("occurred_on") or "")[:10],
        "qty": round_or_none(as_float(r.get("qty")), 2),
        "reason": (r.get("reason") or "").strip(),
    } for r in rows]


def _claim_events_of(code: str, snap: date) -> list[dict[str, Any]]:
    rows = _events("jac_supplier_t1_claim_event", code, snap,
                   "event_no, batch_no, material_no, material_name, defect_level, "
                   "defect_qty, unit_amount, amount, occurred_on")
    return [{
        "eventNo": (r.get("event_no") or "").strip(),
        "batchNo": (r.get("batch_no") or "").strip(),
        "materialNo": (r.get("material_no") or "").strip(),
        "materialName": (r.get("material_name") or "").strip(),
        "defectLevel": (r.get("defect_level") or "").strip(),
        "defectQty": round_or_none(as_float(r.get("defect_qty")), 2),
        "unitAmount": round_or_none(as_float(r.get("unit_amount")), 2),
        "amount": round_or_none(as_float(r.get("amount")), 2),
        "occurredOn": str(r.get("occurred_on") or "")[:10],
    } for r in rows]


def profile(code: str, snapshot: Any = None) -> dict[str, Any]:
    """单个 T1 供应商的画像卡 + 六维明细 + 变更/索赔事件 + 穿透。"""
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    snap = ensure(snapshot)
    raw = dao.query_one(
        f"SELECT {_PROFILE_COLS} FROM jac_supplier_t1_profile "
        "WHERE snapshot_date=%s AND supplier_code=%s", (snap, key),
    )
    if not raw:
        raise not_found(f"供应商 {key} 在该快照无 T1 画像（仅 T1 级建模）")
    card = _row_out(raw)
    card["changeEvents"] = _change_events_of(key, snap)
    card["claimEvents"] = _claim_events_of(key, snap)

    own = card["score"]
    kids = score._children_map(score._master()).get(key, [])
    child_scores = _child_scores(snap)
    child_list = [child_scores[c] for c in kids if c in child_scores]
    child_avg = round(sum(child_list) / len(child_list), 2) if child_list else None
    pen = _cfg().get("penetration") or {"own": 0.75, "child": 0.25}
    effective = own if (own is None or child_avg is None) else round(
        float(pen["own"]) * float(own) + float(pen["child"]) * child_avg, 2)
    card["penetration"] = {
        "own": own,
        "child": child_avg,
        "penetration": effective,
        "children": [{"code": c, "name": (score._master().get(c, {}).get("supplier_name") or "").strip(),
                      "score": child_scores.get(c)} for c in kids],
    }
    return card


def trend(code: str, days: int = 90) -> dict[str, Any]:
    """某供应商历次快照的分/评级/色带轨迹。"""
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    span = max(1, min(int(days or 90), 365))
    since = date.today() - timedelta(days=span)
    rows = dao.query(
        "SELECT snapshot_date, total_score, grade, band, risk_level, risk_score, veto_flag "
        "FROM jac_supplier_t1_profile WHERE supplier_code=%s AND snapshot_date>=%s "
        "ORDER BY snapshot_date",
        (key, since), limit=400,
    )
    if not rows:
        rows = dao.query(
            "SELECT snapshot_date, total_score, grade, band, risk_level, risk_score, veto_flag "
            "FROM jac_supplier_t1_profile WHERE supplier_code=%s "
            "ORDER BY snapshot_date DESC LIMIT 60",
            (key,), limit=64,
        )
        rows = list(reversed(rows))
    if not rows:
        raise not_found(f"供应商 {key} 尚无 T1 画像记录")
    name = (score._master().get(key, {}).get("supplier_name") or "").strip()
    return {
        "code": key,
        "name": name,
        "points": [{
            "date": str(r.get("snapshot_date"))[:10],
            "score": round_or_none(as_float(r.get("total_score")), 2),
            "grade": (r.get("grade") or "").strip(),
            "band": (r.get("band") or "").strip(),
            "risk": (r.get("risk_level") or "").strip(),
        } for r in rows],
    }
