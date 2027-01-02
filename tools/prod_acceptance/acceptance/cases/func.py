# -*- coding: utf-8 -*-
"""FUNC-001/002：独立算法复算与统计口径。"""
from __future__ import annotations

import math
from typing import Any

from ..context import CaseContext
from ..errors import Blocked
from ..models import BLOCKED, CaseSpec, Outcome
from .common import as_float, as_int, envelope_ok, has_secret_fields


def _spc_expected(values: list[float], lsl: float, usl: float) -> dict[str, Any] | None:
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    sd = math.sqrt(var)
    if sd <= 0:
        return None
    mr = [abs(values[i] - values[i - 1]) for i in range(1, n)]
    mr_bar = sum(mr) / len(mr) if mr else 0.0
    sd_within = (mr_bar / 1.128) if mr_bar > 0 else sd
    if sd_within <= 0:
        return None

    def stat(sigma: float) -> tuple[float, float]:
        low = (mean - lsl) / (3.0 * sigma)
        high = (usl - mean) / (3.0 * sigma)
        return min(low, high), (usl - lsl) / (6.0 * sigma)

    cpk, cp = stat(sd_within)
    ppk, pp = stat(sd)
    index = min(cpk, ppk)
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "sdWithin": sd_within,
        "cp": cp,
        "cpk": cpk,
        "pp": pp,
        "ppk": ppk,
        "index": index,
        "basis": "within" if cpk < ppk else "overall",
    }


def _num_equal(a: Any, b: float, tol: float) -> bool:
    v = as_float(a)
    return v is not None and abs(v - b) <= tol


def run_spc(ctx: CaseContext) -> Outcome:
    _, token = ctx.any_token()
    points = ctx.config.section("cases").get("spc_points") or ["MQ-03"]
    if not isinstance(points, list):
        points = ["MQ-03"]
    points = [str(p) for p in points][:3]

    checked_series = False
    valid_points = 0
    for point in points:
        cpk_resp = ctx.http.request(
            "GET", "/api/v1/spc/cpk", query={"point": point, "days": 14}, token=token
        )
        if cpk_resp.status == 400 and cpk_resp.code == 40003:
            ctx.info(f"点位 {point}", "配置点位不存在，跳过")
            continue
        if not envelope_ok(ctx, cpk_resp, f"点位 {point} Cpk 接口"):
            continue
        valid_points += 1
        cpk = ctx.data_dict(cpk_resp)
        n = as_int(cpk.get("n")) or 0
        lsl, usl = as_float(cpk.get("lsl")), as_float(cpk.get("usl"))
        cpk_v, ppk_v, index_v = as_float(cpk.get("cpk")), as_float(cpk.get("ppk")), as_float(cpk.get("index"))
        ctx.check(
            f"点位 {point} 索引取 Cpk/Ppk 更保守值",
            (index_v is not None and all(v is not None for v in (cpk_v, ppk_v))
             and abs(index_v - min(cpk_v, ppk_v)) <= 0.002),
            expected="index = min(cpk, ppk)",
            actual=f"cpk={cpk.get('cpk')}, ppk={cpk.get('ppk')}, index={cpk.get('index')}",
            severity=2,
            category="calculation",
        )

        if n < 2 or lsl is None or usl is None or lsl >= usl:
            ctx.info(f"点位 {point} 数据", f"n={n}，规格限不足，跳过独立复算")
            continue
        window = cpk.get("window") if isinstance(cpk.get("window"), dict) else {}
        start, stop = window.get("start"), window.get("stop")
        if not start or not stop:
            ctx.info(f"点位 {point} 窗口", "响应未给出窗口，跳过独立复算")
            continue
        series_resp = ctx.http.request(
            "GET", "/api/v1/spc/series",
            query={"point": point, "start": start, "end": stop, "limit": 20000},
            token=token,
        )
        if not envelope_ok(ctx, series_resp, f"点位 {point} 曲线接口"):
            continue
        series = ctx.data_dict(series_resp).get("series")
        if not isinstance(series, list):
            ctx.check(f"点位 {point} 曲线结构", False, expected="series 数组", actual=type(series).__name__, severity=2)
            continue
        values: list[float] = []
        for row in series:
            if isinstance(row, (list, tuple)) and len(row) >= 2:
                val = as_float(row[1])
                if val is not None:
                    values.append(val)
        if len(values) != n:
            ctx.info(
                f"点位 {point} 独立复算",
                f"Cpk 样本 n={n}，曲线可读样本 {len(values)}，窗口/上限不一致，未做公式复算",
            )
            continue
        expected = _spc_expected(values, lsl, usl)
        if expected is None:
            ctx.info(f"点位 {point} 独立复算", "标准差为 0 或样本不足，无定义")
            continue
        checked_series = True
        cpk_tol = max(0.05, abs(expected["cpk"]) * 0.01)
        ppk_tol = max(0.05, abs(expected["ppk"]) * 0.01)
        ctx.check(
            f"点位 {point} Cpk 公式复算",
            _num_equal(cpk.get("cpk"), expected["cpk"], cpk_tol),
            expected=f"{expected['cpk']:.4f}（MR/d2 组内σ，容差 {cpk_tol:.3f}）",
            actual=str(cpk.get("cpk")),
            severity=2,
            category="calculation",
        )
        ctx.check(
            f"点位 {point} Ppk 公式复算",
            _num_equal(cpk.get("ppk"), expected["ppk"], ppk_tol),
            expected=f"{expected['ppk']:.4f}（样本标准差，容差 {ppk_tol:.3f}）",
            actual=str(cpk.get("ppk")),
            severity=2,
            category="calculation",
        )
        ctx.check(
            f"点位 {point} 均值与标准差",
            _num_equal(cpk.get("mean"), expected["mean"], 0.02)
            and _num_equal(cpk.get("sd"), expected["sd"], 0.05),
            expected=f"mean≈{expected['mean']:.4f}, sd≈{expected['sd']:.4f}",
            actual=f"mean={cpk.get('mean')}, sd={cpk.get('sd')}",
            severity=3,
            category="calculation",
        )
        ctx.outcome.evidence.setdefault("spc", []).append(
            {
                "point": point,
                "n": n,
                "api": {"cpk": cpk.get("cpk"), "ppk": cpk.get("ppk"), "index": cpk.get("index")},
                "oracle": {k: round(expected[k], 4) for k in ("cpk", "ppk", "index")},
            }
        )

    if valid_points == 0:
        raise Blocked("配置的 SPC 点位均不可用，无法验证计算口径")
    if not checked_series and not any(ch.status == "fail" for ch in ctx.outcome.checks):
        ctx.outcome.verdict_override = BLOCKED
        ctx.outcome.notes.append("没有点位同时满足样本数与窗口一致，未完成独立公式复算；仅验证了索引组合关系")
    return ctx.outcome


def run_iqc(ctx: CaseContext) -> Outcome:
    _, token = ctx.any_token()
    resp = ctx.http.request(
        "GET", "/api/v1/iqc/stats", query={"days": 90, "group_by": "supplier"}, token=token
    )
    if not envelope_ok(ctx, resp, "IQC 统计接口"):
        return ctx.outcome
    data = ctx.data_dict(resp)

    def check_slot(prefix: str, slot: dict[str, Any], *, top: bool = False) -> None:
        total = as_int(slot.get("total"))
        ok = as_int(slot.get("ok")) or 0
        ng = as_int(slot.get("ng")) or 0
        concession = as_int(slot.get("concession")) or 0
        pending = as_int(slot.get("pending")) or 0
        decided = slot.get("decided") if "decided" in slot else ok + ng
        rate = as_float(slot.get("passRate"))
        expected_rate = round(100.0 * ok / decided, 1) if decided else 0.0
        ctx.check(
            f"{prefix} 合格率分母",
            as_int(decided) == ok + ng and rate is not None and abs(rate - expected_rate) <= 0.11,
            expected=f"decided=ok+ng={ok + ng}，passRate={expected_rate}",
            actual=f"decided={decided}，passRate={rate}",
            severity=2,
            category="calculation",
        )
        if total is not None:
            ctx.check(
                f"{prefix} 分桶合计",
                total == ok + ng + concession + pending,
                expected=str(ok + ng + concession + pending),
                actual=str(total),
                severity=3,
                category="calculation",
            )

    check_slot("IQC 总计", data, top=True)
    ctx.check(
        "IQC 合格率口径标记",
        data.get("passRateBasis") == "decided",
        expected="passRateBasis=decided",
        actual=str(data.get("passRateBasis")),
        severity=2,
        category="calculation",
    )
    groups = data.get("groups") if isinstance(data.get("groups"), list) else []
    ctx.check(
        "IQC 分组统计结构",
        isinstance(groups, list) and (len(groups) == 0 or isinstance(groups[0], dict)),
        expected="groups 为对象数组",
        actual=f"{len(groups)} 组",
        severity=3,
    )
    for idx, slot in enumerate(groups[:50]):
        if isinstance(slot, dict):
            check_slot(f"IQC 分组[{idx}]", slot)

    by_supplier = data.get("bySupplier") if isinstance(data.get("bySupplier"), list) else []
    for idx, slot in enumerate(by_supplier[:50]):
        if isinstance(slot, dict):
            check_slot(f"IQC 供应商[{idx}]", slot)

    ctx.outcome.evidence["iqc"] = {
        "total": data.get("total"),
        "decided": data.get("decided"),
        "passRate": data.get("passRate"),
        "groupsChecked": min(len(groups), 50),
        "suppliersChecked": min(len(by_supplier), 50),
    }
    return ctx.outcome


FUNC_SPC = CaseSpec(
    id="FUNC-001",
    name="SPC 能力指数独立复算",
    module="SPC 质量分析",
    l1="工序能力",
    l2="Cpk/Ppk",
    point="均值、标准差、组内σ、Cpk、Ppk 与保守索引",
    test_content="从曲线数据独立计算 Cpk/Ppk，与接口结果比较；验证 index 取更保守值",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/spc/cpk", "/api/v1/spc/series"),
    read_only=True,
    max_requests=12,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="SPC 能力指数计算口径与独立复算一致",
    priority="高",
    run=run_spc,
)

FUNC_IQC = CaseSpec(
    id="FUNC-002",
    name="IQC 合格率与统计分桶口径",
    module="来料质量",
    l1="IQC 统计",
    l2="合格率",
    point="合格率分母排除让步接收与待检，分桶合计一致",
    test_content="按原始分桶复算合格率，核对总计、分组和供应商统计",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/iqc/stats",),
    read_only=True,
    max_requests=5,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="IQC 合格率分母与分桶合计口径一致",
    priority="中",
    run=run_iqc,
)


def run_supplier(ctx: CaseContext) -> Outcome:
    """FUNC-003：供应商评分卡等级/风险映射与列表口径（只读）。"""
    _, token = ctx.any_token()
    resp = ctx.http.request(
        "GET", "/api/v1/supplier/scorecards",
        query={"page": 1, "page_size": 20}, token=token,
    )
    if not envelope_ok(ctx, resp, "供应商评分卡接口", severity=2):
        return ctx.outcome
    rows = ctx.items(resp)
    ctx.check(
        "评分卡返回列表结构",
        isinstance(resp.data, list),
        expected="data 为数组",
        actual=type(resp.data).__name__,
        severity=2,
    )
    risk_of = {"A": "低", "B": "低", "C": "中", "D": "高", "E": "高"}
    bad_score: list[str] = []
    bad_risk: list[str] = []
    for row in rows:
        code = str(row.get("code") or row.get("supplierCode") or "")
        score = as_float(row.get("score"))
        if score is None or not 0 <= score <= 100:
            bad_score.append(code)
        grade = str(row.get("grade") or "").strip().upper()
        expected_risk = risk_of.get(grade)
        if row.get("veto"):
            expected_risk = "高"
        risk = str(row.get("risk") or row.get("riskLevel") or "").strip()
        if expected_risk and risk and risk != expected_risk:
            bad_risk.append(code)
    ctx.check(
        "供应商总分范围",
        not bad_score,
        expected="0 ≤ score ≤ 100（无异常行）",
        actual=f"异常 {len(bad_score)}/{len(rows)}",
        severity=2,
        standard="供应商评分卡总分须位于 0–100",
    )
    ctx.check(
        "供应商等级与风险映射",
        not bad_risk,
        expected="A/B→低、C→中、D/E→高；一票否决强制高风险",
        actual=f"异常 {len(bad_risk)}/{len(rows)}",
        severity=2,
        standard="供应商评级与风险等级映射必须符合业务口径",
    )
    ctx.check(
        "评分卡响应不含敏感字段",
        not has_secret_fields(resp.json_body),
        expected="不含 password/token/secret 等字段",
        actual="、".join(has_secret_fields(resp.json_body)[:10]) or "无",
        severity=2,
        category="security",
        standard="业务接口不得输出账号口令或令牌材料",
    )
    lst = ctx.http.request(
        "GET", "/api/v1/supplier/list", query={"page": 1, "page_size": 5}, token=token,
    )
    envelope_ok(ctx, lst, "供应商主数据列表", severity=2)
    if rows:
        ctx.info("供应商评分样本", f"检查 {len(rows)} 条评分卡记录")
    else:
        ctx.info("供应商评分样本", "当前无评分卡数据")
    ctx.outcome.evidence["supplier"] = {
        "scorecardRows": len(rows), "badScore": len(bad_score), "badRisk": len(bad_risk),
        "listStatus": lst.status,
    }
    return ctx.outcome


FUNC_SUPPLIER = CaseSpec(
    id="FUNC-003",
    name="供应商评分卡等级与风险口径",
    module="供应商质量",
    l1="供应商画像",
    l2="评分卡与风险映射",
    point="总分范围、等级→风险映射、一票否决规则、响应脱敏",
    test_content="读取供应商评分卡与主数据列表，核对分数范围、等级风险映射及敏感字段",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/supplier/scorecards", "/api/v1/supplier/list"),
    read_only=True,
    max_requests=5,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="供应商画像评分范围与等级风险映射符合业务规则",
    priority="中",
    run=run_supplier,
)


def run_equipment(ctx: CaseContext) -> Outcome:
    """FUNC-004：设备健康度与 PdM 概览结构/分数范围（只读）。"""
    _, token = ctx.any_token()
    health = ctx.http.request("GET", "/api/v1/equipment/health", token=token)
    if not envelope_ok(ctx, health, "设备健康度接口", severity=2):
        return ctx.outcome
    data = ctx.data_dict(health)
    latest = data.get("latest") if isinstance(data.get("latest"), list) else []
    bad_latest: list[str] = []
    for row in latest:
        if not isinstance(row, dict):
            continue
        score = as_float(row.get("score"))
        if score is None or not 0 <= score <= 100:
            bad_latest.append(str(row.get("equipment") or row.get("code") or ""))
    trend = data.get("healthTrend") if isinstance(data.get("healthTrend"), list) else []
    bad_trend: list[str] = []
    for row in trend:
        if not isinstance(row, dict):
            continue
        for key in ("score", "score14"):
            if key in row:
                val = as_float(row.get(key))
                if val is None or not 0 <= val <= 100:
                    bad_trend.append(str(row.get("date") or ""))
                    break
    ctx.check(
        "设备健康度结构完整",
        isinstance(data.get("latest"), list) and isinstance(data.get("healthTrend"), list),
        expected="latest/healthTrend 为数组",
        actual=f"latest={type(data.get('latest')).__name__}，healthTrend={type(data.get('healthTrend')).__name__}",
        severity=2,
        standard="设备健康度接口应提供最新快照与趋势序列",
    )
    ctx.check(
        "设备健康度分数范围",
        not bad_latest and not bad_trend,
        expected="latest/healthTrend 的 score 在 0–100",
        actual=f"latest异常={len(bad_latest)}，trend异常={len(bad_trend)}",
        severity=2,
        standard="健康度评分模型取值范围为 0–100",
    )
    pdm = ctx.http.request("GET", "/api/v1/equipment/pdm/overview", token=token)
    if envelope_ok(ctx, pdm, "PdM 车间总览接口", severity=2):
        pdata = ctx.data_dict(pdm)
        ctx.check(
            "PdM 总览关键结构存在",
            "kpis" in pdata and ("matrix" in pdata or "topRisks" in pdata),
            expected="包含 kpis 与 matrix/topRisks",
            actual=f"keys={sorted(pdata.keys())[:12]}",
            severity=3,
            standard="PdM 总览需提供 KPI、区域矩阵或 TopN 风险结构",
        )
    ctx.outcome.evidence["equipment"] = {
        "latestCount": len(latest), "trendCount": len(trend),
        "badLatest": len(bad_latest), "badTrend": len(bad_trend),
        "pdmStatus": pdm.status,
    }
    return ctx.outcome


FUNC_EQUIPMENT = CaseSpec(
    id="FUNC-004",
    name="设备健康度与 PdM 总览口径",
    module="设备预测性维护",
    l1="健康度",
    l2="评分范围与趋势",
    point="latest/healthTrend 结构与 0–100 范围、PdM 总览关键结构",
    test_content="读取设备健康度与 PdM 总览接口，核对最新/趋势分数范围与关键字段结构",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/equipment/health", "/api/v1/equipment/pdm/overview"),
    read_only=True,
    max_requests=5,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="设备健康度与 PdM 总览数据结构及评分范围正确",
    priority="中",
    run=run_equipment,
)


def run_knowledge(ctx: CaseContext) -> Outcome:
    """FUNC-005：知识库/PFMEA 只读接口口径与自定义列表（只读）。"""
    _, token = ctx.any_token()
    kp = ctx.http.request(
        "GET", "/api/v1/knowledge/package",
        query={"include_fmea": 1, "limit_nodes": 20}, token=token,
    )
    if not envelope_ok(ctx, kp, "知识库全量包接口", severity=2):
        return ctx.outcome
    kdata = ctx.data_dict(kp)
    ctx.check(
        "知识库包关键结构",
        isinstance(kdata.get("stats"), dict)
        and isinstance(kdata.get("nodes"), list)
        and isinstance(kdata.get("categories"), (list, dict)),
        expected="包含 stats 对象、nodes 与 categories",
        actual=f"keys={sorted(kdata.keys())[:10]}",
        severity=2,
        standard="知识库包应返回分类、节点与统计信息",
    )
    fs = ctx.http.request("GET", "/api/v1/fmea/stats", token=token)
    if envelope_ok(ctx, fs, "PFMEA 统计接口", severity=2):
        sdata = ctx.data_dict(fs)
        total = as_int(sdata.get("total"))
        high_risk = as_int(sdata.get("highRisk"))
        ctx.check(
            "PFMEA 统计字段与范围",
            total is not None and total >= 0
            and high_risk is not None and 0 <= high_risk <= total,
            expected="total ≥0 且 0 ≤ highRisk ≤ total",
            actual=f"total={sdata.get('total')}，highRisk={sdata.get('highRisk')}",
            severity=2,
            standard="PFMEA 统计数据应满足基本计数一致性",
        )
    fl = ctx.http.request(
        "GET", "/api/v1/fmea/list",
        query={"page": 1, "page_size": 5}, token=token,
    )
    if envelope_ok(ctx, fl, "PFMEA 列表接口", severity=2):
        ctx.check(
            "PFMEA 列表响应脱敏",
            not has_secret_fields(fl.json_body),
            expected="不含 password/token/secret 等字段",
            actual="、".join(has_secret_fields(fl.json_body)[:10]) or "无",
            severity=2,
            category="security",
            standard="业务查询响应不得返回敏感凭据字段",
        )
    ctx.outcome.evidence["knowledge"] = {
        "nodeCount": len(kdata.get("nodes") or []),
        "fmeaStatsStatus": fs.status,
        "fmeaListStatus": fl.status,
    }
    return ctx.outcome


FUNC_KNOWLEDGE = CaseSpec(
    id="FUNC-005",
    name="知识库与 PFMEA 只读口径",
    module="知识库与 PFMEA",
    l1="知识包与失效模式",
    l2="只读查询与统计",
    point="知识包结构、PFMEA 统计一致性、列表脱敏",
    test_content="读取知识库全量包、PFMEA 统计与列表接口，核对关键结构、计数范围及敏感字段",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/knowledge/package", "/api/v1/fmea/stats", "/api/v1/fmea/list"),
    read_only=True,
    max_requests=5,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="知识库与 PFMEA 只读查询结构完整、统计一致且响应脱敏",
    priority="中",
    run=run_knowledge,
)


def run_rectify_inspect(ctx: CaseContext) -> Outcome:
    """FUNC-006：整改与巡检只读列表/概览口径（只读）。"""
    _, token = ctx.any_token()
    rectify = ctx.http.request(
        "GET", "/api/v1/rectify/list",
        query={"page": 1, "page_size": 5}, token=token,
    )
    if not envelope_ok(ctx, rectify, "整改工单列表接口", severity=2):
        return ctx.outcome
    meta = (rectify.envelope or {}).get("meta") or {}
    ctx.check(
        "整改列表分页结构",
        isinstance(rectify.data, list) and as_int(meta.get("page")) == 1
        and as_int(meta.get("page_size")) == 5 and as_int(meta.get("total")) is not None,
        expected="data 为数组且 meta 含 page=1/page_size=5/total",
        actual=f"data={type(rectify.data).__name__}，page={meta.get('page')}，page_size={meta.get('page_size')}，total={meta.get('total')}",
        severity=2,
        standard="整改工单列表应返回统一分页元信息",
    )
    inspect = ctx.http.request("GET", "/api/v1/inspect/overview", token=token)
    if envelope_ok(ctx, inspect, "巡检总览接口", severity=2):
        idata = ctx.data_dict(inspect)
        task_total = as_int(idata.get("taskTotal"))
        alarms = idata.get("alarms")
        ctx.check(
            "巡检总览关键字段",
            task_total is not None and task_total >= 0 and alarms is not None,
            expected="taskTotal≥0 且包含 alarms",
            actual=f"taskTotal={idata.get('taskTotal')}，alarms={type(alarms).__name__}",
            severity=2,
            standard="巡检总览应返回计划数量与告警计数",
        )
    ctx.outcome.evidence["rectifyInspect"] = {
        "rectifyTotal": meta.get("total"),
        "rectifyRows": len(rectify.data) if isinstance(rectify.data, list) else None,
        "inspectStatus": inspect.status,
    }
    return ctx.outcome


FUNC_RECTIFY = CaseSpec(
    id="FUNC-006",
    name="整改与巡检只读统计口径",
    module="整改闭环与巡检",
    l1="列表与总览",
    l2="分页与计数",
    point="整改列表分页元信息、巡检总览 taskTotal/alarms 结构",
    test_content="读取整改工单列表与巡检总览接口，核对统一分页结构和关键计数字段",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/rectify/list", "/api/v1/inspect/overview"),
    read_only=True,
    max_requests=5,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="整改与巡检只读接口返回正确分页与统计数据",
    priority="中",
    run=run_rectify_inspect,
)
