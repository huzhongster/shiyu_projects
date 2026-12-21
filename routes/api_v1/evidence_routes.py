# -*- coding: utf-8 -*-
"""routes.api_v1.evidence_routes —— 区块链存证（台账 / 校验 / 补链 / 看板）。

为什么单独一个路由组
    存证不是某个业务域的子功能：追溯、SPC、整改、供应商、巡检、时序异常、
    报告都可能要「留一份不可篡改的凭据」。所以这里按**横向能力**建组，
    前端左侧栏也是独立的「区块链存证」页签。

端点（前缀 ``/api/v1/evidence``）
    只读  GET  /types        可选存证类型（含是否需要显式 payload）
          GET  /list         台账分页（不返回 payload 全文）
          GET  /detail       单条详情（含 payload，用于「复算哈希」）
          GET  /stats        看板数据（状态/类型分布 + 趋势 + 成功率）
          GET  /chain-info   网关连通性与链配置（脱敏，不泄露凭证）
    写入  POST /submit       登记并存证（支持 ref_id 单条 / ref_ids 批量）
          POST /verify       回链上校验（重算 dataDetails 哈希）
          POST /retry        补链（对 failed / local_hash 的行重新上链）

设计约定
    * 写接口一律 POST + Query 参数（与 ``rectify_routes`` / ``inspect_routes``
      一致，前端 ``httpPost(path, params)`` 直接拼 querystring）。
    * 存证**不能**阻断业务：``submit`` 失败时返回 ``ok:false`` + 台账状态
      ``failed`` + ``lastError``，HTTP 仍是 200；只有「配置不可用」这种
      运维级问题才出 503。
    * 列表接口**绝不**返回 ``payload``（可能几百 KB），详情才返回。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, Body, Query

from core import api_errors, baas_config
from core.baas_client import BaaSError
from routes.api_v1.envelope import (
    Timer,
    new_trace_id,
    ok,
    ok_page,
)
from services import evidence as evidence_service

router = APIRouter(prefix="/evidence", tags=["v1 · evidence"])
logger = logging.getLogger("jac_s800.routes.evidence")

#: 惰性补链节流：同一进程 60 秒内最多触发一次，且放到后台线程执行。
#: 生产环境若 BaaS 网关位于私有网络、当前不可达，同步补偿会让 /list、/stats
#: 先卡几十秒（每行超时重试），前端 15s 超时后整页就像“获取不到上链信息”。
_COMPENSATE_LOCK = threading.Lock()
_LAST_COMPENSATE_AT = 0.0
_COMPENSATE_COOLDOWN_S = 60.0

_STORE_HINT = (
    "检查 .env.{env} 的 JAC_BAAS_*（BASE_URL 形如 http://host:port/luc/api，"
    "URI=协议号，NODE_ID=ZLTC1:1 / CHAIN_ID=1）；"
    "网关不可达或凭据异常时存证接口返回本错误，不影响其他业务。"
    "需要纯演示时可临时设 JAC_BAAS_MODE=mock 走本地模拟链。"
    "排障步骤见 docs/区块链存证对接待办.md"
)


def _store_error(exc: Exception):
    """把配置/网关异常翻译成统一的 ``503 STORE_UNAVAILABLE``。"""
    return api_errors.store_unavailable(
        f"区块链存证服务不可用：{exc}",
        hint=_STORE_HINT,
        detail={"type": type(exc).__name__},
    )


#: 兼容入口（``trace_routes``）复用同一套 503 错误文案
store_error = _store_error


def _lazy_compensate() -> None:
    """在 API 入口触发**异步、节流**的惰性补链，绝不阻塞主请求。

    背景：生产 GaussDB/私有化环境里 BaaS 网关可能不可达。旧实现同步调用
    ``compensate()``，每行失败都要按 15s×3 次重试，请求在查询台账之前就
    超时，表现为区块链页整页没有数据、看不到链配置/上链信息。
    """
    global _LAST_COMPENSATE_AT
    now = time.monotonic()
    with _COMPENSATE_LOCK:
        if now - _LAST_COMPENSATE_AT < _COMPENSATE_COOLDOWN_S:
            return
        _LAST_COMPENSATE_AT = now

    def _run() -> None:
        try:
            evidence_service.compensate()
        except Exception as exc:  # noqa: BLE001 - 补偿是尽力而为
            logger.debug("惰性补链后台执行失败（已忽略）：%s: %s", type(exc).__name__, exc)

    threading.Thread(target=_run, daemon=True, name="evidence-compensate").start()


# ── 只读 ─────────────────────────────────────────────────────
@router.get("/types", summary="存证类型清单（含是否需要显式 payload）")
def evidence_types():
    with Timer() as t:
        data = evidence_service.kind_options()
    return ok({"items": data, "total": len(data)}, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/list", summary="存证台账分页（不含 payload 全文）")
def evidence_list(
    kind: str | None = Query(None, description="存证类型，缺省全部"),
    status: str | None = Query(None, description="local_hash/pending/chained/failed/verified/mismatch"),
    keyword: str | None = Query(None, description="模糊匹配 refId / 摘要 / dataId / 哈希"),
    start: str | None = Query(None, description="登记时间起（YYYY-MM-DD）"),
    end: str | None = Query(None, description="登记时间止"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    if kind and kind not in evidence_service.KINDS:
        raise api_errors.bad_param(
            f"不支持的存证类型：{kind}",
            hint=f"可选：{', '.join(evidence_service.KINDS)}",
            detail={"field": "kind"},
        )
    # 只读台账查询不触发任何补链/网络访问，避免 BaaS 抖动拖死页面
    with Timer() as t:
        items, total, page, page_size = evidence_service.list_page(
            kind=kind, status=status, keyword=keyword, start=start, end=end,
            page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/detail", summary="单条存证详情（含 payload，可复算哈希）")
def evidence_detail(
    kind: str = Query(..., description="存证类型"),
    ref_id: str = Query(..., description="被存证对象业务 ID"),
):
    with Timer() as t:
        item = evidence_service.detail(kind, ref_id)
    if not item:
        raise api_errors.not_found(
            f"未找到存证记录：{kind}:{ref_id}",
            hint="先在「存证台账」页提交，或确认类型/业务 ID 是否正确",
        )
    return ok(item, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/stats", summary="存证看板（状态/类型分布 + 趋势 + 成功率）")
def evidence_stats(days: int = Query(7, ge=1, le=90, description="趋势天数")):
    # 只读看板统计不触发补链/外部网关请求；否则 BaaS 超时会让整页拿不到数据
    with Timer() as t:
        data = evidence_service.stats(days=days)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/chain-info", summary="链配置与网关连通性（脱敏）")
def evidence_chain_info():
    with Timer() as t:
        try:
            data = evidence_service.chain_info()
        except baas_config.BaaSConfigError as exc:
            raise _store_error(exc) from exc
        except BaaSError as exc:
            raise _store_error(exc) from exc
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 写入 ─────────────────────────────────────────────────────
@router.post("/submit", summary="登记并存证（单条 ref_id 或批量 ref_ids）")
def evidence_submit(
    kind: str = Query(..., description="存证类型，见 GET /evidence/types"),
    ref_id: str | None = Query(None, description="单条：被存证对象业务 ID"),
    ref_ids: str | None = Query(None, description="批量：逗号分隔的业务 ID（最多 200）"),
    summary: str | None = Query(None, description="人读摘要，缺省自动生成"),
    occurred_at: str | None = Query(None, description="业务发生时间，缺省取明细里的时间"),
    chain: int = Query(1, ge=0, le=1, description="1 立即上链 / 0 只登记本地哈希"),
    payload: Any = Body(None, description="显式存证内容（trace / rca 等无统一来源时必填）"),
):
    ids = [x.strip() for x in str(ref_ids or "").split(",") if x.strip()]
    if ids and len(ids) > 1:
        if payload is not None:
            raise api_errors.bad_param(
                "批量提交（多个 ref_ids）不支持统一 payload，请改为单条提交或去掉 payload",
                detail={"field": "payload"},
            )
        if summary is not None or occurred_at is not None:
            raise api_errors.bad_param(
                "批量提交（多个 ref_ids）不支持 summary / occurred_at",
                detail={"field": "summary" if summary is not None else "occurred_at"},
            )
    _lazy_compensate()
    try:
        with Timer() as t:
            if ids:
                data = evidence_service.submit_batch(
                    kind, ids,
                    payloads={ids[0]: payload} if payload is not None and len(ids) == 1 else None,
                    chain=bool(chain),
                )
            else:
                if not (ref_id or "").strip():
                    raise api_errors.bad_param(
                        "ref_id 与 ref_ids 至少给一个", detail={"field": "ref_id"}
                    )
                data = evidence_service.submit(
                    kind, ref_id.strip(), payload=payload, summary=summary,
                    occurred_at=occurred_at, chain=bool(chain),
                )
    except baas_config.BaaSConfigError as exc:
        raise _store_error(exc) from exc
    except BaaSError as exc:
        raise _store_error(exc) from exc
    except evidence_service.EvidenceError as exc:
        raise api_errors.bad_param(str(exc)) from exc
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/verify", summary="链上校验（重算 dataDetails 哈希并比对）")
def evidence_verify(
    kind: str | None = Query(None, description="限定类型"),
    ref_id: str | None = Query(None, description="限定单条"),
    limit: int = Query(200, ge=1, le=500, description="本次最多校验条数"),
):
    try:
        with Timer() as t:
            data = evidence_service.verify(kind=kind, ref_id=ref_id, limit=limit)
    except baas_config.BaaSConfigError as exc:
        raise _store_error(exc) from exc
    except BaaSError as exc:
        raise _store_error(exc) from exc
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/retry", summary="补链（对 failed / local_hash 的记录重新上链）")
def evidence_retry(
    kind: str | None = Query(None, description="限定类型"),
    ref_id: str | None = Query(None, description="限定单条"),
    limit: int = Query(20, ge=1, le=200, description="本次最多补链条数"),
):
    try:
        with Timer() as t:
            data = evidence_service.retry(kind=kind, ref_id=ref_id, limit=limit)
    except baas_config.BaaSConfigError as exc:
        raise _store_error(exc) from exc
    except BaaSError as exc:
        raise _store_error(exc) from exc
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
