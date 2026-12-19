# -*- coding: utf-8 -*-
"""供应商质量画像 2.0 —— 六维算分、穿透评级、风险派生。

设计要点
--------
1. **单一算分函数**：真正的加权/插值/评级规则全在
   ``skills/_shared/jac_supplier_score.py``，本模块只负责「取数 → 调它 → 落库」。
   演示数据生成器 ``poc_demo_data/generate_data.py`` 调的是同一个函数，
   所以 ``mes_supplier_profile.quality_score`` 与本服务的 ``total_score`` 同口径。
2. **指标口径固定 28 天窗口**（``WINDOW_DAYS``），与生成器 ``SCORE_WINDOW_DAYS``、
   配置 ``window.snapshot_days`` 三处必须一致（tests/test_supplier_score.py 会断言）。
3. **异常影响维度取 MES 已统计数据**：``abnormal_freq / spc_rel_count / vin_count /
   unplanned_stop_min / rpn_avg`` 来自 ``mes_supplier_profile``——这是 MES 侧按
   供应商维度汇总好的事实，平台不重复实现一套 VIN 关联口径。
4. **结果落归档库** ``jac_supplier_scorecard`` + ``jac_supplier_dim_score``，
   可复算覆盖（同快照同供应商唯一键）。

为什么不把算分放在请求里
------------------------
一次全量算分要跨 6 张 MES 表、14 家供应商、3 个快照。放在 GET 里会让
``/supplier/profile`` 从 5ms 变成 300ms+。所以：巡检/首次访问触发 ``recompute``，
读接口只查归档库。
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Sequence

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, now, round_or_none
from skills._shared import jac_db, jac_supplier_score as engine
from dao import base as dao

logger = logging.getLogger("jac_s800.supplier_score")

__all__ = [
    "WINDOW_DAYS",
    "snapshots",
    "latest_snapshot",
    "dimensions",
    "recompute",
    "scorecards",
    "scorecard",
    "summary",
    "trend",
    "ensure_scorecards",
]

#: 指标统计窗口（天）。三处必须一致，见模块 docstring。
WINDOW_DAYS = 28
#: 评级排序（前端展示用）
GRADE_ORDER = ("E", "D", "C", "B", "A")
RISK_ORDER = {"高": 0, "中": 1, "低": 2}


# ══════════════════════════════════════════════════════════════════════
# 配置与维度元信息
# ══════════════════════════════════════════════════════════════════════
def dimensions() -> list[dict[str, Any]]:
    """六维定义（含权重与指标清单），前端雷达图/表头直接用。"""
    cfg = engine.load_config()
    out = []
    for dim in cfg.get("dims", []):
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
                }
                for ind in dim.get("indicators", [])
            ],
        })
    return out


def _cfg() -> dict[str, Any]:
    return engine.load_config()


# ══════════════════════════════════════════════════════════════════════
# 基础数据
# ══════════════════════════════════════════════════════════════════════
@ttl_cache(300, name="services.supplier_score.snaps")
def snapshots() -> list[date]:
    """MES 画像快照日（升序）。空表时返回空列表，由调用方决定降级。"""
    try:
        rows = jac_db.query(
            "SELECT DISTINCT snapshot_date FROM mes_supplier_profile ORDER BY snapshot_date",
            limit=100,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取画像快照失败: %s", exc)
        return []
    out: list[date] = []
    for r in rows:
        v = r.get("snapshot_date")
        if isinstance(v, datetime):
            v = v.date()
        if isinstance(v, date):
            out.append(v)
        elif v:
            try:
                out.append(date.fromisoformat(str(v)[:10]))
            except ValueError:
                continue
    return out


def latest_snapshot() -> date:
    """最新快照日；``mes_supplier_profile`` 为空时退回今天。"""
    snaps = snapshots()
    return snaps[-1] if snaps else date.today()


def _resolve_snapshot(value: Any) -> date:
    """把前端传来的 ``YYYY-MM-DD`` 解析成快照日，缺省= 最新快照。"""
    snaps = snapshots()
    if value in (None, "", "latest"):
        return snaps[-1] if snaps else date.today()
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        raise bad_param(f"日期格式应为 YYYY-MM-DD，收到 {value!r}")
    if snaps and d not in snaps:
        # 允许传窗口内任意日期，就近落到该日期或之前最近的快照
        prior = [s for s in snaps if s <= d]
        return prior[-1] if prior else snaps[0]
    return d


@ttl_cache(300, name="services.supplier_score.master")
def _master() -> dict[str, dict[str, Any]]:
    """供应商主数据 + 直接下级（穿透链）。"""
    # columns_of 返回 [{name, type, nullable, comment}, ...]，这里只要列名
    cols = {c["name"] for c in jac_db.columns_of("mes_supplier")}
    want = [c for c in ("supplier_code", "supplier_name", "short_name", "level_code",
                        "parent_supplier_code", "is_critical", "access_level",
                        "cert_expiry", "coop_status", "buyer", "sqe", "region") if c in cols]
    if not want:
        return {}
    rows = jac_db.query(f"SELECT {', '.join(want)} FROM mes_supplier", limit=1000)
    return {(r.get("supplier_code") or "").strip(): r for r in rows}


def _children_map(master: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    kids: dict[str, list[str]] = {}
    for code, row in master.items():
        parent = (row.get("parent_supplier_code") or "").strip()
        if parent and parent != code:
            kids.setdefault(parent, []).append(code)
    return kids


# ══════════════════════════════════════════════════════════════════════
# 指标聚合（口径必须与 generate_data.py::supplier_metrics 一致）
# ══════════════════════════════════════════════════════════════════════
def _iqc_metrics(code: str, lo: date, hi: date) -> dict[str, float]:
    # iqc_ppm 口径：不良件数 / 来料件数（即 SQ 常用的交付 PPM），
    # 不是「不良数 / 抽检数」——后者在抽样 8 件、批次 1300 件时会把 PPM 放大百倍。
    # defect_qty 在数据模型里是**批次级不良件数**（抽检发现 + 批次筛查推算）。
    sql = (
        "SELECT COUNT(*) AS rows_n, SUM(defect_qty) AS defects, "
        "       SUM(lot_size) AS units, "
        "       SUM(repeat_flag) AS repeats, "
        "       SUM(CASE WHEN defect_level='致命' THEN 1 ELSE 0 END) AS critical_rows "
        "FROM mes_iqc_inspection "
        "WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s"
    )
    head = jac_db.query_one(sql, (code, lo, hi)) or {}
    lots = jac_db.query(
        # 原写法 IF(SUM(x='合格')=COUNT(*), 1, 0) 是 MySQL 专有表达式，GaussDB
        # 的 M 兼容层没有 IF() 函数；CASE WHEN 两边都认（见 docs/多数据库兼容开发规范.md）。
        "SELECT batch_no, "
        "       CASE WHEN SUM(CASE WHEN judge_result='合格' THEN 1 ELSE 0 END) = COUNT(*) "
        "            THEN 1 ELSE 0 END AS lot_ok "
        "FROM mes_iqc_inspection "
        "WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s "
        "GROUP BY batch_no",
        (code, lo, hi), limit=2000,
    )
    critical = jac_db.query(
        "SELECT COUNT(DISTINCT batch_no) AS n FROM mes_iqc_inspection "
        "WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s AND defect_level='致命'",
        (code, lo, hi), limit=1,
    )
    n = int(head.get("rows_n") or 0)
    if not n:
        return {}
    out: dict[str, float] = {}
    if lots:
        ok = sum(1 for r in lots if int(r.get("lot_ok") or 0))
        out["iqc_pass_rate"] = ok / len(lots) * 100.0
    units = float(head.get("units") or 0) or 1.0
    out["iqc_ppm"] = float(head.get("defects") or 0) / units * 1e6
    out["iqc_critical_cnt"] = float((critical[0] or {}).get("n") or 0) if critical else 0.0
    out["iqc_repeat_rate"] = float(head.get("repeats") or 0) / n * 100.0
    return out


#: 过程能力：取窗口内的原始点，在 Python 侧算 Cpk / 超差 / R1 判异。
#: 刻意不在 SQL 里做——``REPLACE()`` 是 jac_db 的写操作关键字黑名单成员，
#: 而 RF/LF 同一零件的规格归并必须靠它。每供应商每窗口至多数千个点，代价可接受。
_SAMPLE_SQL = (
    "SELECT material_no, metric_code, sample_value "
    "FROM mes_supplier_process_sample "
    "WHERE supplier_code=%s AND DATE(measured_at) BETWEEN %s AND %s "
    "ORDER BY measured_at"
)


@ttl_cache(600, name="services.supplier_score.specs")
def _spec_map() -> dict[tuple[str, str], dict[str, float]]:
    """``(material_no, metric_code) -> {lsl, usl, target}``。"""
    try:
        rows = jac_db.query(
            "SELECT material_no, metric_code, lsl, usl, target FROM mes_supplier_metric_spec",
            limit=1000,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取指标规格失败: %s", exc)
        return {}
    out: dict[tuple[str, str], dict[str, float]] = {}
    for r in rows:
        out[(( r.get("material_no") or "").strip(), (r.get("metric_code") or "").strip())] = {
            "lsl": as_float(r.get("lsl")),
            "usl": as_float(r.get("usl")),
            "target": as_float(r.get("target")),
        }
    return out


def _lf(material_no: str) -> str:
    """涂装物料号归一化钩子（保留空实现，避免调用方分叉）。

    旧版用于把左右门同零件归并到同一规格；涂装物料号本身唯一，无需归并。
    """
    return material_no


def _std(values: Sequence[float]) -> float:
    """样本标准差（n-1），与生成器 ``_cpk`` 口径一致。"""
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    return var ** 0.5


def _process_metrics(code: str, lo: date, hi: date) -> dict[str, float]:
    try:
        rows = jac_db.query(_SAMPLE_SQL, (code, lo, hi), limit=20000)
    except Exception as exc:  # noqa: BLE001
        logger.warning("过程样本读取失败 %s: %s", code, exc)
        return {}
    if not rows:
        return {}
    specs = _spec_map()
    groups: dict[tuple[str, str], list[float]] = {}
    for r in rows:
        key = (_lf((r.get("material_no") or "").strip()), (r.get("metric_code") or "").strip())
        val = as_float(r.get("sample_value"))
        if val is None:
            continue
        groups.setdefault(key, []).append(val)

    cpks: list[float] = []
    red = ooc = ok_cnt = 0
    for key, values in groups.items():
        spec = specs.get(key)
        if not spec or spec.get("lsl") is None or spec.get("usl") is None:
            continue
        lsl, usl = float(spec["lsl"]), float(spec["usl"])
        red += sum(1 for v in values if v < lsl or v > usl)
        mean = sum(values) / len(values)
        sd = _std(values)
        if sd > 0:
            ooc += sum(1 for v in values if abs(v - mean) > 3 * sd)
            cpk = min((usl - mean) / (3 * sd), (mean - lsl) / (3 * sd))
            cpks.append(cpk)
            if cpk >= 1.33:
                ok_cnt += 1
    out: dict[str, float] = {"spc_red": float(red), "spc_judge": float(ooc)}
    if cpks:
        out["cpk_min"] = min(cpks)
        out["cpk_ok_pct"] = ok_cnt / len(cpks) * 100.0
    return out


def _delivery_metrics(code: str, lo: date, hi: date) -> dict[str, float]:
    row = jac_db.query_one(
        "SELECT COUNT(*) AS n, "
        "       SUM(CASE WHEN delay_days<=0 THEN 1 ELSE 0 END) AS ontime, "
        "       SUM(delay_days) AS delay_sum, "
        "       SUM(shortage_qty) AS shortage, SUM(order_qty) AS order_sum "
        "FROM mes_supplier_delivery "
        "WHERE supplier_code=%s AND actual_date BETWEEN %s AND %s",
        (code, lo, hi),
    ) or {}
    n = int(row.get("n") or 0)
    if not n:
        return {}
    order_sum = float(row.get("order_sum") or 0) or 1.0
    return {
        "otd_rate": float(row.get("ontime") or 0) / n * 100.0,
        "avg_delay_days": float(row.get("delay_sum") or 0) / n,
        "shortage_rate": float(row.get("shortage") or 0) / order_sum * 100.0,
    }


def _rectify_rows(code: str, snap: date) -> list[dict[str, Any]]:
    """供应商责任工单：MES 只读表 + 平台归档表（同一 rw_no 以归档为准）。"""
    rows: list[dict[str, Any]] = []
    try:
        rows.extend(jac_db.query(
            "SELECT rw_no, source, d8_due, create_time, plan_finish, actual_finish, status "
            "FROM mes_rectify_order "
            "WHERE supplier_code=%s AND DATE(create_time)<=%s",
            (code, snap), limit=500,
        ))
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 MES 整改工单失败 %s: %s", code, exc)
    try:
        have = {(r.get("rw_no") or "").strip() for r in rows}
        for r in dao.query(
            "SELECT rw_no, source, d8_due, create_time, plan_finish, actual_finish, status "
            "FROM jac_rectify_ticket WHERE supplier_code=%s AND DATE(create_time)<=%s",
            (code, snap), limit=500,
        ):
            key = (r.get("rw_no") or "").strip()
            if key in have:
                rows = [x for x in rows if (x.get("rw_no") or "").strip() != key]
            rows.append(r)
    except Exception as exc:  # noqa: BLE001
        logger.debug("归档整改工单不可用（首次启动未建表？）: %s", exc)
    return rows


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _rectify_metrics(code: str, snap: date) -> dict[str, float]:
    rows = _rectify_rows(code, snap)
    if not rows:
        return {}
    closed = [r for r in rows if (r.get("status") or "") == "已闭环"]
    overdue = 0
    for r in rows:
        if (r.get("status") or "") == "已闭环":
            continue
        plan = _as_date(r.get("plan_finish"))
        if plan and plan < snap:
            overdue += 1
    ontime = 0
    for r in closed:
        done = _as_date(r.get("actual_finish"))
        due = _as_date(r.get("d8_due"))
        if done and due and done <= due:
            ontime += 1
    srcs: dict[str, int] = {}
    for r in rows:
        key = (r.get("source") or "").strip()
        srcs[key] = srcs.get(key, 0) + 1
    return {
        "rw_close_rate": len(closed) / len(rows) * 100.0,
        "rw_overdue": float(overdue),
        "rw_8d_ontime_rate": (ontime / len(closed) * 100.0) if closed else 100.0,
        "rw_recurrence": float(sum(1 for v in srcs.values() if v > 1)),
    }


def _system_metrics(code: str, snap: date, master: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    expiry = _as_date(master.get("cert_expiry"))
    if expiry:
        out["cert_days_left"] = float((expiry - snap).days)
    try:
        row = jac_db.query_one(
            "SELECT score FROM mes_supplier_audit "
            "WHERE supplier_code=%s AND audit_date<=%s ORDER BY audit_date DESC LIMIT 1",
            (code, snap),
        )
        if row and row.get("score") is not None:
            out["audit_score"] = as_float(row.get("score")) or 0.0
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取审核分失败 %s: %s", code, exc)
    if master.get("access_level"):
        levels = _cfg().get("access_levels", {})
        if master["access_level"] in levels:
            out["access_score"] = float(levels[master["access_level"]])
    return out


@ttl_cache(120, name="services.supplier_score.impact")
def _impact_rows(snap: date) -> dict[str, dict[str, Any]]:
    try:
        rows = jac_db.query(
            "SELECT supplier_code, abnormal_freq, spc_rel_count, vin_count, "
            "       unplanned_stop_min, rpn_avg "
            "FROM mes_supplier_profile WHERE snapshot_date=%s",
            (snap,), limit=1000,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取异常影响指标失败: %s", exc)
        return {}
    return {(r.get("supplier_code") or "").strip(): r for r in rows}


def metrics_of(code: str, snap: date, impact: dict[str, Any],
               master_row: dict[str, Any]) -> dict[str, float]:
    """聚合某供应商在 28 天窗口内的全部指标（键与配置 anchors 一一对应）。"""
    lo = snap - timedelta(days=WINDOW_DAYS - 1)
    m: dict[str, float] = {}
    try:
        m.update(_iqc_metrics(code, lo, snap))
        m.update(_process_metrics(code, lo, snap))
        m.update(_delivery_metrics(code, lo, snap))
        m.update(_rectify_metrics(code, snap))
        m.update(_system_metrics(code, snap, master_row))
    except Exception as exc:  # noqa: BLE001
        logger.warning("指标聚合中断 %s: %s", code, exc)
    if impact:
        m["abnormal_freq"] = float(impact.get("abnormal_freq") or 0)
        m["spc_rel_count"] = float(impact.get("spc_rel_count") or 0)
        m["vin_count"] = float(impact.get("vin_count") or 0)
        m["unplanned_stop_min"] = float(impact.get("unplanned_stop_min") or 0)
        if impact.get("rpn_avg") is not None:
            m["rpn_avg"] = as_float(impact.get("rpn_avg")) or 0.0
    return m


# ══════════════════════════════════════════════════════════════════════
# 一票否决
# ══════════════════════════════════════════════════════════════════════
def veto_reason(code: str, snap: date, master_row: dict[str, Any]) -> str | None:
    """一票否决判定，与 ``generate_data.py::supplier_veto`` 规则一致。"""
    expiry = _as_date(master_row.get("cert_expiry"))
    if expiry and expiry < snap:
        return f"资质证书已失效（{expiry.isoformat()}）"
    lo = snap - timedelta(days=WINDOW_DAYS - 1)
    try:
        hit = jac_db.query_one(
            "SELECT batch_no FROM mes_iqc_inspection "
            "WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s "
            "  AND defect_level='致命' LIMIT 1",
            (code, lo, snap),
        )
        if hit:
            return "统计窗口内出现致命缺陷"
    except Exception:  # noqa: BLE001
        pass
    try:
        row = jac_db.query_one(
            "SELECT MAX(corrective_due) AS due FROM mes_supplier_audit "
            "WHERE supplier_code=%s AND audit_date<=%s AND conclusion='有条件通过' "
            "  AND corrective_due IS NOT NULL AND corrective_due<%s",
            (code, snap, snap),
        )
        if row and row.get("due"):
            due = _as_date(row["due"])
            if due:
                return f"重大不符合项纠正措施逾期未闭环（{due.isoformat()}）"
    except Exception:  # noqa: BLE001
        pass
    return None


# ══════════════════════════════════════════════════════════════════════
# 算分与落库
# ══════════════════════════════════════════════════════════════════════
def _compute_all(snap: date) -> list[dict[str, Any]]:
    """对一个快照的所有供应商算分（两轮：先自身分，再算穿透）。"""
    master = _master()
    if not master:
        return []
    kids = _children_map(master)
    impact = _impact_rows(snap)
    total_stop = sum(float(r.get("unplanned_stop_min") or 0) for r in impact.values()) or 1.0

    staged: dict[str, dict[str, Any]] = {}
    for code, row in master.items():
        if not (row.get("coop_status") in (None, "", "在供", "试供")):
            continue
        m = metrics_of(code, snap, impact.get(code) or {}, row)
        m["stop_share_pct"] = float(m.get("unplanned_stop_min") or 0) / total_stop * 100.0
        veto = veto_reason(code, snap, row)
        level = (row.get("access_level") or "").strip() or None
        base = engine.compute(m, veto_reason=veto, children=(), level=level)
        staged[code] = {
            "code": code,
            "name": (row.get("supplier_name") or "").strip(),
            "level_code": (row.get("level_code") or "").strip(),
            "access_level": (row.get("access_level") or "").strip(),
            "metrics": m,
            "veto": veto,
            "own_score": base["own_score"],
        }

    cards: list[dict[str, Any]] = []
    for code, item in staged.items():
        child_scores = [staged[c]["own_score"] for c in kids.get(code, []) if c in staged]
        res = engine.compute(
            item["metrics"],
            veto_reason=item["veto"],
            children=child_scores,
            level=item["access_level"] or None,
        )
        cards.append({**item, "result": res})
    return cards


def recompute(snapshot: Any = None) -> dict[str, Any]:
    """重算并覆盖某快照的算分结果（幂等）。"""
    snap = _resolve_snapshot(snapshot)
    cards = _compute_all(snap)
    if not cards:
        return {"snapshot": snap.isoformat(), "suppliers": 0, "written": 0,
                "reason": "mes_supplier 为空或不可读"}
    cfg_version = str(_cfg().get("version", "1.0"))

    # 旧结果整体删除再插入：维度行随卡片一起重建，避免残留脏维度
    try:
        with dao.transaction() as cur:
            cur.execute("DELETE FROM jac_supplier_dim_score WHERE snapshot_date=%s", (snap,))
            cur.execute("DELETE FROM jac_supplier_scorecard WHERE snapshot_date=%s", (snap,))
    except Exception as exc:  # noqa: BLE001
        logger.error("清理旧算分结果失败 snapshot=%s: %s", snap, exc)
        raise

    written = 0
    for card in cards:
        res = card["result"]
        payload = {
            "snapshot_date": snap.isoformat(),
            "supplier_code": card["code"],
            "supplier_name": card["name"],
            "level_code": card["level_code"],
            "access_level": card["access_level"],
            "total_score": res["total_score"],
            "own_score": res["own_score"],
            "child_score_avg": res["child_score_avg"],
            "penetration_score": res["penetration_score"],
            "grade": res["grade"],
            "grade_label": res["grade_label"],
            "risk_level": res["risk_level"],
            "risk_score": res["risk_score"],
            "veto_flag": res["veto_flag"],
            "veto_reason": res["veto_reason"],
            "open_red_cnt": res["open_red_cnt"],
            "metrics": _json(card["metrics"]),
            "engine_version": cfg_version,
        }
        try:
            card_id = dao.insert(_insert_sql("jac_supplier_scorecard", payload), list(payload.values()))
        except Exception as exc:  # noqa: BLE001
            logger.error("写入算分卡失败 %s: %s", card["code"], exc)
            continue
        written += 1
        for dim in res["dims"]:
            dim_payload = {
                "scorecard_id": card_id,
                "snapshot_date": snap.isoformat(),
                "supplier_code": card["code"],
                "dim_code": dim["code"],
                "dim_name": dim["name"],
                "weight": dim["weight"],
                "score": dim["score"],
                "contribution": dim["contribution"],
                "indicators": _json(dim["indicators"]),
            }
            try:
                dao.execute(_insert_sql("jac_supplier_dim_score", dim_payload),
                            list(dim_payload.values()))
            except Exception as exc:  # noqa: BLE001
                logger.warning("写入维度明细失败 %s/%s: %s", card["code"], dim["code"], exc)

    logger.info("画像重算完成 snapshot=%s suppliers=%d", snap, written)
    return {"snapshot": snap.isoformat(), "suppliers": len(cards), "written": written,
            "computedAt": now()}


def _json(value: Any) -> str:
    """JSON 列写入值（pymysql 不接受 dict/list 作参数，必须自己序列化）。"""
    return json.dumps(value, ensure_ascii=False, default=str)


def _insert_sql(table: str, data: dict[str, Any]) -> str:
    cols = ", ".join(f"`{k}`" for k in data)
    marks = ", ".join(["%s"] * len(data))
    return f"INSERT INTO `{dao.assert_table(table)}` ({cols}) VALUES ({marks})"

# ══════════════════════════════════════════════════════════════════════
# 读取
# ══════════════════════════════════════════════════════════════════════
_CARD_COLS = (
    "id, snapshot_date, supplier_code, supplier_name, level_code, access_level, "
    "total_score, own_score, child_score_avg, penetration_score, grade, grade_label, "
    "risk_level, risk_score, veto_flag, veto_reason, open_red_cnt, metrics, engine_version"
)


def _card_out(raw: dict[str, Any]) -> dict[str, Any]:
    metrics = dao.payload_of(raw.get("metrics"), {}) or {}
    if not isinstance(metrics, dict):
        metrics = {}
    return {
        "code": (raw.get("supplier_code") or "").strip(),
        "name": (raw.get("supplier_name") or "").strip(),
        "level": (raw.get("level_code") or "").strip(),
        "accessLevel": (raw.get("access_level") or "").strip(),
        "snapshotDate": str(raw.get("snapshot_date"))[:10],
        "score": round_or_none(as_float(raw.get("total_score")), 2),
        "ownScore": round_or_none(as_float(raw.get("own_score")), 2),
        "childScore": round_or_none(as_float(raw.get("child_score_avg")), 2),
        "penetrationScore": round_or_none(as_float(raw.get("penetration_score")), 2),
        "grade": (raw.get("grade") or "").strip(),
        "gradeLabel": (raw.get("grade_label") or "").strip(),
        "risk": (raw.get("risk_level") or "低").strip(),
        "riskScore": round_or_none(as_float(raw.get("risk_score")), 2),
        "veto": bool(raw.get("veto_flag")),
        "vetoReason": (raw.get("veto_reason") or "").strip(),
        "openRed": int(raw.get("open_red_cnt") or 0),
        "engineVersion": (raw.get("engine_version") or "").strip(),
        "metrics": {k: round_or_none(as_float(v), 4) if isinstance(v, (int, float)) else v
                    for k, v in metrics.items()},
    }


def ensure_scorecards(snapshot: Any = None) -> date:
    """确保某快照已有算分结果，没有就地重算一次。"""
    snap = _resolve_snapshot(snapshot)
    try:
        n = dao.count("jac_supplier_scorecard", "snapshot_date=%s", (snap,))
    except Exception as exc:  # noqa: BLE001
        logger.warning("算分卡不可读（首次启动？）: %s", exc)
        n = 0
    if not n:
        recompute(snap)
    return snap


def scorecards(
    snapshot: Any = None,
    *,
    risk: str | None = None,
    grade: str | None = None,
    level: str | None = None,
    keyword: str | None = None,
    veto_only: bool = False,
) -> dict[str, Any]:
    """某快照的全部算分卡（按风险分降序）。"""
    snap = ensure_scorecards(snapshot)
    sql = f"SELECT {_CARD_COLS} FROM jac_supplier_scorecard WHERE snapshot_date=%s"
    params: list[Any] = [snap]
    if risk:
        sql += " AND risk_level=%s"
        params.append(risk)
    if grade:
        sql += " AND grade=%s"
        params.append(grade)
    if level:
        sql += " AND level_code=%s"
        params.append(level)
    if veto_only:
        sql += " AND veto_flag=1"
    if keyword:
        sql += " AND (supplier_code LIKE %s OR supplier_name LIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY risk_score DESC, total_score ASC"
    rows = dao.query(sql, params, limit=2000)
    items = [_card_out(r) for r in rows]
    return {
        "snapshotDate": snap.isoformat(),
        "rows": items,
        "stats": summary(snap, items=items) if items else summary(snap, items=[]),
    }


def scorecard(code: str, snapshot: Any = None) -> dict[str, Any]:
    """单个供应商的算分卡 + 六维明细。"""
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    snap = ensure_scorecards(snapshot)
    raw = dao.query_one(
        f"SELECT {_CARD_COLS} FROM jac_supplier_scorecard "
        "WHERE snapshot_date=%s AND supplier_code=%s",
        (snap, key),
    )
    if not raw:
        raise not_found(f"供应商 {key} 在该快照无算分结果")
    card = _card_out(raw)
    dims = _dims_of(int(raw["id"]))
    card["dimensions"] = dims
    card["children"] = _children_of(key)
    return card


def _dims_of(card_id: int) -> list[dict[str, Any]]:
    rows = dao.query(
        "SELECT dim_code, dim_name, weight, score, contribution, indicators "
        "FROM jac_supplier_dim_score WHERE scorecard_id=%s",
        (card_id,), limit=32,
    )
    order = {d["code"]: i for i, d in enumerate(dimensions())}
    out = []
    for r in rows:
        inds = dao.payload_of(r.get("indicators"), []) or []
        out.append({
            "code": (r.get("dim_code") or "").strip(),
            "name": (r.get("dim_name") or "").strip(),
            "weight": round_or_none(as_float(r.get("weight")), 1),
            "score": round_or_none(as_float(r.get("score")), 2),
            "contribution": round_or_none(as_float(r.get("contribution")), 2),
            "indicators": inds,
        })
    out.sort(key=lambda d: order.get(d["code"], 99))
    return out


def _children_of(code: str) -> list[dict[str, Any]]:
    master = _master()
    kids = _children_map(master).get(code, [])
    if not kids:
        return []
    return [{"code": c, "name": (master.get(c, {}).get("supplier_name") or "").strip(),
             "level": (master.get(c, {}).get("level_code") or "").strip()}
            for c in kids]


def summary(snap: date | None = None,
            items: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """评级/风险分布 + 均分 + 否决数。"""
    snap = snap or latest_snapshot()
    rows = list(items) if items is not None else [
        _card_out(r) for r in dao.query(
            f"SELECT {_CARD_COLS} FROM jac_supplier_scorecard WHERE snapshot_date=%s",
            (snap,), limit=2000,
        )
    ]
    grades = {g: 0 for g in reversed(GRADE_ORDER)}
    risks = {"高": 0, "中": 0, "低": 0}
    scores = []
    for r in rows:
        if r["grade"] in grades:
            grades[r["grade"]] += 1
        key = r["risk"] if r["risk"] in risks else "低"
        risks[key] += 1
        if r["score"] is not None:
            scores.append(float(r["score"]))
    return {
        "suppliers": len(rows),
        "veto": sum(1 for r in rows if r["veto"]),
        "avgScore": round(sum(scores) / len(scores), 2) if scores else None,
        "grades": grades,
        "risks": risks,
    }


def trend(code: str, limit: int = 8) -> dict[str, Any]:
    """某供应商历次快照的分/评级轨迹。"""
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    rows = dao.query(
        "SELECT snapshot_date, total_score, penetration_score, grade, risk_level, risk_score, "
        "       veto_flag FROM jac_supplier_scorecard WHERE supplier_code=%s "
        "ORDER BY snapshot_date DESC LIMIT %s",
        (key, max(1, min(int(limit or 8), 60))), limit=64,
    )
    if not rows:
        raise not_found(f"供应商 {key} 尚无算分记录")
    rows = list(reversed(rows))
    name = ""
    master = _master().get(key)
    if master:
        name = (master.get("supplier_name") or "").strip()
    return {
        "code": key,
        "name": name,
        "points": [
            {
                "date": str(r.get("snapshot_date"))[:10],
                "score": round_or_none(as_float(r.get("total_score")), 2),
                "penetration": round_or_none(as_float(r.get("penetration_score")), 2),
                "grade": (r.get("grade") or "").strip(),
                "risk": (r.get("risk_level") or "").strip(),
                "riskScore": round_or_none(as_float(r.get("risk_score")), 2),
                "veto": bool(r.get("veto_flag")),
            }
            for r in rows
        ],
        "generatedAt": now(),
    }
